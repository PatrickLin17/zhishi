from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from local_scheduler.models import Conflict, Demand, Employee, Shift
from local_scheduler.rules import rule_enabled, rule_params
from local_scheduler.services.schedule_service_values import (
    _shift_supports_position,
    positions_match as _positions_match,
)
from local_scheduler.solver import ScheduleInput
from local_scheduler.solver.scheduler import (
    _employee_employment_reason,
    _hours_between,
    _shift_overlaps_forecast,
)


def _reason_category(reason_code: str) -> str:
    if reason_code in {"employment_unavailable", "leave_or_unavailable", "lastday", "request_preference"}:
        return "request_conflict"
    if reason_code in {"position_mismatch", "shift_position_mismatch", "missing_cpd"}:
        return "skill_shortage"
    if reason_code in {"locked_other_shift", "locked_invalid", "same_day_assignment_locked"}:
        return "locked_assignment"
    if reason_code in {"rest_interval", "consecutive_work", "weekly_rest"}:
        return "rest_rule"
    if reason_code in {"already_assigned", "same_day_assignment"}:
        return "staffing_shortage"
    return "unknown"


def _dominant_category(excluded: list[dict], fallback: str = "unknown") -> str:
    counts: Counter[str] = Counter()
    for item in excluded:
        category = _reason_category(str(item.get("reason_code") or ""))
        if category != "unknown":
            counts[category] += 1
    return counts.most_common(1)[0][0] if counts else fallback


def _employee_candidate(employee: Employee, reason_code: str, reason_text: str) -> dict:
    return {
        "employee_id": employee.id,
        "employee_name": employee.name,
        "reason_code": reason_code,
        "reason_text": reason_text,
    }


