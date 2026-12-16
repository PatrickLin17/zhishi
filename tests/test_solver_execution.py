from __future__ import annotations

import os
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import local_scheduler.solver.scheduler_execution as execution
from local_scheduler.models import Cycle, Demand, Employee, Shift
from local_scheduler.solver.scheduler import Scheduler
from local_scheduler.solver.scheduler_contracts import ScheduleInput
from local_scheduler.solver.scheduler_execution import (
    DEFAULT_SOLVER_WORKERS,
    SUFFICIENT_STOP_RULES,
    _SufficientSolutionCallback,
    _solver_worker_count,
)


class SolverWorkerCountTests(unittest.TestCase):
    def test_bounded_by_cpu_count(self) -> None:
        with patch.object(execution.os, "cpu_count", return_value=4):
            self.assertEqual(_solver_worker_count(), 4)

    def test_capped_at_default_workers(self) -> None:
        with patch.object(execution.os, "cpu_count", return_value=64):
            self.assertEqual(_solver_worker_count(), DEFAULT_SOLVER_WORKERS)

    def test_environment_override(self) -> None:
        with patch.dict(os.environ, {"LOCAL_SCHEDULER_SOLVER_WORKERS": "3"}):
            self.assertEqual(_solver_worker_count(), 3)

    def test_invalid_override_falls_back_to_cpu_count(self) -> None:
        with patch.dict(os.environ, {"LOCAL_SCHEDULER_SOLVER_WORKERS": "many"}):
            with patch.object(execution.os, "cpu_count", return_value=2):
                self.assertEqual(_solver_worker_count(), 2)


class SufficientMinSecondsTests(unittest.TestCase):
    def test_default_uses_module_constant(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LOCAL_SCHEDULER_SUFFICIENT_MIN_SECONDS", None)
            self.assertEqual(execution._sufficient_min_seconds(), execution.SUFFICIENT_MIN_SECONDS)

    def test_environment_override(self) -> None:
        with patch.dict(os.environ, {"LOCAL_SCHEDULER_SUFFICIENT_MIN_SECONDS": "7.5"}):
            self.assertEqual(execution._sufficient_min_seconds(), 7.5)

    def test_invalid_override_falls_back(self) -> None:
        with patch.dict(os.environ, {"LOCAL_SCHEDULER_SUFFICIENT_MIN_SECONDS": "soon"}):
            self.assertEqual(execution._sufficient_min_seconds(), execution.SUFFICIENT_MIN_SECONDS)


class SufficientSolutionCallbackTests(unittest.TestCase):
    def test_watches_only_strong_rules(self) -> None:
        self.assertEqual(SUFFICIENT_STOP_RULES, {"H01", "H02", "H03", "H06"})

    def _solve(self, value: int, min_seconds: float = 0.0, preference: int = 0, preference_seconds: float = 0.0) -> bool:
        model = execution.cp_model.CpModel()
        variable = model.NewIntVar(0, 5, "shortage")
        model.Add(variable == value)
        preference_variable = model.NewIntVar(0, 5, "request")
        model.Add(preference_variable == preference)
        model.Minimize(variable + preference_variable)
        solver = execution.cp_model.CpSolver()
        callback = _SufficientSolutionCallback([variable], [preference_variable], min_seconds, preference_seconds)
        solver.Solve(model, callback)
        return callback.stopped

    def test_stops_when_every_strong_term_is_zero(self) -> None:
        self.assertTrue(self._solve(0))

    def test_keeps_searching_while_a_strong_term_is_positive(self) -> None:
        self.assertFalse(self._solve(2))

    def test_minimum_seconds_defers_the_early_stop(self) -> None:
        self.assertFalse(self._solve(0, min_seconds=600.0))

    def test_unmet_preference_defers_the_early_stop(self) -> None:
        self.assertFalse(self._solve(0, preference=1, preference_seconds=600.0))

    def test_preference_deadline_releases_the_early_stop(self) -> None:
        self.assertTrue(self._solve(0, preference=1, preference_seconds=0.0))


class GreedyHintTests(unittest.TestCase):
    def _input(self, days: int, employees: int = 1, shifts: list[Shift] | None = None) -> ScheduleInput:
        start = date(2026, 7, 1)
        dates = [start + timedelta(days=index) for index in range(days)]
        shift_list = shifts or [Shift(1, "D", "白班", "09:00", "18:00", position_name="客服")]
        return ScheduleInput(
            cycle=Cycle(1, "提示测试", dates[0], dates[-1]),
            employees=[
                Employee(index, f"E{index:03d}", f"员工{index}", primary_position="客服")
                for index in range(1, employees + 1)
            ],
            shifts=shift_list,
            demands=[Demand(day, shift.id, "客服", 1) for day in dates for shift in shift_list],
            requests=[],
            backup_positions={index: set() for index in range(1, employees + 1)},
            locked_assignments=[],
        )

    def test_fills_every_demand_when_capacity_suffices(self) -> None:
        data = self._input(days=5)
        scheduler = Scheduler()
        plan = scheduler._prepare_candidate_plan(data, allow_backup=True)

        chosen = scheduler._greedy_assignments(data, plan)

        self.assertEqual(len(chosen), 5)

    def test_stops_at_consecutive_work_limit(self) -> None:
        data = self._input(days=7)
        scheduler = Scheduler()
        plan = scheduler._prepare_candidate_plan(data, allow_backup=True)

        chosen = scheduler._greedy_assignments(data, plan)

        self.assertEqual(len(chosen), 6)

    def test_respects_rest_interval_between_shifts(self) -> None:
        shifts = [
            Shift(1, "E", "晚班", "14:00", "22:00", position_name="客服"),
            Shift(2, "M", "早班", "08:00", "16:00", position_name="客服"),
        ]
        start = date(2026, 7, 1)
        data = ScheduleInput(
            cycle=Cycle(1, "休息间隔", start, start + timedelta(days=1)),
            employees=[Employee(1, "E001", "员工", primary_position="客服")],
            shifts=shifts,
            demands=[Demand(start, 1, "客服", 1), Demand(start + timedelta(days=1), 2, "客服", 1)],
            requests=[],
            backup_positions={1: set()},
            locked_assignments=[],
        )
        scheduler = Scheduler()
        plan = scheduler._prepare_candidate_plan(data, allow_backup=True)

        chosen = scheduler._greedy_assignments(data, plan)

        self.assertIn((1, start, 1, "客服"), chosen)
        self.assertNotIn((1, start + timedelta(days=1), 2, "客服"), chosen)


if __name__ == "__main__":
    unittest.main()
