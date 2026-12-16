import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.models import Assignment
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


POSITION = "客服"


class SchedulePublicationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            self.day_shift = repo.upsert_shift({
                "shift_code": "D",
                "name": "白班",
                "start_time": "09:00",
                "end_time": "18:00",
                "position_name": POSITION,
            })
            self.night_shift = repo.upsert_shift({
                "shift_code": "N",
                "name": "晚班",
                "start_time": "14:00",
                "end_time": "23:00",
                "position_name": POSITION,
                "is_night": 1,
            })
            self.alice = repo.upsert_employee({
                "employee_code": "E1",
                "name": "甲",
                "alias": "小甲",
                "primary_position": POSITION,
            })
            self.bob = repo.upsert_employee({
                "employee_code": "E2",
                "name": "乙",
                "alias": "小乙",
                "primary_position": POSITION,
            })
            self.cycle_id = repo.create_cycle("发布测试周期", date(2026, 7, 1), date(2026, 7, 2))
            repo.replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.bob, self.day_shift, POSITION)],
                [],
            )
            repo.manual_adjust(
                self.cycle_id,
                date(2026, 7, 1),
                self.alice,
                self.day_shift,
                is_locked=True,
                reason="固定班次",
                operator_name="tester",
                position_name=POSITION,
            )
        ScheduleService(self.db).validate_cycle(self.cycle_id)
        self.baseline = ScheduleService(self.db).ensure_baseline_version(self.cycle_id)
        self.client = TestClient(create_app(self.db_path))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _schedule_state(self) -> dict:
        with self.db.session() as conn:
            rows = [
                tuple(row)
                for row in conn.execute(
                    """
                    SELECT schedule_date, employee_id, shift_id, position_name, is_locked, source
                    FROM schedule_detail WHERE cycle_id = ? ORDER BY schedule_date, employee_id
                    """,
                    (self.cycle_id,),
                ).fetchall()
            ]
            version_count = int(conn.execute(
                "SELECT COUNT(*) FROM schedule_version WHERE cycle_id = ?",
                (self.cycle_id,),
            ).fetchone()[0])
            conflicts = [
                tuple(row)
                for row in conn.execute(
                    """
                    SELECT conflict_type, severity, conflict_date, employee_id, shift_id
                    FROM schedule_conflict WHERE cycle_id = ? ORDER BY id
                    """,
                    (self.cycle_id,),
                ).fetchall()
            ]
        return {"rows": rows, "version_count": version_count, "conflicts": conflicts}

    def _preview(self) -> dict:
        response = self.client.post(
            f"/schedule/{self.cycle_id}/publications/preview",
            json={"version_id": ScheduleService(self.db).list_versions(self.cycle_id)[0]["version_id"]},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _publish_preview(self, preview: dict) -> dict:
        response = self.client.post(
            f"/schedule/{self.cycle_id}/publications",
            json={
                "version_id": preview["target_version"]["version_id"],
                "write_guard": preview["write_guard"],
                "operator_name": "tester",
                "note": "正式发布",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _set_delivery_status(self, publication_id: int, delivery_id: int, status: str, note: str = "") -> dict:
        response = self.client.post(
            f"/schedule/{self.cycle_id}/publications/{publication_id}/deliveries/status",
            json={"delivery_ids": [delivery_id], "status": status, "operator_name": "tester", "note": note},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_publish_freezes_summary_and_employee_deliveries_without_mutating_schedule(self) -> None:
        status = self.client.get(f"/schedule/{self.cycle_id}/publication")
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["state"], "draft")

        before = self._schedule_state()
        preview = self._preview()
        self.assertEqual(preview["summary"]["locked_assignment_count"], 1)
        self.assertEqual(preview["summary"]["target_employee_count"], 2)
        publication = self._publish_preview(preview)

        self.assertEqual(before, self._schedule_state())
        self.assertEqual(publication["publication_status"]["state"], "published")
        self.assertEqual(publication["publication_status"]["execution_version"]["version_id"], self.baseline["version_id"])
        self.assertTrue(publication["has_frozen_summary"])
        self.assertNotIn("facts", publication)
        self.assertEqual(publication["delivery_summary"], {
            "total": 2,
            "pending": 2,
            "delivered": 0,
            "confirmed": 0,
            "sent": 0,
            "unconfirmed": 2,
            "needs_reconfirmation": 0,
        })
        self.assertEqual(publication["brief"]["version_id"], self.baseline["version_id"])
        self.assertEqual(publication["summary"]["target_version_id"], self.baseline["version_id"])

        deliveries_response = self.client.get(
            f"/schedule/{self.cycle_id}/publications/{publication['publication_id']}/deliveries"
        )
        self.assertEqual(deliveries_response.status_code, 200, deliveries_response.text)
        deliveries = deliveries_response.json()["rows"]
        self.assertEqual({row["status"] for row in deliveries}, {"pending"})
        self.assertTrue(all(row["version_id"] == self.baseline["version_id"] for row in deliveries))
        self.assertTrue(all(row["published_at"] == publication["created_at"] for row in deliveries))
        self.assertTrue(all(row["content_fingerprint"] for row in deliveries))
        alice_delivery = next(row for row in deliveries if row["employee_code"] == "E1")
        self.assertEqual(alice_delivery["content"]["employee"]["employee_alias"], "小甲")
        self.assertEqual(alice_delivery["content"]["assignments"][0]["start_time"], "09:00")
        self.assertEqual(alice_delivery["events"][0]["action"], "pending")

        direct_confirmation = self.client.post(
            f"/schedule/{self.cycle_id}/publications/{publication['publication_id']}/deliveries/status",
            json={"delivery_ids": [alice_delivery["delivery_id"]], "status": "confirmed"},
        )
        self.assertEqual(direct_confirmation.status_code, 400, direct_confirmation.text)
        self.assertIn("先标记班表已发送", direct_confirmation.text)

        delivered = self._set_delivery_status(
            publication["publication_id"],
            alice_delivery["delivery_id"],
            "delivered",
            "电话告知",
        )
        self.assertEqual(delivered["delivery_summary"]["pending"], 1)
        self.assertEqual(delivered["delivery_summary"]["delivered"], 1)
        confirmed = self._set_delivery_status(
            publication["publication_id"],
            alice_delivery["delivery_id"],
            "confirmed",
            "员工回复收到",
        )
        self.assertEqual(confirmed["delivery_summary"]["confirmed"], 1)
        duplicate = self._set_delivery_status(
            publication["publication_id"],
            alice_delivery["delivery_id"],
            "confirmed",
        )
        self.assertEqual(duplicate["updated"], 0)
        refreshed_alice = next(
            row
            for row in self.client.get(
                f"/schedule/{self.cycle_id}/publications/{publication['publication_id']}/deliveries"
            ).json()["rows"]
            if row["employee_code"] == "E1"
        )
        self.assertEqual(refreshed_alice["status"], "confirmed")
        self.assertTrue(refreshed_alice["delivered_at"])
        self.assertTrue(refreshed_alice["confirmed_at"])
        self.assertEqual([event["action"] for event in refreshed_alice["events"]], ["pending", "delivered", "confirmed"])
        self.assertEqual([event["note"] for event in refreshed_alice["events"][-2:]], ["电话告知", "员工回复收到"])

    def test_publish_reuses_one_connection_and_keeps_write_order(self) -> None:
        service = ScheduleService(self.db)
        version_id = int(service.list_versions(self.cycle_id)[0]["version_id"])
        preview = service.publication_preview(self.cycle_id, version_id)
        statements: list[str] = []
        connection_ids: list[int] = []
        original_connect = self.db.connect

        def traced_connect():
            conn = original_connect()
            connection_ids.append(id(conn))
            conn.set_trace_callback(statements.append)
            return conn

        self.db.connect = traced_connect
        try:
            service.publish_schedule_version(
                self.cycle_id,
                version_id,
                operator_name="tester",
                write_guard=preview["write_guard"],
            )
        finally:
            self.db.connect = original_connect

        writes = [statement.upper() for statement in statements]

        def first(prefix: str) -> int:
            return next(index for index, statement in enumerate(writes) if prefix in statement)

        self.assertEqual(len(connection_ids), 1)
        self.assertLess(first("BEGIN IMMEDIATE"), first("INSERT INTO SCHEDULE_PUBLICATION("))
        self.assertLess(
            first("INSERT INTO SCHEDULE_PUBLICATION("),
            first("INSERT INTO SCHEDULE_PUBLICATION_DELIVERY("),
        )
        self.assertLess(
            first("INSERT INTO SCHEDULE_PUBLICATION_DELIVERY("),
            first("INSERT INTO SCHEDULE_PUBLICATION_DELIVERY_EVENT("),
        )

    def test_changes_republish_withdraw_and_republish_keep_history_and_identity_isolated(self) -> None:
        first = self._publish_preview(self._preview())
        first_deliveries = self.client.get(
            f"/schedule/{self.cycle_id}/publications/{first['publication_id']}/deliveries"
        ).json()["rows"]
        first_alice = next(row for row in first_deliveries if row["employee_code"] == "E1")
        first_bob = next(row for row in first_deliveries if row["employee_code"] == "E2")
        self._set_delivery_status(first["publication_id"], first_alice["delivery_id"], "delivered")
        self._set_delivery_status(first["publication_id"], first_alice["delivery_id"], "confirmed", "已确认原班表")
        self._set_delivery_status(first["publication_id"], first_bob["delivery_id"], "delivered")
        first_deliveries = self.client.get(
            f"/schedule/{self.cycle_id}/publications/{first['publication_id']}/deliveries"
        ).json()["rows"]
        first_alice = next(row for row in first_deliveries if row["employee_code"] == "E1")

        with self.db.session() as conn:
            ScheduleRepository(conn).upsert_employee({
                "employee_code": "E1",
                "name": "甲-新姓名",
                "alias": "新花名",
                "primary_position": POSITION,
            })
        ScheduleService(self.db).apply_manual_adjust(
            self.cycle_id,
            {
                "schedule_date": "2026-07-01",
                "employee_id": self.bob,
                "shift_id": self.night_shift,
                "reason": "发布后调整",
                "operator_name": "tester",
            },
        )
        changed_status = self.client.get(f"/schedule/{self.cycle_id}/publication").json()
        self.assertEqual(changed_status["state"], "changed_after_publication")
        self.assertEqual(changed_status["execution_version"]["version_id"], self.baseline["version_id"])

        second_preview = self._preview()
        self.assertEqual(second_preview["summary"]["affected_employee_count"], 1)
        self.assertEqual(second_preview["summary"]["changed_assignment_count"], 1)
        self.assertEqual(second_preview["summary"]["locked_preserved_count"], 1)
        self.assertIn("conflict_delta", second_preview["summary"])
        second = self._publish_preview(second_preview)
        self.assertEqual(second["action"], "republish")
        self.assertNotEqual(second["version_id"], first["version_id"])
        second_deliveries_response = self.client.get(
            f"/schedule/{self.cycle_id}/publications/{second['publication_id']}/deliveries"
        ).json()
        second_alice = next(row for row in second_deliveries_response["rows"] if row["employee_code"] == "E1")
        second_bob = next(row for row in second_deliveries_response["rows"] if row["employee_code"] == "E2")
        self.assertEqual(second_alice["employee_name"], "甲-新姓名")
        self.assertEqual(second_alice["status"], "confirmed")
        self.assertTrue(second_alice["status_inherited"])
        self.assertEqual(second_alice["previous_delivery_id"], first_alice["delivery_id"])
        self.assertEqual(second_alice["confirmed_at"], first_alice["confirmed_at"])
        self.assertFalse(second_alice["needs_reconfirmation"])
        self.assertEqual(second_bob["status"], "pending")
        self.assertTrue(second_bob["needs_reconfirmation"])
        self.assertIsNone(second_bob["delivered_at"])
        self.assertIsNone(second_bob["confirmed_at"])
        self.assertEqual(second_deliveries_response["summary"]["needs_reconfirmation"], 1)
        self.assertEqual(second_deliveries_response["summary"]["confirmed"], 1)
        self.assertEqual(second_deliveries_response["summary"]["unconfirmed"], 1)
        self._set_delivery_status(second["publication_id"], second_bob["delivery_id"], "delivered", "已重新发送")
        self._set_delivery_status(second["publication_id"], second_bob["delivery_id"], "confirmed", "已确认新班表")
        second_after_confirmation = self.client.get(
            f"/schedule/{self.cycle_id}/publications/{second['publication_id']}/deliveries"
        ).json()
        confirmed_bob = next(row for row in second_after_confirmation["rows"] if row["employee_code"] == "E2")
        self.assertTrue(confirmed_bob["requires_reconfirmation"])
        self.assertFalse(confirmed_bob["needs_reconfirmation"])
        self.assertEqual(second_after_confirmation["summary"]["needs_reconfirmation"], 0)

        history = self.client.get(f"/schedule/{self.cycle_id}/publications").json()
        self.assertEqual([row["publication_id"] for row in history[:2]], [second["publication_id"], first["publication_id"]])
        old_deliveries = self.client.get(
            f"/schedule/{self.cycle_id}/publications/{first['publication_id']}/deliveries"
        ).json()["rows"]
        old_alice = next(row for row in old_deliveries if row["employee_code"] == "E1")
        self.assertEqual(old_alice["employee_name"], "甲")
        self.assertEqual(old_alice["employee_alias"], "小甲")
        self.assertEqual(old_alice["content"]["version_id"], first["version_id"])
        self.assertEqual(first_deliveries, old_deliveries)

        stale_delivery = self.client.post(
            f"/schedule/{self.cycle_id}/publications/{first['publication_id']}/deliveries/status",
            json={"delivery_ids": [old_alice["delivery_id"]], "status": "delivered"},
        )
        self.assertEqual(stale_delivery.status_code, 409, stale_delivery.text)

        before_withdraw = self._schedule_state()
        withdrawn = self.client.post(
            f"/schedule/{self.cycle_id}/publications/{second['publication_id']}/withdraw",
            json={"operator_name": "tester", "note": "暂停执行"},
        )
        self.assertEqual(withdrawn.status_code, 200, withdrawn.text)
        self.assertEqual(withdrawn.json()["publication_status"]["state"], "withdrawn")
        self.assertIsNone(withdrawn.json()["publication_status"]["execution_version"])
        self.assertEqual(before_withdraw, self._schedule_state())

        third = self._publish_preview(self._preview())
        self.assertEqual(third["action"], "republish")
        self.assertEqual(third["version_id"], second["version_id"])
        self.assertNotEqual(third["publication_id"], second["publication_id"])
        self.assertEqual(len(self.client.get(f"/schedule/{self.cycle_id}/publications").json()), 4)
        third_deliveries = self.client.get(
            f"/schedule/{self.cycle_id}/publications/{third['publication_id']}/deliveries"
        ).json()["rows"]
        third_alice = next(row for row in third_deliveries if row["employee_code"] == "E1")
        third_bob = next(row for row in third_deliveries if row["employee_code"] == "E2")
        self.assertEqual(third_alice["status"], "confirmed")
        self.assertTrue(third_alice["status_inherited"])
        self.assertEqual(third_bob["status"], "confirmed")
        self.assertTrue(third_bob["status_inherited"])

    def test_stale_publication_preview_is_rejected_without_partial_records(self) -> None:
        preview = self._preview()
        ScheduleService(self.db).publish_schedule_version(
            self.cycle_id,
            int(preview["target_version"]["version_id"]),
            operator_name="concurrent",
        )
        with self.db.session() as conn:
            before_publications = int(conn.execute("SELECT COUNT(*) FROM schedule_publication").fetchone()[0])
            before_deliveries = int(conn.execute("SELECT COUNT(*) FROM schedule_publication_delivery").fetchone()[0])

        stale = self.client.post(
            f"/schedule/{self.cycle_id}/publications",
            json={"version_id": preview["target_version"]["version_id"], "write_guard": preview["write_guard"]},
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        with self.db.session() as conn:
            self.assertEqual(int(conn.execute("SELECT COUNT(*) FROM schedule_publication").fetchone()[0]), before_publications)
            self.assertEqual(int(conn.execute("SELECT COUNT(*) FROM schedule_publication_delivery").fetchone()[0]), before_deliveries)

    def test_version_change_rejects_stale_preview_without_creating_a_publication(self) -> None:
        preview = self._preview()
        ScheduleService(self.db).apply_manual_adjust(
            self.cycle_id,
            {
                "schedule_date": "2026-07-01",
                "employee_id": self.bob,
                "shift_id": self.night_shift,
                "reason": "并发版本变化",
                "operator_name": "tester",
            },
        )
        stale = self.client.post(
            f"/schedule/{self.cycle_id}/publications",
            json={"version_id": preview["target_version"]["version_id"], "write_guard": preview["write_guard"]},
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        with self.db.session() as conn:
            self.assertEqual(int(conn.execute("SELECT COUNT(*) FROM schedule_publication").fetchone()[0]), 0)
            self.assertEqual(int(conn.execute("SELECT COUNT(*) FROM schedule_publication_delivery").fetchone()[0]), 0)

    def test_rollback_after_publish_requires_an_explicit_new_publication(self) -> None:
        first = self._publish_preview(self._preview())
        ScheduleService(self.db).apply_manual_adjust(
            self.cycle_id,
            {
                "schedule_date": "2026-07-01",
                "employee_id": self.bob,
                "shift_id": self.night_shift,
                "reason": "形成新版本",
                "operator_name": "tester",
            },
        )
        ScheduleService(self.db).rollback_to_version(self.cycle_id, int(first["version_id"]), "tester")
        status = self.client.get(f"/schedule/{self.cycle_id}/publication").json()
        self.assertEqual(status["state"], "changed_after_publication")
        self.assertEqual(status["execution_version"]["version_id"], first["version_id"])
        self.assertEqual(status["current_version"]["created_by_action"], "rollback")
        self.assertNotEqual(status["current_version"]["version_id"], first["version_id"])

    def test_legacy_database_adds_delivery_contract_without_fabricating_records(self) -> None:
        legacy_path = Path(self.tmp.name) / "legacy.db"
        conn = sqlite3.connect(legacy_path)
        try:
            conn.execute(
                """
                CREATE TABLE schedule_publication (
                    publication_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cycle_id INTEGER NOT NULL,
                    version_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    previous_publication_id INTEGER,
                    facts_json TEXT NOT NULL DEFAULT '[]',
                    facts_fingerprint TEXT NOT NULL DEFAULT '',
                    operator_name TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE schedule_publication_delivery (
                    delivery_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    publication_id INTEGER NOT NULL,
                    cycle_id INTEGER NOT NULL,
                    version_id INTEGER NOT NULL,
                    employee_id INTEGER NOT NULL,
                    employee_code TEXT NOT NULL DEFAULT '',
                    employee_name TEXT NOT NULL DEFAULT '',
                    employee_alias TEXT NOT NULL DEFAULT '',
                    published_at TEXT NOT NULL,
                    content_json TEXT NOT NULL DEFAULT '{}',
                    content_fingerprint TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(publication_id, employee_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE schedule_publication_delivery_event (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    delivery_id INTEGER NOT NULL,
                    action TEXT NOT NULL CHECK(action IN ('pending', 'delivered')),
                    operator_name TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

        Database(legacy_path).initialize()
        conn = sqlite3.connect(legacy_path)
        try:
            publication_columns = {row[1] for row in conn.execute("PRAGMA table_info(schedule_publication)")}
            delivery_tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'schedule_publication_delivery%'"
                )
            }
            publication_count = int(conn.execute("SELECT COUNT(*) FROM schedule_publication").fetchone()[0])
            delivery_count = int(conn.execute("SELECT COUNT(*) FROM schedule_publication_delivery").fetchone()[0])
            delivery_columns = {row[1] for row in conn.execute("PRAGMA table_info(schedule_publication_delivery)")}
            event_sql = str(conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'schedule_publication_delivery_event'"
            ).fetchone()[0])
        finally:
            conn.close()
        self.assertTrue({"summary_json", "brief_json"}.issubset(publication_columns))
        self.assertEqual(
            delivery_tables,
            {"schedule_publication_delivery", "schedule_publication_delivery_event"},
        )
        self.assertEqual(publication_count, 0)
        self.assertEqual(delivery_count, 0)
        self.assertTrue({"previous_delivery_id", "assignment_fingerprint", "requires_reconfirmation"}.issubset(delivery_columns))
        self.assertIn("'confirmed'", event_sql)


if __name__ == "__main__":
    unittest.main()
