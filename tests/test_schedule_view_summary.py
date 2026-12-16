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


class ScheduleViewSummaryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position("客服", default_minimum_staff=0)
            repo.upsert_position("支援", default_minimum_staff=0)
            self.day_shift = repo.upsert_shift({
                "shift_code": "D",
                "name": "白班",
                "start_time": "09:00",
                "end_time": "18:00",
                "position_name": "客服",
            })
            self.overnight_shift = repo.upsert_shift({
                "shift_code": "N",
                "name": "跨日班",
                "start_time": "22:00",
                "end_time": "06:00",
                "position_name": "支援",
                "is_night": 1,
            })
            self.alice = repo.upsert_employee({
                "employee_code": "E1",
                "name": "甲员工",
                "primary_position": "客服",
            })
            self.bob = repo.upsert_employee({
                "employee_code": "E2",
                "name": "乙员工",
                "primary_position": "支援",
            })
            self.cycle_id = repo.create_cycle("摘要测试周期", date(2026, 7, 6), date(2026, 7, 12))
            repo.replace_schedule_run_config(
                self.cycle_id,
                {"template_id": "balanced", "template_name": "平衡模式"},
                {},
                position_scope=["客服", "支援"],
            )
            repo.save_demand_rows(self.cycle_id, [{
                "demand_date": "2026-07-06",
                "shift_code": "D",
                "position_name": "客服",
                "minimum_staff": 2,
            }])
            repo.add_requests(
                self.cycle_id,
                [Request(employee_id=self.alice, request_date=date(2026, 7, 6), request_type="leave", leave_type="年假")],
            )
            repo.replace_auto_schedule(
                self.cycle_id,
                [
                    Assignment(date(2026, 7, 6), self.alice, self.day_shift, "客服"),
                    Assignment(date(2026, 7, 6), self.bob, self.overnight_shift, "支援"),
                ],
                [],
            )
        service = ScheduleService(self.db)
        service.validate_cycle(self.cycle_id)
        self.baseline = service.ensure_baseline_version(self.cycle_id)
        self.client = TestClient(create_app(self.db_path))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _table_counts(self) -> dict[str, int]:
        tables = (
            "schedule_detail",
            "schedule_conflict",
            "schedule_version",
            "schedule_publication",
            "schedule_publication_delivery",
            "rest_debt",
            "fairness_ledger",
        )
        with self.db.session() as conn:
            return {table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) for table in tables}

    def _publish_current(self) -> dict:
        preview = self.client.post(
            f"/schedule/{self.cycle_id}/publications/preview",
            json={"version_id": self.baseline["version_id"]},
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        response = self.client.post(
            f"/schedule/{self.cycle_id}/publications",
            json={
                "version_id": self.baseline["version_id"],
                "write_guard": preview.json()["write_guard"],
                "operator_name": "tester",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _summary(self, purpose: str, **params) -> dict:
        response = self.client.get(
            f"/schedule/{self.cycle_id}/view-summary",
            params={"purpose": purpose, "week_start": "2026-07-06", **params},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_execution_and_working_summaries_never_cross_versions(self) -> None:
        before_publish = self._summary("execution")
        self.assertEqual(before_publish["status"], "no_execution_publication")
        self.assertIsNone(before_publish["source"])

        publication = self._publish_current()
        execution = self._summary("execution")
        self.assertEqual(execution["source"]["kind"], "execution_version")
        self.assertEqual(execution["source"]["version_id"], self.baseline["version_id"])
        self.assertEqual(execution["source"]["publication_id"], publication["publication_id"])
        self.assertEqual(execution["source"]["hours_basis"], "publication_frozen_times")
        self.assertEqual(execution["position_scope"], ["客服", "支援"])
        self.assertEqual(execution["totals"]["assignments"], 2)
        self.assertEqual(execution["totals"]["gaps"], 1)
        self.assertGreaterEqual(execution["totals"]["conflicts"], 2)
        self.assertEqual(execution["delivery_attention"]["unconfirmed"], 2)
        self.assertEqual(execution["delivery_attention"]["publication_id"], publication["publication_id"])

        delivery_rows = self.client.get(
            f"/schedule/{self.cycle_id}/publications/{publication['publication_id']}/deliveries"
        ).json()["rows"]
        alice_delivery = next(row for row in delivery_rows if row["employee_id"] == self.alice)
        bob_delivery = next(row for row in delivery_rows if row["employee_id"] == self.bob)
        for delivery_id, status in (
            (alice_delivery["delivery_id"], "delivered"),
            (alice_delivery["delivery_id"], "confirmed"),
        ):
            response = self.client.post(
                f"/schedule/{self.cycle_id}/publications/{publication['publication_id']}/deliveries/status",
                json={"delivery_ids": [delivery_id], "status": status},
            )
            self.assertEqual(response.status_code, 200, response.text)
        partial_confirmation = self._summary("execution")
        self.assertEqual(partial_confirmation["delivery_attention"]["unconfirmed"], 1)
        self.assertEqual(partial_confirmation["delivery_attention"]["confirmed"], 1)
        for status in ("delivered", "confirmed"):
            response = self.client.post(
                f"/schedule/{self.cycle_id}/publications/{publication['publication_id']}/deliveries/status",
                json={"delivery_ids": [bob_delivery["delivery_id"]], "status": status},
            )
            self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(self._summary("execution")["delivery_attention"])

        overnight = next(item for item in execution["shifts"] if item["shift_id"] == self.overnight_shift)
        self.assertEqual(overnight["start_time"], "22:00")
        self.assertEqual(overnight["end_time"], "06:00")
        self.assertEqual(overnight["planned_hours"], 8.0)
        bob = next(item for item in execution["employees"] if item["employee_id"] == self.bob)
        self.assertEqual(bob["planned_hours"], 8.0)
        alice = next(item for item in execution["employees"] if item["employee_id"] == self.alice)
        self.assertGreaterEqual(alice["conflict_count"], 1)

        with self.db.session() as conn:
            ScheduleRepository(conn).upsert_shift({
                "shift_code": "D",
                "name": "白班",
                "start_time": "09:00",
                "end_time": "20:00",
                "position_name": "客服",
            })
        changed = ScheduleService(self.db).apply_manual_adjust(
            self.cycle_id,
            {
                "schedule_date": "2026-07-06",
                "employee_id": self.alice,
                "shift_id": self.overnight_shift,
                "position_name": "支援",
                "reason": "发布后形成工作版本",
                "operator_name": "tester",
            },
        )
        working_version_id = changed["version"]["version_id"]

        execution_after_change = self._summary("execution")
        working = self._summary("version_check")
        self.assertEqual(execution_after_change["source"]["version_id"], self.baseline["version_id"])
        self.assertEqual(working["source"]["version_id"], working_version_id)
        self.assertEqual(working["source"]["kind"], "working_version")
        self.assertNotEqual(execution_after_change["request_identity"]["fingerprint"], working["request_identity"]["fingerprint"])
        execution_alice_shift = next(item for item in execution_after_change["shifts"] if self.alice in item["employee_ids"])
        working_alice_shift = next(item for item in working["shifts"] if self.alice in item["employee_ids"])
        self.assertEqual(execution_alice_shift["shift_id"], self.day_shift)
        self.assertEqual(execution_alice_shift["planned_hours"], 9.0)
        self.assertEqual(working_alice_shift["shift_id"], self.overnight_shift)

        historical = self._summary("version_check", version_id=self.baseline["version_id"])
        self.assertEqual(historical["source"]["kind"], "historical_version")
        self.assertEqual(historical["source"]["version_id"], self.baseline["version_id"])
        self.assertEqual(historical["source"]["hours_basis"], "publication_frozen_times")
        historical_day = next(item for item in historical["shifts"] if item["shift_id"] == self.day_shift)
        self.assertEqual(historical_day["end_time"], "18:00")
        self.assertEqual(historical_day["planned_hours"], 9.0)

    def test_position_scope_is_server_filtered_and_reads_do_not_write(self) -> None:
        self._publish_current()
        before = self._table_counts()
        customer = self._summary("execution", position_scope="客服")
        support = self._summary("execution", position_scope="支援")
        after = self._table_counts()

        self.assertEqual(before, after)
        self.assertEqual(customer["position_scope"], ["客服"])
        self.assertEqual(customer["totals"]["assignments"], 1)
        self.assertEqual(customer["totals"]["gaps"], 1)
        self.assertEqual({item["position_name"] for item in customer["shifts"]}, {"客服"})
        self.assertEqual(support["position_scope"], ["支援"])
        self.assertEqual(support["totals"]["assignments"], 1)
        self.assertEqual(support["totals"]["gaps"], 0)
        self.assertEqual({item["position_name"] for item in support["shifts"]}, {"支援"})

    def test_withdrawal_returns_no_execution_source_without_falling_back_to_working_version(self) -> None:
        publication = self._publish_current()
        withdrawn = self.client.post(
            f"/schedule/{self.cycle_id}/publications/{publication['publication_id']}/withdraw",
            json={"operator_name": "tester", "expected_publication_id": publication["publication_id"]},
        )
        self.assertEqual(withdrawn.status_code, 200, withdrawn.text)
        before = self._table_counts()
        execution = self._summary("execution")
        working = self._summary("version_check")
        after = self._table_counts()

        self.assertEqual(before, after)
        self.assertEqual(execution["status"], "no_execution_publication")
        self.assertIsNone(execution["source"])
        self.assertEqual(execution["totals"]["assignments"], 0)
        self.assertEqual(working["status"], "ready")
        self.assertEqual(working["source"]["version_id"], self.baseline["version_id"])

    def test_empty_cycle_and_invalid_identity_are_explicit(self) -> None:
        with self.db.session() as conn:
            empty_cycle_id = ScheduleRepository(conn).create_cycle("空周期", date(2026, 8, 3), date(2026, 8, 9))
        before = self._table_counts()
        execution = self.client.get(
            f"/schedule/{empty_cycle_id}/view-summary",
            params={"purpose": "execution", "week_start": "2026-08-03"},
        )
        working = self.client.get(
            f"/schedule/{empty_cycle_id}/view-summary",
            params={"purpose": "version_check", "week_start": "2026-08-03"},
        )
        after = self._table_counts()
        self.assertEqual(before, after)
        self.assertEqual(execution.json()["status"], "no_execution_publication")
        self.assertEqual(working.json()["status"], "no_working_version")

        invalid_purpose = self.client.get(
            f"/schedule/{self.cycle_id}/view-summary",
            params={"purpose": "overview", "week_start": "2026-07-06"},
        )
        forced_execution_version = self.client.get(
            f"/schedule/{self.cycle_id}/view-summary",
            params={"purpose": "execution", "week_start": "2026-07-06", "version_id": self.baseline["version_id"]},
        )
        missing_version = self.client.get(
            f"/schedule/{self.cycle_id}/view-summary",
            params={"purpose": "version_check", "week_start": "2026-07-06", "version_id": 999999},
        )
        unknown_scope = self.client.get(
            f"/schedule/{self.cycle_id}/view-summary",
            params=[("purpose", "version_check"), ("week_start", "2026-07-06"), ("position_scope", "不存在岗位")],
        )
        self.assertEqual(invalid_purpose.status_code, 400)
        self.assertEqual(forced_execution_version.status_code, 400)
        self.assertEqual(missing_version.status_code, 404)
        self.assertEqual(unknown_scope.status_code, 400)


if __name__ == "__main__":
    unittest.main()
