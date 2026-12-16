from __future__ import annotations

from datetime import date, timedelta

from local_scheduler.models import Employee, Request, Shift
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.repositories.schedule_repository import cycle_dates
from local_scheduler.rules import rule_enabled, rule_params
from local_scheduler.services.schedule_service_values import (
    _position_options,
    _shift_supports_any_position,
    any_position_matches as _any_position_matches,
    payload_bool as _payload_bool,
    positions_match as _positions_match,
)
from local_scheduler.solver import ScheduleInput
from local_scheduler.solver.scheduler import _hours_between, _hours_between_fact


class ScheduleCandidateRecommendationServiceMixin:
    def assignment_candidates(self, cycle_id: int, target: dict) -> dict:
        raw_day = target.get("date") or target.get("schedule_date")
        if not raw_day:
            raise ValueError("date is required.")
        target_day = date.fromisoformat(str(raw_day))
        current_employee_id = self._payload_int(target.get("current_employee_id"))
        respect_locked = _payload_bool(target.get("respect_locked"), True)
        position_name = str(target.get("position_name") or "").strip()
        position_id = self._payload_int(target.get("position_id"))
        shift_id = self._payload_int(target.get("shift_id"))
        shift_code = str(target.get("shift_code") or "").strip()

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            data = self._load_input(repo, cycle_id)
            if not position_name and position_id is not None:
                position_name = repo.get_position_name_by_id(position_id) or ""
                if not position_name:
                    raise ValueError("position_id does not exist.")
            schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
            conflict_rows = [dict(row) for row in repo.list_conflict_rows(cycle_id)]
            current_row = repo.get_schedule_row(cycle_id, target_day, current_employee_id) if current_employee_id is not None else None

        shifts_by_id = {shift.id: shift for shift in data.shifts}
        shift = shifts_by_id.get(shift_id) if shift_id is not None else None
        if shift is None and shift_code:
            lowered = shift_code.lower()
            shift = next((item for item in data.shifts if item.shift_code.lower() == lowered or item.name.lower() == lowered), None)
        if shift is None and current_row and current_row["shift_id"] is not None:
            shift = shifts_by_id.get(int(current_row["shift_id"]))
        if shift is None:
            raise ValueError("shift_id or shift_code is required.")
        if not position_name and current_row:
            position_name = str(current_row["position_name"] or "").strip()
        position_name = position_name or shift.position_name or ""

        request_index = self._index_requests(data.requests)
        active_employees = [employee for employee in data.employees if employee.status == "active"]
        base_schedule_rows = [
            row
            for row in schedule_rows
            if not (
                current_employee_id is not None
                and int(row.get("employee_id") or 0) == current_employee_id
                and str(row.get("schedule_date")) == target_day.isoformat()
            )
        ]
        row_by_employee_day = self._row_by_employee_day(base_schedule_rows)
        target_locked = bool(current_row and int(current_row["is_locked"] or 0))
        fairness_context = self._candidate_fairness_context(active_employees, data.shifts, cycle_dates(data.cycle), row_by_employee_day)
        candidates = [
            self._assignment_candidate(
                data,
                employee,
                target_day,
                shift,
                position_name,
                request_index,
                row_by_employee_day,
                fairness_context,
                conflict_rows,
                current_employee_id,
                target_locked,
                respect_locked,
            )
            for employee in data.employees
        ]
        status_order = {"recommended": 0, "possible": 1, "risky": 2, "unavailable": 3}
        candidates.sort(key=lambda item: (status_order.get(str(item["candidate_status"]), 9), -float(item["score"]), str(item["employee_name"])))
        return {
            "cycle_id": cycle_id,
            "date": target_day.isoformat(),
            "position_name": position_name,
            "shift_id": shift.id,
            "shift_code": shift.shift_code,
            "shift_name": shift.name,
            "current_employee_id": current_employee_id,
            "respect_locked": respect_locked,
            "upstream_schedule": dict(data.upstream_schedule),
            "candidates": candidates,
        }
    def leave_impact(self, cycle_id: int, as_of_date: date | None = None) -> dict:
        """Return read-only leave effects and next actions for the current cycle."""
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            data = self._load_input(repo, cycle_id)
            schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]

        cycle_start = max(data.cycle.start_date, as_of_date or date.today())
        cycle_end = data.cycle.end_date
        if cycle_start > cycle_end:
            return {
                "cycle_id": cycle_id,
                "as_of_date": cycle_start.isoformat(),
                "cycle_end_date": cycle_end.isoformat(),
                "items": [],
                "support_suggestions": [],
            }

        employees = {employee.id: employee for employee in data.employees}
        shifts = {shift.id: shift for shift in data.shifts}
        row_by_employee_day = self._row_by_employee_day(schedule_rows)
        leave_requests: dict[tuple[int, date], Request] = {}
        for request in data.requests:
            if request.request_type != "leave" or request.employee_id is None:
                continue
            if cycle_start <= request.request_date <= cycle_end:
                leave_requests.setdefault((request.employee_id, request.request_date), request)

        items: list[dict] = []
        support_suggestions: list[dict] = []
        for (employee_id, request_day), request in sorted(leave_requests.items(), key=lambda item: (item[0][1], item[0][0])):
            affected_row = row_by_employee_day.get((employee_id, request_day))
            employee = employees.get(employee_id)
            if not affected_row or not employee or affected_row.get("shift_id") is None:
                continue
            shift = shifts.get(int(affected_row["shift_id"]))
            if not shift:
                continue
            position_name = str(affected_row.get("position_name") or shift.position_name or "").strip()
            candidate_response = self.assignment_candidates(
                cycle_id,
                {
                    "date": request_day.isoformat(),
                    "position_name": position_name,
                    "shift_id": shift.id,
                    "current_employee_id": employee_id,
                    "respect_locked": True,
                },
            )
            candidates = candidate_response["candidates"]
            direct_candidates = [
                candidate
                for candidate in candidates
                if candidate["candidate_status"] in {"recommended", "possible"}
            ]
            chain_candidates = [
                candidate
                for candidate in candidates
                if candidate["candidate_status"] == "risky"
            ]
            required = sum(
                int(demand.minimum_staff)
                for demand in data.demands
                if demand.date == request_day
                and demand.shift_id == shift.id
                and _positions_match(demand.position_name or shift.position_name, position_name)
            )
            assigned_after_leave = sum(
                1
                for row in schedule_rows
                if str(row.get("schedule_date")) == request_day.isoformat()
                and int(row.get("shift_id") or 0) == shift.id
                and _positions_match(str(row.get("position_name") or shift.position_name), position_name)
                and int(row.get("employee_id") or 0) != employee_id
            )
            gap_after_leave = max(0, required - assigned_after_leave)
            locked_conflict = bool(affected_row.get("is_locked"))
            if locked_conflict:
                action_kind = "locked_conflict"
                action_label = "先处理锁定冲突"
                action_detail = "该请假时段已锁定，系统不会自动替换；请在班表中先确认锁定业务含义。"
            elif direct_candidates:
                action_kind = "direct"
                action_label = "查看候补并生成调班预览"
                action_detail = "存在当天未排班的候补；仍需先查看预览，再由你确认是否应用。"
            elif chain_candidates:
                action_kind = "chain"
                action_label = "进入局部重排预览"
                action_detail = "候补人员已有安排，补位会牵动其他班次；系统不会自动调整。"
            else:
                action_kind = "no_candidate"
                action_label = "查看班表与缺口"
                action_detail = "没有可直接使用的候补，请结合锁定、岗位资格和缺口线下确认。"

            items.append(
                {
                    "employee_id": employee_id,
                    "employee_name": employee.name,
                    "leave_type": request.leave_type or request.raw_value or "请假",
                    "date": request_day.isoformat(),
                    "shift_id": shift.id,
                    "shift_name": shift.name,
                    "position_name": position_name,
                    "gap_after_leave": gap_after_leave,
                    "required_staff": required,
                    "assigned_after_leave": assigned_after_leave,
                    "locked_conflict": locked_conflict,
                    "action_kind": action_kind,
                    "action_label": action_label,
                    "action_detail": action_detail,
                    "direct_candidates": direct_candidates[:3],
                    "chain_candidates": chain_candidates[:3],
                }
            )
            if gap_after_leave > 0:
                support_suggestions.extend(
                    self._leave_flexible_support_suggestions(
                        data,
                        schedule_rows,
                        request_day,
                        shift,
                        position_name,
                        employee_id,
                        candidates,
                    )
                )

        support_suggestions = support_suggestions[:4]
        return {
            "cycle_id": cycle_id,
            "as_of_date": cycle_start.isoformat(),
            "cycle_end_date": cycle_end.isoformat(),
            "items": items,
            "support_suggestions": support_suggestions,
        }
    def _leave_flexible_support_suggestions(
        self,
        data: ScheduleInput,
        schedule_rows: list[dict],
        target_day: date,
        target_shift: Shift,
        target_position: str,
        absent_employee_id: int,
        candidates: list[dict],
    ) -> list[dict]:
        candidates_by_employee = {int(candidate["employee_id"]): candidate for candidate in candidates}
        employees = {employee.id: employee for employee in data.employees}
        suggestions: list[dict] = []
        for row in schedule_rows:
            if str(row.get("schedule_date")) != target_day.isoformat() or int(row.get("shift_id") or 0) != target_shift.id:
                continue
            employee_id = int(row.get("employee_id") or 0)
            source_position = str(row.get("position_name") or "").strip()
            candidate = candidates_by_employee.get(employee_id)
            employee = employees.get(employee_id)
            if (
                not employee
                or employee_id == absent_employee_id
                or not source_position
                or _positions_match(source_position, target_position)
                or not candidate
                or candidate["candidate_status"] == "unavailable"
            ):
                continue
            source_required = sum(
                int(demand.minimum_staff)
                for demand in data.demands
                if demand.date == target_day
                and demand.shift_id == target_shift.id
                and _positions_match(demand.position_name or target_shift.position_name, source_position)
            )
            source_assigned = sum(
                1
                for item in schedule_rows
                if str(item.get("schedule_date")) == target_day.isoformat()
                and int(item.get("shift_id") or 0) == target_shift.id
                and _positions_match(str(item.get("position_name") or target_shift.position_name), source_position)
                and int(item.get("employee_id") or 0) != absent_employee_id
            )
            if source_required <= 0 or source_assigned <= source_required:
                continue
            suggestions.append(
                {
                    "employee_id": employee_id,
                    "employee_name": employee.name,
                    "date": target_day.isoformat(),
                    "shift_name": target_shift.name,
                    "from_position": source_position,
                    "to_position": target_position,
                    "reason": f"{source_position} 当前 {source_assigned} 人，最低需要 {source_required} 人；可在 {target_shift.name} 期间考虑支援 {target_position}。",
                    "disclaimer": "仅为弹性支援建议，不计入正式覆盖，也不会修改班表。",
                }
            )
        return suggestions
    def _row_by_employee_day(self, schedule_rows: list[dict]) -> dict[tuple[int, date], dict]:
        result: dict[tuple[int, date], dict] = {}
        for row in schedule_rows:
            if row.get("shift_id") is None:
                continue
            result[(int(row["employee_id"]), date.fromisoformat(str(row["schedule_date"])))] = row
        return result
    def _candidate_fairness_context(
        self,
        employees: list[Employee],
        shifts: list[Shift],
        days: list[date],
        row_by_employee_day: dict[tuple[int, date], dict],
    ) -> dict:
        shift_by_id = {shift.id: shift for shift in shifts}
        employee_ids = [employee.id for employee in employees]
        weekend_days = {day for day in days if day.weekday() >= 5}
        night_counts = {employee_id: 0 for employee_id in employee_ids}
        weekend_counts = {employee_id: 0 for employee_id in employee_ids}
        backup_counts = {employee_id: 0 for employee_id in employee_ids}
        for (employee_id, day), row in row_by_employee_day.items():
            if employee_id not in night_counts:
                continue
            shift = shift_by_id.get(int(row.get("shift_id") or 0))
            if shift and shift.is_night:
                night_counts[employee_id] += 1
            if day in weekend_days:
                weekend_counts[employee_id] += 1
            if int(row.get("is_backup") or 0):
                backup_counts[employee_id] += 1

        def average(values: dict[int, int]) -> float:
            return sum(values.values()) / max(1, len(employee_ids))

        return {
            "night_counts": night_counts,
            "weekend_counts": weekend_counts,
            "backup_counts": backup_counts,
            "night_average": average(night_counts),
            "weekend_average": average(weekend_counts),
            "backup_average": average(backup_counts),
        }
    def _assignment_candidate(
        self,
        data: ScheduleInput,
        employee: Employee,
        target_day: date,
        shift: Shift,
        position_name: str,
        request_index: dict,
        row_by_employee_day: dict[tuple[int, date], dict],
        fairness_context: dict,
        conflict_rows: list[dict],
        current_employee_id: int | None,
        target_locked: bool,
        respect_locked: bool,
    ) -> dict:
        score = 100
        reasons: list[str] = []
        risks: list[str] = []
        would_create_conflicts: list[str] = []
        hard_blockers: list[str] = []
        backup_required = False
        backup_penalty = 0
        target_position = position_name or shift.position_name or ""
        target_positions = _position_options(target_position)
        existing = row_by_employee_day.get((employee.id, target_day))

        def block(message: str, penalty: int = 100) -> None:
            nonlocal score
            hard_blockers.append(message)
            risks.append(message)
            would_create_conflicts.append(message)
            score = min(score, max(0, 100 - penalty))

        def risk(message: str, penalty: int) -> None:
            nonlocal score
            risks.append(message)
            would_create_conflicts.append(message)
            score -= penalty

        if target_locked and respect_locked and employee.id != current_employee_id:
            block("目标单元格已锁定，当前设置要求尊重锁定项。", 95)
        elif target_locked and not respect_locked and employee.id != current_employee_id:
            risk("目标单元格已锁定；若替换需要先业务确认解锁。", 45)

        if employee.status != "active":
            block("员工不在职。", 100)
        elif target_day in request_index["blocked"].get(employee.id, set()):
            block("当天有请假或不可排需求。", 90)
        elif (lastday := request_index["lastday"].get(employee.id)) and target_day > lastday:
            block(f"已超过 LastDay（{lastday.isoformat()}）。", 90)

        if not _shift_supports_any_position(shift, target_position):
            block("班次不适用于该岗位。", 90)
        elif target_positions:
            if _any_position_matches(data.primary_position_at(employee, target_day), target_positions):
                reasons.append("主岗位匹配。")
            elif any(_any_position_matches(backup, target_positions) for backup in data.backup_positions.get(employee.id, set())):
                backup_required = True
                backup_penalty = 12
                score -= backup_penalty
                reasons.append("Backup 岗位匹配。")
            else:
                block("主岗位和 Backup 岗位都不匹配。", 95)
        else:
            reasons.append("目标岗位未指定，按班次适用范围评估。")

        if existing:
            existing_name = str(existing.get("shift_name") or existing.get("shift_code") or "其他班次")
            if int(existing.get("is_locked") or 0) and respect_locked:
                block(f"当天已有锁定班次：{existing_name}。", 90)
            elif int(existing.get("is_locked") or 0):
                risk(f"当天已有锁定班次：{existing_name}，需要先确认解锁。", 42)
            else:
                risk(f"当天已有班次：{existing_name}，补位会要求同步改派原班次。", 35)
        else:
            reasons.append("当天未排班。")

        if employee.id == current_employee_id:
            reasons.append("当前单元格员工。")

        if not hard_blockers and rule_enabled(data.rules, "H03"):
            min_hours = float(rule_params(data.rules, "H03").get("min_hours", 11))
            previous_fact = max(
                (
                    fact
                    for fact in data.previous_schedule_facts
                    if fact.employee_id == employee.id and fact.schedule_date < target_day
                ),
                key=lambda fact: fact.schedule_date,
                default=None,
            )
            if previous_fact is not None:
                rest_hours = _hours_between_fact(previous_fact, target_day, shift)
                if rest_hours < min_hours:
                    risk(
                        f"与上期正式发布 {previous_fact.schedule_date.isoformat()} "
                        f"{previous_fact.shift_name or previous_fact.shift_code or '班次'} 实际休息 {rest_hours:g} 小时，"
                        f"低于 {min_hours:g} 小时。",
                        30,
                    )
            shift_by_id = {item.id: item for item in data.shifts}
            for (emp_id, other_day), row in row_by_employee_day.items():
                if emp_id != employee.id or row.get("shift_id") is None or other_day == target_day:
                    continue
                other_shift = shift_by_id.get(int(row["shift_id"]))
                if not other_shift:
                    continue
                rest_hours = _hours_between(other_day, other_shift, target_day, shift) if other_day < target_day else _hours_between(target_day, shift, other_day, other_shift)
                if 0 <= rest_hours < min_hours:
                    risk(f"与 {other_day.isoformat()} {other_shift.name} 间隔 {rest_hours:g} 小时，低于 {min_hours:g} 小时。", 30)
                    break

        if not hard_blockers and rule_enabled(data.rules, "H02"):
            max_days = int(rule_params(data.rules, "H02").get("max_days", 6))
            would_work = {work_day for (emp_id, work_day), row in row_by_employee_day.items() if emp_id == employee.id and row.get("shift_id") is not None}
            would_work.update(
                fact.schedule_date
                for fact in data.previous_schedule_facts
                if fact.employee_id == employee.id
            )
            would_work.add(target_day)
            for offset in range(max_days + 1):
                window_start = target_day - timedelta(days=offset)
                window = [window_start + timedelta(days=index) for index in range(max_days + 1)]
                if sum(1 for item in window if item in would_work) > max_days:
                    cross_cycle = any(item < data.cycle.start_date and item in would_work for item in window)
                    prefix = "结合上期正式发布，" if cross_cycle else ""
                    risk(f"{prefix}加入该班次会超过连续工作 {max_days} 天上限。", 28)
                    break

        if not hard_blockers and rule_enabled(data.rules, "S01"):
            if target_day in request_index["rest_prefer"].get(employee.id, set()):
                risk("员工当天提交了休息偏好。", 8)
            if target_day in request_index["must_work"].get(employee.id, set()):
                reasons.append("员工当天提交了上班需求。")
                score += 4
            preferred = request_index["prefer"].get((employee.id, target_day), set())
            avoided = request_index["avoid"].get((employee.id, target_day), set())
            if preferred and shift.id in preferred:
                reasons.append("匹配员工偏好班次。")
                score += 4
            elif preferred:
                risk("未匹配员工偏好班次。", 6)
            if shift.id in avoided:
                risk("员工希望避免该班次。", 10)

        fairness_impact = self._candidate_fairness_impact(employee, target_day, shift, backup_required, fairness_context)
        for note in fairness_impact["notes"]:
            score -= 6
            risks.append(note)

        score = max(0, min(100, int(round(score))))
        if hard_blockers:
            candidate_status = "unavailable"
            score = min(score, 20)
        elif would_create_conflicts or score < 60:
            candidate_status = "risky"
        elif backup_required or fairness_impact["notes"] or score < 85:
            candidate_status = "possible"
        else:
            candidate_status = "recommended"

        would_resolve_conflicts = []
        if candidate_status != "unavailable":
            would_resolve_conflicts = self._candidate_resolution_notes(
                data,
                target_day,
                shift,
                target_position,
                row_by_employee_day,
                conflict_rows,
                current_employee_id,
                employee.id,
            )

        return {
            "employee_id": employee.id,
            "employee_name": employee.name,
            "candidate_status": candidate_status,
            "score": score,
            "reasons": reasons or ["没有明显加分项。"],
            "risks": risks,
            "would_create_conflicts": would_create_conflicts,
            "would_resolve_conflicts": would_resolve_conflicts,
            "fairness_impact": fairness_impact,
            "backup_required": backup_required,
            "backup_penalty": backup_penalty,
        }
    def _candidate_fairness_impact(
        self,
        employee: Employee,
        target_day: date,
        shift: Shift,
        backup_required: bool,
        fairness_context: dict,
    ) -> dict:
        night_delta = 1 if shift.is_night else 0
        weekend_delta = 1 if target_day.weekday() >= 5 else 0
        backup_delta = 1 if backup_required else 0
        night_after = int(fairness_context["night_counts"].get(employee.id, 0)) + night_delta
        weekend_after = int(fairness_context["weekend_counts"].get(employee.id, 0)) + weekend_delta
        backup_after = int(fairness_context["backup_counts"].get(employee.id, 0)) + backup_delta
        notes: list[str] = []
        if night_delta and night_after > float(fairness_context["night_average"]) + 1:
            notes.append("本周期晚班次数将高于团队均值。")
        if weekend_delta and weekend_after > float(fairness_context["weekend_average"]) + 1:
            notes.append("本周期周末班次数将高于团队均值。")
        if backup_delta and backup_after > float(fairness_context["backup_average"]) + 1:
            notes.append("本周期 Backup 次数将高于团队均值。")
        return {
            "night_delta": night_delta,
            "weekend_delta": weekend_delta,
            "backup_delta": backup_delta,
            "night_count_after": night_after,
            "weekend_count_after": weekend_after,
            "backup_count_after": backup_after,
            "team_avg_night": round(float(fairness_context["night_average"]), 2),
            "team_avg_weekend": round(float(fairness_context["weekend_average"]), 2),
            "team_avg_backup": round(float(fairness_context["backup_average"]), 2),
            "notes": notes,
        }
    def _candidate_resolution_notes(
        self,
        data: ScheduleInput,
        target_day: date,
        shift: Shift,
        position_name: str,
        row_by_employee_day: dict[tuple[int, date], dict],
        conflict_rows: list[dict],
        current_employee_id: int | None,
        candidate_employee_id: int,
    ) -> list[str]:
        notes: list[str] = []
        target_positions = _position_options(position_name)
        for demand in data.demands:
            if demand.date != target_day or demand.shift_id != shift.id:
                continue
            demand_position = demand.position_name or shift.position_name or ""
            if demand_position and target_positions and not _any_position_matches(demand_position, target_positions):
                continue
            actual = sum(
                1
                for (employee_id, day), row in row_by_employee_day.items()
                if day == target_day
                and row.get("shift_id") == shift.id
                and (not demand_position or _positions_match(str(row.get("position_name") or ""), demand_position))
                and employee_id != candidate_employee_id
            )
            missing = max(0, int(demand.minimum_staff) - actual)
            if missing:
                notes.append(f"补足 {target_day.isoformat()} {shift.name} {demand_position or position_name or '未指定岗位'} 缺口 1 人。")
                break
        if current_employee_id is not None and current_employee_id != candidate_employee_id:
            for row in conflict_rows:
                if row.get("employee_id") != current_employee_id:
                    continue
                if str(row.get("conflict_date") or "") != target_day.isoformat():
                    continue
                row_shift_id = row.get("shift_id")
                if row_shift_id not in (None, "", shift.id):
                    continue
                notes.append("可替换当前冲突员工并消除该员工在此单元格的冲突。")
                break
        return notes