class ScheduleConflictAnalysisServiceMixin:
    def _decorate_conflict(self, conflict: Conflict, analysis: dict) -> Conflict:
        conflict.root_cause_category = str(analysis.get("root_cause_category") or "unknown")
        conflict.required_count = analysis.get("required_count")
        conflict.assigned_count = analysis.get("assigned_count")
        conflict.gap_count = analysis.get("gap_count")
        conflict.excluded_candidates = list(analysis.get("excluded_candidates") or [])
        conflict.repair_options = list(analysis.get("repair_options") or [])
        conflict.explain_text = str(analysis.get("explain_text") or conflict.message)
        conflict.next_best_action = str(analysis.get("next_best_action") or conflict.suggestion)
        conflict.metadata = {
            **(conflict.metadata or {}),
            "root_cause_category": conflict.root_cause_category,
            "required_count": conflict.required_count,
            "assigned_count": conflict.assigned_count,
            "gap_count": conflict.gap_count,
            "excluded_candidates": conflict.excluded_candidates,
            "repair_options": conflict.repair_options,
            "explain_text": conflict.explain_text,
            "next_best_action": conflict.next_best_action,
        }
        return conflict

    def _affected_cells(self, day: date | None, employee_id: int | None = None, shift_id: int | None = None) -> list[dict]:
        cell: dict = {}
        if day:
            cell["date"] = day.isoformat()
        if employee_id is not None:
            cell["employee_id"] = employee_id
        if shift_id is not None:
            cell["shift_id"] = shift_id
        return [cell] if cell else []

    def _repair_option(
        self,
        option_type: str,
        description: str,
        affected_cells: list[dict],
        expected_conflict_delta: int,
        fairness_delta: int,
        risk_level: str,
        action_payload: dict | None = None,
    ) -> dict:
        return {
            "option_type": option_type,
            "description": description,
            "affected_cells": affected_cells,
            "expected_conflict_delta": expected_conflict_delta,
            "fairness_delta": fairness_delta,
            "risk_level": risk_level,
            "action_payload": action_payload or {},
        }

    def _unknown_analysis(self, conflict: Conflict) -> dict:
        return {
            "root_cause_category": "unknown",
            "excluded_candidates": [],
            "repair_options": [
                self._repair_option(
                    "review_manually",
                    "先人工核对该日期、员工、班次和规则配置，再决定是否改班或线下接受。",
                    self._affected_cells(conflict.date, conflict.employee_id, conflict.shift_id),
                    0,
                    0,
                    "medium",
                    {"conflict_type": conflict.conflict_type},
                )
            ],
            "explain_text": conflict.message or "系统未能可靠判断该冲突的根因，需要人工复核。",
            "next_best_action": conflict.suggestion or "先人工复核冲突上下文，再选择保守调整。",
        }

    def _candidate_exclusions(
        self,
        data: ScheduleInput,
        employees: list[Employee],
        day: date,
        shift: Shift,
        position_name: str,
        request_index: dict,
        row_by_employee_day: dict[tuple[int, date], dict],
        ignore_employee_id: int | None = None,
    ) -> tuple[int, list[dict]]:
        available_count = 0
        excluded: list[dict] = []
        min_hours = float(rule_params(data.rules, "H03").get("min_hours", 11))
        max_days = int(rule_params(data.rules, "H02").get("max_days", 6))
        shift_by_id = {item.id: item for item in data.shifts}
        for employee in employees:
            if ignore_employee_id is not None and employee.id == ignore_employee_id:
                continue
            reason_code = ""
            reason_text = ""
            if employment_reason := _employee_employment_reason(employee, day):
                reason_code = "employment_unavailable"
                reason_text = f"员工{employment_reason}"
            elif day in request_index["blocked"].get(employee.id, set()):
                reason_code = "leave_or_unavailable"
                reason_text = "当天有请假或不可排需求"
            elif (lastday := request_index["lastday"].get(employee.id)) and day > lastday:
                reason_code = "lastday"
                reason_text = f"已超过 lastday（{lastday.isoformat()}）"
            elif not _shift_supports_position(shift, position_name):
                reason_code = "shift_position_mismatch"
                reason_text = "班次不适用于该岗位"
            elif position_name and not _positions_match(data.primary_position_at(employee, day), position_name) and not any(
                _positions_match(backup, position_name) for backup in data.backup_positions.get(employee.id, set())
            ):
                reason_code = "position_mismatch"
                reason_text = "主岗位和 Backup 岗位都不匹配"
            elif existing := row_by_employee_day.get((employee.id, day)):
                if int(existing.get("is_locked") or 0):
                    reason_code = "locked_other_shift" if int(existing.get("shift_id") or 0) != shift.id else "same_day_assignment_locked"
                    reason_text = "当天已有锁定班次"
                else:
                    reason_code = "already_assigned"
                    reason_text = "当天已被排到其他班次"
            if not reason_code and rule_enabled(data.rules, "H03"):
                for (emp_id, other_day), row in row_by_employee_day.items():
                    if emp_id != employee.id or row.get("shift_id") is None or other_day == day:
                        continue
                    other_shift = shift_by_id.get(int(row["shift_id"]))
                    if not other_shift:
                        continue
                    rest_hours = _hours_between(other_day, other_shift, day, shift) if other_day < day else _hours_between(day, shift, other_day, other_shift)
                    if 0 <= rest_hours < min_hours:
                        reason_code = "rest_interval"
                        reason_text = f"与 {other_day.isoformat()} 班次间隔 {rest_hours:g} 小时，低于 {min_hours:g} 小时"
                        break
            if not reason_code and rule_enabled(data.rules, "H02"):
                would_work = {work_day for (emp_id, work_day), row in row_by_employee_day.items() if emp_id == employee.id and row.get("shift_id") is not None}
                would_work.add(day)
                for offset in range(max_days + 1):
                    window_start = day - timedelta(days=offset)
                    window = [window_start + timedelta(days=index) for index in range(max_days + 1)]
                    if sum(1 for item in window if item in would_work) > max_days:
                        reason_code = "consecutive_work"
                        reason_text = f"加入该班次会超过连续工作 {max_days} 天上限"
                        break
            if reason_code:
                excluded.append(_employee_candidate(employee, reason_code, reason_text))
            else:
                available_count += 1
        return available_count, excluded

    def _demand_root_analysis(
        self,
        data: ScheduleInput,
        employees: list[Employee],
        request_index: dict,
        row_by_employee_day: dict[tuple[int, date], dict],
        demand: Demand,
        shift: Shift,
        assigned_count: int,
    ) -> dict:
        required = int(demand.minimum_staff)
        gap = max(0, required - assigned_count)
        position_name = demand.position_name or shift.position_name or ""
        available_count, excluded = self._candidate_exclusions(data, employees, demand.date, shift, position_name, request_index, row_by_employee_day)
        category = _dominant_category(excluded, "staffing_shortage")
        affected = self._affected_cells(demand.date, None, shift.id)
        repair_options = [
            self._repair_option(
                "add_or_reassign_staff",
                f"为 {demand.date.isoformat()} {shift.name} 补足 {gap} 人，优先找同岗位或可 Backup 的空闲人员。",
                affected,
                -gap,
                -1,
                "medium",
                {"date": demand.date.isoformat(), "shift_id": shift.id, "position_name": position_name, "gap": gap},
            ),
            self._repair_option(
                "adjust_staffing_requirement",
                f"若业务允许，将最低人数从 {required} 调整到 {assigned_count} 或线下接受缺口。",
                affected,
                -gap,
                0,
                "high",
                {"date": demand.date.isoformat(), "shift_id": shift.id, "minimum_staff": assigned_count},
            ),
        ]
        if category in {"skill_shortage", "request_conflict", "locked_assignment", "rest_rule"}:
            repair_options.insert(
                1,
                self._repair_option(
                    "relax_candidate_blocker",
                    "检查被排除人员的岗位/Backup、请假、锁定或休息规则；能业务确认的再放开后重排。",
                    affected,
                    -min(gap, 1),
                    -1,
                    "high",
                    {"excluded_reason_codes": sorted({str(item.get("reason_code")) for item in excluded})},
                ),
            )
        return {
            "root_cause_category": category,
            "required_count": required,
            "assigned_count": assigned_count,
            "gap_count": gap,
            "excluded_candidates": excluded[:20],
            "repair_options": repair_options,
            "explain_text": (
                f"{demand.date.isoformat()} {shift.name} 需要 {required} 人，当前只有 {assigned_count} 人。"
                f"系统评估还有 {available_count} 名可用候选，另有 {len(excluded)} 人因请假、岗位、锁定或休息规则被排除。"
            ),
            "next_best_action": "先查看被排除人员原因；若是岗位不足，补 Backup/改派人员；若是请假或锁定导致，先业务确认再调整。",
        }

    def _forecast_root_analysis(
        self,
        data: ScheduleInput,
        employees: list[Employee],
        request_index: dict,
        row_by_employee_day: dict[tuple[int, date], dict],
        interval,
        assigned_capacity: float,
    ) -> dict:
        required = float(interval.forecast_volume)
        gap = max(0.0, required - assigned_capacity)
        excluded: list[dict] = []
        for shift in data.shifts:
            if not _shift_overlaps_forecast(shift, interval.start_minute, interval.end_minute):
                continue
            _, shift_excluded = self._candidate_exclusions(data, employees, interval.date, shift, interval.position_name, request_index, row_by_employee_day)
            excluded.extend(shift_excluded)
        seen: set[int] = set()
        unique_excluded = []
        for item in excluded:
            employee_id = int(item["employee_id"])
            if employee_id in seen:
                continue
            seen.add(employee_id)
            unique_excluded.append(item)
        start = f"{interval.start_minute // 60:02d}:{interval.start_minute % 60:02d}"
        end = f"{interval.end_minute // 60:02d}:{interval.end_minute % 60:02d}"
        affected = self._affected_cells(interval.date)
        return {
            "root_cause_category": "forecast_capacity_gap",
            "required_count": required,
            "assigned_count": assigned_capacity,
            "gap_count": gap,
            "excluded_candidates": unique_excluded[:20],
            "repair_options": [
                self._repair_option(
                    "add_capacity",
                    f"给 {start}-{end} 补充具备 {interval.position_name} CPD 的人员或延长覆盖班次。",
                    affected,
                    -1,
                    -1,
                    "medium",
                    {"date": interval.date.isoformat(), "position_name": interval.position_name, "capacity_gap": gap},
                ),
                self._repair_option(
                    "adjust_forecast",
                    "复核预测流入量和岗位默认 CPD；确认预测偏高时再调整。",
                    affected,
                    -1,
                    0,
                    "high",
                    {"forecast_volume": required, "actual_capacity": assigned_capacity},
                ),
            ],
            "explain_text": f"{interval.date.isoformat()} {start}-{end} 需要承接 {required:g}，当前排班产能 {assigned_capacity:g}，缺口 {gap:g}。",
            "next_best_action": "优先补有该岗位 CPD 的人员；若没有合适人员，再复核流入量预测或接受缺口。",
        }

    def _manual_assignment_analysis(self, conflict: Conflict, employee: Employee | None, reason: str, is_locked: bool) -> dict:
        if is_locked:
            category = "locked_assignment"
            next_action = "先确认是否必须保留锁定班次；若不必须，解锁或改派后重新校验。"
        elif "岗位" in reason:
            category = "skill_shortage"
            next_action = "优先改派具备该岗位或 Backup 的人员，或维护员工 Backup 岗位。"
        else:
            category = "request_conflict"
            next_action = "先核对员工入离职日期、请假、不可排或 lastday，再决定是否改班或线下协调。"
        excluded = [_employee_candidate(employee, "locked_invalid" if is_locked else "request_preference", reason)] if employee else []
        return {
            "root_cause_category": category,
            "required_count": 1,
            "assigned_count": 1,
            "gap_count": 0,
            "excluded_candidates": excluded,
            "repair_options": [
                self._repair_option(
                    "change_assignment",
                    "改派该单元格到符合需求、岗位和休息规则的员工或班次。",
                    self._affected_cells(conflict.date, conflict.employee_id, conflict.shift_id),
                    -1,
                    -1,
                    "medium",
                    {"employee_id": conflict.employee_id, "shift_id": conflict.shift_id},
                ),
                self._repair_option(
                    "accept_offline",
                    "若业务确认必须保留，标记线下处理并记录原因。",
                    self._affected_cells(conflict.date, conflict.employee_id, conflict.shift_id),
                    -1,
                    0,
                    "high",
                    {"conflict_type": conflict.conflict_type},
                ),
            ],
            "explain_text": conflict.message,
            "next_best_action": next_action,
        }

    def _rule_analysis(
        self,
        conflict: Conflict,
        category: str,
        required: float | int | None,
        assigned: float | int | None,
        gap: float | int | None,
        reason_code: str,
        reason_text: str,
    ) -> dict:
        affected = self._affected_cells(conflict.date, conflict.employee_id, conflict.shift_id)
        return {
            "root_cause_category": category,
            "required_count": required,
            "assigned_count": assigned,
            "gap_count": gap,
            "excluded_candidates": [
                {
                    "employee_id": conflict.employee_id,
                    "employee_name": "",
                    "reason_code": reason_code,
                    "reason_text": reason_text,
                }
            ] if conflict.employee_id is not None else [],
            "repair_options": [
                self._repair_option("manual_reassign", "调整相关日期/员工/班次后重新校验。", affected, -1, -1, "medium", {"conflict_type": conflict.conflict_type}),
                self._repair_option("accept_tradeoff", "业务确认后线下接受该冲突，并记录处理说明。", affected, -1, 0, "high", {"conflict_type": conflict.conflict_type}),
            ],
            "explain_text": conflict.message,
            "next_best_action": conflict.suggestion,
        }

    def _ensure_conflict_analysis(self, conflict: Conflict) -> Conflict:
        if (conflict.metadata or {}).get("root_cause_category"):
            return conflict
        conflict_type = conflict.conflict_type
        rule = str((conflict.metadata or {}).get("rule") or "")
        if conflict_type == "must_work_unassigned" or rule == "S01":
            return self._decorate_conflict(
                conflict,
                self._rule_analysis(conflict, "request_conflict", 1, 0, 1, "request_preference", "个人需求没有被满足"),
            )
        if rule in {"H02", "H03", "H04", "S02", "S03", "S04"} or conflict_type.startswith(("H02_", "H03_", "H04_")):
            expected = (conflict.metadata or {}).get("expected")
            actual = (conflict.metadata or {}).get("actual")
            gap = (conflict.metadata or {}).get("violation_count") or (conflict.metadata or {}).get("owed")
            return self._decorate_conflict(conflict, self._rule_analysis(conflict, "rest_rule", expected, actual, gap, "rest_rule", "休息或连续工作规则未满足"))
        if rule in {"S08", "S09", "S10"}:
            return self._decorate_conflict(conflict, self._rule_analysis(conflict, "fairness_tradeoff", None, None, None, "fairness_tradeoff", "为满足覆盖或偏好产生公平性权衡"))
        return self._decorate_conflict(conflict, self._unknown_analysis(conflict))
