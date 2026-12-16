from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    from ortools.sat.python import cp_model  # noqa: F401

    HAS_ORTOOLS = True
except Exception:
    HAS_ORTOOLS = False

from local_scheduler.models import Assignment, Cycle, Demand, Employee, LockedAssignment, Request, Shift, SolveResult
from local_scheduler.rules import default_rule_rows, rule_configs_from_rows
from local_scheduler.services.schedule_service import ScheduleService
from local_scheduler.solver import ScheduleInput, Scheduler
from local_scheduler.solver.scheduler import ComponentPlan


PHONE = "Phone"
EMAIL = "Email"
CHAT = "Chat"
TODAY = date(2026, 7, 1)


def _employee(employee_id: int, position: str = PHONE, **kwargs) -> Employee:
    return Employee(employee_id, f"E{employee_id:03d}", f"Employee {employee_id}", primary_position=position, **kwargs)


def _shift(shift_id: int = 1, position: str = PHONE) -> Shift:
    return Shift(shift_id, f"S{shift_id}", f"Shift {shift_id}", "09:00", "17:00", position_name=position)


def _rules_without_global_fairness() -> dict:
    rules = rule_configs_from_rows(default_rule_rows())
    for rule_key in ("S07", "S08", "S09", "S10"):
        rules[rule_key] = replace(rules[rule_key], is_enabled=False, weight=0)
    return rules


def _data(
    employees: list[Employee],
    shifts: list[Shift],
    demands: list[Demand],
    *,
    requests: list[Request] | None = None,
    backups: dict[int, set[str]] | None = None,
    locks: list[LockedAssignment] | None = None,
    rules: dict | None = None,
) -> ScheduleInput:
    return ScheduleInput(
        cycle=Cycle(1, "preprocessing", TODAY, TODAY),
        employees=employees,
        shifts=shifts,
        demands=demands,
        requests=requests or [],
        backup_positions=backups or {},
        locked_assignments=locks or [],
        rules=rules or rule_configs_from_rows(default_rule_rows()),
    )


