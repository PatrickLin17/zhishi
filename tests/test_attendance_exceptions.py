import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient
from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.models import Assignment
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


POSITION = "客服"
OTHER_POSITION = "后勤"


class AttendanceExceptionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            repo.upsert_position(OTHER_POSITION, default_minimum_staff=0)
            self.day_shift = repo.upsert_shift({
                "shift_code": "D",
                "name": "白班",
                "start_time": "09:00",
                "end_time": "18:00",
                "position_name": POSITION,
            })
            self.night_shift = repo.upsert_shift({
                "shift_code": "N",
                "name": "夜班",
                "start_time": "22:00",
                "end_time": "06:00",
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
            self.charlie = repo.upsert_employee({
                "employee_code": "E3",
                "name": "丙",
                "alias": "小丙",
                "primary_position": OTHER_POSITION,
            })
            self.cycle_id = repo.create_cycle("出勤测试周期", date(2026, 7, 1), date(2026, 7, 3))
            repo.replace_auto_schedule(
                self.cycle_id,
                [
                    Assignment(date(2026, 7, 1), self.alice, self.day_shift, POSITION),
                    Assignment(date(2026, 7, 1), self.bob, self.day_shift, POSITION),
                    Assignment(date(2026, 7, 2), self.alice, self.night_shift, POSITION),
                    Assignment(date(2026, 7, 2), self.bob, self.night_shift, POSITION),
                ],
                [],
            )
        ScheduleService(self.db).validate_cycle(self.cycle_id)
        ScheduleService(self.db).ensure_baseline_version(self.cycle_id)
        self.client = TestClient(create_app(self.db_path))
        self.publication = self._publish()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _publish(self) -> dict:
        preview = self.client.post(f"/schedule/{self.cycle_id}/publications/preview", json={})
        self.assertEqual(preview.status_code, 200, preview.text)
        result = self.client.post(
            f"/schedule/{self.cycle_id}/publications",
            json={
                "version_id": preview.json()["target_version"]["version_id"],
                "write_guard": preview.json()["write_guard"],
            },
        )
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def _preview(self, row: dict) -> dict:
        result = self.client.post(f"/attendance-exceptions/{self.cycle_id}/preview", json=row)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def _confirm(self, row: dict) -> dict:
        preview = self._preview(row)
        self.assertTrue(preview["ready"], preview)
        result = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}",
            json={"row": preview["rows"][0]},
        )
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def _protected_state(self) -> dict:
        with self.db.session() as conn:
            result = {}
            queries = {
                "schedule_detail": "SELECT * FROM schedule_detail WHERE cycle_id = ? ORDER BY schedule_date, employee_id",
                "schedule_version": "SELECT * FROM schedule_version WHERE cycle_id = ? ORDER BY version_id",
                "schedule_publication": "SELECT * FROM schedule_publication WHERE cycle_id = ? ORDER BY publication_id",
                "schedule_conflict": "SELECT * FROM schedule_conflict WHERE cycle_id = ? ORDER BY id",
                "rest_debt": "SELECT * FROM rest_debt WHERE cycle_id = ? ORDER BY id",
                "rest_debt_detail": "SELECT detail.* FROM rest_debt_detail detail JOIN rest_debt debt ON debt.id = detail.rest_debt_id WHERE debt.cycle_id = ? ORDER BY detail.id",
                "fairness_ledger": "SELECT * FROM fairness_ledger WHERE cycle_id = ? ORDER BY id",
                "demand_forecast": "SELECT * FROM demand_forecast WHERE cycle_id = ? ORDER BY id",
            }
            for table, query in queries.items():
                result[table] = [tuple(row) for row in conn.execute(query, (self.cycle_id,)).fetchall()]
            return result

    def _read_only_state(self) -> dict:
        result = self._protected_state()
        with self.db.session() as conn:
            result["attendance_exception"] = [
                tuple(row) for row in conn.execute(
                    "SELECT * FROM attendance_exception WHERE cycle_id = ? ORDER BY exception_id",
                    (self.cycle_id,),
                ).fetchall()
            ]
            result["attendance_exception_event"] = [
                tuple(row) for row in conn.execute(
                    "SELECT event.* FROM attendance_exception_event event "
                    "JOIN attendance_exception item ON item.exception_id = event.exception_id "
                    "WHERE item.cycle_id = ? ORDER BY event.event_id",
                    (self.cycle_id,),
                ).fetchall()
            ]
        return result

    def test_manual_five_types_keep_schedule_fairness_rest_and_demand_unchanged(self) -> None:
        before = self._protected_state()
        examples = [
            {"employee": "小甲", "attendance_date": "2026-07-01", "exception_type": "迟到", "actual_time": "09:15"},
            {"employee": "E1", "attendance_date": "2026-07-02", "exception_type": "早退", "actual_time": "05:30"},
            {"employee": "乙", "attendance_date": "2026-07-01", "exception_type": "缺勤", "reason": "临时请假"},
            {"employee": "乙", "attendance_date": "2026-07-02", "exception_type": "临时替班", "actual_employee": "丙"},
            {"employee": "丙", "attendance_date": "2026-07-01", "exception_type": "计划外到岗", "position_name": POSITION, "shift_name": "白班"},
        ]
        for row in examples:
            self.assertEqual(self._confirm(row)["imported"], 1)
        after = self._protected_state()
        self.assertEqual(before, after)

        rows = self.client.get(f"/attendance-exceptions/{self.cycle_id}").json()
        self.assertEqual({"计划外到岗", "早退", "临时替班", "迟到", "缺勤"}, {row["exception_type_label"] for row in rows})
        early = next(row for row in rows if row["exception_type"] == "early_leave")
        self.assertEqual(early["actual_at"], "2026-07-03T05:30:00")
        self.assertEqual(early["planned_assignment"]["end_time"], "06:00")

    def test_conditional_required_fields_stay_in_preview_and_never_become_a_record(self) -> None:
        invalid = [
            {"attendance_date": "2026-07-01", "exception_type": "迟到", "actual_time": "09:15"},
            {"employee": "甲", "exception_type": "迟到", "actual_time": "09:15"},
            {"employee": "甲", "attendance_date": "2026-07-01"},
            {"employee": "甲", "attendance_date": "2026-07-01", "exception_type": "迟到"},
            {"employee": "乙", "attendance_date": "2026-07-02", "exception_type": "临时替班"},
            {"employee": "丙", "attendance_date": "2026-07-01", "exception_type": "计划外到岗"},
            {"employee": "甲", "attendance_date": "2026-07-01", "exception_type": "资料待补"},
        ]
        for row in invalid:
            preview = self._preview(row)
            self.assertFalse(preview["ready"], preview)
            self.assertEqual(preview["rows"], [])
        self.assertEqual(self.client.get(f"/attendance-exceptions/{self.cycle_id}").json(), [])

    def test_excel_partial_valid_duplicate_and_conflicting_existing_record(self) -> None:
        workbook = Path(self.tmp.name) / "attendance.xlsx"
        pd.DataFrame([
            {"员工": "甲", "日期": "2026-07-01", "实际情况": "迟到", "实际时间": "09:20"},
            {"员工": "乙", "日期": "2026-07-01", "实际情况": "迟到", "实际时间": ""},
            {"员工": "不存在", "日期": "2026-07-01", "实际情况": "缺勤", "实际时间": ""},
        ]).to_excel(workbook, index=False)
        preview = self.client.post(
            "/imports/attendance/validate",
            json={"cycle_id": self.cycle_id, "path": str(workbook)},
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        report = preview.json()
        self.assertTrue(report["ready"])
        self.assertEqual(report["valid_rows"], 1)
        self.assertEqual(report["error_rows"], 2)
        committed = self.client.post(
            "/imports/attendance/commit",
            json={"cycle_id": self.cycle_id, "rows": report["rows"], "mapping": report["field_mapping_used"]},
        )
        self.assertEqual(committed.status_code, 200, committed.text)
        self.assertEqual(committed.json()["imported"], 1)

        duplicate = self.client.post(
            "/imports/attendance/validate",
            json={"cycle_id": self.cycle_id, "path": str(workbook)},
        ).json()
        self.assertTrue(duplicate["ready"])
        self.assertEqual(duplicate["impact_summary"]["unchanged"], 1)
        unchanged = self.client.post(
            "/imports/attendance/commit",
            json={"cycle_id": self.cycle_id, "rows": duplicate["rows"], "mapping": duplicate["field_mapping_used"]},
        )
        self.assertEqual(unchanged.status_code, 200, unchanged.text)
        self.assertEqual(unchanged.json()["imported"], 0)
        self.assertEqual(unchanged.json()["impact_summary"]["unchanged"], 1)

        pd.DataFrame([
            {"员工": "甲", "日期": "2026-07-01", "实际情况": "迟到", "实际时间": "09:40"},
        ]).to_excel(workbook, index=False)
        conflict = self.client.post(
            "/imports/attendance/validate",
            json={"cycle_id": self.cycle_id, "path": str(workbook)},
        ).json()
        self.assertFalse(conflict["ready"])
        self.assertEqual(conflict["valid_rows"], 0)
        self.assertEqual(len(conflict["duplicate_records"]), 1)

    def test_correction_revoke_old_publication_and_stale_guards(self) -> None:
        created = self._confirm({
            "employee": "甲",
            "attendance_date": "2026-07-01",
            "exception_type": "迟到",
            "actual_time": "09:10",
        })["rows"][0]
        exception_id = created["exception_id"]

        correction_preview = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{exception_id}/correction-preview",
            json={"actual_time": "09:30", "note": "核对门禁后改正"},
        )
        self.assertEqual(correction_preview.status_code, 200, correction_preview.text)
        corrected = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{exception_id}/correct",
            json={"changes": {"actual_time": "09:30", "note": "核对门禁后改正"}, "write_guard": correction_preview.json()["write_guard"]},
        )
        self.assertEqual(corrected.status_code, 200, corrected.text)
        self.assertEqual(corrected.json()["revision"], 2)
        stale_correction = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{exception_id}/correct",
            json={"changes": {"actual_time": "09:30", "note": "核对门禁后改正"}, "write_guard": correction_preview.json()["write_guard"]},
        )
        self.assertEqual(stale_correction.status_code, 409)

        old_publication_id = created["publication_id"]
        ScheduleService(self.db).manual_adjust(
            self.cycle_id,
            "2026-07-01",
            self.alice,
            self.night_shift,
            reason="建立新工作版本",
            operator_name="test",
            position_name=POSITION,
            force=True,
        )
        next_publication = self._publish()
        self.assertNotEqual(next_publication["publication_id"], old_publication_id)
        old_preview = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{exception_id}/correction-preview",
            json={"note": "在新发布后改正旧记录"},
        )
        self.assertEqual(old_preview.status_code, 200, old_preview.text)
        old_corrected = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{exception_id}/correct",
            json={"changes": {"note": "在新发布后改正旧记录"}, "write_guard": old_preview.json()["write_guard"]},
        )
        self.assertEqual(old_corrected.status_code, 200, old_corrected.text)
        self.assertEqual(old_corrected.json()["publication_id"], old_publication_id)

        revoke_preview = self.client.post(f"/attendance-exceptions/{self.cycle_id}/{exception_id}/revoke-preview")
        self.assertEqual(revoke_preview.status_code, 200, revoke_preview.text)
        revoked = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{exception_id}/revoke",
            json={"write_guard": revoke_preview.json()["write_guard"]},
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(revoked.json()["status"], "revoked")
        stale_revoke = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{exception_id}/revoke",
            json={"write_guard": revoke_preview.json()["write_guard"]},
        )
        self.assertEqual(stale_revoke.status_code, 409)
        history = self.client.get(f"/attendance-exceptions/{self.cycle_id}?include_revoked=true").json()[0]
        self.assertEqual(["recorded", "corrected", "corrected", "revoked"], [event["action"] for event in history["events"]])

    def test_republish_rejects_old_import_preview_without_writing_attendance(self) -> None:
        workbook = Path(self.tmp.name) / "stale.xlsx"
        pd.DataFrame([
            {"员工": "甲", "日期": "2026-07-01", "实际情况": "迟到", "实际时间": "09:20"},
        ]).to_excel(workbook, index=False)
        report = self.client.post(
            "/imports/attendance/validate",
            json={"cycle_id": self.cycle_id, "path": str(workbook)},
        ).json()
        ScheduleService(self.db).manual_adjust(
            self.cycle_id,
            "2026-07-01",
            self.alice,
            self.night_shift,
            reason="让出勤预检过期",
            operator_name="test",
            position_name=POSITION,
            force=True,
        )
        self._publish()
        before = self._protected_state()
        stale = self.client.post(
            "/imports/attendance/commit",
            json={"cycle_id": self.cycle_id, "rows": report["rows"], "mapping": report["field_mapping_used"]},
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(self.client.get(f"/attendance-exceptions/{self.cycle_id}").json(), [])
        self.assertEqual(before, self._protected_state())

    def test_out_of_range_unknown_identity_and_old_database_add_empty_tables(self) -> None:
        out_of_range = self._preview({"employee": "甲", "attendance_date": "2026-07-10", "exception_type": "缺勤"})
        self.assertFalse(out_of_range["ready"])
        self.assertEqual(len(out_of_range["invalid_dates"]), 1)
        unknown = self._preview({"employee": "未知人员", "attendance_date": "2026-07-01", "exception_type": "缺勤"})
        self.assertFalse(unknown["ready"])
        self.assertEqual(len(unknown["unknown_employees"]), 1)

        legacy_path = Path(self.tmp.name) / "legacy.db"
        legacy_db = Database(legacy_path)
        legacy_db.initialize()
        conn = sqlite3.connect(legacy_path)
        try:
            conn.execute("DROP TABLE attendance_exception_event")
            conn.execute("DROP TABLE attendance_exception")
            conn.commit()
        finally:
            conn.close()
        legacy_db.initialize()
        conn = sqlite3.connect(legacy_path)
        try:
            names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'attendance_exception%'"
                ).fetchall()
            }
            count = conn.execute("SELECT COUNT(*) FROM attendance_exception").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(names, {"attendance_exception", "attendance_exception_event"})
        self.assertEqual(count, 0)

    def test_difference_empty_incomplete_and_revoked_records_are_excluded(self) -> None:
        empty = self.client.get(f"/attendance-differences/{self.cycle_id}")
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(empty.json()["conclusion"]["total_differences"], 0)
        self.assertEqual(empty.json()["rows"], [])

        incomplete = self._preview({
            "employee": "甲",
            "attendance_date": "2026-07-01",
            "exception_type": "迟到",
        })
        self.assertFalse(incomplete["ready"])
        self.assertEqual(self.client.get(f"/attendance-differences/{self.cycle_id}").json()["rows"], [])

        created = self._confirm({
            "employee": "甲",
            "attendance_date": "2026-07-01",
            "exception_type": "缺勤",
        })["rows"][0]
        revoke_preview = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{created['exception_id']}/revoke-preview"
        ).json()
        revoked = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{created['exception_id']}/revoke",
            json={"write_guard": revoke_preview["write_guard"]},
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(self.client.get(f"/attendance-differences/{self.cycle_id}").json()["rows"], [])

        export_path = Path(self.tmp.name) / "empty-attendance.xlsx"
        exported = self.client.post(
            "/exports/attendance_differences",
            json={"cycle_id": self.cycle_id, "path": str(export_path)},
        )
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(exported.json()["exported_rows"], 0)
        workbook = load_workbook(export_path, read_only=True)
        self.assertEqual(workbook["出勤差异"].max_row, 1)
        workbook.close()

    def test_difference_filters_summary_and_export_share_one_read_only_result(self) -> None:
        self._confirm({
            "employee": "乙",
            "attendance_date": "2026-07-02",
            "exception_type": "临时替班",
            "actual_employee": "丙",
        })
        self._confirm({
            "employee": "甲",
            "attendance_date": "2026-07-02",
            "exception_type": "迟到",
            "actual_time": "22:15",
        })
        before = self._read_only_state()

        report = self.client.get(f"/attendance-differences/{self.cycle_id}").json()
        self.assertEqual(report["conclusion"]["total_differences"], 2)
        self.assertEqual(report["conclusion"]["concentrated_dates"], [{"date": "2026-07-02", "count": 2}])
        self.assertEqual(report["conclusion"]["concentrated_positions"], [{"position_name": POSITION, "count": 2}])
        substitution = next(row for row in report["rows"] if row["exception_type"] == "substitution")
        self.assertEqual(substitution["original_plan"]["position_name"], POSITION)
        self.assertEqual(substitution["actual"]["position_name"], OTHER_POSITION)

        actual_employee_filter = self.client.get(
            f"/attendance-differences/{self.cycle_id}", params={"employee_id": self.charlie}
        ).json()
        self.assertEqual([row["exception_id"] for row in actual_employee_filter["rows"]], [substitution["exception_id"]])
        actual_position_filter = self.client.get(
            f"/attendance-differences/{self.cycle_id}", params={"position_name": OTHER_POSITION}
        ).json()
        self.assertEqual([row["exception_id"] for row in actual_position_filter["rows"]], [substitution["exception_id"]])
        empty_date = self.client.get(
            f"/attendance-differences/{self.cycle_id}",
            params={"date_from": "2026-07-01", "date_to": "2026-07-01"},
        ).json()
        self.assertEqual(empty_date["rows"], [])

        export_path = Path(self.tmp.name) / "attendance-filtered.xlsx"
        exported = self.client.post(
            "/exports/attendance_differences",
            json={
                "cycle_id": self.cycle_id,
                "path": str(export_path),
                "position_name": OTHER_POSITION,
            },
        )
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(exported.json()["conclusion"], actual_position_filter["conclusion"])
        self.assertEqual(exported.json()["exported_rows"], len(actual_position_filter["rows"]))
        workbook = load_workbook(export_path, read_only=True, data_only=True)
        detail_rows = list(workbook["出勤差异"].iter_rows(values_only=True))
        self.assertEqual(len(detail_rows), 2)
        self.assertEqual(detail_rows[1][0], substitution["attendance_date"])
        self.assertEqual(detail_rows[1][6], substitution["exception_type_label"])
        self.assertEqual(detail_rows[1][10], substitution["actual"]["position_name"])
        workbook.close()
        self.assertEqual(before, self._read_only_state())

    def test_difference_detail_repeated_correction_cross_midnight_and_old_publication(self) -> None:
        created = self._confirm({
            "employee": "甲",
            "attendance_date": "2026-07-02",
            "exception_type": "早退",
            "actual_time": "05:20",
        })["rows"][0]
        exception_id = created["exception_id"]
        preview = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{exception_id}/correction-preview",
            json={"actual_time": "05:40", "note": "根据原始凭据改正"},
        ).json()
        corrected = self.client.post(
            f"/attendance-exceptions/{self.cycle_id}/{exception_id}/correct",
            json={
                "changes": {"actual_time": "05:40", "note": "根据原始凭据改正"},
                "write_guard": preview["write_guard"],
            },
        )
        self.assertEqual(corrected.status_code, 200, corrected.text)

        detail = self.client.get(f"/attendance-differences/{self.cycle_id}/{exception_id}").json()
        self.assertEqual(detail["record"]["original_plan"]["shift_name"], "夜班")
        self.assertEqual(detail["record"]["original_plan"]["end_time"], "06:00")
        self.assertEqual(detail["record"]["actual"]["actual_at"], "2026-07-03T05:40:00")
        self.assertIn("07月03日 05:40", detail["record"]["actual"]["summary"])
        self.assertEqual([event["action_label"] for event in detail["change_history"]], ["登记", "改正"])
        self.assertEqual(len(self.client.get(f"/attendance-differences/{self.cycle_id}").json()["rows"]), 1)

        ScheduleService(self.db).manual_adjust(
            self.cycle_id,
            "2026-07-02",
            self.alice,
            self.day_shift,
            reason="建立后来发布的班表",
            operator_name="test",
            position_name=POSITION,
            force=True,
        )
        self._publish()
        historical = self.client.get(f"/attendance-differences/{self.cycle_id}/{exception_id}").json()["record"]
        self.assertEqual(historical["original_plan"]["shift_name"], "夜班")
        self.assertEqual(historical["actual"]["actual_at"], "2026-07-03T05:40:00")


if __name__ == "__main__":
    unittest.main()
