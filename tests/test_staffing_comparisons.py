from __future__ import annotations

import json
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
from local_scheduler.models import Assignment, SolveResult
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.staffing_comparison_runner import main as staffing_comparison_runner_main
from local_scheduler.services.schedule_service import ScheduleService
from local_scheduler.services.staffing_comparison_engine import (
    apply_scenario,
    load_source_snapshot,
    normalize_scenarios,
    run_staffing_comparison,
)
from local_scheduler.services.staffing_comparison_service import (
    StaffingComparisonAlreadyRunningError,
    StaffingComparisonNotFoundError,
    StaffingComparisonService,
)
import local_scheduler.services.staffing_comparison_service as comparison_module


POSITION = "客服"
SUPPORT = "支援"
PROTECTED_TABLES = (
    "position",
    "employee",
    "backup_capability",
    "shift",
    "position_shift_staffing",
    "schedule_cycle",
    "position_assignment",
    "schedule_request",
    "schedule_request_event",
    "demand_forecast",
    "forecast_interval",
    "productivity",
    "schedule_detail",
    "schedule_conflict",
    "schedule_archive",
    "schedule_change_log",
    "rule_config",
    "schedule_version",
    "schedule_version_assignment",
    "schedule_publication",
    "schedule_publication_delivery",
    "schedule_publication_delivery_event",
    "attendance_exception",
    "attendance_exception_event",
    "schedule_adjustment_request",
    "schedule_adjustment_request_event",
    "leave_quota",
    "fairness_ledger",
    "rest_debt",
    "rest_debt_detail",
    "schedule_scorecard",
    "schedule_run_config",
    "schedule_run_history",
    "duty_roster_plan",
    "duty_roster_slot",
    "duty_roster_exclusion",
    "duty_roster_assignment",
    "duty_roster_change_log",
    "import_mapping",
    "app_config",
    "local_holiday",
    "excel_template_profile",
)


class FakeProcess:
    _next_pid = 12000

    def __init__(self, *_args, **_kwargs) -> None:
        self.pid = FakeProcess._next_pid
        FakeProcess._next_pid += 1
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = -15


class StaffingComparisonFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.day = date(2026, 8, 3)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            repo.upsert_position(SUPPORT, default_minimum_staff=0)
            self.day_shift = repo.upsert_shift(
                {
                    "shift_code": "D",
                    "name": "白班",
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "paid_hours": 8,
                    "position_name": POSITION,
                }
            )
            self.alice = repo.upsert_employee({"employee_code": "E001", "name": "甲", "primary_position": POSITION})
            self.bob = repo.upsert_employee({"employee_code": "E002", "name": "乙", "primary_position": POSITION})
            self.cycle_id = repo.create_cycle("临时比较测试", self.day, self.day)
            repo.upsert_demand(self.cycle_id, self.day, self.day_shift, POSITION, 1)
            repo.upsert_productivity(None, POSITION, 5)
            repo.replace_forecast_intervals(
                self.cycle_id,
                [{"forecast_date": self.day, "start_minute": 9 * 60, "end_minute": 18 * 60, "position_name": POSITION, "forecast_volume": 5}],
            )
            repo.replace_auto_schedule(
                self.cycle_id,
                [Assignment(self.day, self.alice, self.day_shift, POSITION)],
                [],
            )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _snapshot(self) -> dict[str, list[dict]]:
        with self.db.session() as conn:
            return {
                table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()]
                for table in PROTECTED_TABLES
            }

    def _source(self, scope: list[str] | None = None):
        with self.db.session() as conn:
            return load_source_snapshot(
                ScheduleService(self.db),
                ScheduleRepository(conn),
                self.cycle_id,
                scope or [POSITION],
            )

    def _forecast_scenario(self, percent: float = 100) -> list[dict]:
        return [
            {
                "changes": [
                    {
                        "type": "forecast_volume_percent",
                        "start_date": self.day.isoformat(),
                        "end_date": self.day.isoformat(),
                        "percent": percent,
                        "position_name": POSITION,
                    }
                ]
            }
        ]


