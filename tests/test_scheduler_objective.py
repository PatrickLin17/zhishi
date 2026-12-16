from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    from ortools.sat.python import cp_model  # noqa: F401

    HAS_ORTOOLS = True
except Exception:
    HAS_ORTOOLS = False

from local_scheduler.models import Cycle, Demand, Employee, HistoryStats, LockedAssignment, PublishedScheduleFact, Request, Shift
from local_scheduler.rules import apply_rule_template_to_rows, default_rule_rows, rule_configs_from_rows
from local_scheduler.services.schedule_service import ScheduleService
from local_scheduler.solver import ScheduleInput, Scheduler

HOTLINE = "Phone"
EMAIL = "Email"


def _rules(**overrides):
    rules = rule_configs_from_rows(default_rule_rows())
    for key, values in overrides.items():
        config = rules[key]
        params = dict(config.params)
        params.update(values.get("params", {}))
        rules[key] = replace(
            config,
            is_enabled=values.get("is_enabled", config.is_enabled),
            weight=values.get("weight", config.weight),
            params=params,
        )
    return rules


def _cycle(start: date, days: int, cycle_id: int = 1) -> Cycle:
    return Cycle(cycle_id, "objective-test", start, start + timedelta(days=days - 1))


def _shift(shift_id: int = 1, position: str = HOTLINE, is_night: bool = False) -> Shift:
    return Shift(shift_id, f"S{shift_id}", f"Shift-{shift_id}", "09:00", "17:00", is_night=is_night, position_name=position)


def _employee(employee_id: int, position: str, name: str | None = None) -> Employee:
    return Employee(employee_id, f"E{employee_id:03d}", name or f"Emp-{employee_id}", primary_position=position)


def _input(
    *,
    cycle: Cycle,
    employees: list[Employee],
    shifts: list[Shift],
    demands: list[Demand],
    backup_positions: dict[int, set[str]] | None = None,
    requests: list[Request] | None = None,
    rules: dict | None = None,
    history_stats: dict[int, HistoryStats] | None = None,
    history_shift_counts: dict[tuple, int] | None = None,
    locked_assignments: list[LockedAssignment] | None = None,
    previous_schedule_facts: list[PublishedScheduleFact] | None = None,
) -> ScheduleInput:
    return ScheduleInput(
        cycle=cycle,
        employees=employees,
        shifts=shifts,
        demands=demands,
        requests=requests or [],
        backup_positions=backup_positions or {},
        locked_assignments=locked_assignments or [],
        rules=rules or _rules(),
        history_stats=history_stats or {},
        history_shift_counts=history_shift_counts or {},
        previous_schedule_facts=previous_schedule_facts or [],
    )


def _component(result, component: str) -> int:
    return sum(int(item.get("raw_value") or 0) for item in result.score_breakdown if item.get("component") == component)


