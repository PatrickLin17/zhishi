from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.models import Assignment, Conflict, Cycle, Demand, Employee, Shift, SolveResult
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService
from local_scheduler.solver import ScheduleInput, Scheduler
import local_scheduler.solver.scheduler as solver_module


class FakeCpSolver:
    def __init__(
        self,
        status: int,
        wall_time: float,
        objective_value: float = 12.0,
        best_bound: float = 12.0,
        assignment_value: int = 0,
    ) -> None:
        self.status = status
        self.wall_time = wall_time
        self.objective_value = objective_value
        self.best_bound = best_bound
        self.assignment_value = assignment_value

    def WallTime(self) -> float:
        return self.wall_time

    def ObjectiveValue(self) -> float:
        return self.objective_value

    def BestObjectiveBound(self) -> float:
        return self.best_bound

    def NumBooleans(self) -> int:
        return 3

    def NumConflicts(self) -> int:
        return 4

    def NumBranches(self) -> int:
        return 5

    def ResponseStats(self) -> str:
        return "deterministic test statistics"

    def StatusName(self, status: int) -> str:
        if status == solver_module.cp_model.OPTIMAL:
            return "OPTIMAL"
        if status == solver_module.cp_model.FEASIBLE:
            return "FEASIBLE"
        if status == solver_module.cp_model.INFEASIBLE:
            return "INFEASIBLE"
        if status == solver_module.cp_model.UNKNOWN:
            return "UNKNOWN"
        return "MODEL_INVALID"

    def Value(self, _expression) -> int:
        return self.assignment_value


@unittest.skipIf(solver_module.cp_model is None, "OR-Tools is required for CP-SAT termination tests")
class SolveResultTerminationTest(unittest.TestCase):
    def _input(self) -> ScheduleInput:
        schedule_date = date(2026, 7, 1)
        return ScheduleInput(
            cycle=Cycle(1, "终态测试", schedule_date, schedule_date),
            employees=[Employee(1, "E001", "甲", primary_position="客服")],
            shifts=[Shift(1, "D", "白班", "09:00", "18:00", position_name="客服")],
            demands=[Demand(schedule_date, 1, "客服", 1)],
            requests=[],
            backup_positions={1: set()},
            locked_assignments=[],
        )

    def _result_for(
        self,
        status: int,
        wall_time: float = 0.1,
        objective_value: float = 12.0,
        best_bound: float = 12.0,
        assignment_value: int = 0,
    ) -> SolveResult:
        scheduler = Scheduler()
        fake_solver = FakeCpSolver(
            status,
            wall_time,
            objective_value,
            best_bound,
            assignment_value,
        )
        with patch.object(scheduler, "_solve_objective_model", return_value=(status, fake_solver, False)):
            return scheduler._solve_cp_sat(
                self._input(),
                allow_backup=True,
                backup_fallback=False,
                max_time_seconds=0.1,
            )

    def test_unknown_at_time_limit_is_incomplete_not_infeasible(self) -> None:
        result = self._result_for(solver_module.cp_model.UNKNOWN)

        self.assertEqual(result.status, "incomplete")
        self.assertEqual(result.termination_reason, "time_limit_without_solution")
        self.assertIn("不能判断无解", result.summary)
        self.assertIsNone(result.objective_value)
        self.assertIsNone(result.best_objective_bound)
        self.assertIsNone(result.objective_gap)
        self.assertEqual(result.model_statistics["cp_sat_status"], "UNKNOWN")
        self.assertEqual(result.model_statistics["configured_time_limit_seconds"], 0.1)
        self.assertEqual(result.conflicts, [])

    def test_proven_infeasible_keeps_its_own_termination_reason(self) -> None:
        result = self._result_for(solver_module.cp_model.INFEASIBLE, wall_time=0.02)

        self.assertEqual(result.status, "infeasible")
        self.assertEqual(result.termination_reason, "proven_infeasible")
        self.assertIn("已证明无解", result.summary)
        self.assertEqual(result.model_statistics["cp_sat_status"], "INFEASIBLE")

    def test_feasible_solution_exposes_gap_without_claiming_optimality(self) -> None:
        result = self._result_for(
            solver_module.cp_model.FEASIBLE,
            objective_value=12.0,
            best_bound=8.0,
            assignment_value=1,
        )

        self.assertEqual(result.status, "feasible")
        self.assertEqual(result.termination_reason, "time_limit_with_solution")
        self.assertEqual(result.elapsed_seconds, 0.1)
        self.assertEqual(result.objective_value, 12.0)
        self.assertEqual(result.best_objective_bound, 8.0)
        self.assertEqual(result.objective_gap, 4.0)
        self.assertIn("尚未证明最优", result.summary)
        self.assertEqual(len(result.assignments), 1)

    def test_feasible_without_assignments_is_incomplete_not_a_writable_schedule(self) -> None:
        result = self._result_for(
            solver_module.cp_model.FEASIBLE,
            objective_value=0.0,
            best_bound=0.0,
        )

        self.assertEqual(result.status, "incomplete")
        self.assertEqual(result.termination_reason, "time_limit_without_solution")
        self.assertIn("未得到可用方案", result.summary)
        self.assertEqual(result.assignments, [])
        self.assertIsNone(result.objective_value)
        self.assertIsNone(result.best_objective_bound)
        self.assertIsNone(result.objective_gap)

    def test_optimal_solution_has_zero_gap(self) -> None:
        result = self._result_for(solver_module.cp_model.OPTIMAL, objective_value=8.0, best_bound=8.0)

        self.assertEqual(result.status, "optimal")
        self.assertEqual(result.termination_reason, "optimal")
        self.assertEqual(result.objective_gap, 0.0)
        self.assertIn("已找到并证明最优", result.summary)


class SyncResultPersistenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "scheduler.db")
        self.db.initialize()
        self.schedule_date = date(2026, 7, 1)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position("客服", default_minimum_staff=0)
            self.day_shift = repo.upsert_shift(
                {"shift_code": "D", "name": "白班", "start_time": "09:00", "end_time": "18:00", "position_name": "客服"}
            )
            self.evening_shift = repo.upsert_shift(
                {"shift_code": "E", "name": "晚班", "start_time": "14:00", "end_time": "23:00", "position_name": "客服"}
            )
            self.employee_id = repo.upsert_employee({"employee_code": "E001", "name": "甲", "primary_position": "客服"})
            self.cycle_id = repo.create_cycle("终态写入保护", self.schedule_date, self.schedule_date)
            repo.upsert_demand(self.cycle_id, self.schedule_date, self.day_shift, "客服", 1)
            repo.replace_auto_schedule(
                self.cycle_id,
                [Assignment(self.schedule_date, self.employee_id, self.evening_shift, "客服")],
                [],
            )
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="保留旧班表")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _schedule_rows(self) -> list[dict]:
        with self.db.session() as conn:
            return [dict(row) for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)]

    def _version_ids(self) -> list[int]:
        with self.db.session() as conn:
            return [int(row["version_id"]) for row in ScheduleRepository(conn).list_schedule_versions(self.cycle_id)]

    def test_non_successful_sync_results_keep_schedule_and_versions(self) -> None:
        service = ScheduleService(self.db)
        before_rows = self._schedule_rows()
        before_versions = self._version_ids()
        root_cause = Conflict(
            conflict_type="demand_shortage",
            message="客服缺 1 人",
            root_cause_category="staffing_shortage",
            required_count=1,
            assigned_count=0,
            gap_count=1,
        )
        outcomes = [
            SolveResult(
                status="incomplete",
                assignments=[Assignment(self.schedule_date, self.employee_id, self.day_shift, "客服")],
                summary="计算时间不足，不能判断无解。",
                termination_reason="time_limit_without_solution",
                elapsed_seconds=0.1,
                model_statistics={"cp_sat_status": "UNKNOWN"},
            ),
            SolveResult(
                status="infeasible",
                summary="已证明无解。",
                conflicts=[root_cause],
                termination_reason="proven_infeasible",
                elapsed_seconds=0.2,
                model_statistics={"cp_sat_status": "INFEASIBLE"},
            ),
        ]

        for expected in outcomes:
            with self.subTest(status=expected.status), patch.object(service.scheduler, "solve", return_value=expected):
                result = service.auto_schedule(self.cycle_id)
                self.assertIs(result, expected)
                self.assertEqual(self._schedule_rows(), before_rows)
                self.assertEqual(self._version_ids(), before_versions)

        self.assertEqual(outcomes[1].conflicts[0].root_cause_category, "staffing_shortage")

    def test_feasible_sync_result_keeps_legacy_write_behavior(self) -> None:
        service = ScheduleService(self.db)
        result = SolveResult(
            status="feasible",
            assignments=[Assignment(self.schedule_date, self.employee_id, self.day_shift, "客服")],
            engine="cp-sat",
            summary="已有可用方案，但未证明最优。",
            termination_reason="time_limit_with_solution",
            elapsed_seconds=0.1,
            objective_value=10.0,
            best_objective_bound=8.0,
            objective_gap=2.0,
            model_statistics={"cp_sat_status": "FEASIBLE"},
        )

        with patch.object(service.scheduler, "solve", return_value=result):
            applied = service.auto_schedule(self.cycle_id)

        self.assertEqual(applied.status, "feasible")
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.day_shift)

    def test_non_successful_sync_result_does_not_create_a_baseline_version(self) -> None:
        with self.db.session() as conn:
            conn.execute("DELETE FROM schedule_version WHERE cycle_id = ?", (self.cycle_id,))
        service = ScheduleService(self.db)
        result = SolveResult(
            status="incomplete",
            summary="计算时间不足，不能判断无解。",
            termination_reason="time_limit_without_solution",
        )

        with patch.object(service.scheduler, "solve", return_value=result):
            service.auto_schedule(self.cycle_id)

        self.assertEqual(self._version_ids(), [])
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.evening_shift)

    def test_payload_round_trip_keeps_termination_metadata(self) -> None:
        result = SolveResult(
            status="incomplete",
            summary="计算未完成，不能判断无解。",
            termination_reason="incomplete_unknown",
            elapsed_seconds=0.2,
            model_statistics={"cp_sat_status": "UNKNOWN", "num_branches": 7},
        )

        restored = ScheduleService.solve_result_from_payload(ScheduleService.solve_result_to_payload(result))

        self.assertEqual(restored.status, "incomplete")
        self.assertEqual(restored.termination_reason, "incomplete_unknown")
        self.assertEqual(restored.elapsed_seconds, 0.2)
        self.assertEqual(restored.model_statistics["num_branches"], 7)

    def test_api_run_exposes_termination_metadata(self) -> None:
        with TestClient(create_app(self.db.path)) as client:
            response = client.post(f"/schedule/{self.cycle_id}/run", json={"max_time_seconds": 5})

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        for field_name in (
            "termination_reason",
            "elapsed_seconds",
            "objective_value",
            "best_objective_bound",
            "objective_gap",
            "model_statistics",
        ):
            self.assertIn(field_name, payload)
        self.assertIn(payload["status"], {"optimal", "feasible"})
        self.assertIn(payload["termination_reason"], {"optimal", "time_limit_with_solution", "feasible_not_proven_optimal"})


if __name__ == "__main__":
    unittest.main()
