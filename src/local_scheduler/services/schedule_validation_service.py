from __future__ import annotations

import json
import re
from datetime import date, timedelta

from local_scheduler.models import Conflict, Employee, PublishedScheduleFact, Request, Shift
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.repositories.schedule_repository import cycle_dates
from local_scheduler.rules import rule_enabled, rule_params, rule_weight
from local_scheduler.staffing_policy import expected_weekly_rest_days, weekly_rest_eligible_days
from local_scheduler.services.schedule_service_values import (
    _shift_supports_position,
    _split_config_values,
    positions_match as _positions_match,
)
from local_scheduler.solver import ScheduleInput
from local_scheduler.solver.scheduler import (
    _employee_employment_reason,
    _hours_between,
    _hours_between_fact,
    _shift_overlaps_forecast,
    _time_minutes,
)


def _cross_cycle_shift_name(
    published_fact: PublishedScheduleFact | None,
    current_row,
    shifts: dict[int, Shift],
) -> str:
    if published_fact is not None:
        return published_fact.shift_name or published_fact.shift_code or "班次"
    if current_row is None or current_row["shift_id"] is None:
        return "班次"
    shift = shifts.get(int(current_row["shift_id"]))
    return shift.name if shift is not None else "班次"


def _shift_code_or_name_matches(shift: Shift, keys: set[str]) -> bool:
    return shift.shift_code.lower() in keys or shift.name.lower() in keys


def _early_late_shifts(rules: dict, shifts: list[Shift]) -> tuple[list[Shift], list[Shift]]:
    params = rule_params(rules, "H09")
    early_keys = {item.lower() for item in _split_config_values(params.get("early_shift_codes"))}
    late_keys = {item.lower() for item in _split_config_values(params.get("late_shift_codes"))}
    early = [shift for shift in shifts if _shift_code_or_name_matches(shift, early_keys)] if early_keys else []
    late = [shift for shift in shifts if _shift_code_or_name_matches(shift, late_keys)] if late_keys else []
    if not early and shifts:
        earliest = min(_time_minutes(shift.start_time) for shift in shifts)
        early = [shift for shift in shifts if _time_minutes(shift.start_time) == earliest]
    if not late and shifts:
        latest = max(_time_minutes(shift.start_time) for shift in shifts)
        late = [shift for shift in shifts if _time_minutes(shift.start_time) == latest]
    return early, late


def _mid13_shifts(rules: dict, shifts: list[Shift]) -> list[Shift]:
    params = rule_params(rules, "H10")
    keys = {item.lower() for item in _split_config_values(params.get("mid13_shift_codes") or ["中13"])}
    matched = [shift for shift in shifts if _shift_code_or_name_matches(shift, keys)]
    return matched or [shift for shift in shifts if "中13" in shift.shift_code or "中13" in shift.name]