@unittest.skipUnless(HAS_ORTOOLS, "OR-Tools is required for scheduler objective tests.")
class SchedulerObjectiveTest(unittest.TestCase):
    @staticmethod
    def _template_rules(template_id: str):
        return rule_configs_from_rows(apply_rule_template_to_rows(default_rule_rows(), template_id))

    @staticmethod
    def _employee_shift_sequences(result) -> dict[int, list[int]]:
        sequences: dict[int, list[tuple[date, int]]] = {}
        for assignment in result.assignments:
            sequences.setdefault(assignment.employee_id, []).append((assignment.date, assignment.shift_id))
        return {employee_id: [shift_id for _day, shift_id in sorted(items)] for employee_id, items in sequences.items()}

    def test_three_templates_change_real_assignments(self) -> None:
        start = date(2026, 8, 3)
        cycle = _cycle(start, 2)
        early = Shift(1, "早8", "早8", "08:00", "16:00", position_name=HOTLINE)
        early_nine = Shift(2, "早9", "早9", "09:00", "17:00", position_name=HOTLINE)
        employees = [_employee(1, HOTLINE), _employee(2, HOTLINE)]
        demands = [Demand(day, shift.id, HOTLINE, 1, 1) for day in (start, start + timedelta(days=1)) for shift in (early, early_nine)]

        balanced_rules = self._template_rules("balanced")
        coverage_rules = self._template_rules("coverage_first")
        balanced_rules["S04"] = replace(balanced_rules["S04"], is_enabled=False)
        coverage_rules["S04"] = replace(coverage_rules["S04"], is_enabled=False)
        balanced = Scheduler().solve(_input(cycle=cycle, employees=employees, shifts=[early, early_nine], demands=demands, rules=balanced_rules), max_time_seconds=5)
        coverage = Scheduler().solve(_input(cycle=cycle, employees=employees, shifts=[early, early_nine], demands=demands, rules=coverage_rules), max_time_seconds=5)

        self.assertNotEqual(self._employee_shift_sequences(balanced), self._employee_shift_sequences(coverage))
        self.assertEqual(_component(balanced, "shift_continuity"), 0)
        self.assertGreater(_component(coverage, "shift_continuity"), 0)

        one_day = _cycle(start, 1)
        optional_demands = [Demand(start, shift.id, HOTLINE, 0, 1) for shift in (early, early_nine)]
        request = [Request(1, start, "must_work")]
        balanced_request = Scheduler().solve(_input(cycle=one_day, employees=[employees[0]], shifts=[early, early_nine], demands=optional_demands, requests=request, rules=self._template_rules("balanced")), max_time_seconds=5)
        preference_request = Scheduler().solve(_input(cycle=one_day, employees=[employees[0]], shifts=[early, early_nine], demands=optional_demands, requests=request, rules=self._template_rules("preference_first")), max_time_seconds=5)
        self.assertEqual(len(balanced_request.assignments), 0)
        self.assertEqual(len(preference_request.assignments), 1)

    def test_shift_continuity_allows_switch_after_two_complete_rest_days(self) -> None:
        start = date(2026, 8, 3)
        cycle = _cycle(start, 4)
        early = Shift(1, "早8", "早8", "08:00", "16:00", position_name=HOTLINE)
        early_nine = Shift(2, "早9", "早9", "09:00", "17:00", position_name=HOTLINE)
        data = _input(cycle=cycle, employees=[_employee(1, HOTLINE)], shifts=[early, early_nine], demands=[], rules=self._template_rules("balanced"))
        scheduler = Scheduler()
        plan = scheduler._prepare_candidate_plan(data, allow_backup=True)
        _model, objective, *_ = scheduler._build_cp_sat_model(data, allow_backup=True, candidate_plan=plan)
        s11_buckets = [bucket for bucket in objective.buckets if bucket.rule == "S11"]
        self.assertEqual(len(s11_buckets), 5)

    def test_explicit_shift_request_overrides_continuity(self) -> None:
        start = date(2026, 8, 3)
        cycle = _cycle(start, 2)
        early = Shift(1, "早8", "早8", "08:00", "16:00", position_name=HOTLINE)
        early_nine = Shift(2, "早9", "早9", "09:00", "17:00", position_name=HOTLINE)
        data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE)],
            shifts=[early, early_nine],
            demands=[Demand(start + timedelta(days=1), early_nine.id, HOTLINE, 1, 1)],
            requests=[Request(1, start + timedelta(days=1), "prefer", early_nine.id)],
            locked_assignments=[LockedAssignment(start, 1, early.id, HOTLINE)],
            rules=self._template_rules("preference_first"),
        )
        result = Scheduler().solve(data, max_time_seconds=5)
        assigned = {(item.date, item.shift_id) for item in result.assignments}
        self.assertIn((start + timedelta(days=1), early_nine.id), assigned)
        self.assertEqual(_component(result, "shift_continuity"), 0)

    def test_cross_cycle_continuity_uses_previous_published_fact(self) -> None:
        start = date(2026, 8, 3)
        cycle = _cycle(start, 1)
        early = Shift(1, "早8", "早8", "08:00", "16:00", position_name=HOTLINE)
        early_nine = Shift(2, "早9", "早9", "09:00", "17:00", position_name=HOTLINE)
        previous = PublishedScheduleFact(8, 3, 9, 1, start - timedelta(days=1), early.id, early.shift_code, early.name, early.start_time, early.end_time)
        data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE)],
            shifts=[early, early_nine],
            demands=[Demand(start, shift.id, HOTLINE, 0, 1) for shift in (early, early_nine)],
            requests=[Request(1, start, "must_work")],
            previous_schedule_facts=[previous],
            rules=self._template_rules("preference_first"),
        )
        result = Scheduler().solve(data, max_time_seconds=5)
        self.assertEqual({item.shift_id for item in result.assignments}, {early.id})
        self.assertEqual(_component(result, "shift_continuity_cross_cycle"), 0)

    def test_soft_rules_stay_in_server_declared_priority_layers(self) -> None:
        start = date(2026, 8, 3)
        cycle = _cycle(start, 7)
        early = Shift(1, "早8", "早8", "08:00", "16:00", position_name=HOTLINE)
        late = Shift(2, "晚", "晚", "15:00", "23:00", position_name=HOTLINE, is_night=True)
        data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE), _employee(2, EMAIL)],
            shifts=[early, late],
            demands=[Demand(start + timedelta(days=offset), shift.id, HOTLINE, 1, 1) for offset in range(7) for shift in (early, late)],
            requests=[Request(1, start, "must_work")],
            backup_positions={2: {HOTLINE}},
        )
        scheduler = Scheduler()
        plan = scheduler._prepare_candidate_plan(data, allow_backup=True)
        _model, objective, *_ = scheduler._build_cp_sat_model(data, allow_backup=True, candidate_plan=plan)
        tiers = {rule: {bucket.tier for bucket in objective.buckets if bucket.rule == rule} for rule in ("S01", "S02", "S03", "S04", "S08", "S09", "S10", "S11")}

        self.assertEqual(tiers, {"S01": {5}, "S02": {3}, "S03": {6}, "S04": {3}, "S08": {4}, "S09": {6}, "S10": {4}, "S11": {6}})

    def test_backup_is_used_when_it_solves_staffing_gap(self) -> None:
        cycle = _cycle(date(2026, 7, 6), 1)
        shift = _shift(position=HOTLINE)
        data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE), _employee(2, EMAIL)],
            shifts=[shift],
            demands=[Demand(cycle.start_date, shift.id, HOTLINE, 2, 2)],
            backup_positions={2: {HOTLINE}},
        )

        result = Scheduler().solve(data, max_time_seconds=5)

        self.assertIn(result.status, {"optimal", "feasible"})
        self.assertEqual(sum(1 for item in result.assignments if item.is_backup), 1)
        self.assertEqual(_component(result, "coverage_minimum_staff"), 0)
        self.assertIn("backup_usage", {item["component"] for item in result.score_breakdown})

    def test_backup_is_not_used_when_primary_staff_can_cover(self) -> None:
        cycle = _cycle(date(2026, 7, 6), 1)
        shift = _shift(position=HOTLINE)
        data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE), _employee(2, HOTLINE), _employee(3, EMAIL)],
            shifts=[shift],
            demands=[Demand(cycle.start_date, shift.id, HOTLINE, 2, 2)],
            backup_positions={3: {HOTLINE}},
        )

        result = Scheduler().solve(data, max_time_seconds=5)

        self.assertIn(result.status, {"optimal", "feasible"})
        self.assertEqual(sum(1 for item in result.assignments if item.is_backup), 0)
        self.assertEqual({item.employee_id for item in result.assignments}, {1, 2})

    def test_unified_model_uses_backup_to_avoid_primary_local_optimum(self) -> None:
        start = date(2026, 7, 6)
        cycle = _cycle(start, 2)
        hotline = _shift(1, HOTLINE)
        email = _shift(2, EMAIL)
        rules = _rules(H02={"params": {"max_days": 1}})
        data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE, "Alice"), _employee(2, HOTLINE, "Bob"), _employee(3, EMAIL, "Carol")],
            shifts=[hotline, email],
            demands=[
                Demand(start, hotline.id, HOTLINE, 1, 1),
                Demand(start, email.id, EMAIL, 1, 1),
                Demand(start + timedelta(days=1), email.id, EMAIL, 1, 1),
            ],
            backup_positions={2: {EMAIL}},
            rules=rules,
        )

        result = Scheduler().solve(data, max_time_seconds=5)

        self.assertIn(result.status, {"optimal", "feasible"})
        self.assertEqual(_component(result, "coverage_minimum_staff"), 0)
        self.assertEqual(_component(result, "rest_consecutive_limit"), 0)
        self.assertTrue(any(item.employee_id == 2 and item.position_name == EMAIL and item.is_backup for item in result.assignments))

    def test_objective_modes_have_observable_preference_and_fairness_behavior(self) -> None:
        start = date(2026, 7, 4)  # Saturday.
        cycle = _cycle(start, 1)
        shift = _shift(position=HOTLINE)
        base_rules = _rules()
        service = ScheduleService(None)  # _local_objective_rules does not use the database handle.

        preference_data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE), _employee(2, HOTLINE)],
            shifts=[shift],
            demands=[Demand(start, shift.id, HOTLINE, 1, 1)],
            requests=[Request(1, start, "must_work")],
            rules=service._local_objective_rules(base_rules, "preference_first"),
        )
        preference_result = Scheduler().solve(preference_data, max_time_seconds=5)
        self.assertIn(1, {item.employee_id for item in preference_result.assignments})

        fairness_data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE), _employee(2, HOTLINE)],
            shifts=[shift],
            demands=[Demand(start, shift.id, HOTLINE, 1, 1)],
            rules=service._local_objective_rules(base_rules, "fairness_first"),
            history_stats={1: HistoryStats(1, weekend_shifts=5), 2: HistoryStats(2, weekend_shifts=0)},
        )
        fairness_result = Scheduler().solve(fairness_data, max_time_seconds=5)
        self.assertEqual({item.employee_id for item in fairness_result.assignments}, {2})

        coverage_data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE), _employee(2, HOTLINE)],
            shifts=[shift],
            demands=[Demand(start, shift.id, HOTLINE, 2, 2)],
            requests=[Request(1, start, "rest_prefer")],
            rules=service._local_objective_rules(base_rules, "coverage_first"),
        )
        coverage_result = Scheduler().solve(coverage_data, max_time_seconds=5)
        self.assertEqual(len(coverage_result.assignments), 2)
        self.assertEqual(_component(coverage_result, "coverage_minimum_staff"), 0)

    def test_score_breakdown_exposes_major_objective_components(self) -> None:
        start = date(2026, 7, 4)
        cycle = _cycle(start, 7)
        shift = _shift(position=HOTLINE)
        employees = [_employee(1, HOTLINE), _employee(2, HOTLINE), _employee(3, EMAIL)]
        demands = [Demand(start + timedelta(days=offset), shift.id, HOTLINE, 1, 1) for offset in range(7)]
        data = _input(
            cycle=cycle,
            employees=employees,
            shifts=[shift],
            demands=demands,
            backup_positions={3: {HOTLINE}},
            requests=[Request(1, start, "rest_prefer")],
            history_stats={1: HistoryStats(1, rest_debt_cumulative=2, weekend_shifts=2), 2: HistoryStats(2), 3: HistoryStats(3)},
        )

        result = Scheduler().solve(data, max_time_seconds=5)
        components = {item["component"] for item in result.score_breakdown}

        self.assertIn(result.status, {"optimal", "feasible"})
        self.assertTrue({"coverage_minimum_staff", "backup_usage", "rest_debt", "fairness_weekend", "preference_requests", "fairness_rest_debt_history"}.issubset(components))

    def test_retired_special_rules_add_no_targets_and_all_shifts_use_generic_rotation(self) -> None:
        start = date(2026, 8, 3)
        cycle = _cycle(start, 2)
        early = Shift(1, "早", "早班", "08:00", "16:00", position_name="TL")
        late = Shift(2, "晚", "晚班", "16:00", "23:00", position_name="TL")
        mid13 = Shift(3, "中13", "中13", "13:00", "21:00", position_name="升投")
        data = _input(
            cycle=cycle,
            employees=[
                _employee(1, "TL"),
                _employee(2, "TL"),
                _employee(3, "升投"),
                _employee(4, "升投"),
            ],
            shifts=[early, late, mid13],
            demands=[
                Demand(day, shift.id, shift.position_name, 1, 1)
                for day in (start, start + timedelta(days=1))
                for shift in (early, late, mid13)
            ],
            rules=_rules(
                H09={"is_enabled": True},
                H10={"is_enabled": True},
                S07={"is_enabled": True},
            ),
        )
        scheduler = Scheduler()
        plan = scheduler._prepare_candidate_plan(data, allow_backup=True)
        _model, objective, *_ = scheduler._build_cp_sat_model(data, allow_backup=True, candidate_plan=plan)
        components = [bucket.component for bucket in objective.buckets]

        self.assertEqual(components.count("fairness_shift_rotation"), 3)
        self.assertNotIn("coverage_tl", components)
        self.assertNotIn("coverage_key_role", components)
        self.assertNotIn("fairness_mid13", components)
        self.assertTrue(all(bucket.tier == 6 for bucket in objective.buckets if bucket.rule == "S09"))

    def test_shift_rotation_excludes_unqualified_employee(self) -> None:
        start = date(2026, 8, 3)
        cycle = _cycle(start, 3)
        shift = _shift(position=HOTLINE)
        data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE), _employee(2, HOTLINE), _employee(3, EMAIL)],
            shifts=[shift],
            demands=[Demand(start + timedelta(days=offset), shift.id, HOTLINE, 1, 1) for offset in range(3)],
        )

        result = Scheduler().solve(data, max_time_seconds=5)

        rotation_raw = _component(result, "fairness_shift_rotation") + _component(result, "fairness_shift_rotation_history")
        self.assertEqual(rotation_raw, 2)
        self.assertNotIn(3, {item.employee_id for item in result.assignments})

    def test_personal_request_precedes_shift_rotation_fairness(self) -> None:
        start = date(2026, 8, 3)
        cycle = _cycle(start, 1)
        shift = _shift(position=HOTLINE)
        data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE), _employee(2, HOTLINE)],
            shifts=[shift],
            demands=[Demand(start, shift.id, HOTLINE, 1, 1)],
            requests=[Request(2, start, "must_work")],
            history_shift_counts={(1, shift.id, HOTLINE): 0, (2, shift.id, HOTLINE): 5},
        )

        result = Scheduler().solve(data, max_time_seconds=5)

        self.assertEqual({item.employee_id for item in result.assignments}, {2})

    def test_locked_assignment_precedes_personal_request_and_fairness(self) -> None:
        start = date(2026, 8, 3)
        cycle = _cycle(start, 1)
        shift = _shift(position=HOTLINE)
        data = _input(
            cycle=cycle,
            employees=[_employee(1, HOTLINE), _employee(2, HOTLINE)],
            shifts=[shift],
            demands=[Demand(start, shift.id, HOTLINE, 1, 1)],
            requests=[Request(2, start, "must_work")],
            locked_assignments=[LockedAssignment(start, 1, shift.id, HOTLINE)],
        )

        result = Scheduler().solve(data, max_time_seconds=5)

        self.assertEqual({item.employee_id for item in result.assignments}, {1})


if __name__ == "__main__":
    unittest.main()
