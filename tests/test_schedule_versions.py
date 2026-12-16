from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    from ortools.sat.python import cp_model  # noqa: F401

    HAS_ORTOOLS = True
except Exception:
    HAS_ORTOOLS = False

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.exports.excel_exporter import ExcelExporter
from local_scheduler.models import Assignment
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.import_service import ImportService
from local_scheduler.services.master_data_service import MasterDataInUseError, MasterDataService
from local_scheduler.services.schedule_service import ScheduleService


POSITION = "客服"


class ScheduleVersionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            self.day_shift = repo.upsert_shift(
                {
                    "shift_code": "D",
                    "name": "白班",
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "position_name": POSITION,
                }
            )
            self.evening_shift = repo.upsert_shift(
                {
                    "shift_code": "E",
                    "name": "晚班",
                    "start_time": "14:00",
                    "end_time": "23:00",
                    "is_night": 1,
                    "position_name": POSITION,
                }
            )
            self.alice = repo.upsert_employee({"employee_code": "E1", "name": "甲", "primary_position": POSITION})
            self.bob = repo.upsert_employee({"employee_code": "E2", "name": "乙", "primary_position": POSITION})
            self.cycle_id = repo.create_cycle("版本测试周期", date(2026, 7, 1), date(2026, 7, 1))
            repo.upsert_demand(self.cycle_id, date(2026, 7, 1), self.day_shift, POSITION, 1)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _seed_current_schedule(self, shift_id: int | None = None) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.alice, shift_id or self.day_shift, POSITION)],
                [],
            )
        ScheduleService(self.db).validate_cycle(self.cycle_id)

    @unittest.skipUnless(HAS_ORTOOLS, "OR-Tools is required for auto scheduling version coverage.")
    def test_auto_manual_compare_rollback_and_version_export(self) -> None:
        service = ScheduleService(self.db)
        result = service.auto_schedule(self.cycle_id)
        self.assertIn(result.status, {"optimal", "feasible"})

        versions = service.list_versions(self.cycle_id)
        auto_version = next(row for row in versions if row["created_by_action"] == "auto_run")
        self.assertTrue(auto_version["assignment_count"])
        self.assertTrue(auto_version["score_snapshot"])
        self.assertTrue(auto_version["rule_snapshot"])
        self.assertIn("solve_score_breakdown", result.scorecard)
        self.assertIn("solve_score_breakdown", auto_version["score_snapshot"])
        self.assertIsInstance(auto_version["conflict_snapshot"], list)
        self.assertTrue(auto_version["fairness_snapshot"])

        auto_rows = service.get_version_matrix(self.cycle_id, auto_version["version_id"])["rows"]
        self.assertTrue(any(row.get("employee:1") or row.get("employee:2") for row in auto_rows))
        with self.db.session() as conn:
            current_row = dict(ScheduleRepository(conn).list_schedule_rows(self.cycle_id)[0])
        service.apply_manual_adjust(
            self.cycle_id,
            {
                "schedule_date": current_row["schedule_date"],
                "employee_id": current_row["employee_id"],
                "shift_id": self.evening_shift,
                "reason": "版本测试人工调整",
                "operator_name": "tester",
            },
        )

        versions = service.list_versions(self.cycle_id)
        manual_version = next(row for row in versions if row["is_current"])
        self.assertEqual(manual_version["created_by_action"], "manual_adjust")
        with self.db.session() as conn:
            changes = [dict(row) for row in ScheduleRepository(conn).list_change_log_rows(self.cycle_id, manual_version["version_id"])]
        self.assertTrue(changes)

        with self.db.session() as conn:
            rows = ScheduleRepository(conn).list_rule_rows()
            for row in rows:
                if row["rule_key"] == "S08":
                    row["is_enabled"] = 0
            ScheduleRepository(conn).save_rule_rows(rows)

        client = TestClient(create_app(self.db_path))
        compare = client.post(
            f"/schedule/{self.cycle_id}/versions/compare",
            json={"left_version_id": auto_version["version_id"], "right_version_id": manual_version["version_id"]},
        )
        self.assertEqual(compare.status_code, 200, compare.text)
        compare_body = compare.json()
        self.assertGreaterEqual(len(compare_body["changed_cells"]) + len(compare_body["added_assignments"]) + len(compare_body["removed_assignments"]), 1)
        self.assertIn("overall_score", compare_body["score_delta"])

        export_path = Path(self.tmp.name) / "auto_version.xlsx"
        ExcelExporter(self.db).export_final_schedule(self.cycle_id, export_path, version_id=auto_version["version_id"])
        wb = load_workbook(export_path, read_only=True)
        try:
            rows = list(wb["最终班表-明细"].iter_rows(values_only=True))
        finally:
            wb.close()
        header = list(rows[0])
        shift_index = header.index("班次")
        exported_shifts = [row[shift_index] for row in rows[1:]]
        self.assertIn("白班", exported_shifts)
        self.assertNotIn("晚班", exported_shifts)
        fairness_path = Path(self.tmp.name) / "auto_fairness.xlsx"
        ExcelExporter(self.db).export_fairness_ledger(self.cycle_id, fairness_path, version_id=auto_version["version_id"])
        wb = load_workbook(fairness_path, read_only=True)
        try:
            fairness_rows = list(wb["公平账本"].iter_rows(values_only=True))
        finally:
            wb.close()
        fairness_header = list(fairness_rows[0])
        night_index = fairness_header.index("晚班次数")
        self.assertGreater(len(fairness_rows), 1)
        self.assertEqual(sum(int(row[night_index] or 0) for row in fairness_rows[1:]), 0)

        bundle_path = Path(self.tmp.name) / "auto_bundle.xlsx"
        ExcelExporter(self.db).export_schedule_bundle(self.cycle_id, bundle_path, version_id=auto_version["version_id"])
        wb = load_workbook(bundle_path, read_only=True)
        try:
            bundle_fairness_rows = list(wb["公平性统计"].iter_rows(values_only=True))
            self.assertNotIn("需求表模板", wb.sheetnames)
        finally:
            wb.close()
        self.assertGreater(len(bundle_fairness_rows), 1)


        rollback = client.post(f"/schedule/{self.cycle_id}/versions/{auto_version['version_id']}/rollback", json={"operator_name": "tester"})
        self.assertEqual(rollback.status_code, 200, rollback.text)
        self.assertEqual(rollback.json()["version"]["created_by_action"], "rollback")
        self.assertTrue(rollback.json()["version"]["rule_snapshot"]["S08"]["is_enabled"])
        with self.db.session() as conn:
            current_rows = [dict(row) for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)]
        self.assertEqual(current_rows[0]["shift_id"], self.day_shift)

    def test_import_adjustment_creates_one_batch_version(self) -> None:
        self._seed_current_schedule(self.day_shift)
        result = ImportService(self.db).save_schedule_adjustment_rows(
            self.cycle_id,
            [
                {"schedule_date": "2026-07-01", "employee_id": self.alice, "shift_id": self.evening_shift, "reason": "导入调整1"},
                {"schedule_date": "2026-07-01", "employee_id": self.bob, "shift_id": self.day_shift, "reason": "导入调整2"},
            ],
            operator_name="importer",
        )
        self.assertEqual(result.imported, 2)
        versions = ScheduleService(self.db).list_versions(self.cycle_id)
        import_versions = [row for row in versions if row["created_by_action"] == "import_adjustment"]
        self.assertEqual(len(import_versions), 1)
        with self.db.session() as conn:
            changes = [dict(row) for row in ScheduleRepository(conn).list_change_log_rows(self.cycle_id, import_versions[0]["version_id"])]
        self.assertEqual(len(changes), 2)

    def test_version_snapshot_blocks_master_data_delete(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.replace_auto_schedule(
                self.cycle_id,
                [Assignment(date(2026, 7, 1), self.bob, self.day_shift, POSITION)],
                [],
            )
            repo.create_schedule_version(
                self.cycle_id,
                "仅版本引用",
                "manual_adjust",
                None,
                {},
                {},
                {},
                [],
                [],
            )
            conn.execute("DELETE FROM schedule_detail WHERE cycle_id = ?", (self.cycle_id,))

        master = MasterDataService(self.db)
        preview = master.preview_employee_deletion([self.bob])
        self.assertFalse(preview["can_delete"])
        self.assertIn("班表版本", {item["label"] for item in preview["blocking_references"]})
        self.assertIn("离职", preview["next_step"])
        with self.assertRaises(MasterDataInUseError):
            master.delete_employees([self.bob])
        with self.assertRaises(MasterDataInUseError):
            master.delete_shifts([self.day_shift])

    def test_safe_employee_delete_removes_only_personal_cpd_and_empty_fairness_rows(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            departing = repo.upsert_employee({"employee_code": "E3", "name": "丙", "primary_position": POSITION})
            repo.upsert_productivity(departing, POSITION, 42, notes="可随未排班人员一并删除")
            repo.replace_fairness_ledger_rows(
                self.cycle_id,
                [{"employee_id": departing, "employee_code": "E3", "employee_name": "丙", "employee_status": "active"}],
            )

        master = MasterDataService(self.db)
        preview = master.preview_employee_deletion([departing])
        self.assertTrue(preview["can_delete"])
        self.assertEqual(
            {item["label"] for item in preview["removable_references"]},
            {"个人 CPD", "无工作记录的公平账本"},
        )
        self.assertEqual(master.delete_employees([departing]), 1)
        with self.db.session() as conn:
            self.assertIsNone(conn.execute("SELECT id FROM employee WHERE id = ?", (departing,)).fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM productivity WHERE employee_id = ?", (departing,)).fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fairness_ledger WHERE employee_id = ?", (departing,)).fetchone()[0], 0)


    @unittest.skipUnless(HAS_ORTOOLS, "OR-Tools is required for local reschedule version coverage.")
    def test_local_reschedule_creates_version_when_cells_change(self) -> None:
        self._seed_current_schedule(self.evening_shift)
        result = ScheduleService(self.db).apply_local_reschedule(
            self.cycle_id,
            {
                "date_range": {"start_date": "2026-07-01", "end_date": "2026-07-01"},
                "employee_ids": [self.alice],
                "preserve_manual_adjustments": False,
                "objective_mode": "coverage_first",
                "operator_name": "tester",
            },
        )
        self.assertTrue(result["applied"], result.get("preview"))
        self.assertEqual(result["version"]["created_by_action"], "local_reschedule")
        with self.db.session() as conn:
            current_rows = [dict(row) for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)]
        self.assertEqual(current_rows[0]["shift_id"], self.day_shift)


if __name__ == "__main__":
    unittest.main()