class ScheduleValidationServiceMixin:
    def _validate_current_schedule(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        data: ScheduleInput | None = None,
    ) -> list[Conflict]:
        data = data or self._load_input(repo, cycle_id)
        employees = {employee.id: employee for employee in data.employees}
        shifts = {shift.id: shift for shift in data.shifts}
        request_index = self._index_requests(data.requests)
        schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        days = cycle_dates(data.cycle)
        active_employees = [employee for employee in data.employees if employee.status == "active"]
        rows_by_employee: dict[int, list[dict]] = {}
        row_by_employee_day: dict[tuple[int, date], dict] = {}
        for row in schedule_rows:
            if row.get("shift_id") is None:
                continue
            employee_id = int(row["employee_id"])
            schedule_date = date.fromisoformat(str(row["schedule_date"]))
            rows_by_employee.setdefault(employee_id, []).append(row)
            row_by_employee_day[(employee_id, schedule_date)] = row

        conflicts: list[Conflict] = []
        for row in schedule_rows:
            if row.get("shift_id") is None:
                continue
            employee = employees.get(int(row["employee_id"]))
            shift = shifts.get(int(row["shift_id"]))
            schedule_date = date.fromisoformat(str(row["schedule_date"]))
            if employee is None or shift is None:
                conflicts.append(
                    Conflict(
                        conflict_type="manual_assignment_invalid",
                        severity="error",
                        date=schedule_date,
                        shift_id=row.get("shift_id"),
                        employee_id=row.get("employee_id"),
                        message=f"{row['schedule_date']} 的人工班次引用了不存在的员工或班次。",
                        suggestion="请重新选择员工和班次，或删除该条班表。",
                    )
                )
                continue
            reason = self._assignment_violation(data, employee, schedule_date, shift, str(row.get("position_name") or ""), request_index)
            if reason:
                conflict = Conflict(
                    conflict_type="manual_assignment_conflict",
                    severity="error" if int(row.get("is_locked") or 0) else "warning",
                    date=schedule_date,
                    shift_id=shift.id,
                    employee_id=employee.id,
                    message=f"{schedule_date.isoformat()} {employee.name} 的 {shift.name} 存在冲突：{reason}。",
                    suggestion="可调整入离职日期、请假/lastday、改派其他员工、配置 Backup 岗位、清空该班次后线下协调。",
                    metadata={
                        "rule": "H05" if any(token in reason for token in ("请假", "lastday", "未入职", "离职", "不在职", "只能")) else "H07",
                        "is_locked": int(row.get("is_locked") or 0),
                        "reason": reason,
                    },
                )
                conflicts.append(self._decorate_conflict(conflict, self._manual_assignment_analysis(conflict, employee, reason, bool(int(row.get("is_locked") or 0)))))
        for demand in data.demands:
            shift = shifts.get(demand.shift_id)
            if not shift:
                continue
            target_position = demand.position_name or shift.position_name or ""
            actual = 0
            for row in schedule_rows:
                if str(row["schedule_date"]) != demand.date.isoformat():
                    continue
                if row.get("shift_id") != demand.shift_id:
                    continue
                if target_position and not _positions_match(str(row.get("position_name") or ""), target_position):
                    continue
                actual += 1
            missing = max(0, int(demand.minimum_staff) - actual)
            if missing:
                conflict = Conflict(
                    conflict_type="demand_shortage",
                    severity="error",
                    date=demand.date,
                    shift_id=demand.shift_id,
                    message=f"{demand.date.isoformat()} {shift.name} 最低需要 {demand.minimum_staff} 人，当前已排 {actual} 人，缺 {missing} 人。",
                    suggestion="强冲突需权衡：可降低最低人数、调整请假/lastday、配置 Backup 岗位、补充人员，或线下协调接受缺口。",
                    metadata={
                        "rule": "H06",
                        "impact": "strong",
                        "position_name": target_position,
                        "shortage": missing,
                        "actual": actual,
                        "expected": int(demand.minimum_staff),
                        "minimum_staff": int(demand.minimum_staff),
                    },
                )
                conflicts.append(self._decorate_conflict(conflict, self._demand_root_analysis(data, active_employees, request_index, row_by_employee_day, demand, shift, actual)))
            if demand.maximum_staff is not None and actual > int(demand.maximum_staff):
                conflict = Conflict(
                    conflict_type="demand_overstaffed",
                    severity="error",
                    date=demand.date,
                    shift_id=demand.shift_id,
                    message=f"{demand.date.isoformat()} {shift.name} 最高允许 {demand.maximum_staff} 人，当前已排 {actual} 人，超 {actual - int(demand.maximum_staff)} 人。",
                    suggestion="强冲突需权衡：可提高最高人数、减少该班次排班、调整锁定班次，或线下协调接受超员。",
                    metadata={
                        "rule": "H06",
                        "impact": "strong",
                        "expected": int(demand.maximum_staff),
                        "actual": actual,
                        "maximum_staff": int(demand.maximum_staff),
                        "overstaffed": actual - int(demand.maximum_staff),
                    },
                )
                conflicts.append(
                    self._decorate_conflict(
                        conflict,
                        {
                            "root_cause_category": "locked_assignment" if any(int(row.get("is_locked") or 0) for row in schedule_rows if str(row["schedule_date"]) == demand.date.isoformat() and row.get("shift_id") == demand.shift_id) else "staffing_shortage",
                            "required_count": int(demand.maximum_staff),
                            "assigned_count": actual,
                            "gap_count": actual - int(demand.maximum_staff),
                            "excluded_candidates": [],
                            "repair_options": [
                                self._repair_option("remove_or_reassign_staff", "减少该班次超出的排班，优先处理非锁定单元格。", self._affected_cells(demand.date, None, demand.shift_id), -1, -1, "medium", {"shift_id": demand.shift_id}),
                                self._repair_option("raise_maximum_staff", "若业务确认可超员，提高该班次最高人数或线下接受。", self._affected_cells(demand.date, None, demand.shift_id), -1, 0, "high", {"maximum_staff": actual}),
                            ],
                            "explain_text": f"{demand.date.isoformat()} {shift.name} 最高允许 {demand.maximum_staff} 人，当前 {actual} 人，超出 {actual - int(demand.maximum_staff)} 人。",
                            "next_best_action": "先移除或改派非锁定人员；如果超员来自锁定班次，先确认是否解锁。",
                        },
                    )
                )

        if rule_enabled(data.rules, "H01"):
            for interval in data.forecast_intervals:
                actual_capacity = 0.0
                for row in schedule_rows:
                    if str(row.get("schedule_date")) != interval.date.isoformat() or row.get("shift_id") is None:
                        continue
                    shift = shifts.get(int(row["shift_id"]))
                    position_name = str(row.get("position_name") or "")
                    if not shift or not _shift_overlaps_forecast(shift, interval.start_minute, interval.end_minute):
                        continue
                    if interval.position_name and not _positions_match(position_name, interval.position_name):
                        continue
                    actual_capacity += data.cpd_by_assignment.get((int(row["employee_id"]), position_name, interval.date), 0)
                missing = max(0.0, interval.forecast_volume - actual_capacity)
                if missing > 0.0001:
                    start = f"{interval.start_minute // 60:02d}:{interval.start_minute % 60:02d}"
                    end = f"{interval.end_minute // 60:02d}:{interval.end_minute % 60:02d}"
                    conflict = Conflict(
                        conflict_type="forecast_capacity_shortage",
                        severity="error",
                        date=interval.date,
                        message=(
                            f"{interval.date.isoformat()} {start}-{end} {interval.position_name} "
                            f"需承接 {interval.forecast_volume:g}，当前产能 {actual_capacity:g}，缺 {missing:g}。"
                        ),
                        suggestion="强冲突需权衡：补充该时段具备 CPD 的人员、调整流入量预测、维护岗位默认 CPD，或线下接受缺口。",
                        metadata={
                            "rule": "H01",
                            "impact": "strong",
                            "expected": interval.forecast_volume,
                            "actual": actual_capacity,
                            "forecast_volume": interval.forecast_volume,
                            "actual_capacity": actual_capacity,
                            "shortage": missing,
                            "position_name": interval.position_name,
                            "time_range": f"{start}-{end}",
                        },
                    )
                    conflicts.append(self._decorate_conflict(conflict, self._forecast_root_analysis(data, active_employees, request_index, row_by_employee_day, interval, actual_capacity)))

        if rule_enabled(data.rules, "H02"):
            max_days = int(rule_params(data.rules, "H02").get("max_days", 6))
            previous_by_employee_day = {
                (fact.employee_id, fact.schedule_date): fact
                for fact in data.previous_schedule_facts
            }
            for employee in active_employees:
                for end_day in days:
                    window = [end_day - timedelta(days=offset) for offset in range(max_days, -1, -1)]
                    actual = sum(
                        1
                        for day in window
                        if (employee.id, day) in row_by_employee_day
                        or (employee.id, day) in previous_by_employee_day
                    )
                    if actual > max_days:
                        first_day, last_day = window[0], window[-1]
                        first_fact = previous_by_employee_day.get((employee.id, first_day))
                        first_row = row_by_employee_day.get((employee.id, first_day))
                        last_fact = previous_by_employee_day.get((employee.id, last_day))
                        last_row = row_by_employee_day.get((employee.id, last_day))
                        first_shift = _cross_cycle_shift_name(first_fact, first_row, shifts)
                        last_shift = _cross_cycle_shift_name(last_fact, last_row, shifts)
                        conflicts.append(
                            Conflict(
                                conflict_type="H02_consecutive_work_limit",
                                severity="error",
                                date=max(data.cycle.start_date, first_day),
                                employee_id=employee.id,
                                message=f"{employee.name} 从 {first_day.isoformat()} {first_shift} 至 {last_day.isoformat()} {last_shift} 连续工作 {actual} 天，超过 {max_days} 天上限。",
                                suggestion="强冲突需权衡：减少该员工其中一天班次，或调整最低人数/锁定班次后重新检测。",
                                metadata={
                                    "rule": "H02",
                                    "impact": "strong",
                                    "actual": actual,
                                    "expected": max_days,
                                    "violation_count": actual - max_days,
                                    "max_days": max_days,
                                    "window_start": first_day.isoformat(),
                                    "window_end": last_day.isoformat(),
                                    "cross_cycle": first_day < data.cycle.start_date,
                                    "upstream_schedule": dict(data.upstream_schedule),
                                },
                            )
                        )

        if rule_enabled(data.rules, "H03"):
            min_hours = float(rule_params(data.rules, "H03").get("min_hours", 11))
            latest_previous: dict[int, PublishedScheduleFact] = {}
            for fact in data.previous_schedule_facts:
                current_fact = latest_previous.get(fact.employee_id)
                if current_fact is None or fact.schedule_date > current_fact.schedule_date:
                    latest_previous[fact.employee_id] = fact
            for employee in active_employees:
                rows = sorted(rows_by_employee.get(employee.id, []), key=lambda item: str(item["schedule_date"]))
                previous_fact = latest_previous.get(employee.id)
                if previous_fact is not None and rows:
                    current = rows[0]
                    current_date = date.fromisoformat(str(current["schedule_date"]))
                    current_shift = shifts.get(int(current["shift_id"]))
                    if current_shift is not None:
                        rest_hours = _hours_between_fact(previous_fact, current_date, current_shift)
                        if rest_hours < min_hours:
                            conflicts.append(
                                Conflict(
                                    conflict_type="H03_shift_rest_interval",
                                    severity="error",
                                    date=current_date,
                                    shift_id=current_shift.id,
                                    employee_id=employee.id,
                                    message=f"{employee.name} 从 {previous_fact.schedule_date.isoformat()} {previous_fact.shift_name} 到 {current_date.isoformat()} {current_shift.name} 实际休息 {rest_hours:g} 小时，低于 {min_hours:g} 小时。",
                                    suggestion="强冲突需权衡：改派本期班次，避免上期末班后休息不足；上期正式发布事实不会被修改。",
                                    metadata={
                                        "rule": "H03",
                                        "impact": "strong",
                                        "actual": rest_hours,
                                        "expected": min_hours,
                                        "rest_hours": rest_hours,
                                        "min_hours": min_hours,
                                        "cross_cycle": True,
                                        "previous_date": previous_fact.schedule_date.isoformat(),
                                        "current_date": current_date.isoformat(),
                                        "upstream_schedule": dict(data.upstream_schedule),
                                    },
                                )
                            )
                for previous, current in zip(rows, rows[1:]):
                    previous_date = date.fromisoformat(str(previous["schedule_date"]))
                    current_date = date.fromisoformat(str(current["schedule_date"]))
                    previous_shift = shifts.get(int(previous["shift_id"]))
                    current_shift = shifts.get(int(current["shift_id"]))
                    if not previous_shift or not current_shift:
                        continue
                    rest_hours = _hours_between(previous_date, previous_shift, current_date, current_shift)
                    if rest_hours < min_hours:
                        conflicts.append(
                            Conflict(
                                conflict_type="H03_shift_rest_interval",
                                severity="error",
                                date=current_date,
                                shift_id=current_shift.id,
                                employee_id=employee.id,
                                message=f"{employee.name} 从 {previous_date.isoformat()} {previous_shift.name} 到 {current_date.isoformat()} {current_shift.name} 间隔 {rest_hours:g} 小时，低于 {min_hours:g} 小时。",
                                suggestion="强冲突需权衡：改派其中一个班次，避免晚班后早班或跨天休息不足。",
                                metadata={"rule": "H03", "impact": "strong", "actual": rest_hours, "expected": min_hours, "rest_hours": rest_hours, "min_hours": min_hours},
                            )
                        )

        if rule_enabled(data.rules, "H04"):
            rest_days = int(rule_params(data.rules, "H04").get("rest_days", 2))
            for chunk_start in range(0, len(days), 7):
                chunk = days[chunk_start : chunk_start + 7]
                if len(chunk) < 7:
                    continue
                for employee in active_employees:
                    available = [day for day in chunk if not self._is_hard_blocked(employee, day, request_index)]
                    rest_eligible = weekly_rest_eligible_days(available, data.staffing_policy)
                    expected_rest = expected_weekly_rest_days(rest_days, len(rest_eligible), len(chunk))
                    expected_work = max(0, len(rest_eligible) - expected_rest)
                    actual_work = sum(1 for day in rest_eligible if (employee.id, day) in row_by_employee_day)
                    owed = max(0, actual_work - expected_work)
                    if owed:
                        conflicts.append(
                            Conflict(
                                conflict_type="H04_weekly_rest_days",
                                severity="warning",
                                date=chunk[0],
                                employee_id=employee.id,
                                message=f"{employee.name} 在 {chunk[0].isoformat()} 至 {chunk[-1].isoformat()} 每周休息目标 {expected_rest} 天，当前少休 {owed} 天；法定节假日OFF单独计算。",
                                suggestion="弱冲突：可保留当前班表并记录欠休，后续周期通过还休补回；也可手工调整本周期班次。",
                                metadata={"rule": "H04", "impact": "weak", "expected": expected_rest, "actual": max(0, len(rest_eligible) - actual_work), "owed": owed, "expected_work": expected_work, "actual_work": actual_work},
                            )
                        )

        scheduled_keys = {
            (int(row["employee_id"]), str(row["schedule_date"]))
            for row in schedule_rows
            if row.get("shift_id") is not None
        }
        for employee_id, days in request_index["must_work"].items():
            employee = employees.get(employee_id)
            for must_day in days:
                if (employee_id, must_day.isoformat()) in scheduled_keys:
                    continue
                conflicts.append(
                    Conflict(
                        conflict_type="must_work_unassigned",
                        severity="warning",
                        date=must_day,
                        employee_id=employee_id,
                        message=f"{must_day.isoformat()} {employee.name if employee else '员工'} 标记了上班，但当前没有排班。",
                        suggestion="可手工指定班次，或确认该上班要求是否可线下协调。",
                    )
                )
        conflicts.extend(
            self._soft_conflicts(
                data,
                active_employees,
                shifts,
                days,
                request_index,
                row_by_employee_day,
            )
        )
        return [self._ensure_conflict_analysis(item) for item in conflicts]

    def _soft_conflicts(
        self,
        data: ScheduleInput,
        employees: list[Employee],
        shifts: dict[int, Shift],
        days: list[date],
        request_index: dict,
        row_by_employee_day: dict[tuple[int, date], dict],
    ) -> list[Conflict]:
        conflicts: list[Conflict] = []

        def soft(rule: str, employee: Employee | None, day: date | None, message: str, metadata: dict | None = None) -> Conflict:
            return Conflict(
                conflict_type=f"{rule}_soft_unmet",
                severity="warning",
                date=day,
                employee_id=employee.id if employee else None,
                message=message,
                suggestion=(
                    "软约束未完全满足。方案A：保持当前班表，OM确认该妥协；"
                    "方案B：手工调整相关人员班次后重新检测。推荐方案：优先不破坏硬约束和流入量承接。"
                ),
                metadata={"rule": rule, **(metadata or {})},
            )

        if rule_enabled(data.rules, "S01"):
            for employee in employees:
                for rest_day in request_index["rest_prefer"].get(employee.id, set()):
                    if (employee.id, rest_day) in row_by_employee_day:
                        conflicts.append(soft("S01", employee, rest_day, f"{employee.name} 提交了休息需求，但当天仍被排班。"))
                for must_day in request_index["must_work"].get(employee.id, set()):
                    if (employee.id, must_day) not in row_by_employee_day:
                        conflicts.append(soft("S01", employee, must_day, f"{employee.name} 提交了上班需求，但当天未排班。"))
                for (employee_id, request_day), preferred in request_index["prefer"].items():
                    if employee_id != employee.id:
                        continue
                    row = row_by_employee_day.get((employee.id, request_day))
                    if row and int(row["shift_id"]) in preferred:
                        continue
                    conflicts.append(soft("S01", employee, request_day, f"{employee.name} 的偏好班次未满足。"))
                for (employee_id, request_day), avoided in request_index["avoid"].items():
                    if employee_id != employee.id:
                        continue
                    row = row_by_employee_day.get((employee.id, request_day))
                    if row and int(row["shift_id"]) in avoided:
                        conflicts.append(soft("S01", employee, request_day, f"{employee.name} 被排到希望避免的班次。"))

        for employee in employees:
            work_flags = [1 if (employee.id, day) in row_by_employee_day else 0 for day in days]
            if rule_enabled(data.rules, "S02"):
                for index in range(0, max(0, len(days) - 5)):
                    if sum(work_flags[index : index + 6]) == 6:
                        conflicts.append(soft("S02", employee, days[index], f"{employee.name} 出现连续6天工作。"))
            if rule_enabled(data.rules, "S03"):
                for index in range(1, len(days) - 1):
                    if work_flags[index - 1] and not work_flags[index] and work_flags[index + 1]:
                        conflicts.append(soft("S03", employee, days[index], f"{employee.name} 出现单休被拆分。"))

        if rule_enabled(data.rules, "S04"):
            early_shifts, late_shifts = _early_late_shifts(data.rules, list(shifts.values()))
            early_ids = {shift.id for shift in early_shifts}
            late_ids = {shift.id for shift in late_shifts}
            for employee in employees:
                for day in days:
                    next_day = day + timedelta(days=1)
                    if next_day not in days:
                        continue
                    current = row_by_employee_day.get((employee.id, day))
                    following = row_by_employee_day.get((employee.id, next_day))
                    if current and following and int(current["shift_id"]) in late_ids and int(following["shift_id"]) in early_ids:
                        conflicts.append(soft("S04", employee, next_day, f"{employee.name} 出现晚班后次日早班切换。"))

        weekend_days = [day for day in days if day.weekday() >= 5]
        if rule_enabled(data.rules, "S08") and weekend_days and employees:
            weekend_counts = {
                employee.id: sum(1 for day in weekend_days if (employee.id, day) in row_by_employee_day)
                for employee in employees
            }
            if weekend_counts and max(weekend_counts.values()) - min(weekend_counts.values()) > 1:
                conflicts.append(soft("S08", None, weekend_days[0], "周期内周末工作天数差异超过1天。", {"counts": weekend_counts}))

        if rule_weight(data.rules, "S09", 360):
            candidate_plan = self.scheduler._prepare_candidate_plan(data, allow_backup=True)
            for shift in shifts.values():
                position_names = list(dict.fromkeys(
                    position_name
                    for day in days
                    for position_name in candidate_plan.slot_positions.get((day, shift.id), [])
                    if position_name
                ))
                for position_name in position_names:
                    eligible_ids = {
                        employee_id
                        for employee_id, _day, shift_id, candidate_position in candidate_plan.eligible_keys
                        if shift_id == shift.id and _positions_match(candidate_position, position_name)
                    }
                    if len(eligible_ids) < 2:
                        continue
                    counts = {
                        employee_id: sum(
                            1 for day in days
                            if (
                                (row := row_by_employee_day.get((employee_id, day)))
                                and int(row["shift_id"]) == shift.id
                                and _positions_match(str(row.get("position_name") or ""), position_name)
                            )
                        )
                        for employee_id in eligible_ids
                    }
                    if max(counts.values()) - min(counts.values()) > 2:
                        conflicts.append(soft("S09", None, days[0] if days else None, f"{position_name}的{shift.name}班次分布不够均匀。", {"position_name": position_name, "shift_id": shift.id, "counts": counts, "eligible_employee_ids": sorted(eligible_ids)}))

        if rule_enabled(data.rules, "S10"):
            backup_counts = {
                employee.id: sum(1 for day in days if (row := row_by_employee_day.get((employee.id, day))) and int(row.get("is_backup") or 0))
                for employee in employees
            }
            if backup_counts and max(backup_counts.values()) - min(backup_counts.values()) > 1:
                conflicts.append(soft("S10", None, days[0] if days else None, "Backup支撑频率不均匀。", {"counts": backup_counts}))

        return conflicts

    def _note_preference_shift_ids(self, employee: Employee, shifts: list[Shift]) -> set[int]:
        lookup: dict[str, int] = {}
        for shift in shifts:
            for key in (shift.shift_code, shift.name):
                text = str(key or "").strip()
                if text:
                    lookup[text] = shift.id
                    lookup[text.lower()] = shift.id
        preferred: set[int] = set()
        for key in ("偏好班次", "喜欢班次"):
            for match in re.finditer(rf"{key}\s*[:：]\s*([^;；\n]+)", employee.notes or ""):
                for token in _split_config_values(match.group(1)):
                    shift_id = lookup.get(token) or lookup.get(token.lower())
                    if shift_id:
                        preferred.add(shift_id)
        return preferred

    def _is_hard_blocked(self, employee: Employee, day: date, request_index: dict) -> bool:
        if _employee_employment_reason(employee, day):
            return True
        if day in request_index["blocked"].get(employee.id, set()):
            return True
        lastday = request_index["lastday"].get(employee.id)
        return bool(lastday and day > lastday)

    def _index_requests(self, requests: list[Request]) -> dict:
        blocked: dict[int, set[date]] = {}
        rest_prefer: dict[int, set[date]] = {}
        must_work: dict[int, set[date]] = {}
        prefer: dict[tuple[int, date], set[int]] = {}
        avoid: dict[tuple[int, date], set[int]] = {}
        only: dict[tuple[int, date], set[int]] = {}
        lastday: dict[int, date] = {}
        for req in requests:
            if req.employee_id is None:
                continue
            if req.request_type in {"leave", "training", "unavailable"}:
                blocked.setdefault(req.employee_id, set()).add(req.request_date)
            elif req.request_type == "rest_prefer":
                rest_prefer.setdefault(req.employee_id, set()).add(req.request_date)
            elif req.request_type == "must_work":
                must_work.setdefault(req.employee_id, set()).add(req.request_date)
            elif req.request_type == "prefer" and req.target_shift_id:
                prefer.setdefault((req.employee_id, req.request_date), set()).add(req.target_shift_id)
            elif req.request_type == "avoid" and req.target_shift_id:
                avoid.setdefault((req.employee_id, req.request_date), set()).add(req.target_shift_id)
            elif req.request_type == "only" and req.target_shift_id:
                only.setdefault((req.employee_id, req.request_date), set()).add(req.target_shift_id)
            elif req.request_type == "lastday":
                current = lastday.get(req.employee_id)
                if current is None or req.request_date < current:
                    lastday[req.employee_id] = req.request_date
        return {
            "blocked": blocked,
            "rest_prefer": rest_prefer,
            "must_work": must_work,
            "prefer": prefer,
            "avoid": avoid,
            "only": only,
            "lastday": lastday,
        }

    def _assignment_violation(
        self,
        data: ScheduleInput,
        employee: Employee,
        schedule_date: date,
        shift: Shift,
        position_name: str,
        request_index: dict,
    ) -> str:
        employment_reason = _employee_employment_reason(employee, schedule_date)
        if employment_reason:
            return f"员工{employment_reason}"
        if schedule_date in request_index["blocked"].get(employee.id, set()):
            return "员工当天请假或不可排"
        only_shifts = request_index["only"].get((employee.id, schedule_date), set())
        if only_shifts and shift.id not in only_shifts:
            return "员工当天只能安排已提交的指定班次"
        lastday = request_index["lastday"].get(employee.id)
        if lastday and schedule_date > lastday:
            return "已超过员工 lastday"
        target_position = position_name or shift.position_name or ""
        if not _shift_supports_position(shift, target_position):
            return "班次不适用于该岗位"
        if (
            target_position
            and not _positions_match(data.primary_position_at(employee, schedule_date), target_position)
            and not any(_positions_match(backup, target_position) for backup in data.backup_positions.get(employee.id, set()))
        ):
            return "员工主岗位或 Backup 岗位不匹配"
        return ""

    def _conflict_to_dict(self, conflict: Conflict) -> dict:
        metadata = {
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
        return {
            "conflict_date": conflict.date.isoformat() if conflict.date else "",
            "shift_id": conflict.shift_id,
            "employee_id": conflict.employee_id,
            "conflict_type": conflict.conflict_type,
            "severity": conflict.severity,
            "message": conflict.message,
            "suggestion": conflict.suggestion,
            "metadata": metadata,
            "root_cause_category": conflict.root_cause_category,
            "required_count": conflict.required_count,
            "assigned_count": conflict.assigned_count,
            "gap_count": conflict.gap_count,
            "excluded_candidates": conflict.excluded_candidates,
            "repair_options": conflict.repair_options,
            "explain_text": conflict.explain_text,
            "next_best_action": conflict.next_best_action,
        }

    def _conflict_row_to_dict(self, row: dict) -> dict:
        raw_metadata = row.get("metadata_json") or row.get("metadata") or "{}"
        try:
            metadata = json.loads(raw_metadata) if isinstance(raw_metadata, str) else raw_metadata
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        result = dict(row)
        result["metadata"] = metadata
        result["rule"] = str(metadata.get("rule") or "")
        for key in (
            "root_cause_category",
            "required_count",
            "assigned_count",
            "gap_count",
            "excluded_candidates",
            "repair_options",
            "explain_text",
            "next_best_action",
        ):
            result[key] = metadata.get(key)
        result["root_cause_category"] = result.get("root_cause_category") or "unknown"
        result["excluded_candidates"] = result.get("excluded_candidates") or []
        result["repair_options"] = result.get("repair_options") or []
        result["explain_text"] = result.get("explain_text") or result.get("message") or ""
        result["next_best_action"] = result.get("next_best_action") or result.get("suggestion") or ""
        return result
