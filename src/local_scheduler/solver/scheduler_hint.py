from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from local_scheduler.rules import rule_params
from local_scheduler.solver.scheduler_contracts import CandidatePlan, ScheduleInput
from local_scheduler.solver.scheduler_values import _hours_between, _positions_match


class SchedulerHintMixin:
    """Offer CP-SAT a cheap greedy schedule so the first feasible solution is usable.

    The hint never adds constraints: it only marks one candidate per covered
    demand.  CP-SAT keeps optimizing from there, and the regular hard rules
    still decide what is allowed.
    """

    def _apply_greedy_hint(self, model, data: ScheduleInput, candidate_plan: CandidatePlan, y: dict) -> int:
        chosen = self._greedy_assignments(data, candidate_plan)
        hinted = 0
        for key in chosen:
            variable = y.get(key)
            if variable is None:
                continue
            model.AddHint(variable, 1)
            hinted += 1
        return hinted

    def _greedy_assignments(self, data: ScheduleInput, candidate_plan: CandidatePlan) -> set[tuple]:
        shifts = {shift.id: shift for shift in candidate_plan.shifts}
        slot_positions = candidate_plan.slot_positions
        eligible = candidate_plan.eligible_keys
        max_days = int(rule_params(data.rules, "H02").get("max_days", 6) or 6)
        min_rest = float(rule_params(data.rules, "H03").get("min_hours", 11) or 0)
        rest_config = data.rules.get("H03")
        rest_enabled = True if rest_config is None else bool(rest_config.is_enabled)

        demands_by_day: dict[date, list] = defaultdict(list)
        for demand in data.demands:
            demands_by_day[demand.date].append(demand)

        chosen: set[tuple] = set()
        day_assignment: dict[tuple[int, date], int] = {}
        last_shift: dict[int, tuple[date, int]] = {}
        worked: dict[int, set[date]] = defaultdict(set)

        for (employee_id, day), lock in candidate_plan.locked.items():
            if lock.shift_id is None:
                continue
            chosen.add((employee_id, day, int(lock.shift_id), lock.position_name))
            day_assignment[(employee_id, day)] = int(lock.shift_id)
            last_shift[employee_id] = (day, int(lock.shift_id))
            worked[employee_id].add(day)

        for day in candidate_plan.days:
            demands = sorted(
                demands_by_day.get(day, []),
                key=lambda item: (-item.target_staff, item.shift_id, item.position_name),
            )
            for demand in demands:
                target = int(demand.target_staff)
                shift = shifts.get(demand.shift_id)
                if target <= 0 or shift is None:
                    continue
                positions = [
                    position
                    for position in slot_positions.get((day, demand.shift_id), [])
                    if not demand.position_name or _positions_match(position, demand.position_name)
                ]
                if not positions:
                    continue
                assigned = sum(
                    1
                    for _employee_id, assigned_day, shift_id, position in chosen
                    if assigned_day == day
                    and shift_id == demand.shift_id
                    and (not demand.position_name or _positions_match(position, demand.position_name))
                )
                need = target - assigned
                if need <= 0:
                    continue
                preferred: list[tuple] = []
                fallback: list[tuple] = []
                for employee in candidate_plan.employees:
                    if (employee.id, day) in day_assignment:
                        continue
                    position = next(
                        (
                            candidate
                            for candidate in positions
                            if (employee.id, day, demand.shift_id, candidate) in eligible
                        ),
                        None,
                    )
                    if position is None:
                        continue
                    if not self._greedy_consecutive_ok(worked[employee.id], day, max_days):
                        continue
                    if rest_enabled and not self._greedy_rest_ok(
                        last_shift.get(employee.id), day, shift, shifts, min_rest
                    ):
                        continue
                    primary = _positions_match(data.primary_position_at(employee, day), position)
                    week_count = self._greedy_week_count(worked[employee.id], day)
                    item = (
                        len(worked[employee.id]),
                        0 if primary else 1,
                        week_count,
                        employee.id,
                        position,
                    )
                    (fallback if week_count >= 5 else preferred).append(item)
                preferred.sort()
                fallback.sort()
                for _count, _rank, _week, employee_id, position in (preferred + fallback)[:need]:
                    chosen.add((employee_id, day, demand.shift_id, position))
                    day_assignment[(employee_id, day)] = demand.shift_id
                    last_shift[employee_id] = (day, demand.shift_id)
                    worked[employee_id].add(day)
        return chosen

    @staticmethod
    def _greedy_consecutive_ok(worked: set[date], day: date, max_days: int) -> bool:
        run = 0
        cursor = day - timedelta(days=1)
        while cursor in worked:
            run += 1
            cursor -= timedelta(days=1)
        return run < max(1, max_days)

    @staticmethod
    def _greedy_rest_ok(previous, day: date, shift, shifts: dict, min_rest: float) -> bool:
        if previous is None:
            return True
        previous_day, previous_shift_id = previous
        previous_shift = shifts.get(previous_shift_id)
        if previous_shift is None:
            return True
        hours = _hours_between(previous_day, previous_shift, day, shift)
        required = max(min_rest, float(previous_shift.min_rest_hours or 0), float(shift.min_rest_hours or 0))
        return hours >= required

    @staticmethod
    def _greedy_week_count(worked: set[date], day: date) -> int:
        week_start = day - timedelta(days=day.weekday())
        return sum(1 for item in worked if week_start <= item <= day)