class StaffingComparisonEngineTest(StaffingComparisonFixture):
    def test_three_change_types_and_combination_are_temporary_overlays(self) -> None:
        data, rows, scope, _fingerprint = self._source([POSITION, SUPPORT])
        raw_scenarios = [
            {
                "changes": [
                    {
                        "type": "forecast_volume_percent",
                        "start_date": self.day.isoformat(),
                        "percent": 100,
                        "position_name": POSITION,
                    },
                    {
                        "type": "employee_unavailable",
                        "employee_id": self.alice,
                        "start_date": self.day.isoformat(),
                        "end_date": self.day.isoformat(),
                    },
                    {"type": "cross_position_support", "enabled": False},
                ]
            }
        ]
        normalized = normalize_scenarios(data, raw_scenarios)
        overlaid, scenario_scope, applied = apply_scenario(data, normalized[0], scope)

        self.assertEqual(len(rows), 1)
        self.assertEqual(overlaid.demands[0].minimum_staff, 1)
        self.assertEqual(overlaid.forecast_intervals[0].forecast_volume, 10)
        self.assertTrue(
            any(
                request.employee_id == self.alice
                and request.request_date == self.day
                and request.request_type == "unavailable"
                and request.source == "staffing_comparison_overlay"
                for request in overlaid.requests
            )
        )
        self.assertEqual(scenario_scope["backup_mode"], "disabled")
        self.assertEqual(applied["forecast_intervals"], 1)
        self.assertEqual(applied["unavailable_days"], 1)
        self.assertFalse(applied["cross_position_support"])
        fresh_data, _rows, fresh_scope, _fingerprint = self._source([POSITION, SUPPORT])
        self.assertEqual(fresh_data.demands[0].minimum_staff, 1)
        self.assertEqual(fresh_data.forecast_intervals[0].forecast_volume, 5)
        self.assertEqual(fresh_scope["backup_mode"], "within_scope")
        self.assertFalse(any(item.source == "staffing_comparison_overlay" for item in fresh_data.requests))

    def test_real_forecast_comparison_writes_no_business_table(self) -> None:
        data, _rows, _scope, fingerprint = self._source([POSITION])
        self.assertEqual(data.forecast_intervals[0].forecast_volume, 5)
        before = self._snapshot()

        result = run_staffing_comparison(
            self.db,
            self.cycle_id,
            self._forecast_scenario(100),
            fingerprint,
            [POSITION],
        )

        self.assertEqual([item["comparison_key"] for item in result["comparisons"]], ["current", "scenario_1"])
        self.assertEqual(result["comparisons"][0]["changed_employee_count"], 0)
        self.assertEqual(result["comparisons"][0]["new_required_issue_count"], 0)
        self.assertEqual(result["comparisons"][1]["status"], "succeeded")
        self.assertEqual(result["comparisons"][1]["remaining_gap"], 0)
        self.assertEqual(result["comparisons"][1]["changed_employee_count"], 1)
        self.assertIn("当前情况和临时方案一的剩余缺口同为最少", result["overall_summary"])
        self.assertEqual(self._snapshot(), before)

    def test_cross_position_support_change_can_be_used_alone(self) -> None:
        data, _rows, scope, _fingerprint = self._source([POSITION, SUPPORT])
        normalized = normalize_scenarios(
            data,
            [{"changes": [{"type": "cross_position_support", "enabled": False}]}],
        )
        overlaid, scenario_scope, applied = apply_scenario(data, normalized[0], scope)
        self.assertEqual(overlaid.demands, data.demands)
        self.assertEqual(overlaid.requests, data.requests)
        self.assertEqual(scope["backup_mode"], "within_scope")
        self.assertEqual(scenario_scope["backup_mode"], "disabled")
        self.assertFalse(applied["cross_position_support"])

    def test_demand_and_employee_changes_cannot_escape_the_selected_scope(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            support_shift = repo.upsert_shift(
                {
                    "shift_code": "S",
                    "name": "支援班",
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "position_name": SUPPORT,
                }
            )
            support_employee = repo.upsert_employee(
                {"employee_code": "E003", "name": "丙", "primary_position": SUPPORT}
            )
            repo.upsert_demand(self.cycle_id, self.day, support_shift, SUPPORT, 2)
        data, rows, scope, _fingerprint = self._source([POSITION])
        scoped = ScheduleService(self.db)._scope_input(data, scope, rows)
        normalized = normalize_scenarios(
            scoped,
            self._forecast_scenario(100),
            list(scope["position_scope"]),
        )
        overlaid, _scenario_scope, _applied = apply_scenario(data, normalized[0], scope)
        minimums = {item.position_name: item.minimum_staff for item in overlaid.demands}
        self.assertEqual(minimums[POSITION], 1)
        self.assertEqual(minimums[SUPPORT], 2)
        self.assertEqual(overlaid.forecast_intervals[0].forecast_volume, 10)
        with self.assertRaisesRegex(ValueError, "员工不存在"):
            normalize_scenarios(
                scoped,
                [
                    {
                        "changes": [
                            {
                                "type": "employee_unavailable",
                                "employee_id": support_employee,
                                "start_date": self.day.isoformat(),
                            }
                        ]
                    }
                ],
                list(scope["position_scope"]),
            )

    def test_runner_uses_the_read_only_engine_and_returns_a_temporary_result(self) -> None:
        data, _rows, _scope, fingerprint = self._source([POSITION])
        request_path = self.root / "comparison-request.json"
        result_path = self.root / "comparison-result.json"
        progress_path = self.root / "comparison-progress.json"
        request_path.write_text(
            json.dumps(
                {
                    "scenarios": normalize_scenarios(data, self._forecast_scenario()),
                    "source_fingerprint": fingerprint,
                    "position_scope": [POSITION],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        before = self._snapshot()
        exit_code = staffing_comparison_runner_main(
            [
                str(self.db_path),
                str(self.cycle_id),
                str(result_path),
                str(progress_path),
                "balanced",
                str(request_path),
            ]
        )
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertEqual(exit_code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["comparisons"][1]["status"], "succeeded")
        self.assertEqual(self._snapshot(), before)

    def test_unavailable_and_combined_changes_use_the_same_solver(self) -> None:
        _data, _rows, _scope, fingerprint = self._source([POSITION])
        scenarios = [
            {
                "changes": [
                    {
                        "type": "employee_unavailable",
                        "employee_id": self.alice,
                        "start_date": self.day.isoformat(),
                        "end_date": self.day.isoformat(),
                    }
                ]
            },
            {
                "changes": [
                    {
                        "type": "forecast_volume_percent",
                        "start_date": self.day.isoformat(),
                        "percent": 100,
                    },
                    {
                        "type": "employee_unavailable",
                        "employee_id": self.alice,
                        "start_date": self.day.isoformat(),
                        "end_date": self.day.isoformat(),
                    },
                    {"type": "cross_position_support", "enabled": False},
                ]
            },
        ]
        result = run_staffing_comparison(self.db, self.cycle_id, scenarios, fingerprint, [POSITION])
        self.assertEqual(len(result["comparisons"]), 3)
        self.assertTrue(all(item["status"] == "succeeded" for item in result["comparisons"]))
        self.assertEqual(result["comparisons"][1]["remaining_gap"], 0)
        self.assertEqual(result["comparisons"][2]["remaining_gap"], 1)
        self.assertIn("当前情况和临时方案一的剩余缺口同为最少", result["overall_summary"])

    def test_incomplete_and_no_feasible_results_are_distinct(self) -> None:
        _data, _rows, _scope, fingerprint = self._source([POSITION])
        for solver_status, expected in (("incomplete", "incomplete"), ("infeasible", "no_feasible_result")):
            with self.subTest(solver_status=solver_status):
                solve_result = SolveResult(
                    status=solver_status,
                    summary="测试终态",
                    termination_reason="time_limit_without_solution" if solver_status == "incomplete" else "proven_infeasible",
                )
                with patch("local_scheduler.solver.scheduler.Scheduler.solve", return_value=solve_result):
                    result = run_staffing_comparison(
                        self.db,
                        self.cycle_id,
                        self._forecast_scenario(),
                        fingerprint,
                        [POSITION],
                    )
                self.assertEqual(result["comparisons"][1]["status"], expected)
                self.assertIsNone(result["comparisons"][1]["remaining_gap"])


class StaffingComparisonServiceTest(StaffingComparisonFixture):
    def setUp(self) -> None:
        super().setUp()
        self.runtime_patch = patch.object(comparison_module, "state_root", return_value=self.root)
        self.runtime_patch.start()
        self.processes: list[FakeProcess] = []

        def fake_popen(*args, **kwargs):
            process = FakeProcess(*args, **kwargs)
            self.processes.append(process)
            return process

        self.popen_patch = patch.object(comparison_module.subprocess, "Popen", side_effect=fake_popen)
        self.popen_patch.start()
        self.services: list[StaffingComparisonService] = []

    def tearDown(self) -> None:
        for service in self.services:
            service.shutdown()
        self.popen_patch.stop()
        self.runtime_patch.stop()
        super().tearDown()

    def _service(self) -> StaffingComparisonService:
        service = StaffingComparisonService(self.db, poll_interval_seconds=3600)
        self.services.append(service)
        return service

    def _payload(self, scenario_status: str = "succeeded") -> dict:
        scenario = {
            "comparison_key": "scenario_1",
            "status": scenario_status,
            "summary": "测试方案结论。",
            "remaining_gap": 0 if scenario_status == "succeeded" else None,
            "shortage_locations": [],
            "changed_employee_count": 1 if scenario_status == "succeeded" else None,
            "new_required_issue_count": 0 if scenario_status == "succeeded" else None,
            "details": {"new_required_issues": []},
        }
        return {
            "ok": True,
            "overall_summary": "当前情况和临时方案一的剩余缺口同为最少。",
            "comparisons": [
                {
                    "comparison_key": "current",
                    "status": "succeeded",
                    "summary": "当前结论。",
                    "remaining_gap": 0,
                    "shortage_locations": [],
                    "changed_employee_count": 0,
                    "new_required_issue_count": 0,
                    "details": {"new_required_issues": []},
                },
                scenario,
            ],
        }

    def _finish(self, task_id: str, payload: dict | None = None, returncode: int = 0) -> None:
        result_path, progress_path, _request_path = StaffingComparisonService._task_paths(task_id)
        result_path.parent.mkdir(parents=True, exist_ok=True)
        progress_path.write_text(
            json.dumps({"percent": 80, "phase": "计算中", "message": "测试进度"}, ensure_ascii=False),
            encoding="utf-8",
        )
        result_path.write_text(json.dumps(payload or self._payload(), ensure_ascii=False), encoding="utf-8")
        self.processes[-1].returncode = returncode

    def test_success_keeps_details_in_memory_and_removes_technical_job_row(self) -> None:
        before = self._snapshot()
        service = self._service()
        task = service.start_task(self.cycle_id, self._forecast_scenario(), position_scope=[POSITION])
        self.assertEqual(task["status"], "running")
        with self.db.session() as conn:
            row = ScheduleRepository(conn).get_schedule_job(task["task_id"])
            self.assertEqual(row["job_kind"], "staffing_comparison")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM schedule_candidate_batch").fetchone()[0], 0)
        self._finish(task["task_id"])

        completed = service.get_task(task["task_id"], [POSITION])
        self.assertEqual(completed["status"], "succeeded")
        self.assertEqual(completed["overall_summary"], "当前情况和临时方案一的剩余缺口同为最少。")
        self.assertNotIn("details", completed["comparisons"][1])
        self.assertTrue(completed["comparisons"][1]["details_available"])
        details = service.get_details(task["task_id"], "scenario_1", [POSITION])
        self.assertEqual(details["details"]["new_required_issues"], [])
        with self.db.session() as conn:
            self.assertIsNone(ScheduleRepository(conn).get_schedule_job(task["task_id"]))
        self.assertEqual(self._snapshot(), before)

        restarted_service = self._service()
        with self.assertRaises(StaffingComparisonNotFoundError):
            restarted_service.get_task(task["task_id"])

    def test_cancel_failure_incomplete_and_no_result_never_write_business_tables(self) -> None:
        for terminal in ("cancelled", "failed", "incomplete", "no_feasible_result"):
            with self.subTest(terminal=terminal):
                before = self._snapshot()
                service = self._service()
                task = service.start_task(self.cycle_id, self._forecast_scenario(), position_scope=[POSITION])
                if terminal == "cancelled":
                    result = service.cancel_task(task["task_id"])
                    self.assertEqual(result["status"], "cancelled")
                elif terminal == "failed":
                    self._finish(task["task_id"], {"ok": False, "error": "测试失败"}, returncode=1)
                    result = service.get_task(task["task_id"])
                    self.assertEqual(result["status"], "failed")
                else:
                    self._finish(task["task_id"], self._payload(terminal))
                    result = service.get_task(task["task_id"])
                    self.assertEqual(result["status"], "incomplete" if terminal == "incomplete" else "no_result")
                self.assertEqual(self._snapshot(), before)
                service.discard_task(task["task_id"])

    def test_schedule_forecast_and_position_scope_changes_mark_old_result_stale(self) -> None:
        mutations = ("schedule", "forecast", "scope")
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                service = self._service()
                task = service.start_task(self.cycle_id, self._forecast_scenario(), position_scope=[POSITION])
                if mutation == "schedule":
                    with self.db.session() as conn:
                        ScheduleRepository(conn).replace_auto_schedule(self.cycle_id, [], [])
                elif mutation == "forecast":
                    with self.db.session() as conn:
                        ScheduleRepository(conn).replace_forecast_intervals(
                            self.cycle_id,
                            [
                                {
                                    "forecast_date": self.day.isoformat(),
                                    "start_minute": 540,
                                    "end_minute": 600,
                                    "position_name": POSITION,
                                    "forecast_volume": 10,
                                }
                            ],
                        )
                if mutation != "scope":
                    self._finish(task["task_id"])
                stale = service.get_task(task["task_id"], [POSITION, SUPPORT] if mutation == "scope" else [POSITION])
                self.assertEqual(stale["status"], "stale")
                self.assertEqual(stale["message"], "数据已变化，请重新比较。")
                service.discard_task(task["task_id"])
                if mutation == "schedule":
                    with self.db.session() as conn:
                        ScheduleRepository(conn).replace_auto_schedule(
                            self.cycle_id,
                            [Assignment(self.day, self.alice, self.day_shift, POSITION)],
                            [],
                        )

    def test_api_start_status_cancel_and_discard_contract(self) -> None:
        app = create_app(self.db_path, token="")
        with TestClient(app) as client:
            started = client.post(
                f"/schedule/{self.cycle_id}/staffing-comparisons",
                json={"position_scope": [POSITION], "scenarios": self._forecast_scenario()},
            )
            self.assertEqual(started.status_code, 202, started.text)
            task_id = started.json()["task_id"]
            status = client.get(
                f"/schedule/{self.cycle_id}/staffing-comparisons/{task_id}",
                params=[("position_scope", POSITION)],
            )
            self.assertEqual(status.status_code, 200)
            cancelled = client.post(f"/schedule/{self.cycle_id}/staffing-comparisons/{task_id}/cancel")
            self.assertEqual(cancelled.status_code, 200)
            self.assertEqual(cancelled.json()["status"], "cancelled")
            discarded = client.delete(f"/schedule/{self.cycle_id}/staffing-comparisons/{task_id}")
            self.assertEqual(discarded.status_code, 200)
            self.assertTrue(discarded.json()["discarded"])

    def test_comparison_reuses_the_existing_background_mutex(self) -> None:
        service = self._service()
        with self.db.session() as conn:
            ScheduleRepository(conn).create_schedule_job(
                "existing-auto-job",
                self.cycle_id,
                None,
                "balanced",
            )
        with self.assertRaises(StaffingComparisonAlreadyRunningError):
            service.start_task(self.cycle_id, self._forecast_scenario(), position_scope=[POSITION])
        with self.db.session() as conn:
            ScheduleRepository(conn).delete_schedule_job("existing-auto-job")


if __name__ == "__main__":
    unittest.main()