@unittest.skipUnless(HAS_ORTOOLS, "OR-Tools is required for scheduler preprocessing tests.")
class SchedulerPreprocessingTest(unittest.TestCase):
    def _single_slot_plan(self, employee: Employee, *, request: Request | None = None, shift_position: str = PHONE, backups: dict[int, set[str]] | None = None):
        shift = _shift(position=shift_position)
        data = _data(
            [employee],
            [shift],
            [Demand(TODAY, shift.id, PHONE, 1)],
            requests=[request] if request else [],
            backups=backups,
        )
        return Scheduler()._prepare_candidate_plan(data, allow_backup=True)

    def test_absolute_prefilter_tracks_employment_and_hard_reasons(self) -> None:
        cases = (
            ("不在职", _employee(1, status="inactive"), None, PHONE, None),
            ("未入职", _employee(2, hire_date="2026-07-02"), None, PHONE, None),
            ("离职后不可排", _employee(3, leave_date="2026-07-01"), None, PHONE, None),
            ("请假/不可排", _employee(4), Request(4, TODAY, "unavailable"), PHONE, None),
            ("lastday后不可排", _employee(5), Request(5, date(2026, 6, 30), "lastday"), PHONE, None),
            ("班次不适用岗位", _employee(6), None, EMAIL, None),
            ("主岗位/Backup岗位不匹配", _employee(7, EMAIL), None, PHONE, None),
        )
        for reason, employee, request, shift_position, backups in cases:
            with self.subTest(reason=reason):
                plan = self._single_slot_plan(employee, request=request, shift_position=shift_position, backups=backups)
                self.assertEqual(plan.baseline_candidate_count, 0 if employee.status != "active" else 1)
                self.assertEqual(len(plan.eligible_keys), 0)
                self.assertEqual(plan.input_exclusion_counts, {reason: 1})
                self.assertEqual(plan.exclusion_counts, {} if employee.status != "active" else {reason: 1})

        hires_today = self._single_slot_plan(_employee(8, hire_date="2026-07-01"))
        self.assertEqual(len(hires_today.eligible_keys), 1)
        backup_today = self._single_slot_plan(_employee(9, EMAIL), backups={9: {PHONE}})
        self.assertEqual(len(backup_today.eligible_keys), 1)
        soft_request = self._single_slot_plan(_employee(11), request=Request(11, TODAY, "rest_prefer"))
        self.assertEqual(len(soft_request.eligible_keys), 1)
        self.assertEqual(soft_request.exclusion_counts, {})

        lock_shift = _shift(1, PHONE)
        lock_target = _shift(2, PHONE)
        locked_data = _data(
            [_employee(10)],
            [lock_shift, lock_target],
            [Demand(TODAY, lock_shift.id, PHONE, 1)],
            locks=[LockedAssignment(TODAY, 10, lock_target.id, PHONE)],
        )
        locked_plan = Scheduler()._prepare_candidate_plan(locked_data, allow_backup=True)
        self.assertEqual(locked_plan.exclusion_counts.get("已有锁定/同日占用"), 1)
        self.assertEqual(len(locked_plan.eligible_keys), 1)

    def test_candidate_statistics_keep_input_and_active_baselines_separate(self) -> None:
        shift = _shift()
        data = _data(
            [_employee(1, status="inactive"), _employee(2), _employee(3)],
            [shift],
            [Demand(TODAY, shift.id, PHONE, 1)],
            requests=[Request(2, TODAY, "unavailable")],
        )
        scheduler = Scheduler()
        plan = scheduler._prepare_candidate_plan(data, allow_backup=True)
        statistics = plan.statistics()

        self.assertEqual(statistics["candidate_input_count"], 3)
        self.assertEqual(statistics["candidate_baseline_count"], 2)
        self.assertEqual(statistics["candidate_variable_count"], 1)
        self.assertEqual(statistics["candidate_filtered_count"], 1)
        self.assertEqual(statistics["candidate_variable_reduction_ratio"], 0.5)
        self.assertEqual(statistics["candidate_exclusion_counts"], {"请假/不可排": 1})
        self.assertEqual(statistics["candidate_input_exclusion_counts"], {"不在职": 1, "请假/不可排": 1})
        self.assertEqual(sum(statistics["candidate_exclusion_counts"].values()), statistics["candidate_filtered_count"])
        self.assertEqual(
            sum(statistics["candidate_input_exclusion_counts"].values()),
            statistics["candidate_input_count"] - statistics["candidate_variable_count"],
        )

        preprocessing = scheduler._preprocessing_statistics(plan, scheduler._plan_components(data, plan))["candidate_preprocessing"]
        self.assertEqual(preprocessing["input_candidate_count"], 3)
        self.assertEqual(preprocessing["baseline_candidate_count"], 2)
        self.assertEqual(preprocessing["input_exclusion_counts"], {"不在职": 1, "请假/不可排": 1})

    def test_employment_locked_conflicts_use_h05_and_request_category(self) -> None:
        shift = _shift()
        scheduler = Scheduler()
        for reason, employee in (
            ("未入职", _employee(1, hire_date="2026-07-02")),
            ("离职后不可排", _employee(2, leave_date="2026-07-01")),
        ):
            with self.subTest(reason=reason):
                lock = LockedAssignment(TODAY, employee.id, shift.id, PHONE)
                data = _data([employee], [shift], [Demand(TODAY, shift.id, PHONE, 1)], locks=[lock])
                result = scheduler.solve(data, max_time_seconds=5)
                lock_conflict = next(
                    conflict for conflict in result.conflicts if conflict.conflict_type == "locked_assignment_infeasible"
                )

                self.assertEqual(lock_conflict.root_cause_category, "request_conflict")
                self.assertEqual(lock_conflict.metadata["rule"], "H05")
                self.assertIn("入职/离职日期", lock_conflict.suggestion)

                diagnostics = scheduler._diagnose(data, scheduler._index_requests(data.requests), {(lock.employee_id, lock.date): lock})
                self.assertEqual(diagnostics[0].root_cause_category, "request_conflict")

    def test_effective_backup_builds_components_but_default_fairness_falls_back(self) -> None:
        phone_shift = _shift(1, PHONE)
        chat_shift = _shift(2, CHAT)
        data = _data(
            [_employee(1, PHONE), _employee(2, EMAIL), _employee(3, CHAT)],
            [phone_shift, chat_shift],
            [Demand(TODAY, phone_shift.id, PHONE, 1), Demand(TODAY, chat_shift.id, CHAT, 1)],
            backups={2: {PHONE}},
        )
        scheduler = Scheduler()
        plan = scheduler._prepare_candidate_plan(data, allow_backup=True)
        components = scheduler._plan_components(data, plan)

        self.assertEqual(components.mode, "whole_model")
        self.assertEqual({component.employee_ids for component in components.components}, {(1, 2), (3,)})
        self.assertIn("global_workload_balance", components.fallback_reasons)
        self.assertIn("global_weekend_fairness", components.fallback_reasons)
        self.assertIn("global_shift_rotation_fairness", components.fallback_reasons)
        self.assertIn("global_backup_fairness", components.fallback_reasons)

        result = scheduler.solve(data, max_time_seconds=5)
        metrics = result.model_statistics["candidate_preprocessing"]
        self.assertEqual(metrics["grouping_mode"], "whole_model")
        self.assertEqual(metrics["component_count"], 2)
        self.assertIn("global_workload_balance", metrics["fallback_reasons"])
        self.assertIn("global_weekend_fairness", metrics["fallback_reasons"])

    def test_independent_capabilities_fall_back_for_global_workload_score(self) -> None:
        phone_shift = _shift(1, PHONE)
        chat_shift = _shift(2, CHAT)
        data = _data(
            [_employee(1, PHONE), _employee(2, CHAT)],
            [phone_shift, chat_shift],
            [Demand(TODAY, phone_shift.id, PHONE, 2), Demand(TODAY, chat_shift.id, CHAT, 2)],
            rules=_rules_without_global_fairness(),
        )
        scheduler = Scheduler()
        candidate_plan = scheduler._prepare_candidate_plan(data, allow_backup=True)
        component_plan = scheduler._plan_components(data, candidate_plan)
        self.assertEqual(component_plan.mode, "whole_model")
        self.assertIn("global_workload_balance", component_plan.fallback_reasons)

        grouped = scheduler.solve(data, max_time_seconds=5)
        whole = Scheduler()._solve_cp_sat(
            data,
            allow_backup=True,
            backup_fallback=False,
            max_time_seconds=5,
            candidate_plan=candidate_plan,
            component_plan=ComponentPlan("whole_model", component_plan.components, []),
        )
        grouped_cells = sorted((item.employee_id, item.shift_id, item.position_name) for item in grouped.assignments)
        whole_cells = sorted((item.employee_id, item.shift_id, item.position_name) for item in whole.assignments)
        self.assertEqual(grouped.status, "optimal")
        self.assertEqual(grouped_cells, whole_cells)
        self.assertEqual(scheduler._coverage_gap_score(data, grouped.assignments), scheduler._coverage_gap_score(data, whole.assignments))
        self.assertTrue(any(item["component"] == "workload_balance" for item in whole.score_breakdown))
        grouped_scores = sorted(
            (
                item["component"],
                item["rule"],
                int(item.get("raw_value") or 0),
                int(item.get("weight") or 0),
                int(item.get("tier_weight") or 0),
                int(item.get("weighted_value") or 0),
            )
            for item in grouped.score_breakdown
        )
        whole_scores = sorted(
            (
                item["component"],
                item["rule"],
                int(item.get("raw_value") or 0),
                int(item.get("weight") or 0),
                int(item.get("tier_weight") or 0),
                int(item.get("weighted_value") or 0),
            )
            for item in whole.score_breakdown
        )
        self.assertEqual(grouped_scores, whole_scores)
        self.assertEqual(grouped.objective_value, whole.objective_value)
        self.assertEqual(grouped.best_objective_bound, whole.best_objective_bound)
        self.assertEqual(grouped.model_statistics["candidate_preprocessing"]["grouping_mode"], "whole_model")

    def test_component_slot_projection_never_rebuilds_missing_day_slots(self) -> None:
        tomorrow = TODAY + timedelta(days=1)
        shift = _shift(1, f"{PHONE}、{CHAT}")
        rules = _rules_without_global_fairness()
        rules["S04"] = replace(rules["S04"], is_enabled=False, weight=0)
        data = replace(
            _data(
                [_employee(1, PHONE), _employee(2, CHAT)],
                [shift],
                [Demand(TODAY, shift.id, PHONE, 1), Demand(tomorrow, shift.id, CHAT, 1)],
                requests=[Request(1, tomorrow, "must_work")],
                rules=rules,
            ),
            cycle=Cycle(1, "cross-day slots", TODAY, tomorrow),
        )
        scheduler = Scheduler()
        candidate_plan = scheduler._prepare_candidate_plan(data, allow_backup=True)
        component_plan = scheduler._plan_components(data, candidate_plan)
        self.assertEqual(component_plan.mode, "whole_model")
        self.assertIn("global_workload_balance", component_plan.fallback_reasons)

        phone_component = next(component for component in component_plan.components if component.employee_ids == (1,))
        projected_slots = scheduler._component_slot_positions(candidate_plan, phone_component)
        self.assertEqual(projected_slots[(tomorrow, shift.id)], [])

    def test_isolated_active_tl_forces_whole_model_fallback(self) -> None:
        phone_shift = _shift(1, PHONE)
        chat_shift = _shift(2, CHAT)
        data = _data(
            [_employee(1, PHONE), _employee(2, CHAT), _employee(3, "TL")],
            [phone_shift, chat_shift],
            [Demand(TODAY, phone_shift.id, PHONE, 1), Demand(TODAY, chat_shift.id, CHAT, 1)],
            rules=_rules_without_global_fairness(),
        )
        scheduler = Scheduler()
        candidate_plan = scheduler._prepare_candidate_plan(data, allow_backup=True)
        component_plan = scheduler._plan_components(data, candidate_plan)

        self.assertEqual({component.employee_ids for component in component_plan.components}, {(1,), (2,)})
        self.assertEqual(component_plan.mode, "whole_model")
        self.assertIn("isolated_active_employee", component_plan.fallback_reasons)
        result = scheduler.solve(data, max_time_seconds=5)
        self.assertEqual(result.model_statistics["candidate_preprocessing"]["grouping_mode"], "whole_model")

    def test_component_failure_never_returns_partial_assignments(self) -> None:
        phone_shift = _shift(1, PHONE)
        chat_shift = _shift(2, CHAT)
        data = _data(
            [_employee(1, PHONE), _employee(2, CHAT)],
            [phone_shift, chat_shift],
            [Demand(TODAY, phone_shift.id, PHONE, 1), Demand(TODAY, chat_shift.id, CHAT, 1)],
            rules=_rules_without_global_fairness(),
        )
        scheduler = Scheduler()
        candidate_plan = scheduler._prepare_candidate_plan(data, allow_backup=True)
        component_plan = scheduler._plan_components(data, candidate_plan)
        first_assignment = Assignment(TODAY, 1, phone_shift.id, PHONE)
        with patch.object(
            scheduler,
            "_solve_cp_sat",
            side_effect=[
                SolveResult("optimal", assignments=[first_assignment], engine="cp-sat"),
                SolveResult("incomplete", engine="cp-sat", summary="time limit", termination_reason="time_limit_without_solution"),
            ],
        ):
            result = scheduler._solve_component_sequence(data, candidate_plan, component_plan, max_time_seconds=5)
        self.assertEqual(result.status, "incomplete")
        self.assertEqual(result.assignments, [])
        self.assertIn("不返回任何局部班表", result.summary)

    def test_post_schedule_validation_uses_same_employment_window(self) -> None:
        service = ScheduleService(None)
        shift = _shift()
        validation_data = _data([_employee(3)], [shift], [Demand(TODAY, shift.id, PHONE, 1)])
        request_index = service._index_requests([])
        not_hired = service._assignment_violation(validation_data, _employee(1, hire_date="2026-07-02"), TODAY, shift, PHONE, request_index)
        left = service._assignment_violation(validation_data, _employee(2, leave_date="2026-07-01"), TODAY, shift, PHONE, request_index)
        active = service._assignment_violation(validation_data, _employee(3, hire_date="2026-07-01"), TODAY, shift, PHONE, request_index)
        self.assertEqual(not_hired, "员工未入职")
        self.assertEqual(left, "员工离职后不可排")
        self.assertEqual(active, "")


if __name__ == "__main__":
    unittest.main()
