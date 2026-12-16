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
from local_scheduler.models import Assignment, Request
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


CUSTOMER = "客服"
WAREHOUSE = "仓库"


class ScheduleAdjustmentRequestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(CUSTOMER, default_minimum_staff=0)
            repo.upsert_position(WAREHOUSE, default_minimum_staff=0)
            self.morning = repo.upsert_shift(
                {
                    "shift_code": "M",
                    "name": "早班",
                    "start_time": "08:00",
                    "end_time": "16:00",
                    "position_name": CUSTOMER,
                }
            )
            self.evening = repo.upsert_shift(
                {
                    "shift_code": "E",
                    "name": "晚班",
                    "start_time": "16:00",
                    "end_time": "23:00",
                    "position_name": CUSTOMER,
                    "is_night": 1,
                }
            )
            self.warehouse_shift = repo.upsert_shift(
                {
                    "shift_code": "W",
                    "name": "仓库早班",
                    "start_time": "08:00",
                    "end_time": "16:00",
                    "position_name": WAREHOUSE,
                }
            )
            self.alice = repo.upsert_employee(
                {"employee_code": "A", "name": "甲", "primary_position": CUSTOMER, "status": "active"}
            )
            self.bob = repo.upsert_employee(
                {"employee_code": "B", "name": "乙", "primary_position": CUSTOMER, "status": "active"}
            )
            self.carol = repo.upsert_employee(
                {"employee_code": "C", "name": "丙", "primary_position": CUSTOMER, "status": "active"}
            )
            self.dave = repo.upsert_employee(
                {"employee_code": "D", "name": "丁", "primary_position": WAREHOUSE, "status": "active"}
            )
        self.client = TestClient(create_app(self.db_path))

    def tearDown(self) -> None:
        self.client.close()
        self.tmp.cleanup()

    def _published_cycle(self, assignments: list[Assignment], demands: list[tuple] | None = None) -> tuple[int, dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle_id = repo.create_cycle("线下调整测试", date(2026, 7, 1), date(2026, 7, 4))
            for demand_date, shift_id, position_name, minimum_staff in demands or []:
                repo.upsert_demand(cycle_id, demand_date, shift_id, position_name, minimum_staff, None, "test")
            repo.replace_auto_schedule(cycle_id, assignments, [])
        service = ScheduleService(self.db)
        service.validate_cycle(cycle_id)
        version = service.ensure_baseline_version(cycle_id)
        preview = service.publication_preview(cycle_id, int(version["version_id"]))
        publication = service.publish_schedule_version(
            cycle_id,
            int(version["version_id"]),
            operator_name="",
            write_guard=preview["write_guard"],
        )
        return cycle_id, publication

    def _schedule_state(self, cycle_id: int) -> dict:
        queries = {
            "schedule": "SELECT schedule_date, employee_id, shift_id, position_name, is_locked, source FROM schedule_detail WHERE cycle_id = ? ORDER BY schedule_date, employee_id",
            "conflicts": "SELECT conflict_type, severity, conflict_date, employee_id, shift_id, message FROM schedule_conflict WHERE cycle_id = ? ORDER BY id",
            "score": "SELECT * FROM schedule_scorecard WHERE cycle_id = ? ORDER BY cycle_id",
            "fairness": "SELECT * FROM fairness_ledger WHERE cycle_id = ? ORDER BY employee_id",
            "rest_debt": "SELECT * FROM rest_debt WHERE cycle_id = ? ORDER BY employee_id, id",
            "rest_debt_detail": "SELECT d.* FROM rest_debt_detail d JOIN rest_debt r ON r.id = d.rest_debt_id WHERE r.cycle_id = ? ORDER BY d.rest_debt_id, d.id",
            "versions": "SELECT version_id, created_by_action, base_version_id, is_current FROM schedule_version WHERE cycle_id = ? ORDER BY version_id",
            "changes": "SELECT id, version_id, schedule_date, employee_id, old_shift_id, new_shift_id, operator_name, reason FROM schedule_change_log WHERE cycle_id = ? ORDER BY id",
            "publications": "SELECT publication_id, version_id, action FROM schedule_publication WHERE cycle_id = ? ORDER BY publication_id",
            "deliveries": "SELECT delivery_id, publication_id, version_id, employee_id FROM schedule_publication_delivery WHERE cycle_id = ? ORDER BY delivery_id",
        }
        with self.db.session() as conn:
            return {
                key: [tuple(row) for row in conn.execute(sql, (cycle_id,)).fetchall()]
                for key, sql in queries.items()
            }

    def _register_fill(self, cycle_id: int, employee_id: int, target_date: str = "2026-07-02") -> dict:
        response = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests",
            json={
                "request_kind": "fill",
                "employee_id": employee_id,
                "target_date": target_date,
                "target_shift_id": self.morning,
                "target_position_name": CUSTOMER,
                "note": "线下电话确认",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _register_swap(self, cycle_id: int) -> dict:
        response = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests",
            json={
                "request_kind": "swap",
                "employee_a_id": self.alice,
                "employee_b_id": self.bob,
                "origin_date": "2026-07-02",
                "origin_shift_id": self.morning,
                "target_date": "2026-07-02",
                "target_shift_id": self.evening,
                "communication_confirmed": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_multiple_fill_volunteers_and_terminal_decisions_do_not_write_schedule(self) -> None:
        cycle_id, publication = self._published_cycle(
            [Assignment(date(2026, 7, 2), self.alice, self.morning, CUSTOMER)],
            [(date(2026, 7, 2), self.morning, CUSTOMER, 2)],
        )
        before = self._schedule_state(cycle_id)
        first = self._register_fill(cycle_id, self.bob)
        second = self._register_fill(cycle_id, self.carol)
        self.assertEqual(before, self._schedule_state(cycle_id))
        self.assertEqual(first["publication_id"], publication["publication_id"])
        self.assertEqual(first["execution_version_id"], first["base_version_id"])
        self.assertEqual(first["status"], "recorded")
        self.assertEqual(second["status"], "recorded")

        not_adopted = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{first['request_id']}/decision",
            json={"action": "not_adopted"},
        )
        cancelled = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{second['request_id']}/decision",
            json={"action": "cancelled"},
        )
        self.assertEqual(not_adopted.status_code, 200, not_adopted.text)
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(before, self._schedule_state(cycle_id))

    def test_fill_preview_reports_position_leave_same_day_and_rest_in_plain_language(self) -> None:
        cycle_id, _ = self._published_cycle(
            [
                Assignment(date(2026, 7, 1), self.carol, self.evening, CUSTOMER),
                Assignment(date(2026, 7, 2), self.alice, self.evening, CUSTOMER),
            ],
            [(date(2026, 7, 2), self.morning, CUSTOMER, 1)],
        )
        with self.db.session() as conn:
            ScheduleRepository(conn).add_requests(
                cycle_id,
                [
                    Request(
                        employee_id=self.bob,
                        request_date=date(2026, 7, 2),
                        request_type="leave",
                        leave_type="年假",
                        raw_value="年假",
                        source="test",
                    )
                ],
            )

        position_request = self._register_fill(cycle_id, self.dave)
        position_preview = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{position_request['request_id']}/preview"
        )
        self.assertEqual(position_preview.status_code, 200, position_preview.text)
        self.assertEqual(position_preview.json()["short_conclusion"], "该岗位不能安排")
        self.assertFalse(position_preview.json()["can_apply"])
        before_blocked_apply = self._schedule_state(cycle_id)
        blocked_apply = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{position_request['request_id']}/apply",
            json={"preview_fingerprint": position_preview.json()["preview_fingerprint"]},
        )
        self.assertEqual(blocked_apply.status_code, 400, blocked_apply.text)
        self.assertEqual(before_blocked_apply, self._schedule_state(cycle_id))

        leave_request = self._register_fill(cycle_id, self.bob)
        leave_preview = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{leave_request['request_id']}/preview"
        )
        self.assertEqual(leave_preview.json()["short_conclusion"], "员工当天请假或不可排")
        self.assertFalse(leave_preview.json()["can_apply"])

        same_day_request = self._register_fill(cycle_id, self.alice)
        same_day_preview = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{same_day_request['request_id']}/preview"
        )
        self.assertEqual(same_day_preview.json()["short_conclusion"], "员工当天已有班次")
        self.assertFalse(same_day_preview.json()["can_apply"])

        rest_request = self._register_fill(cycle_id, self.carol)
        rest_preview = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{rest_request['request_id']}/preview"
        )
        self.assertEqual(rest_preview.status_code, 200, rest_preview.text)
        self.assertEqual(rest_preview.json()["short_conclusion"], "休息时间不足")
        self.assertTrue(rest_preview.json()["can_apply"])

    def test_swap_requires_communication_and_locked_source_blocks_apply(self) -> None:
        cycle_id, _ = self._published_cycle(
            [
                Assignment(date(2026, 7, 2), self.alice, self.morning, CUSTOMER),
                Assignment(date(2026, 7, 2), self.bob, self.evening, CUSTOMER),
            ]
        )
        missing_confirmation = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests",
            json={
                "request_kind": "swap",
                "employee_a_id": self.alice,
                "employee_b_id": self.bob,
                "origin_date": "2026-07-02",
                "origin_shift_id": self.morning,
                "target_date": "2026-07-02",
                "target_shift_id": self.evening,
            },
        )
        self.assertEqual(missing_confirmation.status_code, 400, missing_confirmation.text)
        self.assertIn("双方已经沟通", missing_confirmation.text)

        request = self._register_swap(cycle_id)
        with self.db.session() as conn:
            ScheduleRepository(conn).set_assignment_lock(
                cycle_id,
                date(2026, 7, 2),
                self.alice,
                True,
                "锁定测试",
                "",
            )
        preview = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{request['request_id']}/preview"
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["short_conclusion"], "班次已锁定，不能调整")
        self.assertFalse(preview.json()["can_apply"])

    def test_successful_swap_creates_one_version_and_does_not_publish(self) -> None:
        cycle_id, publication = self._published_cycle(
            [
                Assignment(date(2026, 7, 2), self.alice, self.morning, CUSTOMER),
                Assignment(date(2026, 7, 2), self.bob, self.evening, CUSTOMER),
            ]
        )
        request = self._register_swap(cycle_id)
        preview = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{request['request_id']}/preview"
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertTrue(preview.json()["can_apply"])
        before = self._schedule_state(cycle_id)
        applied = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{request['request_id']}/apply",
            json={"preview_fingerprint": preview.json()["preview_fingerprint"]},
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        result = applied.json()
        self.assertTrue(result["applied"])
        self.assertTrue(result["requires_republication"])
        self.assertEqual(result["publication_status"]["state"], "changed_after_publication")
        self.assertEqual(set(result["affected_employee_ids"]), {self.alice, self.bob})
        after = self._schedule_state(cycle_id)
        self.assertEqual(len(after["versions"]), len(before["versions"]) + 1)
        self.assertEqual(after["publications"], before["publications"])
        self.assertEqual(after["deliveries"], before["deliveries"])
        self.assertEqual(after["publications"][0][0], publication["publication_id"])
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            alice_row = repo.get_schedule_row(cycle_id, date(2026, 7, 2), self.alice)
            bob_row = repo.get_schedule_row(cycle_id, date(2026, 7, 2), self.bob)
        self.assertEqual(int(alice_row["shift_id"]), self.evening)
        self.assertEqual(int(bob_row["shift_id"]), self.morning)
        self.assertEqual(result["request"]["status"], "applied")
        self.assertTrue(all(not row[6] for row in after["changes"]))

    def test_successful_fill_expires_other_volunteers_and_creates_one_version(self) -> None:
        cycle_id, _ = self._published_cycle(
            [Assignment(date(2026, 7, 2), self.alice, self.morning, CUSTOMER)],
            [(date(2026, 7, 2), self.morning, CUSTOMER, 2)],
        )
        selected = self._register_fill(cycle_id, self.bob)
        other = self._register_fill(cycle_id, self.carol)
        preview = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{selected['request_id']}/preview"
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["short_conclusion"], "可以调整")
        before = self._schedule_state(cycle_id)
        applied = self.client.post(
            f"/schedule/{cycle_id}/adjustment-requests/{selected['request_id']}/apply",
            json={"preview_fingerprint": preview.json()["preview_fingerprint"]},
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        after = self._schedule_state(cycle_id)
        self.assertEqual(len(after["versions"]), len(before["versions"]) + 1)
        self.assertEqual(after["publications"], before["publications"])
        self.assertEqual(after["deliveries"], before["deliveries"])
        other_status = self.client.get(
            f"/schedule/{cycle_id}/adjustment-requests/{other['request_id']}"
        )
        self.assertEqual(other_status.status_code, 200, other_status.text)
        self.assertEqual(other_status.json()["status"], "expired")
        with self.db.session() as conn:
            row = ScheduleRepository(conn).get_schedule_row(cycle_id, date(2026, 7, 2), self.bob)
        self.assertEqual(int(row["shift_id"]), self.morning)

    def test_stale_fill_and_swap_are_rejected_without_additional_writes(self) -> None:
        cycle_id, _ = self._published_cycle(
            [
                Assignment(date(2026, 7, 2), self.alice, self.morning, CUSTOMER),
                Assignment(date(2026, 7, 2), self.bob, self.evening, CUSTOMER),
            ],
            [(date(2026, 7, 3), self.morning, CUSTOMER, 1)],
        )
        fill_request = self._register_fill(cycle_id, self.carol, target_date="2026-07-03")
        swap_request = self._register_swap(cycle_id)
        preview = ScheduleService(self.db).preview_manual_adjust(
            cycle_id,
            {
                "schedule_date": "2026-07-02",
                "employee_id": self.alice,
                "shift_id": self.evening,
                "position_name": CUSTOMER,
            },
        )
        ScheduleService(self.db).apply_manual_adjust(
            cycle_id,
            {
                "schedule_date": "2026-07-02",
                "employee_id": self.alice,
                "shift_id": self.evening,
                "position_name": CUSTOMER,
                "write_guard": preview["write_guard"],
            },
        )
        before_stale_calls = self._schedule_state(cycle_id)
        for request_id in (fill_request["request_id"], swap_request["request_id"]):
            stale = self.client.post(
                f"/schedule/{cycle_id}/adjustment-requests/{request_id}/preview"
            )
            self.assertEqual(stale.status_code, 409, stale.text)
            self.assertIn("班表已变化", stale.text)
        self.assertEqual(before_stale_calls, self._schedule_state(cycle_id))


if __name__ == "__main__":
    unittest.main()
