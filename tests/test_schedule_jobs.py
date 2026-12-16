from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.auto_schedule_runner import main as auto_schedule_runner_main
from local_scheduler.db import Database
from local_scheduler.models import Assignment
from local_scheduler.repositories import AppRepository, ScheduleRepository
from local_scheduler.services.schedule_job_service import (
    BACKGROUND_SOLVE_MAX_SECONDS,
    DEFAULT_PERFORMANCE_PROFILE,
    ScheduleJobAlreadyRunningError,
    ScheduleJobService,
)
from local_scheduler.services.rule_service import RuleService
import local_scheduler.services.schedule_job_service as job_module
from local_scheduler.services.schedule_service import ScheduleService
import local_scheduler.solver.scheduler as solver_module
from local_scheduler.solver.scheduler_execution import _solver_worker_count


class FakeProcess:
    _next_pid = 4000

    def __init__(self, *_args, **_kwargs) -> None:
        self.pid = FakeProcess._next_pid
        FakeProcess._next_pid += 1
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = -15


class ScheduleJobServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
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
            self.cycle_id = repo.create_cycle("后台任务测试", date(2026, 7, 1), date(2026, 7, 1))
            repo.upsert_demand(self.cycle_id, date(2026, 7, 1), self.day_shift, "客服", 1)
        self.runtime_patch = patch.object(job_module, "state_root", return_value=self.root)
        self.runtime_patch.start()
        self.processes: list[FakeProcess] = []

        def fake_popen(*args, **kwargs):
            process = FakeProcess(*args, **kwargs)
            self.processes.append(process)
            return process

        self.popen_patch = patch.object(job_module.subprocess, "Popen", side_effect=fake_popen)
        self.popen_mock = self.popen_patch.start()
        self.services: list[ScheduleJobService] = []

    def tearDown(self) -> None:
        for service in self.services:
            service.shutdown()
        self.popen_patch.stop()
        self.runtime_patch.stop()
        self.tmp.cleanup()

    def _service(self) -> ScheduleJobService:
        service = ScheduleJobService(self.db, poll_interval_seconds=3600)
        self.services.append(service)
        return service

    def _publish_previous_schedule(self) -> dict:
        previous_day = date(2026, 6, 30)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            previous_cycle_id = repo.create_cycle("后台任务上期", previous_day, previous_day)
            repo.replace_auto_schedule(
                previous_cycle_id,
                [Assignment(previous_day, self.employee_id, self.evening_shift, "客服")],
                [],
            )
        service = ScheduleService(self.db)
        version = service.create_version_from_current(previous_cycle_id, "auto_run")
        publication = service.publish_schedule_version(previous_cycle_id, int(version["version_id"]), "tester")
        publication["previous_cycle_id"] = previous_cycle_id
        return publication

    def _result_payload(self, shift_id: int | None = None) -> dict:
        return {
            "ok": True,
            "rule_template": {},
            "rule_snapshot": {},
            "result": {
                "status": "optimal",
                "engine": "test",
                "summary": "测试求解完成。",
                "score_breakdown": [],
                "termination_reason": "optimal",
                "elapsed_seconds": 1.25,
                "objective_value": 12.0,
                "best_objective_bound": 12.0,
                "objective_gap": 0.0,
                "model_statistics": {"cp_sat_status": "OPTIMAL", "num_branches": 3},
                "assignments": [
                    {
                        "date": "2026-07-01",
                        "employee_id": self.employee_id,
                        "shift_id": shift_id or self.day_shift,
                        "position_name": "客服",
                        "is_backup": False,
                        "source": "auto",
                        "explanation": "test",
                    }
                ],
                "conflicts": [],
            },
        }

    def _finish_worker(self, job_id: str, payload: dict | None = None) -> None:
        result_path, progress_path = ScheduleJobService._job_paths(job_id)
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        progress_path.write_text(json.dumps({"percent": 55, "phase": "求解中", "message": "测试求解"}, ensure_ascii=False), encoding="utf-8")
        result_path.write_text(json.dumps(payload or self._result_payload(), ensure_ascii=False), encoding="utf-8")
        self.processes[-1].returncode = 0

    def _schedule_rows(self) -> list[dict]:
        with self.db.session() as conn:
            return [dict(row) for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)]

    def test_status_transition_mutex_and_cancel_keep_schedule(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.employee_id, self.evening_shift, "客服")],
                [],
            )
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="保留当前班表")
        service = self._service()
        job = service.start_job(self.cycle_id)
        self.assertEqual(job["status"], "running")
        self.assertEqual(job["performance_profile"], DEFAULT_PERFORMANCE_PROFILE)
        self.assertNotIn("max_time_seconds", job)
        self.assertNotIn("max_time_minutes", job)
        with self.assertRaises(ScheduleJobAlreadyRunningError):
            service.start_job(self.cycle_id)

        cancelling = service.cancel_job(job["job_id"])
        self.assertEqual(cancelling["status"], "cancelling")
        cancelled = service.get_job(job["job_id"])
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["result"]["termination_reason"], "cancelled")
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.evening_shift)

    def test_new_job_has_no_expiry_deadline(self) -> None:
        service = self._service()
        job = service.start_job(self.cycle_id, "priority")
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT performance_profile, max_time_seconds, expires_at FROM schedule_job WHERE job_id = ?",
                (job["job_id"],),
            ).fetchone()
            self.assertEqual(row["performance_profile"], "priority")
            self.assertEqual(row["max_time_seconds"], 0)
            self.assertIsNone(row["expires_at"])
        self.assertEqual(service.get_job(job["job_id"])["status"], "running")
        self.assertEqual(self._schedule_rows(), [])

    def test_historic_expired_job_never_applies_result(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.employee_id, self.evening_shift, "客服")],
                [],
            )
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="保留当前班表")
        service = self._service()
        job = service.start_job(self.cycle_id)
        self._finish_worker(job["job_id"])
        with self.db.session() as conn:
            conn.execute(
                "UPDATE schedule_job SET status = 'expired', active_slot = NULL WHERE job_id = ?",
                (job["job_id"],),
            )
        expired = service.get_job(job["job_id"])
        self.assertEqual(expired["status"], "expired")
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.evening_shift)

    def test_performance_profiles_map_to_windows_process_priority(self) -> None:
        service = self._service()
        job = service.start_job(self.cycle_id, "quiet")
        self.assertEqual(job["performance_profile"], "quiet")
        self.assertEqual(self.popen_mock.call_args.args[0][-1], "quiet")
        with (
            patch.object(job_module.sys, "platform", "win32"),
            patch.object(job_module.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True),
            patch.object(job_module.subprocess, "IDLE_PRIORITY_CLASS", 0x40, create=True),
            patch.object(job_module.subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x4000, create=True),
            patch.object(job_module.subprocess, "NORMAL_PRIORITY_CLASS", 0x20, create=True),
        ):
            self.assertEqual(ScheduleJobService._subprocess_options("quiet")["creationflags"], 0x08000040)
            self.assertEqual(ScheduleJobService._subprocess_options("balanced")["creationflags"], 0x08004000)
            self.assertEqual(ScheduleJobService._subprocess_options("priority")["creationflags"], 0x08000020)

    def test_invalid_performance_profile_is_rejected(self) -> None:
        service = self._service()
        with self.assertRaisesRegex(ValueError, "运行方式"):
            service.start_job(self.cycle_id, "fastest")

    def test_background_job_freezes_and_persists_staffing_policy_snapshot(self) -> None:
        with self.db.session() as conn:
            AppRepository(conn).save_staffing_policy(
                [{"holiday_date": "2026-07-01", "holiday_name": "节日", "day_type": "holiday", "staffing_mode": "normal"}],
            )
        service = self._service()
        job = service.start_job(self.cycle_id, "balanced", "service_guarantee")
        policy_path = ScheduleJobService._policy_path(job["job_id"])
        snapshot = json.loads(policy_path.read_text(encoding="utf-8"))
        self.assertEqual(snapshot["strategy"], "service_guarantee")
        self.assertEqual(snapshot["holidays"][0]["staffing_mode"], "normal")

        payload = self._result_payload()
        payload["policy_snapshot"] = snapshot
        self._finish_worker(job["job_id"], payload)
        finished = service.get_job(job["job_id"])
        self.assertEqual(finished["status"], "succeeded")
        versions = ScheduleService(self.db).list_versions(self.cycle_id)
        auto_version = next(version for version in versions if version["created_by_action"] == "auto_run")
        self.assertEqual(auto_version["policy_snapshot"]["strategy"], "service_guarantee")
        self.assertEqual(auto_version["score_snapshot"]["staffing_policy"]["holidays"][0]["day_type"], "holiday")

    def test_existing_job_rows_gain_balanced_performance_profile_on_migration(self) -> None:
        legacy_db_path = self.root / "legacy-scheduler.db"
        conn = sqlite3.connect(legacy_db_path)
        try:
            conn.executescript(
                """
                CREATE TABLE schedule_cycle (id INTEGER PRIMARY KEY);
                CREATE TABLE schedule_job (
                    job_id TEXT PRIMARY KEY,
                    cycle_id INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    active_slot INTEGER UNIQUE,
                    base_version_id INTEGER,
                    max_time_seconds INTEGER NOT NULL,
                    progress_percent INTEGER NOT NULL DEFAULT 0,
                    phase TEXT NOT NULL DEFAULT '排队中',
                    message TEXT NOT NULL DEFAULT '',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    error_message TEXT NOT NULL DEFAULT '',
                    process_id INTEGER,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    started_at TEXT,
                    finished_at TEXT,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at TEXT
                );
                INSERT INTO schedule_job(job_id, cycle_id, status, max_time_seconds)
                VALUES('legacy-job', 1, 'succeeded', 600);
                """
            )
            conn.commit()
        finally:
            conn.close()
        legacy_db = Database(legacy_db_path)
        legacy_db.initialize()
        with legacy_db.session() as conn:
            row = conn.execute("SELECT performance_profile FROM schedule_job WHERE job_id = 'legacy-job'").fetchone()
        self.assertEqual(row["performance_profile"], "balanced")

    def test_failed_solver_result_keeps_existing_schedule(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.employee_id, self.evening_shift, "客服")],
                [],
            )
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="保留当前班表")
        service = self._service()
        job = service.start_job(self.cycle_id)
        failed_payload = self._result_payload()
        failed_payload["result"]["status"] = "infeasible"
        failed_payload["result"]["termination_reason"] = "proven_infeasible"
        failed_payload["result"]["summary"] = "已证明无解：测试不可行"
        failed_payload["result"]["conflicts"] = [
            {
                "conflict_type": "demand_shortage",
                "message": "客服缺 1 人",
                "root_cause_category": "staffing_shortage",
                "required_count": 1,
                "assigned_count": 0,
                "gap_count": 1,
                "excluded_candidates": [],
                "repair_options": [],
                "explain_text": "没有可用客服",
                "next_best_action": "补充人员",
                "metadata": {},
            }
        ]
        self._finish_worker(job["job_id"], failed_payload)

        failed = service.get_job(job["job_id"])
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["phase"], "已证明无解")
        self.assertEqual(failed["result"]["termination_reason"], "proven_infeasible")
        self.assertEqual(failed["result"]["conflicts"][0]["root_cause_category"], "staffing_shortage")
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.evening_shift)

    def test_time_limited_result_keeps_existing_schedule_and_metadata(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.employee_id, self.evening_shift, "客服")],
                [],
            )
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="保留当前班表")
        service = self._service()
        job = service.start_job(self.cycle_id)
        incomplete_payload = self._result_payload()
        incomplete_payload["result"].update(
            {
                "status": "incomplete",
                "termination_reason": "time_limit_without_solution",
                "summary": "计算时间不足，未得到可用方案；不能判断无解。",
                "elapsed_seconds": 0.1,
                "objective_value": None,
                "best_objective_bound": None,
                "objective_gap": None,
                "model_statistics": {"cp_sat_status": "UNKNOWN", "configured_time_limit_seconds": 0.1},
            }
        )
        self._finish_worker(job["job_id"], incomplete_payload)

        incomplete = service.get_job(job["job_id"])
        self.assertEqual(incomplete["status"], "failed")
        self.assertEqual(incomplete["phase"], "计算时间不足")
        self.assertEqual(incomplete["result"]["solver_status"], "incomplete")
        self.assertEqual(incomplete["result"]["termination_reason"], "time_limit_without_solution")
        self.assertIsNone(incomplete["result"]["objective_gap"])
        self.assertEqual(incomplete["result"]["model_statistics"]["cp_sat_status"], "UNKNOWN")
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.evening_shift)

    def test_worker_failure_keeps_existing_schedule_and_marks_failure(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.employee_id, self.evening_shift, "客服")],
                [],
            )
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="保留当前班表")
        service = self._service()
        job = service.start_job(self.cycle_id)
        self.processes[-1].returncode = 1

        failed = service.get_job(job["job_id"])

        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["phase"], "计算失败")
        self.assertEqual(failed["result"]["termination_reason"], "failed")
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.evening_shift)

    def test_feasible_result_applies_at_background_time_limit(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.employee_id, self.evening_shift, "客服")],
                [],
            )
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="保留当前班表")
        service = self._service()
        job = service.start_job(self.cycle_id)
        incomplete_payload = self._result_payload()
        incomplete_payload["result"]["status"] = "feasible"
        incomplete_payload["result"]["termination_reason"] = "time_limit_with_solution"
        incomplete_payload["result"]["summary"] = "测试中的未证明最优结果"
        self._finish_worker(job["job_id"], incomplete_payload)

        finished = service.get_job(job["job_id"])
        self.assertEqual(finished["status"], "succeeded")
        self.assertEqual(finished["result"]["termination_reason"], "time_limit_with_solution")
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.day_shift)

    def test_rule_change_marks_running_result_stale(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.employee_id, self.evening_shift, "客服")],
                [],
            )
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="保留当前班表")
        service = self._service()
        job = service.start_job(self.cycle_id)
        rows = RuleService(self.db).rule_rows()
        for row in rows:
            if row["rule_key"] == "S09":
                row["weight"] = int(row["weight"]) + 1
        RuleService(self.db).save_rule_rows(rows)
        self._finish_worker(job["job_id"])

        stale = service.get_job(job["job_id"])
        self.assertEqual(stale["status"], "stale")
        self.assertIn("排班输入", stale["message"])
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.evening_shift)

    def test_restart_marks_active_job_interrupted_without_schedule_write(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).create_schedule_job(
                "orphaned-job",
                self.cycle_id,
                None,
                "balanced",
            )
        service = self._service()
        recovered = service.get_job("orphaned-job")
        self.assertEqual(recovered["status"], "interrupted")
        self.assertEqual(recovered["result"]["termination_reason"], "interrupted")
        self.assertEqual(self._schedule_rows(), [])

    def test_changed_base_version_marks_result_stale_and_preserves_live_schedule(self) -> None:
        service = self._service()
        job = service.start_job(self.cycle_id)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.employee_id, self.evening_shift, "客服")],
                [],
            )
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="并行人工修改")
        self._finish_worker(job["job_id"], self._result_payload(self.day_shift))

        stale = service.get_job(job["job_id"])
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(stale["result"]["termination_reason"], "stale")
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.evening_shift)

    def test_changed_previous_publication_marks_result_stale_and_preserves_live_schedule(self) -> None:
        publication = self._publish_previous_schedule()
        service = self._service()
        job = service.start_job(self.cycle_id)
        ScheduleService(self.db).publish_schedule_version(
            int(publication["previous_cycle_id"]),
            int(publication["version_id"]),
            "tester",
        )
        self._finish_worker(job["job_id"], self._result_payload(self.day_shift))

        stale = service.get_job(job["job_id"])
        self.assertEqual(stale["status"], "stale")
        self.assertIn("上一期正式发布", stale["message"])
        self.assertEqual(self._schedule_rows(), [])

    def test_successful_result_uses_existing_versioned_write_chain(self) -> None:
        service = self._service()
        job = service.start_job(self.cycle_id)
        self._finish_worker(job["job_id"])

        completed = service.get_job(job["job_id"])
        self.assertEqual(completed["status"], "succeeded")
        self.assertEqual(completed["progress_percent"], 100)
        self.assertEqual(self._schedule_rows()[0]["shift_id"], self.day_shift)
        versions = ScheduleService(self.db).list_versions(self.cycle_id)
        self.assertTrue(any(row["created_by_action"] == "auto_run" and row["is_current"] for row in versions))

    def test_runner_only_solves_and_never_writes_live_schedule(self) -> None:
        result_path = self.root / "runner-result.json"
        progress_path = self.root / "runner-progress.json"
        exit_code = auto_schedule_runner_main(
            [str(self.db_path), str(self.cycle_id), str(result_path), str(progress_path), "balanced"]
        )
        self.assertEqual(exit_code, 0)
        self.assertTrue(result_path.exists())
        self.assertTrue(json.loads(result_path.read_text(encoding="utf-8")).get("ok"))
        self.assertEqual(self._schedule_rows(), [])

    def test_real_worker_process_completes_through_job_service(self) -> None:
        self.popen_patch.stop()
        try:
            with patch.object(job_module, "runtime_root", return_value=ROOT):
                service = self._service()
                job = service.start_job(self.cycle_id)
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    job = service.get_job(job["job_id"])
                    if job["status"] not in {"queued", "running", "cancelling"}:
                        break
                    time.sleep(0.1)
            self.assertEqual(job["status"], "succeeded", job)
            self.assertEqual(self._schedule_rows()[0]["shift_id"], self.day_shift)
        finally:
            self.popen_mock = self.popen_patch.start()

    def test_runner_returns_early_or_stops_after_five_minutes(self) -> None:
        result_path = self.root / "quality-result.json"
        progress_path = self.root / "quality-progress.json"
        with patch("local_scheduler.auto_schedule_runner.ScheduleService") as service_class:
            service_class.return_value.solve_auto_schedule_snapshot.return_value = {
                "result": {"status": "optimal"},
                "rule_template": {},
                "rule_snapshot": {},
            }
            exit_code = auto_schedule_runner_main(
                [str(self.db_path), str(self.cycle_id), str(result_path), str(progress_path), "balanced"]
            )
        self.assertEqual(exit_code, 0)
        _, kwargs = service_class.return_value.solve_auto_schedule_snapshot.call_args
        self.assertTrue(kwargs["require_optimal"])
        self.assertEqual(kwargs["max_time_seconds"], BACKGROUND_SOLVE_MAX_SECONDS)

    def test_complete_quality_policy_leaves_cp_sat_time_unset(self) -> None:
        class FakeSolver:
            def __init__(self) -> None:
                self.parameters = SimpleNamespace()

            def Solve(self, _model) -> int:
                return solver_module.cp_model.OPTIMAL

        class FakeModel:
            def Minimize(self, _objective) -> None:
                pass

        class FakeObjective:
            @staticmethod
            def objective_terms() -> list[int]:
                return [1]

        complete_solver = FakeSolver()
        with patch.object(solver_module.cp_model, "CpSolver", return_value=complete_solver):
            status, _, stopped_sufficient = solver_module.Scheduler()._solve_objective_model(
                FakeModel(),
                FakeObjective(),
                None,
                True,
                lambda _percent, _message: None,
                False,
            )
        self.assertEqual(status, solver_module.cp_model.OPTIMAL)
        self.assertFalse(stopped_sufficient)
        self.assertFalse(hasattr(complete_solver.parameters, "max_time_in_seconds"))
        self.assertEqual(complete_solver.parameters.num_search_workers, _solver_worker_count())
        self.assertEqual(complete_solver.parameters.random_seed, 1)

    def test_api_start_status_and_cancel_chain(self) -> None:
        with TestClient(create_app(self.db_path)) as client:
            started = client.post(f"/schedule/{self.cycle_id}/jobs", json={"performance_profile": "priority"})
            self.assertEqual(started.status_code, 202, started.text)
            job = started.json()
            self.assertEqual(job["performance_profile"], "priority")
            status = client.get(f"/schedule/{self.cycle_id}/jobs/{job['job_id']}")
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json()["status"], "running")
            duplicate = client.post(f"/schedule/{self.cycle_id}/jobs", json={"performance_profile": "balanced"})
            self.assertEqual(duplicate.status_code, 409, duplicate.text)
            cancelled = client.post(f"/schedule/{self.cycle_id}/jobs/{job['job_id']}/cancel")
            self.assertEqual(cancelled.status_code, 200, cancelled.text)
            self.assertEqual(cancelled.json()["status"], "cancelling")


if __name__ == "__main__":
    unittest.main()
