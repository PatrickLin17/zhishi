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
from local_scheduler.models import Assignment, Request, SolveResult
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_candidate_batch_service import ScheduleCandidateBatchService
from local_scheduler.services.schedule_job_service import ScheduleJobService
from local_scheduler.services.schedule_service import ScheduleService
import local_scheduler.services.schedule_candidate_batch_service as candidate_module
import local_scheduler.services.schedule_job_service as job_module


ONLINE = "在线"
HOTLINE = "热线"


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


class PositionScopeContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.day = date(2026, 8, 3)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(ONLINE, default_minimum_staff=0)
            repo.upsert_position(HOTLINE, default_minimum_staff=0)
            repo.upsert_position("停用岗位", default_minimum_staff=0, is_active=False)
            self.online_shift = repo.upsert_shift(
                {"shift_code": "ON", "name": "在线白班", "start_time": "09:00", "end_time": "18:00", "position_name": ONLINE}
            )
            self.hotline_shift = repo.upsert_shift(
                {"shift_code": "HL", "name": "热线白班", "start_time": "09:00", "end_time": "18:00", "position_name": HOTLINE}
            )
            self.alice = repo.upsert_employee({"employee_code": "E001", "name": "甲", "primary_position": ONLINE})
            self.bob = repo.upsert_employee({"employee_code": "E002", "name": "乙", "primary_position": ONLINE})
            self.carol = repo.upsert_employee({"employee_code": "E003", "name": "丙", "primary_position": HOTLINE})
            self.mover = repo.upsert_employee({"employee_code": "E004", "name": "丁", "primary_position": HOTLINE})
            self.cycle_id = repo.create_cycle("岗位范围测试", self.day, self.day)
            repo.upsert_position_assignment(self.mover, ONLINE, self.day, "本周期生效主岗")
            repo.set_backup_capabilities(self.alice, [HOTLINE])
            repo.upsert_demand(self.cycle_id, self.day, self.online_shift, ONLINE, 1)
            repo.upsert_demand(self.cycle_id, self.day, self.hotline_shift, HOTLINE, 1)
            repo.add_requests(
                self.cycle_id,
                [
                    Request(employee_id=self.alice, request_date=self.day, request_type="note", remarks="有需求"),
                    Request(employee_id=self.mover, request_date=self.day, request_type="unknown_option", raw_value="未知值"),
                ],
            )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_preflight_scopes_effective_primary_positions_and_request_statuses(self) -> None:
        app = create_app(self.db_path, token="scope-test")
        with TestClient(app, headers={"x-scheduler-token": "scope-test"}) as client:
            response = client.get(
                f"/schedule/{self.cycle_id}/preflight",
                params=[("position_scope", ONLINE)],
            )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["position_scope"], [ONLINE])
        self.assertEqual(payload["backup_mode"], "disabled")
        self.assertEqual(payload["scheduling_mode_label"], "单岗位排班")
        self.assertEqual(payload["employee_count"], 3)
        self.assertEqual(
            payload["request_status_summary"],
            {"has_request": 1, "no_request": 1, "unrecognized": 1, "total": 3},
        )
        statuses = {row["employee_id"]: row["status"] for row in payload["request_status_rows"]}
        self.assertEqual(statuses[self.alice], "has_request")
        self.assertEqual(statuses[self.bob], "no_request")
        self.assertEqual(statuses[self.mover], "unrecognized")
        self.assertNotIn(self.carol, statuses)
        self.assertNotIn("missing_requests", {row["code"] for row in payload["blocking_issues"]})

    def test_multi_position_preflight_enables_only_within_scope_backup_mode(self) -> None:
        app = create_app(self.db_path, token="scope-test")
        with TestClient(app, headers={"x-scheduler-token": "scope-test"}) as client:
            response = client.get(
                f"/schedule/{self.cycle_id}/preflight",
                params=[("position_scope", ONLINE), ("position_scope", HOTLINE), ("position_scope", ONLINE)],
            )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["position_scope"], [ONLINE, HOTLINE])
        self.assertEqual(payload["backup_mode"], "within_scope")
        self.assertEqual(payload["scheduling_mode_label"], "多岗位联合排班")
        self.assertEqual(payload["employee_count"], 4)

    def test_api_rejects_explicit_empty_unknown_or_inactive_scope(self) -> None:
        app = create_app(self.db_path, token="scope-test")
        headers = {"x-scheduler-token": "scope-test"}
        with TestClient(app, headers=headers) as client:
            self.assertEqual(client.post(f"/schedule/{self.cycle_id}/run", json={"position_scope": []}).status_code, 400)
            self.assertEqual(client.post(f"/schedule/{self.cycle_id}/jobs", json={"position_scope": []}).status_code, 400)
            self.assertEqual(client.post(f"/schedule/{self.cycle_id}/candidate-batches", json={"position_scope": []}).status_code, 400)
            unknown = client.get(
                f"/schedule/{self.cycle_id}/preflight",
                params=[("position_scope", "不存在")],
            )
            inactive = client.get(
                f"/schedule/{self.cycle_id}/preflight",
                params=[("position_scope", "停用岗位")],
            )
        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(inactive.status_code, 400)

    def test_sync_run_and_version_freeze_scope_contract(self) -> None:
        app = create_app(self.db_path, token="scope-test")
        with patch(
            "local_scheduler.services.schedule_service.Scheduler.solve",
            return_value=SolveResult(status="feasible", engine="test", summary="测试完成"),
        ):
            with TestClient(app, headers={"x-scheduler-token": "scope-test"}) as client:
                response = client.post(
                    f"/schedule/{self.cycle_id}/run",
                    json={"position_scope": [ONLINE]},
                )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["position_scope"], [ONLINE])
        self.assertEqual(response.json()["backup_mode"], "disabled")
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            config = repo.get_schedule_run_config(self.cycle_id)
            version = repo.current_schedule_version(self.cycle_id)
        self.assertEqual(config["position_scope"], [ONLINE])
        self.assertEqual(config["backup_mode"], "disabled")
        self.assertEqual(version["position_scope"], [ONLINE])
        self.assertEqual(version["backup_mode"], "disabled")

    def test_background_job_and_candidate_batch_freeze_scope_contract(self) -> None:
        with patch.object(job_module, "runtime_root", return_value=self.root), patch.object(
            job_module.subprocess, "Popen", side_effect=FakeProcess
        ):
            jobs = ScheduleJobService(self.db, poll_interval_seconds=3600)
            try:
                job = jobs.start_job(self.cycle_id, position_scope=[ONLINE])
                self.assertEqual(job["position_scope"], [ONLINE])
                self.assertEqual(job["backup_mode"], "disabled")
            finally:
                jobs.shutdown()

        with patch.object(candidate_module, "runtime_root", return_value=self.root), patch.object(
            candidate_module.subprocess, "Popen", side_effect=FakeProcess
        ):
            batches = ScheduleCandidateBatchService(self.db, poll_interval_seconds=3600)
            try:
                batch = batches.start_batch(self.cycle_id, position_scope=[ONLINE, HOTLINE])
                self.assertEqual(batch["position_scope"], [ONLINE, HOTLINE])
                self.assertEqual(batch["backup_mode"], "within_scope")
                with self.db.session() as conn:
                    repo = ScheduleRepository(conn)
                    stored_batch = repo.get_candidate_batch(batch["batch_id"])
                    worker = repo.get_schedule_job(stored_batch["worker_job_id"])
                self.assertEqual(worker["position_scope"], [ONLINE, HOTLINE])
                self.assertEqual(worker["backup_mode"], "within_scope")
            finally:
                batches.shutdown()

    def test_migration_columns_exist(self) -> None:
        expected = {
            "schedule_run_config",
            "schedule_run_history",
            "schedule_job",
            "schedule_candidate_batch",
            "schedule_version",
        }
        with self.db.session() as conn:
            for table_name in expected:
                columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
                self.assertIn("position_scope_json", columns)
                self.assertIn("backup_mode", columns)

    def test_migration_disables_retired_special_rules_without_deleting_them(self) -> None:
        with self.db.session() as conn:
            conn.execute("UPDATE rule_config SET is_enabled = 1 WHERE rule_key IN ('H09', 'H10', 'S07')")

        self.db.initialize()

        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT rule_key, is_enabled FROM rule_config WHERE rule_key IN ('H09', 'H10', 'S07') ORDER BY rule_key"
            ).fetchall()
        self.assertEqual([row["rule_key"] for row in rows], ["H09", "H10", "S07"])
        self.assertTrue(all(int(row["is_enabled"]) == 0 for row in rows))

    def test_repeated_initialize_does_not_rewrite_already_retired_rules(self) -> None:
        marker = "2001-02-03 04:05:06"
        with self.db.session() as conn:
            conn.execute(
                """
                UPDATE rule_config
                SET is_enabled = 0, updated_at = ?
                WHERE rule_key IN ('H09', 'H10', 'S07')
                """,
                (marker,),
            )

        self.db.initialize()

        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT rule_key, updated_at FROM rule_config WHERE rule_key IN ('H09', 'H10', 'S07') ORDER BY rule_key"
            ).fetchall()
        self.assertEqual([row["rule_key"] for row in rows], ["H09", "H10", "S07"])
        self.assertTrue(all(row["updated_at"] == marker for row in rows))

    def test_single_position_run_preserves_other_position_and_existing_occupancy(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.replace_auto_schedule(
                self.cycle_id,
                [
                    Assignment(self.day, self.alice, self.hotline_shift, HOTLINE),
                    Assignment(self.day, self.carol, self.hotline_shift, HOTLINE),
                ],
                [],
            )

        result = ScheduleService(self.db).auto_schedule(self.cycle_id, position_scope=[ONLINE])

        self.assertIn(result.status, {"optimal", "feasible"})
        self.assertTrue(
            any(item.employee_id == self.alice and item.position_name == HOTLINE for item in result.assignments)
        )
        self.assertFalse(
            any(item.employee_id == self.alice and item.position_name == ONLINE for item in result.assignments)
        )
        with self.db.session() as conn:
            rows = [dict(row) for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)]
        by_employee = {int(row["employee_id"]): row for row in rows}
        self.assertEqual(by_employee[self.alice]["position_name"], HOTLINE)
        self.assertEqual(by_employee[self.carol]["position_name"], HOTLINE)
        online_employee_ids = {
            int(row["employee_id"])
            for row in rows
            if row["position_name"] == ONLINE
        }
        self.assertTrue(online_employee_ids)
        self.assertNotIn(self.alice, online_employee_ids)
        self.assertNotIn(self.carol, online_employee_ids)

    def test_multi_position_run_uses_only_selected_employee_backup_links(self) -> None:
        outside_position = "外呼"
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(outside_position, default_minimum_staff=0)
            outsider = repo.upsert_employee({"employee_code": "E005", "name": "戊", "primary_position": outside_position})
            repo.set_backup_capabilities(outsider, [HOTLINE])
            repo.upsert_demand(self.cycle_id, self.day, self.online_shift, ONLINE, 2, 2)
            repo.upsert_demand(self.cycle_id, self.day, self.hotline_shift, HOTLINE, 2, 2)

        result = ScheduleService(self.db).auto_schedule(
            self.cycle_id,
            position_scope=[ONLINE, HOTLINE],
        )

        self.assertIn(result.status, {"optimal", "feasible"})
        self.assertNotIn(outsider, {item.employee_id for item in result.assignments})
        self.assertTrue(
            any(
                item.employee_id == self.alice
                and item.position_name == HOTLINE
                and item.is_backup
                for item in result.assignments
            )
        )

    def test_scoped_run_preserves_manual_and_locked_assignments(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.manual_adjust(
                self.cycle_id,
                self.day,
                self.alice,
                self.online_shift,
                is_locked=False,
                reason="人工指定",
            )
            repo.manual_adjust(
                self.cycle_id,
                self.day,
                self.bob,
                self.online_shift,
                is_locked=True,
                reason="人工锁定",
            )

        ScheduleService(self.db).auto_schedule(self.cycle_id, position_scope=[ONLINE])

        with self.db.session() as conn:
            rows = {
                int(row["employee_id"]): dict(row)
                for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)
            }
        self.assertEqual(rows[self.alice]["source"], "manual")
        self.assertEqual(int(rows[self.alice]["is_locked"]), 0)
        self.assertEqual(rows[self.bob]["source"], "manual")
        self.assertEqual(int(rows[self.bob]["is_locked"]), 1)


if __name__ == "__main__":
    unittest.main()
