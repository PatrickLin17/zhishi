from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.api.app import create_app
from local_scheduler.models import Assignment
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.import_service import ImportService
from local_scheduler.services.schedule_service import BaseVersionChangedError, LockedAssignmentError, ScheduleService
from local_scheduler.solver import Scheduler
from local_scheduler.importers.excel_mapping import SHIFT_FIELDS


class BatchScheduleItemsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "scheduler.db")
        self.db.initialize()
        self.start = date(2026, 7, 1)
        self.next_day = self.start + timedelta(days=1)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position("热线", default_minimum_staff=0)
            repo.upsert_position("售后", default_minimum_staff=0)
            self.shift_id = repo.upsert_shift({"shift_code": "D", "name": "白班", "start_time": "09:00", "end_time": "18:00", "position_name": "热线"})
            self.employee_id = repo.upsert_employee({"employee_code": "E1", "name": "甲", "primary_position": "热线"})
            self.cycle_id = repo.create_cycle("批量事项", self.start, self.next_day)
            repo.upsert_demand(self.cycle_id, self.start, self.shift_id, "热线", 1)
            repo.upsert_demand(self.cycle_id, self.next_day, self.shift_id, "热线", 1)
            repo.replace_auto_schedule(self.cycle_id, [
                Assignment(self.start, self.employee_id, self.shift_id, "热线"),
                Assignment(self.next_day, self.employee_id, self.shift_id, "热线"),
            ], [])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _item(self, kind: str, start: date | None = None, **extra) -> dict:
        return {
            "items": [{
                "kind": kind,
                "employee_ids": [self.employee_id],
                "start_date": (start or self.start).isoformat(),
                **extra,
            }],
            "operator_name": "test",
        }

    def _publish_previous_schedule(self) -> dict:
        previous_day = self.start - timedelta(days=1)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            previous_cycle_id = repo.create_cycle("批量事项上期", previous_day, previous_day)
            repo.replace_auto_schedule(
                previous_cycle_id,
                [Assignment(previous_day, self.employee_id, self.shift_id, "热线")],
                [],
            )
        service = ScheduleService(self.db)
        version = service.create_version_from_current(previous_cycle_id, "auto_run")
        publication = service.publish_schedule_version(previous_cycle_id, int(version["version_id"]), "test")
        publication["previous_cycle_id"] = previous_cycle_id
        return publication

    def test_locked_conflict_is_previewed_and_never_overwritten(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).set_assignment_lock(self.cycle_id, self.start, self.employee_id, True, "已有锁定")
        service = ScheduleService(self.db)
        preview = service.preview_batch_items(self.cycle_id, self._item("training"))
        self.assertEqual(preview["summary"]["locked_conflicts"], 1)
        with self.assertRaises(LockedAssignmentError):
            service.apply_batch_items(self.cycle_id, self._item("training"))
        with self.db.session() as conn:
            row = ScheduleRepository(conn).get_schedule_row(self.cycle_id, self.start, self.employee_id)
        self.assertEqual(row["shift_id"], self.shift_id)
        self.assertEqual(row["is_locked"], 1)

    def test_batch_preview_api_returns_business_impact(self) -> None:
        client = TestClient(create_app(self.db.path))
        response = client.post(f"/schedule/{self.cycle_id}/batch-items/preview", json=self._item("training"))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["summary"]["affected_assignments"], 1)

    def test_batch_preview_is_rejected_after_previous_schedule_is_republished(self) -> None:
        publication = self._publish_previous_schedule()
        service = ScheduleService(self.db)
        body = self._item("training")
        preview = service.preview_batch_items(self.cycle_id, body)
        before_rows = service.schedule_rows(self.cycle_id)
        service.publish_schedule_version(
            int(publication["previous_cycle_id"]),
            int(publication["version_id"]),
            "test",
        )

        with self.assertRaisesRegex(BaseVersionChangedError, "批量事项预览已过期"):
            service.apply_batch_items(self.cycle_id, {**body, "write_guard": preview["write_guard"]})
        self.assertEqual(before_rows, service.schedule_rows(self.cycle_id))
        with self.db.session() as conn:
            self.assertEqual([], ScheduleRepository(conn).list_requests(self.cycle_id))

    def test_training_keeps_published_assignment_and_reports_conflict(self) -> None:
        service = ScheduleService(self.db)
        result = service.apply_batch_items(self.cycle_id, self._item("training"))
        self.assertTrue(result["applied"])
        self.assertTrue(result["version"])
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            row = repo.get_schedule_row(self.cycle_id, self.start, self.employee_id)
            requests = repo.list_requests(self.cycle_id)
        self.assertEqual(row["shift_id"], self.shift_id)
        self.assertTrue(any(request.request_type == "training" for request in requests))
        self.assertTrue(any(item["severity"] == "warning" and "请假或不可排" in item["message"] for item in result["conflicts"]))

    def test_transfer_uses_effective_primary_position_and_backup_only(self) -> None:
        service = ScheduleService(self.db)
        service.apply_batch_items(self.cycle_id, self._item("transfer", self.next_day, position_name="售后"))
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            data = service._load_input(repo, self.cycle_id)
            employee = next(item for item in data.employees if item.id == self.employee_id)
        self.assertEqual(data.primary_position_at(employee, self.start), "热线")
        self.assertEqual(data.primary_position_at(employee, self.next_day), "售后")
        plan = Scheduler()._prepare_candidate_plan(data, allow_backup=True)
        self.assertFalse(any(key[0] == self.employee_id and key[1] == self.next_day for key in plan.eligible_keys))
        conflicts = service.validate_cycle(self.cycle_id)
        self.assertTrue(any(item["severity"] == "warning" and "主岗位或 Backup 岗位不匹配" in item["message"] for item in conflicts))
        with self.db.session() as conn:
            ScheduleRepository(conn).set_backup_capabilities(self.employee_id, ["热线"])
            data = service._load_input(ScheduleRepository(conn), self.cycle_id)
        plan = Scheduler()._prepare_candidate_plan(data, allow_backup=True)
        self.assertTrue(any(key[0] == self.employee_id and key[1] == self.next_day for key in plan.eligible_keys))
        conflicts = service.validate_cycle(self.cycle_id)
        self.assertFalse(any("主岗位或 Backup 岗位不匹配" in item["message"] for item in conflicts))

    def test_employee_import_records_effect_without_deleting_published_schedule(self) -> None:
        result = ImportService(self.db).confirm_import(
            "employee",
            [{"employee_code": "E1", "name": "甲", "primary_position": "热线", "leave_date": self.start.isoformat()}],
            cycle_id=self.cycle_id,
            operator_name="test",
        )
        self.assertEqual(result.imported, 1)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            row = repo.get_schedule_row(self.cycle_id, self.start, self.employee_id)
            changes = list(repo.list_change_log_rows(self.cycle_id))
        self.assertEqual(row["shift_id"], self.shift_id)
        self.assertTrue(any("人员导入" in str(row["reason"]) for row in changes))
        self.assertTrue(ScheduleService(self.db).list_versions(self.cycle_id))

    def test_employee_import_without_legacy_status_keeps_existing_employment_record(self) -> None:
        with self.db.session() as conn:
            conn.execute("UPDATE employee SET status = 'inactive' WHERE id = ?", (self.employee_id,))

        result = ImportService(self.db).save_employee_rows([
            {"employee_code": "E1", "name": "甲", "primary_position": "热线", "leave_date": self.start.isoformat()},
        ])

        self.assertEqual(result.imported, 1)
        with self.db.session() as conn:
            employee = ScheduleRepository(conn).list_employees(active_only=False)[0]
        self.assertEqual(employee.status, "inactive")
        self.assertEqual(employee.leave_date, self.start.isoformat())

    def test_employee_import_adds_positions_without_overwriting_existing_configuration(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position("热线", default_cpd=7, default_minimum_staff=2, use_forecast_capacity=False, is_active=False)
            before_position = dict(conn.execute("SELECT * FROM position WHERE position_name = ?", ("热线",)).fetchone())
            before_schedule = [dict(row) for row in repo.list_schedule_rows(self.cycle_id)]

        result = ImportService(self.db).save_employee_rows([
            {"employee_code": "E1", "name": "甲", "primary_position": "热线"},
            {"employee_code": "E2", "name": "乙", "primary_position": "二线-升级"},
            {"employee_code": "E3", "name": "丙", "primary_position": "二线-升级"},
            {"employee_code": "E4", "name": "丁", "primary_position": ""},
            {"employee_code": "E5", "name": "", "primary_position": "不应新增"},
        ])

        self.assertEqual(result.imported, 4)
        self.assertEqual(len(result.warnings), 1)
        with self.db.session() as conn:
            positions = {row["position_name"]: dict(row) for row in conn.execute("SELECT * FROM position")}
            self.assertEqual(positions["热线"], before_position)
            self.assertEqual(positions["二线-升级"]["is_active"], 1)
            self.assertIsNone(positions["二线-升级"]["default_cpd"])
            self.assertNotIn("", positions)
            self.assertNotIn("不应新增", positions)
            self.assertEqual([dict(row) for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)], before_schedule)

    def test_employee_import_preflight_lists_future_schedule_impact(self) -> None:
        path = Path(self.tmp.name) / "employees.xlsx"
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append(["employee_code", "name", "primary_position", "leave_date"])
        worksheet.append(["E1", "甲", "热线", self.start.isoformat()])
        workbook.save(path)
        report = ImportService(self.db).preview_import("employee", path, cycle_id=self.cycle_id)
        self.assertEqual(report.impact_summary["affected_assignments"], 2)
        self.assertTrue(any("确认前不会改写班表" in warning for warning in report.warnings))

    def test_shift_import_does_not_expose_or_apply_unused_rest_hours(self) -> None:
        self.assertNotIn("min_rest_hours", SHIFT_FIELDS)
        ImportService(self.db).save_shift_rows([
            {
                "shift_code": "D",
                "name": "白班",
                "start_time": "09:00",
                "end_time": "18:00",
                "position_name": "热线",
                "min_rest_hours": 3,
            },
        ])
        with self.db.session() as conn:
            stored = conn.execute("SELECT min_rest_hours FROM shift WHERE shift_code = 'D'").fetchone()
        self.assertEqual(float(stored["min_rest_hours"]), 10.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
