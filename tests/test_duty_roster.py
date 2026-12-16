from __future__ import annotations

import tempfile
import unittest
import sys
from datetime import date
from pathlib import Path

from openpyxl import load_workbook
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.exports.excel_exporter import ExcelExporter
from local_scheduler.models import Assignment
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.duty_roster_service import DutyRosterService
from local_scheduler.services.schedule_service import ScheduleService


class DutyRosterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "scheduler.db")
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            self.cycle_id = repo.create_cycle("值班测试", "2026-07-01", "2026-07-03")
            conn.executemany("INSERT INTO employee(employee_code, name, primary_position, status) VALUES(?, ?, ?, 'active')", [("E01", "甲", "客服"), ("E02", "乙", "客服")])
            conn.execute("INSERT INTO shift(shift_code, name, start_time, end_time, position_name, is_work_shift) VALUES('D', '白班', '08:00', '18:00', '客服', 1)")
            shift = repo.list_shifts(work_only=True)[0]
            employee_ids = [employee.id for employee in repo.list_employees(active_only=True)]
            repo.replace_auto_schedule(self.cycle_id, [
                Assignment(date=date(2026, 7, day), employee_id=employee_ids[(day - 1) % 2], shift_id=shift.id, position_name="客服")
                for day in range(1, 4)
            ], [])
        self.service = DutyRosterService(self.db)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _plan(self, **overrides) -> dict:
        payload = {"name": "白班值守", "task_groups": ["客服"], "window_start": "09:00", "window_end": "17:00", "max_people_per_cell": 1, "name_separator": "、", "role_name": "Back up", "prefer_even": True, "max_consecutive_days": 2}
        payload.update(overrides)
        return self.service.create_plan(self.cycle_id, payload)

    def _cover_all_employees(self) -> list[int]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            conn.execute("INSERT INTO employee(employee_code, name, primary_position, status) VALUES('E03', '丙', '客服', 'active')")
            shift = repo.list_shifts(work_only=True)[0]
            employee_ids = [employee.id for employee in repo.list_employees(active_only=True)]
            repo.replace_auto_schedule(self.cycle_id, [
                Assignment(date=date(2026, 7, day), employee_id=employee_id, shift_id=shift.id, position_name="客服")
                for day in range(1, 4)
                for employee_id in employee_ids
            ], [])
        return employee_ids

    def test_preview_uses_only_covering_formal_shift_and_keeps_schedule_unchanged(self) -> None:
        plan = self._plan()
        result = self.service.preview(self.cycle_id, plan["id"])
        self.assertEqual(3, len(result["assignments"]))
        self.assertTrue(all(row["role_name"] == "Back up" for row in result["assignments"]))
        with self.db.session() as conn:
            self.assertEqual(3, len(ScheduleRepository(conn).list_schedule_rows(self.cycle_id)))

    def test_limit_separator_and_exclusion_are_reflected_in_matrix(self) -> None:
        plan = self._plan(max_people_per_cell=2, name_separator=" | ", exclusions=[{"employee_id": 1, "start_date": "2026-07-01", "end_date": "2026-07-01"}])
        plan = self.service.update_plan(self.cycle_id, plan["id"], {**plan, "exclusions": [{"employee_id": 1, "start_date": "2026-07-01", "end_date": "2026-07-01"}]})
        result = self.service.preview(self.cycle_id, plan["id"])
        first = result["matrix"][0]["cells"][0]
        self.assertLessEqual(len(first["assignments"]), 2)
        self.assertNotIn("甲", first["names"])

    def test_window_must_be_fully_covered_by_the_formal_shift(self) -> None:
        plan = self._plan(window_start="07:00", window_end="17:00")
        result = self.service.preview(self.cycle_id, plan["id"])
        self.assertEqual([], result["assignments"])
        self.assertEqual(3, len(result["preview_gaps"]))

    def test_consecutive_tolerance_and_saved_slot_settings(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            shift = repo.list_shifts(work_only=True)[0]
            first_employee = repo.list_employees(active_only=True)[0]
            repo.replace_auto_schedule(self.cycle_id, [
                Assignment(date=date(2026, 7, day), employee_id=first_employee.id, shift_id=shift.id, position_name="客服")
                for day in range(1, 4)
            ], [])
        plan = self._plan(max_consecutive_days=2, name_separator=" | ")
        result = self.service.preview(self.cycle_id, plan["id"])
        self.assertEqual(2, len(result["assignments"]))
        self.assertEqual(1, result["preview_gaps"][-1]["gap"])
        reopened = DutyRosterService(self.db).get_plan(self.cycle_id, plan["id"])
        self.assertEqual(" | ", reopened["slots"][0]["name_separator"])
        self.assertEqual(2, reopened["slots"][0]["max_consecutive_days"])

    def test_display_options_persist_and_drive_excel_headers(self) -> None:
        plan = self._plan(display_options={
            "date_format": "month_day_weekday",
            "date_colors": {"2026-07-02": "#267a6a", "not-a-date": "#ffffff", "2026-07-03": "invalid"},
        })
        self.service.preview(self.cycle_id, plan["id"])

        reopened = DutyRosterService(Database(self.db.path)).get_plan(self.cycle_id, plan["id"])
        self.assertEqual("month_day_weekday", reopened["display_options"]["date_format"])
        self.assertEqual({"2026-07-02": "#267A6A"}, reopened["display_options"]["date_colors"])

        output = Path(self.tmp.name) / "duty-display.xlsx"
        ExcelExporter(Database(self.db.path)).export_duty_roster(self.cycle_id, plan["id"], output)
        workbook = load_workbook(output)
        sheet = workbook["值班表"]
        self.assertEqual("7月2日 周四", sheet.cell(1, 4).value)
        self.assertEqual("267A6A", sheet.cell(1, 4).fill.fgColor.rgb[-6:])

    def test_lock_stale_and_export(self) -> None:
        plan = self._plan()
        result = self.service.preview(self.cycle_id, plan["id"])
        first = result["assignments"][0]
        locked = self.service.set_lock(self.cycle_id, plan["id"], first["slot_id"], first["duty_date"], first["employee_id"], True)
        self.assertTrue(next(row for row in locked["assignments"] if row["employee_id"] == first["employee_id"])["is_locked"])
        published = self.service.publish(self.cycle_id, plan["id"])
        self.assertEqual("published", published["status"])
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "test_change")
        stale = self.service.get_plan(self.cycle_id, plan["id"])
        self.assertTrue(stale["is_stale"])
        output = Path(self.tmp.name) / "duty.xlsx"
        ExcelExporter(self.db).export_duty_roster(self.cycle_id, plan["id"], output)
        self.assertTrue(output.exists())

    def test_manual_add_remove_replace_and_locked_regeneration_are_atomic(self) -> None:
        self._cover_all_employees()
        plan = self._plan(max_people_per_cell=1, max_consecutive_days=0)
        preview = self.service.preview(self.cycle_id, plan["id"])
        slot = preview["matrix"][0]
        cell = slot["cells"][0]
        original = cell["assignments"][0]
        replacement = cell["candidates"][0]
        base_version_id = preview["base_version_id"]

        replaced = self.service.edit_assignment(self.cycle_id, plan["id"], {
            "action": "replace",
            "slot_id": slot["id"],
            "duty_date": cell["date"],
            "employee_id": original["employee_id"],
            "replacement_employee_id": replacement["employee_id"],
            "base_version_id": base_version_id,
        })
        replaced_cell = replaced["matrix"][0]["cells"][0]
        self.assertEqual([replacement["employee_id"]], [row["employee_id"] for row in replaced_cell["assignments"]])
        self.assertEqual("manual", replaced_cell["assignments"][0]["source"])
        self.assertEqual("draft", replaced["status"])

        locked = self.service.set_lock(
            self.cycle_id, plan["id"], slot["id"], cell["date"], replacement["employee_id"], True, base_version_id,
        )
        updated = self.service.update_plan(self.cycle_id, plan["id"], {
            **locked,
            "slots": [
                {**locked["slots"][0], "task_group_name": "日间值班"},
                {
                    "task_group_name": "夜间值班",
                    "eligible_positions": [],
                    "window_start": "09:00",
                    "window_end": "18:00",
                    "role_name": "值班",
                    "max_people_per_cell": 1,
                    "name_separator": " / ",
                    "max_consecutive_days": 0,
                },
            ],
        })
        self.assertEqual(slot["id"], updated["slots"][0]["id"])
        regenerated = self.service.preview(self.cycle_id, plan["id"])
        preserved = regenerated["matrix"][0]["cells"][0]["assignments"][0]
        self.assertEqual(replacement["employee_id"], preserved["employee_id"])
        self.assertTrue(preserved["is_locked"])
        with self.assertRaisesRegex(ValueError, "已锁定"):
            self.service.edit_assignment(self.cycle_id, plan["id"], {
                "action": "remove", "slot_id": slot["id"], "duty_date": cell["date"],
                "employee_id": replacement["employee_id"], "base_version_id": base_version_id,
            })

        unlocked = self.service.set_lock(
            self.cycle_id, plan["id"], slot["id"], cell["date"], replacement["employee_id"], False, base_version_id,
        )
        removed = self.service.edit_assignment(self.cycle_id, plan["id"], {
            "action": "remove", "slot_id": slot["id"], "duty_date": cell["date"],
            "employee_id": replacement["employee_id"], "base_version_id": base_version_id,
        })
        self.assertEqual([], removed["matrix"][0]["cells"][0]["assignments"])
        candidate = removed["matrix"][0]["cells"][0]["candidates"][0]
        added = self.service.edit_assignment(self.cycle_id, plan["id"], {
            "action": "add", "slot_id": slot["id"], "duty_date": cell["date"],
            "employee_id": candidate["employee_id"], "base_version_id": base_version_id,
        })
        self.assertEqual(candidate["employee_id"], added["matrix"][0]["cells"][0]["assignments"][0]["employee_id"])
        with self.db.session() as conn:
            actions = [row["action"] for row in conn.execute(
                "SELECT action FROM duty_roster_change_log WHERE plan_id = ? ORDER BY id", (plan["id"],),
            ).fetchall()]
        self.assertIn("assignment_replaced", actions)
        self.assertIn("assignment_removed", actions)
        self.assertIn("assignment_added", actions)
        self.assertTrue(unlocked)

    def test_manual_edit_rejects_duplicate_limit_exclusion_ineligible_and_stale(self) -> None:
        employee_ids = self._cover_all_employees()
        plan = self._plan(max_people_per_cell=2, max_consecutive_days=0)
        preview = self.service.preview(self.cycle_id, plan["id"])
        slot = preview["matrix"][0]
        cell = slot["cells"][0]
        base_version_id = preview["base_version_id"]
        first = cell["assignments"][0]

        with self.assertRaisesRegex(ValueError, "重复安排"):
            self.service.edit_assignment(self.cycle_id, plan["id"], {
                "action": "add", "slot_id": slot["id"], "duty_date": cell["date"],
                "employee_id": first["employee_id"], "base_version_id": base_version_id,
            })
        with self.assertRaisesRegex(ValueError, "人数上限"):
            self.service.edit_assignment(self.cycle_id, plan["id"], {
                "action": "add", "slot_id": slot["id"], "duty_date": cell["date"],
                "employee_id": employee_ids[2], "base_version_id": base_version_id,
            })

        one_person = self._plan(max_people_per_cell=1, max_consecutive_days=0, exclusions=[{
            "employee_id": employee_ids[2], "start_date": "2026-07-01", "end_date": "2026-07-01",
        }])
        one_person = self.service.update_plan(self.cycle_id, one_person["id"], {**one_person, "max_people_per_cell": 1, "max_consecutive_days": 0, "exclusions": [{
            "employee_id": employee_ids[2], "start_date": "2026-07-01", "end_date": "2026-07-01", "reason": "专项排除",
        }]})
        one_preview = self.service.preview(self.cycle_id, one_person["id"])
        one_slot = one_preview["matrix"][0]
        one_cell = one_slot["cells"][0]
        with self.assertRaisesRegex(ValueError, "不符合"):
            self.service.edit_assignment(self.cycle_id, one_person["id"], {
                "action": "replace", "slot_id": one_slot["id"], "duty_date": one_cell["date"],
                "employee_id": one_cell["assignments"][0]["employee_id"],
                "replacement_employee_id": employee_ids[2], "base_version_id": one_preview["base_version_id"],
            })

        before = [row["employee_id"] for row in one_cell["assignments"]]
        ScheduleService(self.db).create_version_from_current(self.cycle_id, "manual_edit_stale")
        with self.assertRaisesRegex(ValueError, "正式班表版本已经变化"):
            self.service.edit_assignment(self.cycle_id, one_person["id"], {
                "action": "remove", "slot_id": one_slot["id"], "duty_date": one_cell["date"],
                "employee_id": before[0], "base_version_id": one_preview["base_version_id"],
            })
        self.assertEqual(before, [row["employee_id"] for row in self.service.get_plan(self.cycle_id, one_person["id"])["matrix"][0]["cells"][0]["assignments"]])

    def test_api_preview_and_detail_chain(self) -> None:
        plan = self._plan()
        client = TestClient(create_app(self.db.path))
        preview = client.post(f"/schedule/{self.cycle_id}/duty-rosters/{plan['id']}/preview")
        self.assertEqual(200, preview.status_code)
        detail = client.get(f"/schedule/{self.cycle_id}/duty-rosters/{plan['id']}")
        self.assertEqual(200, detail.status_code)
        self.assertEqual(1, len(detail.json()["slots"]))

    def test_api_manual_assignment_edit_chain(self) -> None:
        self._cover_all_employees()
        plan = self._plan(max_people_per_cell=1, max_consecutive_days=0)
        client = TestClient(create_app(self.db.path))
        preview = client.post(f"/schedule/{self.cycle_id}/duty-rosters/{plan['id']}/preview").json()
        slot = preview["matrix"][0]
        cell = slot["cells"][0]
        response = client.post(f"/schedule/{self.cycle_id}/duty-rosters/{plan['id']}/assignments/edit", json={
            "action": "replace",
            "slot_id": slot["id"],
            "duty_date": cell["date"],
            "employee_id": cell["assignments"][0]["employee_id"],
            "replacement_employee_id": cell["candidates"][0]["employee_id"],
            "base_version_id": preview["base_version_id"],
        })
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("manual", response.json()["matrix"][0]["cells"][0]["assignments"][0]["source"])


if __name__ == "__main__":
    unittest.main()
