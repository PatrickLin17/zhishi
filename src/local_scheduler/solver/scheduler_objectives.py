from __future__ import annotations

from datetime import date, timedelta

from local_scheduler.models import Employee, HistoryStats, Shift
from local_scheduler.rules import rule_weight
from local_scheduler.solver.scheduler_contracts import ObjectiveCollector, ScheduleInput
from local_scheduler.solver.ortools_runtime import load_cp_model
from local_scheduler.solver.scheduler_values import (
    TIER_FAIRNESS,
    TIER_PREFERENCE,
    TIER_REST,
    TIER_ROTATION,
)


class SchedulerObjectivesMixin:
    def _add_candidate_cost_objective(
        self,
        data: ScheduleInput,
        shifts: list[Shift],
        days: list[date],
        slot_positions: dict[tuple[date, int], list[str]],
        y: dict,
        objective: ObjectiveCollector,
    ) -> None:
        """Add an opt-in lean-staffing tie-breaker for stored candidate plans only.

        Normal scheduling keeps its historic objective exactly because the
        default weight is zero.  A candidate plan can instead minimize paid
        hours after coverage, rest, and fairness tiers have been satisfied.
        """
        weight = max(0, int(data.candidate_cost_weight or 0))
        if not weight:
            return
        shift_by_id = {shift.id: shift for shift in shifts}
        terms: list[object] = []
        upper_bound = 0
        for (_employee_id, day, shift_id, _position_name), value in y.items():
            shift = shift_by_id.get(shift_id)
            if shift is None:
                continue
            unit = max(1, int(round(max(0.0, float(shift.paid_hours or 0)) * 100)))
            terms.append(value * unit)
            upper_bound += unit
        if terms:
            objective.add(
                "candidate_paid_hours",
                "candidate_cost",
                TIER_FAIRNESS,
                sum(terms),
                weight,
                upper_bound,
                "精简用工候选在覆盖、休息和公平目标后，按班次带薪工时减少总排班工时。",
            )
    def _add_soft_objective_terms(
        self,
        model,
        data: ScheduleInput,
        employees: list[Employee],
        shifts: list[Shift],
        days: list[date],
        slot_positions: dict[tuple[date, int], list[str]],
        y: dict,
        work: dict,
        shift_work: dict,
        requests: dict,
        allow_backup: bool,
        objective: ObjectiveCollector,
    ) -> None:
        s01 = rule_weight(data.rules, "S01", 2000)
        for employee in employees:
            for day in days:
                objective.add("workload_total", "workload", TIER_PREFERENCE, work[(employee.id, day)], 1000, 1, "低优先级总工作量惩罚，避免无需求时多排班。")
                if s01 and day in requests["rest_prefer"].get(employee.id, set()):
                    objective.add("preference_requests", "S01", TIER_PREFERENCE, work[(employee.id, day)], s01, 1, "个人休息需求违反惩罚。")
                if s01 and day in requests["must_work"].get(employee.id, set()):
                    objective.add("preference_requests", "S01", TIER_PREFERENCE, 1 - work[(employee.id, day)], s01, 1, "个人上班需求违反惩罚。")
                preferred = requests["prefer"].get((employee.id, day), set())
                avoided = requests["avoid"].get((employee.id, day), set())
                for shift in shifts:
                    shift_expr = shift_work[(employee.id, day, shift.id)]
                    if s01 and shift.id in preferred:
                        objective.add("preference_requests", "S01", TIER_PREFERENCE, 1 - shift_expr, s01, 1, "个人偏好班次未满足惩罚。")
                    if s01 and shift.id in avoided:
                        objective.add("preference_requests", "S01", TIER_PREFERENCE, shift_expr, s01, 1, "个人避免班次违反惩罚。")
                    if allow_backup:
                        for position_name in slot_positions[(day, shift.id)]:
                            if self._is_backup_assignment(data, employee, day, position_name):
                                backup_weight = rule_weight(data.rules, "S10", 330)
                                if backup_weight:
                                    objective.add(
                                        "backup_usage",
                                        "S10",
                                        TIER_FAIRNESS,
                                        y.get((employee.id, day, shift.id, position_name), 0),
                                        backup_weight * 10,
                                        1,
                                        "主岗位足够时优先不用 Backup；出现真实覆盖缺口时仍允许支援。",
                                    )

        if rule_weight(data.rules, "S02", 900):
            weight = rule_weight(data.rules, "S02", 900)
            for employee in employees:
                for start in range(0, max(0, len(days) - 5)):
                    window = days[start : start + 6]
                    violation = model.NewBoolVar(f"s02_e{employee.id}_{start}")
                    model.Add(sum(work[(employee.id, day)] for day in window) <= 5 + violation)
                    objective.add("rest_consecutive_risk", "S02", TIER_REST, violation, weight, 1, "连续工作舒适度风险惩罚。")

        if rule_weight(data.rules, "S03", 750):
            weight = rule_weight(data.rules, "S03", 750)
            for employee in employees:
                for index in range(1, len(days) - 1):
                    violation = model.NewBoolVar(f"s03_e{employee.id}_{index}")
                    model.Add(
                        work[(employee.id, days[index - 1])]
                        + work[(employee.id, days[index + 1])]
                        - work[(employee.id, days[index])]
                        <= 1 + violation
                    )
                    objective.add("single_rest", "S03", TIER_ROTATION, violation, weight, 1, "单休拆分惩罚。")

        if rule_weight(data.rules, "S04", 700):
            weight = rule_weight(data.rules, "S04", 700)
            early_shifts, late_shifts = self._early_late_shifts(data, shifts)
            for employee in employees:
                for day in days:
                    next_day = day + timedelta(days=1)
                    if next_day not in days:
                        continue
                    for late_shift in late_shifts:
                        for early_shift in early_shifts:
                            violation = model.NewBoolVar(f"s04_e{employee.id}_{day.isoformat()}_{late_shift.id}_{early_shift.id}")
                            model.Add(
                                shift_work[(employee.id, day, late_shift.id)]
                                + shift_work[(employee.id, next_day, early_shift.id)]
                                <= 1 + violation
                            )
                            objective.add("late_to_early", "S04", TIER_REST, violation, weight, 1, "晚班后早班切换惩罚。")

        self._add_shift_continuity_objective_terms(
            model,
            data,
            employees,
            shifts,
            days,
            work,
            shift_work,
            requests,
            objective,
        )

        self._add_balance_objective_terms(
            model,
            data,
            employees,
            shifts,
            days,
            slot_positions,
            y,
            work,
            shift_work,
            allow_backup,
            objective,
        )

    @staticmethod
    def _shift_period_key(start_time: str, end_time: str) -> tuple[str, str]:
        return (str(start_time or "")[:5], str(end_time or "")[:5])

    @staticmethod
    def _has_explicit_shift_request(requests: dict, employee_id: int, day: date) -> bool:
        key = (employee_id, day)
        return any(requests[kind].get(key, set()) for kind in ("prefer", "avoid", "only"))

    def _add_shift_continuity_objective_terms(
        self,
        model,
        data: ScheduleInput,
        employees: list[Employee],
        shifts: list[Shift],
        days: list[date],
        work: dict,
        shift_work: dict,
        requests: dict,
        objective: ObjectiveCollector,
    ) -> None:
        weight = rule_weight(data.rules, "S11", 900)
        if not weight or not employees or not shifts or not days:
            return
        cp_model = load_cp_model()
        if cp_model is None:
            return

        period_keys = list(dict.fromkeys(self._shift_period_key(shift.start_time, shift.end_time) for shift in shifts))
        if len(period_keys) < 2:
            return
        period_index = {key: index for index, key in enumerate(period_keys, start=1)}
        period_by_shift = {
            shift.id: period_index[self._shift_period_key(shift.start_time, shift.end_time)]
            for shift in shifts
        }
        period_count = len(period_keys)

        def period_expression(employee_id: int, day: date):
            return sum(shift_work[(employee_id, day, shift.id)] * period_by_shift[shift.id] for shift in shifts)

        for employee in employees:
            for current_index, current_day in enumerate(days):
                for gap in (1, 2):
                    previous_index = current_index - gap
                    if previous_index < 0:
                        continue
                    previous_day = days[previous_index]
                    if (current_day - previous_day).days != gap:
                        continue
                    if self._has_explicit_shift_request(requests, employee.id, previous_day) or self._has_explicit_shift_request(requests, employee.id, current_day):
                        continue
                    violation = model.NewBoolVar(f"s11_e{employee.id}_{previous_day.isoformat()}_{current_day.isoformat()}")
                    middle_work = work[(employee.id, days[previous_index + 1])] if gap == 2 else 0
                    relaxation = cp_model.LinearExpr.Sum([
                        violation,
                        work[(employee.id, previous_day)] * -1,
                        work[(employee.id, current_day)] * -1,
                        middle_work,
                    ]) + 2
                    previous_period = period_expression(employee.id, previous_day)
                    current_period = period_expression(employee.id, current_day)
                    model.Add(previous_period - current_period <= period_count * relaxation)
                    model.Add(current_period - previous_period <= period_count * relaxation)
                    objective.add(
                        "shift_continuity",
                        "S11",
                        TIER_ROTATION,
                        violation,
                        weight,
                        1,
                        "少于2个完整休息日时切换班次时段的体验惩罚。",
                    )

            latest_previous = max(
                (fact for fact in data.previous_schedule_facts if fact.employee_id == employee.id),
                key=lambda fact: fact.schedule_date,
                default=None,
            )
            if latest_previous is None:
                continue
            previous_period_key = self._shift_period_key(latest_previous.start_time, latest_previous.end_time)
            previous_period = period_index.get(previous_period_key, period_count + 1)
            cross_period_bound = max(period_count, previous_period)
            for current_index, current_day in enumerate(days[:2]):
                calendar_gap = (current_day - latest_previous.schedule_date).days
                if calendar_gap not in (1, 2):
                    continue
                if self._has_explicit_shift_request(requests, employee.id, current_day):
                    continue
                violation = model.NewBoolVar(f"s11_cross_e{employee.id}_{current_day.isoformat()}")
                earlier_work = sum(work[(employee.id, day)] for day in days[:current_index])
                relaxation = cp_model.LinearExpr.Sum([
                    violation,
                    work[(employee.id, current_day)] * -1,
                    earlier_work,
                ]) + 1
                current_period = period_expression(employee.id, current_day)
                model.Add(previous_period - current_period <= cross_period_bound * relaxation)
                model.Add(current_period - previous_period <= cross_period_bound * relaxation)
                objective.add(
                    "shift_continuity_cross_cycle",
                    "S11",
                    TIER_ROTATION,
                    violation,
                    weight,
                    1,
                    "上一正式发布班表与本周期首个班次少于2个完整休息日时的时段切换惩罚。",
                )

    def _add_balance_objective_terms(
        self,
        model,
        data: ScheduleInput,
        employees: list[Employee],
        shifts: list[Shift],
        days: list[date],
        slot_positions: dict[tuple[date, int], list[str]],
        y: dict,
        work: dict,
        shift_work: dict,
        allow_backup: bool,
        objective: ObjectiveCollector,
    ) -> None:
        if not employees:
            return

        work_counts = []
        for employee in employees:
            count = model.NewIntVar(0, len(days), f"work_count_{employee.id}")
            model.Add(count == sum(work[(employee.id, day)] for day in days))
            work_counts.append(count)
        min_work = model.NewIntVar(0, len(days), "min_work")
        max_work = model.NewIntVar(0, len(days), "max_work")
        model.AddMinEquality(min_work, work_counts)
        model.AddMaxEquality(max_work, work_counts)
        objective.add("workload_balance", "workload_balance", TIER_PREFERENCE, max_work - min_work, 20, len(days), "周期工作天数均衡惩罚。")
        history_work_values = [int(data.history_stats.get(employee.id, HistoryStats(employee.id)).work_days) for employee in employees]
        if any(history_work_values):
            history_work_counts = []
            max_history_work_bound = len(days) + max(history_work_values)
            for employee in employees:
                history_work = int(data.history_stats.get(employee.id, HistoryStats(employee.id)).work_days)
                count = model.NewIntVar(0, max_history_work_bound, f"history_work_count_{employee.id}")
                model.Add(count == history_work + sum(work[(employee.id, day)] for day in days))
                history_work_counts.append(count)
            min_history_work = model.NewIntVar(0, max_history_work_bound, "min_history_work")
            max_history_work = model.NewIntVar(0, max_history_work_bound, "max_history_work")
            model.AddMinEquality(min_history_work, history_work_counts)
            model.AddMaxEquality(max_history_work, history_work_counts)
            objective.add("workload_history_balance", "workload_balance", TIER_FAIRNESS, max_history_work - min_history_work, 4, max_history_work_bound, "跨周期工作天数均衡惩罚。")

        for employee in employees:
            cumulative_debt = int(data.history_stats.get(employee.id, HistoryStats(employee.id)).rest_debt_cumulative)
            if cumulative_debt > 0:
                objective.add(
                    "fairness_rest_debt_history",
                    "H04",
                    TIER_FAIRNESS,
                    sum(work[(employee.id, day)] for day in days),
                    max(1, cumulative_debt * 20),
                    len(days),
                    "历史累计欠休负担惩罚。",
                )

        weekend_weight = rule_weight(data.rules, "S08", 450)
        if weekend_weight:
            weekend_days = [day for day in days if day.weekday() >= 5]
            if weekend_days:
                counts = []
                for employee in employees:
                    count = model.NewIntVar(0, len(weekend_days), f"weekend_count_{employee.id}")
                    model.Add(count == sum(work[(employee.id, day)] for day in weekend_days))
                    counts.append(count)
                min_count = model.NewIntVar(0, len(weekend_days), "min_weekend")
                max_count = model.NewIntVar(0, len(weekend_days), "max_weekend")
                model.AddMinEquality(min_count, counts)
                model.AddMaxEquality(max_count, counts)
                objective.add("fairness_weekend", "S08", TIER_FAIRNESS, max_count - min_count, weekend_weight, len(weekend_days), "周末公平惩罚。")
                history_weekend_values = [int(data.history_stats.get(employee.id, HistoryStats(employee.id)).weekend_shifts) for employee in employees]
                if any(history_weekend_values):
                    history_counts = []
                    max_history_weekend_bound = len(weekend_days) + max(history_weekend_values)
                    for employee in employees:
                        history_weekend = int(data.history_stats.get(employee.id, HistoryStats(employee.id)).weekend_shifts)
                        count = model.NewIntVar(0, max_history_weekend_bound, f"history_weekend_count_{employee.id}")
                        model.Add(count == history_weekend + sum(work[(employee.id, day)] for day in weekend_days))
                        history_counts.append(count)
                    min_history = model.NewIntVar(0, max_history_weekend_bound, "min_history_weekend")
                    max_history = model.NewIntVar(0, max_history_weekend_bound, "max_history_weekend")
                    model.AddMinEquality(min_history, history_counts)
                    model.AddMaxEquality(max_history, history_counts)
                    objective.add("fairness_weekend_history", "S08", TIER_FAIRNESS, max_history - min_history, max(1, weekend_weight // 5), max_history_weekend_bound, "跨周期周末公平惩罚。")

        rotate_weight = rule_weight(data.rules, "S09", 360)
        if rotate_weight:
            for shift in shifts:
                position_names = list(dict.fromkeys(
                    position_name
                    for day in days
                    for position_name in slot_positions[(day, shift.id)]
                    if position_name
                ))
                for position_index, position_name in enumerate(position_names):
                    current_counts = []
                    history_counts = []
                    history_values: list[int] = []
                    for employee in employees:
                        terms = [
                            y[(employee.id, day, shift.id, position_name)]
                            for day in days
                            if (employee.id, day, shift.id, position_name) in y
                        ]
                        if not terms:
                            continue
                        count = model.NewIntVar(0, len(terms), f"shift_count_{employee.id}_{shift.id}_{position_index}")
                        model.Add(count == sum(terms))
                        current_counts.append(count)
                        history_count = int(
                            data.history_shift_counts.get(
                                (employee.id, shift.id, position_name),
                                data.history_shift_counts.get((employee.id, shift.id), 0),
                            )
                        )
                        history_values.append(history_count)
                        history_total = model.NewIntVar(
                            0,
                            len(terms) + history_count,
                            f"history_shift_count_{employee.id}_{shift.id}_{position_index}",
                        )
                        model.Add(history_total == history_count + sum(terms))
                        history_counts.append(history_total)
                    if len(current_counts) < 2:
                        continue
                    min_count = model.NewIntVar(0, len(days), f"min_shift_{shift.id}_{position_index}")
                    max_count = model.NewIntVar(0, len(days), f"max_shift_{shift.id}_{position_index}")
                    model.AddMinEquality(min_count, current_counts)
                    model.AddMaxEquality(max_count, current_counts)
                    objective.add(
                        "fairness_shift_rotation",
                        "S09",
                        TIER_ROTATION,
                        max_count - min_count,
                        rotate_weight,
                        len(days),
                        "岗位班次轮换公平惩罚。",
                    )
                    max_history_bound = len(days) + max(history_values, default=0)
                    min_history = model.NewIntVar(0, max_history_bound, f"min_history_shift_{shift.id}_{position_index}")
                    max_history = model.NewIntVar(0, max_history_bound, f"max_history_shift_{shift.id}_{position_index}")
                    model.AddMinEquality(min_history, history_counts)
                    model.AddMaxEquality(max_history, history_counts)
                    objective.add(
                        "fairness_shift_rotation_history",
                        "S09",
                        TIER_ROTATION,
                        max_history - min_history,
                        max(1, rotate_weight // 5),
                        max_history_bound,
                        "跨周期岗位班次轮换公平惩罚。",
                    )

        backup_weight = rule_weight(data.rules, "S10", 330)
        if backup_weight and allow_backup:
            counts = []
            for employee in employees:
                backup_terms = []
                for day in days:
                    for shift in shifts:
                        for position_name in slot_positions[(day, shift.id)]:
                            if self._is_backup_assignment(data, employee, day, position_name):
                                value = y.get((employee.id, day, shift.id, position_name))
                                if value is not None:
                                    backup_terms.append(value)
                count = model.NewIntVar(0, len(days), f"backup_count_{employee.id}")
                if backup_terms:
                    model.Add(count == sum(backup_terms))
                else:
                    model.Add(count == 0)
                counts.append(count)
            min_count = model.NewIntVar(0, len(days), "min_backup")
            max_count = model.NewIntVar(0, len(days), "max_backup")
            model.AddMinEquality(min_count, counts)
            model.AddMaxEquality(max_count, counts)
            objective.add("fairness_backup", "S10", TIER_FAIRNESS, max_count - min_count, backup_weight, len(days), "Backup 分布公平惩罚。")
            history_backup_values = [int(data.history_stats.get(employee.id, HistoryStats(employee.id)).backup_count) for employee in employees]
            if any(history_backup_values):
                history_backup_counts = []
                max_history_backup_bound = len(days) + max(history_backup_values)
                for employee in employees:
                    backup_terms = []
                    for day in days:
                        for shift in shifts:
                            for position_name in slot_positions[(day, shift.id)]:
                                if self._is_backup_assignment(data, employee, day, position_name):
                                    value = y.get((employee.id, day, shift.id, position_name))
                                    if value is not None:
                                        backup_terms.append(value)
                    history_backup = int(data.history_stats.get(employee.id, HistoryStats(employee.id)).backup_count)
                    count = model.NewIntVar(0, max_history_backup_bound, f"history_backup_count_{employee.id}")
                    model.Add(count == history_backup + (sum(backup_terms) if backup_terms else 0))
                    history_backup_counts.append(count)
                min_history_backup = model.NewIntVar(0, max_history_backup_bound, "min_history_backup")
                max_history_backup = model.NewIntVar(0, max_history_backup_bound, "max_history_backup")
                model.AddMinEquality(min_history_backup, history_backup_counts)
                model.AddMaxEquality(max_history_backup, history_backup_counts)
                objective.add("fairness_backup_history", "S10", TIER_FAIRNESS, max_history_backup - min_history_backup, max(1, backup_weight // 5), max_history_backup_bound, "跨周期 Backup 公平惩罚。")
