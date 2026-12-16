from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.models import Assignment, SolveResult
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import BaseVersionChangedError, ScheduleService


POSITION = "客服"


class CrossCycleRestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            self.night_shift = repo.upsert_shift({
                "shift_code": "N",
                "name": "夜班",
                "start_time": "22:00",
                "end_time": "06:00",
                "is_night": 1,
                "position_name": POSITION,
            })
            self.day_shift = repo.upsert_shift({
                "shift_code": "D",
                "name": "早班",
                "start_time": "08:00",
                "end_time": "16:00",
                "position_name": POSITION,
            })
            self.employee_id = repo.upsert_employee({
                "employee_code": "E001",
                "name": "甲",
                "primary_position": POSITION,
            })
            self.previous_cycle_id = repo.create_cycle(
                "上期",
                date(2026, 6, 25),
                date(2026, 6, 30),
            )
            self.current_cycle_id = repo.create_cycle(
                "本期",
                date(2026, 7, 1),
                date(2026, 7, 7),
            )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _replace_schedule(self, cycle_id: int, rows: list[Assignment]) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(cycle_id, rows, [])

    def _publish_previous(self, assigned: bool = True) -> dict:
        if assigned:
            rows = [
                Assignment(date(2026, 6, 25) + timedelta(days=offset), self.employee_id, self.night_shift, POSITION)
                for offset in range(6)
            ]
            self._replace_schedule(self.previous_cycle_id, rows)
            ScheduleService(self.db).validate_cycle(self.previous_cycle_id)
        version = ScheduleService(self.db).create_version_from_current(
            self.previous_cycle_id,
            "auto_run",
            version_name="上期正式候选",
        )
        return ScheduleService(self.db).publish_schedule_version(
            self.previous_cycle_id,
            int(version["version_id"]),
            operator_name="tester",
        )

    def _validate_current_first_day(self) -> list[dict]:
        self._replace_schedule(
            self.current_cycle_id,
            [Assignment(date(2026, 7, 1), self.employee_id, self.day_shift, POSITION)],
        )
        return ScheduleService(self.db).validate_cycle(self.current_cycle_id)

    def test_cross_midnight_interval_and_consecutive_days_use_published_facts(self) -> None:
        publication = self._publish_previous()
        with self.db.session() as conn:
            ScheduleRepository(conn).upsert_shift({
                "shift_code": "N",
                "name": "夜班",
                "start_time": "22:00",
                "end_time": "05:00",
                "is_night": 1,
                "position_name": POSITION,
            })

        conflicts = self._validate_current_first_day()
        h02 = next(item for item in conflicts if item["conflict_type"] == "H02_consecutive_work_limit")
        h03 = next(item for item in conflicts if item["conflict_type"] == "H03_shift_rest_interval")

        self.assertIn("2026-06-25 夜班", h02["message"])
        self.assertIn("2026-07-01 早班", h02["message"])
        self.assertIn("连续工作 7 天", h02["message"])
        self.assertIn("2026-06-30 夜班", h03["message"])
        self.assertIn("实际休息 2 小时", h03["message"])
        self.assertTrue(h02["metadata"]["cross_cycle"])
        self.assertEqual(publication["publication_id"], h03["metadata"]["upstream_schedule"]["publication_id"])

        version = ScheduleService(self.db).create_version_from_current(self.current_cycle_id, "manual_adjust")
        self.assertEqual(publication["publication_id"], version["upstream_publication_id"])
        self.assertEqual(publication["facts_fingerprint"], version["upstream_fingerprint"])

    def test_auto_schedule_carries_the_same_published_upstream_context(self) -> None:
        publication = self._publish_previous()
        with self.db.session() as conn:
            ScheduleRepository(conn).upsert_demand(
                self.current_cycle_id,
                date(2026, 7, 1),
                self.day_shift,
                POSITION,
                1,
            )

        result = ScheduleService(self.db).auto_schedule(self.current_cycle_id)

        self.assertIn(result.status, {"optimal", "feasible"})
        self.assertEqual(publication["publication_id"], result.upstream_schedule["publication_id"])
        self.assertEqual(publication["facts_fingerprint"], result.upstream_schedule["fingerprint"])
        current_version = next(item for item in ScheduleService(self.db).list_versions(self.current_cycle_id) if item["is_current"])
        self.assertEqual(publication["publication_id"], current_version["upstream_publication_id"])

    def test_manual_candidate_uses_frozen_previous_publication_rest_facts(self) -> None:
        publication = self._publish_previous()
        with self.db.session() as conn:
            ScheduleRepository(conn).upsert_shift({
                "shift_code": "N",
                "name": "夜班",
                "start_time": "20:00",
                "end_time": "04:00",
                "is_night": 1,
                "position_name": POSITION,
            })

        result = ScheduleService(self.db).assignment_candidates(
            self.current_cycle_id,
            {
                "date": "2026-07-01",
                "shift_id": self.day_shift,
                "position_name": POSITION,
                "respect_locked": True,
            },
        )
        candidate = next(item for item in result["candidates"] if item["employee_id"] == self.employee_id)

        self.assertEqual("risky", candidate["candidate_status"])
        self.assertTrue(any("实际休息 2 小时" in item for item in candidate["risks"]))
        self.assertTrue(any("结合上期正式发布" in item for item in candidate["risks"]))
        self.assertEqual(publication["publication_id"], result["upstream_schedule"]["publication_id"])

    def test_no_previous_cycle_keeps_current_cycle_behavior(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            isolated_cycle_id = repo.create_cycle("独立周期", date(2026, 6, 1), date(2026, 6, 2))
            repo.replace_auto_schedule(
                isolated_cycle_id,
                [Assignment(date(2026, 6, 1), self.employee_id, self.day_shift, POSITION)],
                [],
            )
        conflicts = ScheduleService(self.db).validate_cycle(isolated_cycle_id)
        self.assertFalse(any(item["conflict_type"] in {"H02_consecutive_work_limit", "H03_shift_rest_interval"} for item in conflicts))

    def test_published_previous_cycle_without_employee_assignment_adds_no_rest_conflict(self) -> None:
        self._publish_previous(assigned=False)
        conflicts = self._validate_current_first_day()
        self.assertFalse(any(item["conflict_type"] in {"H02_consecutive_work_limit", "H03_shift_rest_interval"} for item in conflicts))

    def test_legacy_confirmed_cycle_is_not_treated_as_published(self) -> None:
        rows = [
            Assignment(date(2026, 6, 25) + timedelta(days=offset), self.employee_id, self.night_shift, POSITION)
            for offset in range(6)
        ]
        self._replace_schedule(self.previous_cycle_id, rows)
        ScheduleService(self.db).validate_cycle(self.previous_cycle_id)
        self.assertEqual([], ScheduleService(self.db).confirm_cycle(self.previous_cycle_id, "tester"))

        conflicts = self._validate_current_first_day()
        self.assertFalse(any(item["conflict_type"] in {"H02_consecutive_work_limit", "H03_shift_rest_interval"} for item in conflicts))
        preflight = ScheduleService(self.db).schedule_preflight(self.current_cycle_id, [POSITION])
        self.assertEqual("missing_publication", preflight["upstream_schedule"]["status"])

    def test_same_nearest_end_date_is_ambiguous_and_ignored(self) -> None:
        self._publish_previous()
        with self.db.session() as conn:
            ScheduleRepository(conn).create_cycle(
                "重叠上期",
                date(2026, 6, 29),
                date(2026, 6, 30),
            )

        conflicts = self._validate_current_first_day()
        self.assertFalse(any(item["conflict_type"] in {"H02_consecutive_work_limit", "H03_shift_rest_interval"} for item in conflicts))
        preflight = ScheduleService(self.db).schedule_preflight(self.current_cycle_id, [POSITION])
        self.assertEqual("ambiguous_previous_cycle", preflight["upstream_schedule"]["status"])

    def test_publication_events_are_append_only_and_withdrawal_does_not_change_schedule(self) -> None:
        first = self._publish_previous()
        before = ScheduleService(self.db).get_version_matrix(self.previous_cycle_id, int(first["version_id"]))
        second = ScheduleService(self.db).publish_schedule_version(
            self.previous_cycle_id,
            int(first["version_id"]),
            operator_name="tester",
            note="显式重新发布",
        )
        withdrawn = ScheduleService(self.db).withdraw_schedule_publication(self.previous_cycle_id, "tester")

        self.assertEqual("publish", first["action"])
        self.assertEqual("republish", second["action"])
        self.assertEqual("withdraw", withdrawn["action"])
        self.assertIsNone(ScheduleService(self.db).current_schedule_publication(self.previous_cycle_id))
        self.assertEqual(3, len(ScheduleService(self.db).list_schedule_publications(self.previous_cycle_id)))
        after = ScheduleService(self.db).get_version_matrix(self.previous_cycle_id, int(first["version_id"]))
        self.assertEqual(before, after)

    def test_tampered_publication_facts_are_ignored(self) -> None:
        publication = self._publish_previous()
        with self.db.session() as conn:
            conn.execute(
                "UPDATE schedule_publication SET facts_json = REPLACE(facts_json, '22:00', '21:00') WHERE publication_id = ?",
                (int(publication["publication_id"]),),
            )

        conflicts = self._validate_current_first_day()
        self.assertFalse(any(item["conflict_type"] in {"H02_consecutive_work_limit", "H03_shift_rest_interval"} for item in conflicts))
        preflight = ScheduleService(self.db).schedule_preflight(self.current_cycle_id, [POSITION])
        self.assertEqual("invalid_publication_facts", preflight["upstream_schedule"]["status"])

    def test_manual_preview_is_rejected_after_previous_schedule_is_republished(self) -> None:
        publication = self._publish_previous()
        service = ScheduleService(self.db)
        body = {
            "schedule_date": "2026-07-01",
            "employee_id": self.employee_id,
            "shift_id": self.day_shift,
            "position_name": POSITION,
        }
        preview = service.preview_manual_adjust(self.current_cycle_id, body)
        before_rows = service.schedule_rows(self.current_cycle_id)
        service.publish_schedule_version(
            self.previous_cycle_id,
            int(publication["version_id"]),
            operator_name="tester",
        )

        with self.assertRaisesRegex(BaseVersionChangedError, "人工调班预览已过期"):
            service.apply_manual_adjust(self.current_cycle_id, {**body, "write_guard": preview["write_guard"]})
        self.assertEqual(before_rows, service.schedule_rows(self.current_cycle_id))

    def test_local_reschedule_preview_is_rejected_after_previous_schedule_is_republished(self) -> None:
        publication = self._publish_previous()
        self._replace_schedule(
            self.current_cycle_id,
            [Assignment(date(2026, 7, 1), self.employee_id, self.day_shift, POSITION)],
        )
        service = ScheduleService(self.db)
        body = {
            "date_range": {"start_date": "2026-07-01", "end_date": "2026-07-01"},
            "employee_ids": [self.employee_id],
            "positions": [POSITION],
            "objective_mode": "balanced",
        }
        preview = service.local_reschedule_preview(self.current_cycle_id, body)
        before_rows = service.schedule_rows(self.current_cycle_id)
        service.publish_schedule_version(
            self.previous_cycle_id,
            int(publication["version_id"]),
            operator_name="tester",
        )

        with self.assertRaisesRegex(BaseVersionChangedError, "局部重排预览已过期"):
            service.apply_local_reschedule(self.current_cycle_id, {**body, "write_guard": preview["write_guard"]})
        self.assertEqual(before_rows, service.schedule_rows(self.current_cycle_id))

    def test_sync_auto_schedule_rejects_previous_publication_change_during_solve(self) -> None:
        publication = self._publish_previous()
        service = ScheduleService(self.db)

        def changed_during_solve(*_args, **_kwargs):
            ScheduleService(self.db).publish_schedule_version(
                self.previous_cycle_id,
                int(publication["version_id"]),
                operator_name="tester",
            )
            return SolveResult(status="optimal", engine="test", summary="测试结果")

        service.scheduler.solve = changed_during_solve
        with self.assertRaisesRegex(BaseVersionChangedError, "自动排班结果已过期"):
            service.auto_schedule(self.current_cycle_id, position_scope=[POSITION])
        self.assertEqual([], service.schedule_rows(self.current_cycle_id))

    def test_rollback_revalidates_against_current_publication_state(self) -> None:
        self._publish_previous()
        self._replace_schedule(
            self.current_cycle_id,
            [Assignment(date(2026, 7, 1), self.employee_id, self.day_shift, POSITION)],
        )
        service = ScheduleService(self.db)
        service.validate_cycle(self.current_cycle_id)
        target = service.create_version_from_current(self.current_cycle_id, "manual_adjust", version_name="有跨周期冲突")
        self._replace_schedule(self.current_cycle_id, [])
        service.create_version_from_current(self.current_cycle_id, "manual_adjust", version_name="当前空班表")
        service.withdraw_schedule_publication(self.previous_cycle_id, "tester")

        rolled_back = service.rollback_to_version(self.current_cycle_id, int(target["version_id"]))

        self.assertTrue(service.schedule_rows(self.current_cycle_id))
        self.assertFalse(any(item["conflict_type"] in {"H02_consecutive_work_limit", "H03_shift_rest_interval"} for item in rolled_back["conflicts"]))


class CrossCycleMigrationTest(unittest.TestCase):
    def test_legacy_database_adds_empty_publication_contract_without_auto_publishing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(path)
            conn.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE schedule_cycle (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(name, start_date, end_date)
                );
                CREATE TABLE schedule_version (
                    version_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
                    version_name TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    created_by_action TEXT NOT NULL,
                    base_version_id INTEGER,
                    rule_template_json TEXT NOT NULL DEFAULT '{}',
                    score_snapshot_json TEXT NOT NULL DEFAULT '{}',
                    conflict_snapshot_json TEXT NOT NULL DEFAULT '[]',
                    note TEXT NOT NULL DEFAULT '',
                    is_current INTEGER NOT NULL DEFAULT 0
                );
                INSERT INTO schedule_cycle(name, start_date, end_date, status)
                VALUES('旧确认周期', '2026-06-01', '2026-06-07', 'confirmed');
                INSERT INTO schedule_version(cycle_id, version_name, created_by_action, is_current)
                VALUES(1, '旧当前版本', 'legacy', 1);
                """
            )
            conn.commit()
            conn.close()

            Database(path).initialize()
            conn = sqlite3.connect(path)
            try:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(schedule_version)")}
                publication_count = conn.execute("SELECT COUNT(*) FROM schedule_publication").fetchone()[0]
            finally:
                conn.close()

            self.assertTrue({"upstream_cycle_id", "upstream_publication_id", "upstream_version_id", "upstream_status", "upstream_basis_fingerprint", "upstream_fingerprint"}.issubset(columns))
            self.assertEqual(0, publication_count)


if __name__ == "__main__":
    unittest.main()
