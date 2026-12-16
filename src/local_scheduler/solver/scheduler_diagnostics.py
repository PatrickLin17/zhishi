from __future__ import annotations

from dataclasses import replace
from datetime import date

from local_scheduler.models import Assignment, Conflict, Employee, LockedAssignment, Shift, SolveResult
from local_scheduler.rules import rule_enabled
from local_scheduler.solver.scheduler_contracts import ScheduleInput
from local_scheduler.solver.scheduler_values import _date_range, _positions_match, _shift_overlaps_forecast, _target_position


class SchedulerDiagnosticsMixin:
    def _infeasible(self, conflict_type: str, message: str, suggestion: str) -> SolveResult:
        category = "staffing_shortage" if conflict_type == "missing_employee" else "unknown"
        status = "missing_ortools" if conflict_type == "missing_ortools" else "infeasible"
        termination_reason = "missing_ortools" if conflict_type == "missing_ortools" else "input_validation_failed"
        return SolveResult(
            status=status,
            engine="cp-sat",
            conflicts=[
                Conflict(
                    conflict_type=conflict_type,
                    severity="error",
                    message=message,
                    suggestion=suggestion,
                    root_cause_category=category,
                    excluded_candidates=[],
                    repair_options=[
                        {
                            "option_type": "fix_input_data",
                            "description": suggestion,
                            "affected_cells": [],
                            "expected_conflict_delta": -1,
                            "fairness_delta": 0,
                            "risk_level": "low",
                            "action_payload": {"conflict_type": conflict_type},
                        }
                    ],
                    explain_text=message,
                    next_best_action=suggestion,
                )
            ],
            summary=message,
            termination_reason=termination_reason,
            elapsed_seconds=0.0,
            model_statistics={"cp_sat_status": "INPUT_VALIDATION"},
        )
    def _coverage_gap_score(self, data: ScheduleInput, assignments: list[Assignment]) -> int:
        shifts = {shift.id: shift for shift in data.shifts}
        score = 0
        for demand in data.demands:
            actual = sum(
                1
                for assignment in assignments
                if assignment.date == demand.date
                and assignment.shift_id == demand.shift_id
                and (not demand.position_name or _positions_match(assignment.position_name, demand.position_name))
            )
            score += max(0, int(demand.target_staff) - actual) * 1000
            if demand.maximum_staff is not None:
                score += max(0, actual - int(demand.maximum_staff)) * 500

        if rule_enabled(data.rules, "H01"):
            for interval in data.forecast_intervals:
                capacity = 0.0
                for assignment in assignments:
                    shift = shifts.get(assignment.shift_id)
                    if assignment.date != interval.date or not shift:
                        continue
                    if not _shift_overlaps_forecast(shift, interval.start_minute, interval.end_minute):
                        continue
                    if interval.position_name and not _positions_match(assignment.position_name, interval.position_name):
                        continue
                    capacity += data.cpd_by_assignment.get((assignment.employee_id, assignment.position_name, assignment.date), 0)
                score += max(0, int(round((interval.forecast_volume - capacity) * 1000)))

        return score
    def _fallback_input_for_invalid_locks(self, data: ScheduleInput) -> tuple[ScheduleInput | None, list[Conflict]]:
        employees = {employee.id: employee for employee in data.employees if employee.status == "active"}
        shifts = {shift.id: shift for shift in data.shifts if shift.is_work_shift}
        days = _date_range(data.cycle)
        slot_positions = self._slot_positions(data, days, list(shifts.values()))
        requests = self._index_requests(data.requests)
        locked = {(item.employee_id, item.date): item for item in data.locked_assignments}
        next_locked: list[LockedAssignment] = []
        conflicts: list[Conflict] = []
        changed = False
        for lock in data.locked_assignments:
            if lock.shift_id is None:
                next_locked.append(lock)
                continue
            employee = employees.get(lock.employee_id)
            shift = shifts.get(lock.shift_id)
            if employee is None or shift is None or lock.date not in days:
                next_locked.append(lock)
                continue
            candidate_positions = [lock.position_name] if lock.position_name else slot_positions.get((lock.date, lock.shift_id), [])
            candidate_positions = candidate_positions or [shift.position_name or employee.primary_position]
            reasons = [
                self._exclusion_reason(data, employee, lock.date, shift, position_name, requests, locked, allow_backup=True)
                for position_name in candidate_positions
            ]
            if any(not reason for reason in reasons):
                next_locked.append(lock)
                continue
            reason = next((item for item in reasons if item), "锁定项不可满足")
            conflicts.append(self._locked_assignment_conflict(lock, employee, shift, reason))
            next_locked.append(LockedAssignment(date=lock.date, employee_id=lock.employee_id, shift_id=None, position_name=lock.position_name))
            changed = True
        if not changed:
            return None, []
        return replace(data, locked_assignments=next_locked), conflicts
    def _locked_assignment_conflict(self, lock: LockedAssignment, employee: Employee, shift: Shift, reason: str) -> Conflict:
        employment_date_conflict = reason in {"未入职", "离职后不可排"}
        if employment_date_conflict or "请假" in reason or "lastday" in reason:
            rule = "H05"
            category = "request_conflict"
        elif "岗位" in reason or "班次不适用" in reason:
            rule = "H07"
            category = "skill_shortage"
        else:
            rule = "locked_assignment"
            category = "locked_assignment"
        message = f"{lock.date.isoformat()} {employee.name} 的锁定班次 {shift.name} 无法满足自动排班硬保护：{reason}。"
        suggestion = (
            "请先核对该员工的入职/离职日期与锁定班次日期；如业务确认无效，解锁或改派后重新排班。"
            if employment_date_conflict
            else "请先复核该锁定项；如业务确认无效，解锁或改派后重新排班。"
        )
        return Conflict(
            conflict_type="locked_assignment_infeasible",
            severity="error",
            date=lock.date,
            shift_id=lock.shift_id,
            employee_id=lock.employee_id,
            message=message,
            suggestion=suggestion,
            root_cause_category=category,
            required_count=1,
            assigned_count=0,
            gap_count=1,
            excluded_candidates=[
                {
                    "employee_id": employee.id,
                    "employee_name": employee.name,
                    "reason_code": reason,
                    "reason_text": reason,
                }
            ],
            repair_options=[
                {
                    "option_type": "unlock_or_reassign",
                    "description": suggestion,
                    "affected_cells": [{"date": lock.date.isoformat(), "employee_id": lock.employee_id, "shift_id": lock.shift_id}],
                    "expected_conflict_delta": -1,
                    "fairness_delta": 0,
                    "risk_level": "high",
                    "action_payload": {"employee_id": lock.employee_id, "shift_id": lock.shift_id},
                }
            ],
            explain_text=message,
            next_best_action=suggestion,
            metadata={"rule": rule, "reason": reason, "is_locked": 1},
        )
    def _diagnose(
        self,
        data: ScheduleInput,
        requests: dict,
        locked: dict[tuple[int, date], LockedAssignment],
    ) -> list[Conflict]:
        def reason_category(reason: str) -> str:
            if reason in {"未入职", "离职后不可排", "请假/不可排", "lastday后不可排"}:
                return "request_conflict"
            if reason in {"非主岗位", "主岗位/Backup岗位不匹配", "班次不适用岗位"}:
                return "skill_shortage"
            if reason == "已有锁定/同日占用":
                return "locked_assignment"
            if reason == "不在职":
                return "staffing_shortage"
            return "unknown"

        def dominant_category(reason_counts: dict[str, int]) -> str:
            category_counts: dict[str, int] = {}
            for reason, count in reason_counts.items():
                category = reason_category(reason)
                if category != "unknown":
                    category_counts[category] = category_counts.get(category, 0) + count
            if not category_counts:
                return "unknown"
            return max(category_counts, key=lambda key: category_counts[key])

        def repair_options(day: date | None, shift_id: int | None, position_name: str, gap: float | int) -> list[dict]:
            affected = [{"date": day.isoformat() if day else "", "shift_id": shift_id}]
            return [
                {
                    "option_type": "relax_candidate_blocker",
                    "description": "核对被排除人员的请假、锁定、岗位或 Backup 配置，业务确认后放开再重排。",
                    "affected_cells": affected,
                    "expected_conflict_delta": -1,
                    "fairness_delta": -1,
                    "risk_level": "high",
                    "action_payload": {"position_name": position_name},
                },
                {
                    "option_type": "adjust_requirement",
                    "description": "若业务允许，下调最低人数或接受缺口。",
                    "affected_cells": affected,
                    "expected_conflict_delta": -1,
                    "fairness_delta": 0,
                    "risk_level": "high",
                    "action_payload": {"gap": gap},
                },
            ]

        shifts = {shift.id: shift for shift in data.shifts}
        conflicts: list[Conflict] = []
        for demand in data.demands:
            shift = shifts.get(demand.shift_id)
            if shift is None:
                continue
            position_name = _target_position(demand, shift)
            candidates = 0
            reason_counts: dict[str, int] = {}
            excluded_candidates: list[dict] = []
            for employee in data.employees:
                reason = self._exclusion_reason(data, employee, demand.date, shift, position_name, requests, locked)
                if reason:
                    reason_counts[reason] = reason_counts.get(reason, 0) + 1
                    excluded_candidates.append(
                        {
                            "employee_id": employee.id,
                            "employee_name": employee.name,
                            "reason_code": reason,
                            "reason_text": reason,
                        }
                    )
                else:
                    candidates += 1
            missing = max(0, int(demand.target_staff) - candidates)
            if missing > 0:
                reason_text = "、".join(f"{reason}{count}人" for reason, count in reason_counts.items()) or "没有可用候选人"
                conflicts.append(
                    Conflict(
                        conflict_type="demand_infeasible",
                        severity="error",
                        date=demand.date,
                        shift_id=demand.shift_id,
                        message=(
                            f"{demand.date.isoformat()} {shift.name} 目标需求{demand.target_staff}人，"
                            f"可用候选{candidates}人，缺{missing}人。主要原因：{reason_text}。"
                        ),
                        suggestion="可降低最低人数、调整请假/lastday、配置 Backup 岗位、补充人员，或线下协调。",
                        root_cause_category=dominant_category(reason_counts),
                        required_count=int(demand.target_staff),
                        assigned_count=candidates,
                        gap_count=missing,
                        excluded_candidates=excluded_candidates[:20],
                        repair_options=repair_options(demand.date, demand.shift_id, position_name, missing),
                        explain_text=(
                            f"{demand.date.isoformat()} {shift.name} 目标需要 {demand.target_staff} 人，"
                            f"但硬约束下只有 {candidates} 名候选可用，缺 {missing} 人。主要排除原因：{reason_text}。"
                        ),
                        next_best_action="先处理候选被排除原因，再重新运行自动排班；无法放开时再调整最低人数或线下接受。",
                        metadata={"rule": "H06", "missing": missing, "candidate_count": candidates, "reasons": reason_counts},
                    )
                )
        if rule_enabled(data.rules, "H01"):
            for interval in data.forecast_intervals:
                candidate_capacity: dict[int, float] = {}
                excluded_candidates: list[dict] = []
                for employee in data.employees:
                    for shift in data.shifts:
                        if not _shift_overlaps_forecast(shift, interval.start_minute, interval.end_minute):
                            continue
                        reason = self._exclusion_reason(data, employee, interval.date, shift, interval.position_name, requests, locked)
                        if reason:
                            excluded_candidates.append(
                                {
                                    "employee_id": employee.id,
                                    "employee_name": employee.name,
                                    "reason_code": reason,
                                    "reason_text": reason,
                                }
                            )
                            continue
                        cpd = data.cpd_by_assignment.get((employee.id, interval.position_name, interval.date), 0)
                        candidate_capacity[employee.id] = max(candidate_capacity.get(employee.id, 0), cpd)
                capacity = sum(candidate_capacity.values())
                if capacity < interval.forecast_volume:
                    start = f"{interval.start_minute // 60:02d}:{interval.start_minute % 60:02d}"
                    end = f"{interval.end_minute // 60:02d}:{interval.end_minute % 60:02d}"
                    conflicts.append(
                        Conflict(
                            conflict_type="forecast_capacity_infeasible",
                            severity="error",
                            date=interval.date,
                            message=(
                                f"{interval.date.isoformat()} {start}-{end} {interval.position_name} 预测流入量"
                                f"{interval.forecast_volume:g}，可用最大产能{capacity:g}，缺{interval.forecast_volume - capacity:g}。"
                            ),
                            suggestion="补充具备该岗位 CPD 的人员、调整请假/班次或下调流入量预测。",
                            root_cause_category="forecast_capacity_gap",
                            required_count=interval.forecast_volume,
                            assigned_count=capacity,
                            gap_count=interval.forecast_volume - capacity,
                            excluded_candidates=excluded_candidates[:20],
                            repair_options=repair_options(interval.date, None, interval.position_name, interval.forecast_volume - capacity),
                            explain_text=(
                                f"{interval.date.isoformat()} {start}-{end} {interval.position_name} 预测流入量 {interval.forecast_volume:g}，"
                                f"硬约束下最大候选产能 {capacity:g}，缺 {interval.forecast_volume - capacity:g}。"
                            ),
                            next_best_action="优先补有该岗位 CPD 的人员；无法补足时复核预测流入量或接受缺口。",
                            metadata={"rule": "H01", "candidate_capacity": capacity, "forecast_volume": interval.forecast_volume},
                        )
                    )
        if not conflicts:
            first = data.demands[0] if data.demands else None
            interval = data.forecast_intervals[0] if data.forecast_intervals else None
            shift = shifts.get(first.shift_id) if first else None
            conflicts.append(
                Conflict(
                    conflict_type="hard_rule_infeasible",
                    severity="error",
                    date=first.date if first else (interval.date if interval else None),
                    shift_id=first.shift_id if first else None,
                    message="没有找到满足全部硬约束的排班方案，可能存在最低人数、连续工作、班次间隔、每周休息或锁定组合冲突。",
                    suggestion="请检查硬约束规则配置、已确认假期、锁定班次和最低人数；硬冲突需先线下协调解决。",
                    root_cause_category="unknown",
                    excluded_candidates=[],
                    repair_options=repair_options(first.date if first else (interval.date if interval else None), first.shift_id if first else None, shift.name if shift else "", 1),
                    explain_text="系统只能判断硬约束组合不可行，暂无法锁定单一根因；建议从锁定班、请假、岗位匹配和休息规则逐项排查。",
                    next_best_action="先减少锁定和硬性个人需求，再重新运行自动排班定位具体缺口。",
                    metadata={"rule": "hard", "shift": shift.name if shift else ""},
                )
            )
        return conflicts
