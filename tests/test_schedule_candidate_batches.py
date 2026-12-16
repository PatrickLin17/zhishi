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
from local_scheduler.models import Assignment, Request, SolveResult
from local_scheduler.repositories import AppRepository, ScheduleRepository
from local_scheduler.services.schedule_candidate_batch_service import ScheduleCandidateBatchService, ScheduleCandidateBatchStaleError
from local_scheduler.services.rule_service import RuleService
from local_scheduler.services.schedule_service import ScheduleService
import local_scheduler.services.schedule_candidate_batch_service as candidate_module
import local_scheduler.candidate_batch_runner as candidate_runner


POSITION = "客服"
PROFILES = ("coverage", "cost", "fairness", "preference")


class FakeProcess:
    _next_pid = 8000

    def __init__(self, *_args, **_kwargs) -> None:
        self.pid = FakeProcess._next_pid
        FakeProcess._next_pid += 1
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = -15


class ScheduleCandidateBatchServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.friday = date(2026, 7, 3)
        self.saturday = date(2026, 7, 4)
        self.sunday = date(2026, 7, 5)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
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
            self.night_shift = repo.upsert_shift(
                {
                    "shift_code": "N",
                    "name": "晚班",
                    "start_time": "18:00",
                    "end_time": "06:00",
                    "paid_hours": 12,
                    "is_night": 1,
                    "position_name": POSITION,
                }
            )
            self.alice = repo.upsert_employee({"employee_code": "E001", "name": "甲", "primary_position": POSITION})
            self.bob = repo.upsert_employee({"employee_code": "E002", "name": "乙", "primary_position": POSITION})
            self.cycle_id = repo.create_cycle("候选批次测试", self.friday, self.sunday)
            repo.upsert_demand(self.cycle_id, self.friday, self.day_shift, POSITION, 1)
            repo.upsert_demand(self.cycle_id, self.saturday, self.day_shift, POSITION, 1, maximum_staff=2, buffer_staff=1)
            repo.upsert_demand(self.cycle_id, self.sunday, self.night_shift, POSITION, 1)
            repo.add_requests(
                self.cycle_id,
                [Request(employee_id=self.bob, request_date=self.sunday, request_type="prefer", target_shift_id=self.night_shift)],
            )
            AppRepository(conn).save_staffing_policy([])
            repo.replace_auto_schedule(
                self.cycle_id,
                [Assignment(self.friday, self.alice, self.day_shift, POSITION)],
                [],
            )
        ScheduleService(self.db).set_lock(
            self.cycle_id,
            self.friday,
            self.alice,
            True,
            reason="候选批次必须保留的锁定班次",
        )
        self.runtime_patch = patch.object(candidate_module, "state_root", return_value=self.root)
        self.runtime_patch.start()
        self.processes: list[FakeProcess] = []

        def fake_popen(*args, **kwargs):
            process = FakeProcess(*args, **kwargs)
            self.processes.append(process)
            return process

        self.popen_patch = patch.object(candidate_module.subprocess, "Popen", side_effect=fake_popen)
        self.popen_patch.start()
        self.services: list[ScheduleCandidateBatchService] = []

    def tearDown(self) -> None:
        for service in self.services:
            service.shutdown()
        self.popen_patch.stop()
        self.runtime_patch.stop()
        self.tmp.cleanup()

    def _service(self) -> ScheduleCandidateBatchService:
        service = ScheduleCandidateBatchService(self.db, poll_interval_seconds=3600)
        self.services.append(service)
        return service

    def _publish_previous_schedule(self) -> dict:
        previous_day = date(2026, 7, 2)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            previous_cycle_id = repo.create_cycle("候选批次上期", previous_day, previous_day)
            repo.replace_auto_schedule(
                previous_cycle_id,
                [Assignment(previous_day, self.alice, self.night_shift, POSITION)],
                [],
            )
        service = ScheduleService(self.db)
        version = service.create_version_from_current(previous_cycle_id, "auto_run")
        publication = service.publish_schedule_version(previous_cycle_id, int(version["version_id"]), "tester")
        publication["previous_cycle_id"] = previous_cycle_id
        return publication

    def _assignment(self, day: date, employee_id: int, shift_id: int) -> dict:
        return {
            "date": day.isoformat(),
            "employee_id": employee_id,
            "shift_id": shift_id,
            "position_name": POSITION,
            "is_backup": False,
            "source": "auto",
            "explanation": "candidate-test",
        }

    def _profile_assignments(self) -> dict[str, list[dict]]:
        locked = self._assignment(self.friday, self.alice, self.day_shift)
        return {
            "coverage": [
                locked,
                self._assignment(self.saturday, self.alice, self.day_shift),
                self._assignment(self.saturday, self.bob, self.day_shift),
                self._assignment(self.sunday, self.alice, self.night_shift),
            ],
            "cost": [
                locked,
                self._assignment(self.saturday, self.bob, self.day_shift),
                self._assignment(self.sunday, self.bob, self.night_shift),
            ],
            "fairness": [
                locked,
                self._assignment(self.saturday, self.alice, self.day_shift),
                self._assignment(self.sunday, self.bob, self.night_shift),
            ],
            "preference": [
                locked,
                self._assignment(self.saturday, self.bob, self.day_shift),
                self._assignment(self.sunday, self.bob, self.night_shift),
            ],
        }

    def _result_payload(self, profile: str, status: str = "optimal") -> dict:
        successful = status == "optimal"
        return {
            "status": status,
            "engine": "test",
            "summary": f"{profile} candidate result",
            "score_breakdown": [],
            "termination_reason": "optimal" if successful else "test_incomplete",
            "elapsed_seconds": 0.01,
            "objective_value": 1.0 if successful else None,
            "best_objective_bound": 1.0 if successful else None,
            "objective_gap": 0.0 if successful else None,
            "model_statistics": {"test_profile": profile},
            "assignments": self._profile_assignments()[profile] if successful else [],
            "conflicts": [],
        }

    def _manifest(self, failed_profile: str | None = None) -> dict:
        return {
            "ok": True,
            "complete": True,
            "plans": [
                {
                    "profile": profile,
                    "result": self._result_payload(profile, "incomplete" if profile == failed_profile else "optimal"),
                }
                for profile in PROFILES
            ],
        }

    def _finish_batch(self, batch_id: str, manifest: dict) -> None:
        result_path, progress_path = ScheduleCandidateBatchService._batch_paths(batch_id)
        result_path.parent.mkdir(parents=True, exist_ok=True)
        progress_path.write_text(
            json.dumps({"percent": 100, "phase": "完成", "message": "候选批次测试完成"}, ensure_ascii=False),
            encoding="utf-8",
        )
        result_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(self.processes, "candidate batch should start exactly one worker process")
        self.processes[-1].returncode = 0

    def _live_signature(self) -> list[tuple]:
        with self.db.session() as conn:
            rows = [dict(row) for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)]
        return [
            (
                str(row["schedule_date"]),
                int(row["employee_id"]),
                row.get("shift_id"),
                str(row.get("position_name") or ""),
                int(row.get("is_locked") or 0),
                str(row.get("source") or ""),
            )
            for row in rows
        ]

    def _version_ids(self) -> list[int]:
        return [int(row["version_id"]) for row in ScheduleService(self.db).list_versions(self.cycle_id)]

    @staticmethod
    def _plan(batch: dict, profile: str) -> dict:
        return next(plan for plan in batch["plans"] if plan["profile"] == profile)

    def _completed_batch(self, service: ScheduleCandidateBatchService, failed_profile: str | None = None) -> dict:
        batch = service.start_batch(self.cycle_id)
        self._finish_batch(batch["batch_id"], self._manifest(failed_profile))
        return service.get_batch(batch["batch_id"])

    def test_four_profiles_are_sequential_and_generation_keeps_live_schedule_and_versions_unchanged(self) -> None:
        service = self._service()
        before_rows = self._live_signature()
        before_versions = self._version_ids()

        batch = service.start_batch(self.cycle_id)
        self.assertEqual([plan["profile"] for plan in batch["plans"]], list(PROFILES))
        self.assertEqual([plan["sequence"] for plan in batch["plans"]], [1, 2, 3, 4])
        self._finish_batch(batch["batch_id"], self._manifest())
        completed = service.get_batch(batch["batch_id"])

        self.assertEqual(completed["status"], "succeeded")
        self.assertEqual([plan["profile"] for plan in completed["plans"]], list(PROFILES))
        self.assertEqual([plan["sequence"] for plan in completed["plans"]], [1, 2, 3, 4])
        self.assertTrue(all(plan["status"] == "succeeded" for plan in completed["plans"]))
        self.assertEqual(self._live_signature(), before_rows)
        self.assertEqual(self._version_ids(), before_versions)

        coverage = self._plan(completed, "coverage")
        matrix = service.get_plan_matrix(completed["batch_id"], coverage["plan_id"])
        friday_row = next(row for row in matrix["rows"] if row.get("row_label") == self.friday.isoformat())
        self.assertEqual(friday_row[f"employee:{self.alice}"], "白班[锁]")

    def test_candidate_snapshot_solves_profiles_one_at_a_time_in_product_order(self) -> None:
        schedule_service = ScheduleService(self.db)
        with self.db.session() as conn:
            baseline_data = schedule_service._load_input(ScheduleRepository(conn), self.cycle_id)

        def signature(data) -> tuple:
            return (
                int(data.candidate_cost_weight or 0),
                tuple(sorted((key, int(config.weight)) for key, config in data.rules.items())),
            )

        profile_by_signature = {
            signature(schedule_service._candidate_profile_input(baseline_data, profile)): profile for profile in PROFILES
        }

        class SequentialSolver:
            def __init__(self) -> None:
                self.active = False
                self.seen: list[str] = []

            def solve(self, data, **_kwargs) -> SolveResult:
                if self.active:
                    raise AssertionError("candidate solvers must not run in parallel")
                self.active = True
                try:
                    profile = profile_by_signature[signature(data)]
                    self.seen.append(profile)
                    return SolveResult(status="optimal", summary=f"{profile} completed")
                finally:
                    self.active = False

        solver = SequentialSolver()
        schedule_service.scheduler = solver
        callback_snapshots: list[list[str]] = []
        payload = schedule_service.solve_candidate_batch_snapshot(
            self.cycle_id,
            plan_callback=lambda _item, plans: callback_snapshots.append([plan["profile"] for plan in plans]),
        )

        self.assertEqual(solver.seen, list(PROFILES))
        self.assertEqual([plan["profile"] for plan in payload["plans"]], list(PROFILES))
        self.assertEqual(
            callback_snapshots,
            [
                ["coverage"],
                ["coverage", "cost"],
                ["coverage", "cost", "fairness"],
                ["coverage", "cost", "fairness", "preference"],
            ],
        )

    def test_candidate_snapshot_keeps_the_saved_rule_and_template_snapshots(self) -> None:
        schedule_service = ScheduleService(self.db)
        with self.db.session() as conn:
            baseline_data = schedule_service._load_input(ScheduleRepository(conn), self.cycle_id)
        saved_rules = schedule_service._rule_snapshot(baseline_data.rules)
        saved_rules["S01"]["weight"] = int(saved_rules["S01"]["weight"]) + 123
        saved_template = {"template_id": "candidate-frozen", "template_name": "候选冻结模板"}

        class SnapshotSolver:
            def solve(self, _data, **_kwargs) -> SolveResult:
                return SolveResult(status="optimal", summary="snapshot completed")

        schedule_service.scheduler = SnapshotSolver()
        payload = schedule_service.solve_candidate_batch_snapshot(
            self.cycle_id,
            rule_template_snapshot=saved_template,
            rule_snapshot=saved_rules,
        )

        self.assertEqual(payload["rule_template"], saved_template)
        self.assertEqual(payload["rule_snapshot"]["S01"]["weight"], saved_rules["S01"]["weight"])

    def test_preference_profile_amplifies_request_and_continuity_weights(self) -> None:
        schedule_service = ScheduleService(self.db)
        with self.db.session() as conn:
            baseline_data = schedule_service._load_input(ScheduleRepository(conn), self.cycle_id)
        preference_data = schedule_service._candidate_profile_input(baseline_data, "preference")

        self.assertGreater(preference_data.rules["S01"].weight, baseline_data.rules["S01"].weight)
        self.assertGreater(preference_data.rules["S11"].weight, baseline_data.rules["S11"].weight)

    def test_runner_passes_saved_policy_and_rule_snapshots_to_solver(self) -> None:
        snapshot_path = self.root / "candidate-input.json"
        result_path = self.root / "result.json"
        progress_path = self.root / "progress.json"
        snapshot = {
            "policy_snapshot": {"strategy": "balanced", "holidays": []},
            "rule_template": {"template_id": "candidate-frozen"},
            "rule_snapshot": {"S01": {"is_enabled": True, "weight": 999, "params": {}}},
        }
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        captured: dict = {}

        class RunnerService:
            def __init__(self, _db) -> None:
                pass

            def solve_candidate_batch_snapshot(self, cycle_id: int, **kwargs) -> dict:
                captured["cycle_id"] = cycle_id
                captured.update(kwargs)
                return {"plans": []}

        with patch.object(candidate_runner, "ScheduleService", RunnerService):
            exit_code = candidate_runner.main(
                [
                    str(self.db_path),
                    str(self.cycle_id),
                    str(result_path),
                    str(progress_path),
                    "balanced",
                    str(snapshot_path),
                ]
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(captured["cycle_id"], self.cycle_id)
        self.assertEqual(captured["policy_snapshot"], snapshot["policy_snapshot"])
        self.assertEqual(captured["rule_template_snapshot"], snapshot["rule_template"])
        self.assertEqual(captured["rule_snapshot"], snapshot["rule_snapshot"])
        self.assertTrue(json.loads(result_path.read_text(encoding="utf-8"))["ok"])

    def test_runner_generates_four_read_only_candidates_on_a_real_solver_input(self) -> None:
        before_rows = self._live_signature()
        before_versions = self._version_ids()
        schedule_service = ScheduleService(self.db)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            policy_snapshot = schedule_service.staffing_policy_snapshot(repo)
            data = schedule_service._load_input(repo, self.cycle_id, policy_snapshot=policy_snapshot)
        snapshot_path = self.root / "real-candidate-input.json"
        result_path = self.root / "real-candidate-result.json"
        progress_path = self.root / "real-candidate-progress.json"
        snapshot_path.write_text(
            json.dumps(
                {
                    "policy_snapshot": policy_snapshot,
                    "rule_template": data.rule_template,
                    "rule_snapshot": schedule_service._rule_snapshot(data.rules),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        exit_code = candidate_runner.main(
            [
                str(self.db_path),
                str(self.cycle_id),
                str(result_path),
                str(progress_path),
                "balanced",
                str(snapshot_path),
            ]
        )
        payload = json.loads(result_path.read_text(encoding="utf-8"))

        self.assertEqual(exit_code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual([item["profile"] for item in payload["plans"]], list(PROFILES))
        self.assertEqual(self._live_signature(), before_rows)
        self.assertEqual(self._version_ids(), before_versions)

    def test_candidate_batch_has_a_dedicated_safe_cancel_endpoint(self) -> None:
        with TestClient(create_app(self.db_path)) as client:
            started = client.post(f"/schedule/{self.cycle_id}/candidate-batches", json={})
            self.assertEqual(started.status_code, 202, started.text)
            batch_id = started.json()["batch_id"]
            with self.db.session() as conn:
                raw_batch = ScheduleRepository(conn).get_candidate_batch(batch_id)
                self.assertIsNotNone(raw_batch)
                worker_job_id = str(raw_batch["worker_job_id"])

            self.assertEqual(client.get(f"/schedule/{self.cycle_id}/jobs/{worker_job_id}").status_code, 404)
            self.assertEqual(client.post(f"/schedule/{self.cycle_id}/jobs/{worker_job_id}/cancel").status_code, 404)

            cancelling = client.post(f"/schedule/{self.cycle_id}/candidate-batches/{batch_id}/cancel")
            self.assertEqual(cancelling.status_code, 200, cancelling.text)
            self.assertEqual(cancelling.json()["status"], "cancelling")
            cancelled = client.get(f"/schedule/{self.cycle_id}/candidate-batches/{batch_id}")
            self.assertEqual(cancelled.status_code, 200, cancelled.text)
            self.assertEqual(cancelled.json()["status"], "cancelled")

            with self.db.session() as conn:
                active = ScheduleRepository(conn).active_schedule_job()
                self.assertIsNone(active)

    def test_candidate_recovery_releases_its_own_shared_active_slot(self) -> None:
        service = self._service()
        batch = service.start_batch(self.cycle_id)
        with self.db.session() as conn:
            raw_batch = ScheduleRepository(conn).get_candidate_batch(batch["batch_id"])
            self.assertIsNotNone(raw_batch)
            worker_job_id = str(raw_batch["worker_job_id"])

        self.assertEqual(service.recover_interrupted_batches(), 1)

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            recovered_batch = repo.get_candidate_batch(batch["batch_id"])
            worker_job = repo.get_schedule_job(worker_job_id)
        self.assertEqual(recovered_batch["status"], "interrupted")
        self.assertEqual(worker_job["status"], "interrupted")
        self.assertIsNone(worker_job.get("active_slot"))

    def test_start_batch_adds_only_one_baseline_for_legacy_live_state(self) -> None:
        legacy_db = Database(self.root / "legacy-scheduler.db")
        legacy_db.initialize()
        with legacy_db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            shift_id = repo.upsert_shift(
                {
                    "shift_code": "D",
                    "name": "白班",
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "paid_hours": 8,
                    "position_name": POSITION,
                }
            )
            employee_id = repo.upsert_employee({"employee_code": "L001", "name": "旧数据员工", "primary_position": POSITION})
            cycle_id = repo.create_cycle("旧数据候选", self.friday, self.friday)
            repo.upsert_demand(cycle_id, self.friday, shift_id, POSITION, 1)
            repo.replace_auto_schedule(cycle_id, [Assignment(self.friday, employee_id, shift_id, POSITION)], [])

        service = ScheduleCandidateBatchService(legacy_db, poll_interval_seconds=3600)
        self.services.append(service)
        service.start_batch(cycle_id)

        with legacy_db.session() as conn:
            versions = ScheduleRepository(conn).list_schedule_versions(cycle_id)
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["created_by_action"], "baseline")

    def test_partial_failure_keeps_completed_candidates_and_populates_server_metrics_and_employee_deltas(self) -> None:
        service = self._service()
        partial = self._completed_batch(service, failed_profile="preference")

        self.assertEqual(partial["status"], "partial")
        successful = [plan for plan in partial["plans"] if plan["status"] == "succeeded"]
        self.assertEqual([plan["profile"] for plan in successful], ["coverage", "cost", "fairness"])
        failed = self._plan(partial, "preference")
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["solver_status"], "incomplete")
        self.assertTrue(failed["error_message"])
        self.assertIsNone(failed["metrics"])
        self.assertEqual(failed["employee_deltas"], [])

        coverage = self._plan(partial, "coverage")
        cost = self._plan(partial, "cost")
        for plan in successful:
            for metric in ("staffing_gap_count", "scheduled_paid_hours", "scheduled_assignment_count", "request_satisfaction_rate"):
                self.assertIn(metric, plan["metrics"])
            self.assertTrue(plan["employee_deltas"])
            for delta in plan["employee_deltas"]:
                self.assertIn("weekend_delta", delta)
                self.assertIn("night_delta", delta)
        self.assertNotEqual(coverage["metrics"]["scheduled_paid_hours"], cost["metrics"]["scheduled_paid_hours"])
        self.assertNotEqual(coverage["employee_deltas"], cost["employee_deltas"])

    def test_stale_apply_is_rejected_without_mutating_the_current_schedule(self) -> None:
        service = self._service()
        batch = self._completed_batch(service)
        coverage = self._plan(batch, "coverage")
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_adjust", note="并行编辑使候选过期")
        before_apply_rows = self._live_signature()
        before_apply_versions = self._version_ids()

        with TestClient(create_app(self.db_path)) as client:
            response = client.post(
                f"/schedule/{self.cycle_id}/candidate-batches/{batch['batch_id']}/plans/{coverage['plan_id']}/apply",
                json={"operator_name": "tester"},
            )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("基础版本", response.json()["detail"])
        self.assertEqual(self._live_signature(), before_apply_rows)
        self.assertEqual(self._version_ids(), before_apply_versions)

    def test_previous_publication_change_marks_completed_batch_stale(self) -> None:
        publication = self._publish_previous_schedule()
        service = self._service()
        batch = self._completed_batch(service)
        coverage = self._plan(batch, "coverage")
        before_apply_rows = self._live_signature()
        before_apply_versions = self._version_ids()
        ScheduleService(self.db).publish_schedule_version(
            int(publication["previous_cycle_id"]),
            int(publication["version_id"]),
            "tester",
        )

        stale = service.get_batch(batch["batch_id"])
        self.assertEqual(stale["status"], "stale")
        self.assertIn("上一期正式发布", stale["message"])
        with self.assertRaisesRegex(ScheduleCandidateBatchStaleError, "重新生成候选"):
            service.apply_plan(batch["batch_id"], coverage["plan_id"])
        self.assertEqual(self._live_signature(), before_apply_rows)
        self.assertEqual(self._version_ids(), before_apply_versions)

    def test_rule_change_preserves_completed_candidates_but_marks_batch_stale(self) -> None:
        service = self._service()
        batch = self._completed_batch(service)
        before_apply_rows = self._live_signature()
        before_apply_versions = self._version_ids()
        rows = RuleService(self.db).rule_rows()
        for row in rows:
            if row["rule_key"] == "S09":
                row["weight"] = int(row["weight"]) + 1
        RuleService(self.db).save_rule_rows(rows)

        stale = service.get_batch(batch["batch_id"])
        self.assertEqual(stale["status"], "stale")
        self.assertIn("排班输入", stale["message"])
        self.assertEqual(len(stale["plans"]), len(PROFILES))
        self.assertEqual(self._live_signature(), before_apply_rows)
        self.assertEqual(self._version_ids(), before_apply_versions)

    def test_api_batch_matrix_and_apply_preserve_locks_refresh_outputs_and_create_one_version(self) -> None:
        before_rows = self._live_signature()
        before_versions = self._version_ids()
        with TestClient(create_app(self.db_path)) as client:
            started = client.post(
                f"/schedule/{self.cycle_id}/candidate-batches",
                json={"performance_profile": "balanced", "staffing_strategy": "balanced"},
            )
            self.assertEqual(started.status_code, 202, started.text)
            batch_id = started.json()["batch_id"]
            self._finish_batch(batch_id, self._manifest())

            listed = client.get(f"/schedule/{self.cycle_id}/candidate-batches")
            self.assertEqual(listed.status_code, 200, listed.text)
            batch = next(item for item in listed.json() if item["batch_id"] == batch_id)
            coverage = self._plan(batch, "coverage")
            matrix = client.get(
                f"/schedule/{self.cycle_id}/candidate-batches/{batch_id}/plans/{coverage['plan_id']}/matrix"
            )
            self.assertEqual(matrix.status_code, 200, matrix.text)
            self.assertTrue(matrix.json()["rows"])
            applied = client.post(
                f"/schedule/{self.cycle_id}/candidate-batches/{batch_id}/plans/{coverage['plan_id']}/apply",
                json={"operator_name": "tester", "note": "候选批次验收"},
            )
            self.assertEqual(applied.status_code, 200, applied.text)
            body = applied.json()

        self.assertTrue(body["applied"])
        self.assertEqual(body["version"]["created_by_action"], "candidate_plan_apply")
        self.assertEqual(len(self._version_ids()), len(before_versions) + 1)
        self.assertEqual(body["scorecard"]["overall_score"], ScheduleService(self.db).scorecard(self.cycle_id)["overall_score"])
        self.assertIsInstance(body["conflicts"], list)
        self.assertTrue(ScheduleService(self.db).fairness_ledger_rows(self.cycle_id))

        with self.db.session() as conn:
            locked = next(
                dict(row)
                for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)
                if str(row["schedule_date"]) == self.friday.isoformat() and int(row["employee_id"]) == self.alice
            )
        self.assertEqual(locked["shift_id"], self.day_shift)
        self.assertEqual(int(locked["is_locked"]), 1)
        self.assertNotEqual(self._live_signature(), before_rows)


if __name__ == "__main__":
    unittest.main()
