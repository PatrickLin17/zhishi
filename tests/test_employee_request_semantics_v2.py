from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.importers.standard_request_template import (
    BASE_REQUEST_OPTIONS,
    HEADER_ROW,
    OPTIONS_SHEET_NAME,
    REQUEST_SHEET_NAME,
    STANDARD_REQUEST_TEMPLATE_VERSION,
)
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


class EmployeeRequestSemanticsV2Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.start = date(2026, 9, 1)
        self.end = self.start + timedelta(days=2)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position("在线", default_minimum_staff=0)
            self.shift_id = repo.upsert_shift({
                "shift_code": "M", "name": "早班", "start_time": "08:00", "end_time": "16:00", "position_name": "在线",
            })
            self.employee_id = repo.upsert_employee({
                "employee_code": "E001", "name": "甲", "alias": "小甲", "primary_position": "在线", "status": "active",
            })
            self.cycle_id = repo.create_cycle("需求语义 v2", self.start, self.end)
        self.client = TestClient(create_app(self.db_path, token="v2"), headers={"x-scheduler-token": "v2"})

    def tearDown(self) -> None:
        self.client.close()
        self.tmp.cleanup()

    def test_export_only_has_four_fixed_options_and_applicable_shift_name(self) -> None:
        path = Path(self.tmp.name) / "request.xlsx"
        response = self.client.post("/exports/request_template", json={"cycle_id": self.cycle_id, "path": str(path), "position_scope": ["在线"]})
        self.assertEqual(response.status_code, 200, response.text)
        workbook = load_workbook(path, data_only=False)
        values = {str(cell.value) for row in workbook[OPTIONS_SHEET_NAME].iter_rows() for cell in row if cell.value}
        self.assertTrue(set(BASE_REQUEST_OPTIONS).issubset(values))
        self.assertIn("早班", values)
        self.assertFalse(any(prefix in value for value in values for prefix in ("希望：", "避免：", "只能:")))
        metadata = {str(row[0].value): row[1].value for row in workbook["_模板信息"].iter_rows(min_col=1, max_col=2) if row[0].value}
        self.assertEqual(metadata["template_version"], STANDARD_REQUEST_TEMPLATE_VERSION)
        workbook.close()

    def test_shift_name_is_soft_preference_and_other_holiday_is_hard_block(self) -> None:
        path = Path(self.tmp.name) / "filled.xlsx"
        self.client.post("/exports/request_template", json={"cycle_id": self.cycle_id, "path": str(path), "position_scope": ["在线"]})
        workbook = load_workbook(path)
        sheet = workbook[REQUEST_SHEET_NAME]
        dates = {
            sheet.cell(HEADER_ROW, column).value.date() if isinstance(sheet.cell(HEADER_ROW, column).value, datetime) else sheet.cell(HEADER_ROW, column).value: column
            for column in range(6, sheet.max_column)
        }
        sheet.cell(5, dates[self.start], "早班")
        sheet.cell(5, dates[self.start + timedelta(days=1)], "其他假期")
        workbook.save(path)
        preview = self.client.post("/imports/requests/validate", json={"cycle_id": self.cycle_id, "path": str(path), "position_scope": ["在线"]})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertTrue(preview.json()["ready"], preview.text)
        rows = preview.json()["rows"]
        self.assertEqual({row["request_type"] for row in rows}, {"prefer", "leave"})
        self.assertEqual(next(row for row in rows if row["raw_value"] == "早班")["target_shift_name"], "早班")
        self.assertEqual(next(row for row in rows if row["raw_value"] == "其他假期")["leave_type"], "其他假期")
        committed = self.client.post("/imports/requests/commit", json={"cycle_id": self.cycle_id, "rows": rows, "position_scope": ["在线"]})
        self.assertEqual(committed.status_code, 200, committed.text)
        with self.db.session() as conn:
            requests = ScheduleRepository(conn).list_request_rows(self.cycle_id, include_inactive=True)
        self.assertEqual({row["request_type"] for row in requests}, {"prefer", "leave"})
        service = ScheduleService(self.db)
        with self.db.session() as conn:
            data = service._load_input(ScheduleRepository(conn), self.cycle_id)
        index = service._index_requests(data.requests)
        self.assertIn(self.start + timedelta(days=1), index["blocked"][self.employee_id])
        self.assertNotIn(self.start, index["blocked"].get(self.employee_id, set()))

    def test_batch_other_holiday_requires_specific_planner_type(self) -> None:
        with self.db.session() as conn:
            service = ScheduleService(self.db)
            with self.assertRaisesRegex(ValueError, "具体假期类型"):
                service._normalize_batch_items(ScheduleRepository(conn), ScheduleRepository(conn).get_cycle(self.cycle_id), {
                    "items": [{"employee_ids": [self.employee_id], "kind": "leave", "start_date": self.start.isoformat(), "end_date": self.start.isoformat(), "leave_type": "其他假期"}]
                })
            items = service._normalize_batch_items(ScheduleRepository(conn), ScheduleRepository(conn).get_cycle(self.cycle_id), {
                "items": [{"employee_ids": [self.employee_id], "kind": "leave", "start_date": self.start.isoformat(), "end_date": self.start.isoformat(), "leave_type": "病假"}]
            })
        self.assertEqual(items[0]["leave_type"], "病假")


if __name__ == "__main__":
    unittest.main()
