from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from local_scheduler.models import Employee, LockedAssignment, PublishedScheduleFact, Shift
from local_scheduler.rules import rule_enabled, rule_params
from local_scheduler.staffing_policy import expected_weekly_rest_days, weekly_rest_eligible_days
from local_scheduler.solver.scheduler_contracts import ObjectiveCollector, ScheduleInput
from local_scheduler.solver.scheduler_values import (
    DEMAND_OVERSTAFF_WEIGHT,
    DEMAND_SHORTAGE_WEIGHT,
    FORECAST_SHORTAGE_WEIGHT,
    REST_TARGET_WEIGHT,
    STRATEGY_TARGET_OVERSTAFF_WEIGHT,
    STRONG_RULE_WEIGHT,
    TIER_COVERAGE,
    TIER_REST,
    _hours_between,
    _hours_between_fact,
    _position_tokens,
    _positions_match,
    _shift_overlaps_forecast,
    _week_chunks,
)


class SchedulerConstraintsMixin:
    def _slot_positions(self, data: ScheduleInput, days: list[date], shifts: list[Shift]) -> dict[tuple[date, int], list[str]]:
        def unique_positions(values: list[str]) -> list[str]:
            result: list[str] = []
            for value in values:
                text = str(value or "").strip()
                if text and not any(_positions_match(existing, text) for existing in result):
                    result.append(text)
            return result or [""]

        slot_positions: dict[tuple[date, int], list[str]] = {}
        for day in days:
            for shift in shifts:
                positions: list[str] = []
                for demand in data.demands:
                    if demand.date != day or demand.shift_id != shift.id:
                        continue
                    if demand.position_name:
                        positions.append(demand.position_name)
                    else:
                        positions.extend(_position_tokens(shift.position_name))
                positions.extend(
                    lock.position_name
                    for lock in data.locked_assignments
                    if lock.date == day and lock.shift_id == shift.id and lock.position_name
                )
                if not positions:
                    positions.extend(_position_tokens(shift.position_name))
                slot_positions[(day, shift.id)] = unique_positions(positions)
        return slot_positions
    def _add_assignment_exclusions(
        self,
        model,
        employees: list[Employee],
        shifts: list[Shift],
        days: list[date],
        slot_positions: dict[tuple[date, int], list[str]],
        y: dict,
        locked: dict[tuple[int, date], LockedAssignment],
    ) -> None:
        """Retain lock equalities after absolute exclusions removed variables."""

        for employee in employees:
            for day in days:
                lock = locked.get((employee.id, day))
                for shift in shifts:
                    shift_position_vars = [
                        y[(employee.id, day, shift.id, position_name)]
                        for position_name in slot_positions[(day, shift.id)]
                        if (employee.id, day, shift.id, position_name) in y
                    ]
                    if lock is not None:
                        if lock.shift_id == shift.id:
                            model.Add(sum(shift_position_vars) == 1)
                        else:
                            model.Add(sum(shift_position_vars) == 0)
    def _add_demand_constraints(
        self,
        model,
        data: ScheduleInput,
        employees: list[Employee],
        shift_by_id: dict[int, Shift],
        slot_positions: dict[tuple[date, int], list[str]],
        y: dict,
        objective: ObjectiveCollector,
    ) -> None:
        coverage_weight = max(1, int(data.candidate_coverage_weight or 1))
        for index, demand in enumerate(data.demands):
            shift = shift_by_id.get(demand.shift_id)
            if shift is None:
                continue
            position_name = demand.position_name.strip()
            demand_vars = [
                y[(employee.id, demand.date, demand.shift_id, slot_position)]
                for employee in employees
                for slot_position in slot_positions.get((demand.date, demand.shift_id), [])
                if not position_name or _positions_match(slot_position, position_name)
                if (employee.id, demand.date, demand.shift_id, slot_position) in y
            ]
            target_staff = max(0, int(demand.target_staff))
            if target_staff:
                shortage = model.NewIntVar(0, target_staff, f"h06_shortage_{index}")
                model.Add(sum(demand_vars) + shortage >= target_staff)
                objective.add(
                    "coverage_minimum_staff",
                    "H06",
                    TIER_COVERAGE,
                    shortage,
                    DEMAND_SHORTAGE_WEIGHT * coverage_weight,
                    target_staff,
                    "最低人数与策略缓冲目标缺口惩罚。",
                )
                strategy_overstaff = model.NewIntVar(0, max(len(employees), target_staff), f"policy_overstaff_{index}")
                model.Add(sum(demand_vars) <= target_staff + strategy_overstaff)
                objective.add(
                    "staffing_policy_target",
                    "staffing_policy",
                    TIER_COVERAGE,
                    strategy_overstaff,
                    STRATEGY_TARGET_OVERSTAFF_WEIGHT,
                    max(len(employees), target_staff),
                    "策略目标外人力惩罚；关键覆盖需要时仍优先保留原有强规则。",
                )
            if demand.maximum_staff is not None:
                maximum_staff = max(0, int(demand.maximum_staff))
                overstaff = model.NewIntVar(0, max(len(employees), maximum_staff), f"h06_overstaff_{index}")
                model.Add(sum(demand_vars) <= maximum_staff + overstaff)
                objective.add("coverage_overstaff", "H06", TIER_COVERAGE, overstaff, DEMAND_OVERSTAFF_WEIGHT, max(len(employees), maximum_staff), "最高人数超员惩罚。")
    def _add_forecast_capacity_constraints(
        self,
        model,
        data: ScheduleInput,
        employees: list[Employee],
        shifts: list[Shift],
        slot_positions: dict[tuple[date, int], list[str]],
        y: dict,
        objective: ObjectiveCollector,
    ) -> None:
        if not rule_enabled(data.rules, "H01"):
            return
        coverage_weight = max(1, int(data.candidate_coverage_weight or 1))
        scale = 1000
        for index, interval in enumerate(data.forecast_intervals):
            terms = []
            for employee in employees:
                for shift in shifts:
                    if not _shift_overlaps_forecast(shift, interval.start_minute, interval.end_minute):
                        continue
                    for slot_position in slot_positions.get((interval.date, shift.id), []):
                        if interval.position_name and not _positions_match(slot_position, interval.position_name):
                            continue
                        cpd = data.cpd_by_assignment.get((employee.id, slot_position, interval.date), 0)
                        key = (employee.id, interval.date, shift.id, slot_position)
                        if cpd > 0 and key in y:
                            terms.append(y[key] * int(round(cpd * scale)))
            required = max(0, int(round(interval.forecast_volume * scale)))
            if required:
                shortage = model.NewIntVar(0, required, f"h01_capacity_shortage_{index}")
                model.Add(sum(terms) + shortage >= required)
                objective.add(
                    "coverage_forecast_capacity",
                    "H01",
                    TIER_COVERAGE,
                    shortage,
                    FORECAST_SHORTAGE_WEIGHT * coverage_weight,
                    required,
                    "流入量承接缺口惩罚。",
                )
    def _add_hard_rule_constraints(
        self,
        model,
        data: ScheduleInput,
        employees: list[Employee],
        shifts: list[Shift],
        days: list[date],
        requests: dict,
        work: dict,
        shift_work: dict,
        objective: ObjectiveCollector,
    ) -> None:
        if rule_enabled(data.rules, "H02"):
            max_days = int(rule_params(data.rules, "H02").get("max_days", 6))
            previous_work_dates: dict[int, set[date]] = defaultdict(set)
            for fact in data.previous_schedule_facts:
                previous_work_dates[fact.employee_id].add(fact.schedule_date)
            for employee in employees:
                for end_index, end_day in enumerate(days):
                    window_start = end_day - timedelta(days=max_days)
                    current_start = max(0, end_index - max_days)
                    window = days[current_start : end_index + 1]
                    previous_count = sum(
                        1
                        for work_day in previous_work_dates.get(employee.id, set())
                        if window_start <= work_day < data.cycle.start_date
                    )
                    if previous_count == 0 and len(window) <= max_days:
                        continue
                    violation = model.NewIntVar(0, max_days + 1, f"h02_extra_e{employee.id}_{end_index}")
                    model.Add(previous_count + sum(work[(employee.id, day)] for day in window) <= max_days + violation)
                    objective.add("rest_consecutive_limit", "H02", TIER_REST, violation, STRONG_RULE_WEIGHT, max_days + 1, "连续工作上限违反惩罚。")

        if rule_enabled(data.rules, "H03"):
            min_hours = float(rule_params(data.rules, "H03").get("min_hours", 11))
            latest_previous: dict[int, PublishedScheduleFact] = {}
            for fact in data.previous_schedule_facts:
                current = latest_previous.get(fact.employee_id)
                if current is None or fact.schedule_date > current.schedule_date:
                    latest_previous[fact.employee_id] = fact
            for employee in employees:
                previous_fact = latest_previous.get(employee.id)
                if previous_fact is not None:
                    for day in days:
                        for next_shift in shifts:
                            if _hours_between_fact(previous_fact, day, next_shift) < min_hours:
                                violation = model.NewBoolVar(f"h03_cross_rest_e{employee.id}_{day.isoformat()}_{next_shift.id}")
                                model.Add(shift_work[(employee.id, day, next_shift.id)] <= violation)
                                objective.add("rest_interval", "H03", TIER_REST, violation, STRONG_RULE_WEIGHT, 1, "跨周期班次间隔违反惩罚。")
                for day in days:
                    next_day = day + timedelta(days=1)
                    if next_day not in days:
                        continue
                    for prev_shift in shifts:
                        for next_shift in shifts:
                            if _hours_between(day, prev_shift, next_day, next_shift) < min_hours:
                                violation = model.NewBoolVar(f"h03_rest_e{employee.id}_{day.isoformat()}_{prev_shift.id}_{next_shift.id}")
                                model.Add(
                                    shift_work[(employee.id, day, prev_shift.id)]
                                    + shift_work[(employee.id, next_day, next_shift.id)]
                                    <= 1 + violation
                                )
                                objective.add("rest_interval", "H03", TIER_REST, violation, STRONG_RULE_WEIGHT, 1, "班次间隔违反惩罚。")

        if rule_enabled(data.rules, "H04"):
            rest_days = int(rule_params(data.rules, "H04").get("rest_days", 2))
            for chunk in _week_chunks(days):
                for employee in employees:
                    available = [day for day in chunk if not self._is_hard_blocked(employee, day, requests)]
                    rest_eligible = weekly_rest_eligible_days(available, data.staffing_policy)
                    expected_rest = expected_weekly_rest_days(rest_days, len(rest_eligible), len(chunk))
                    target_work_days = max(0, len(rest_eligible) - expected_rest)
                    extra_work = model.NewIntVar(0, len(chunk), f"h04_rest_debt_e{employee.id}_{chunk[0].isoformat()}")
                    model.Add(sum(work[(employee.id, day)] for day in rest_eligible) <= target_work_days + extra_work)
                    objective.add(
                        "rest_debt",
                        "H04",
                        TIER_REST,
                        extra_work,
                        REST_TARGET_WEIGHT,
                        len(chunk),
                        "法定节假日OFF不抵扣每周休息；完整7天按设置目标、周期尾段按比例计算欠休。",
                    )
