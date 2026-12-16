from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.models import Assignment, Conflict, Request
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


class ConflictRootCauseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "scheduler.db")
        self.db.initialize()
        self.start = date(2026, 7, 1)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position("热线", default_minimum_staff=0)
            repo.upsert_position("售后", default_minimum_staff=0)
            self.day_shift = repo.upsert_shift({"shift_code": "D", "name": "白班", "start_time": "09:00", "end_time": "18:00", "position_name": "热线", "is_work_shift": 1})
            self.late_shift = repo.upsert_shift({"shift_code": "L", "name": "晚班", "start_time": "14:00", "end_time": "23:00", "position_name": "热线", "is_work_shift": 1})
            self.early_shift = repo.upsert_shift({"shift_code": "E", "name": "早班", "start_time": "08:00", "end_time": "17:00", "position_name": "热线", "is_work_shift": 1})
            self.e1 = repo.upsert_employee({"employee_code": "E1", "name": "甲", "primary_position": "热线"})
            self.e2 = repo.upsert_employee({"employee_code": "E2", "name": "乙", "primary_position": "售后"})
            self.cycle_id = repo.create_cycle("根因分析", self.start, self.start + timedelta(days=1))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _conflicts(self) -> list[dict]:
        return ScheduleService(self.db).validate_cycle(self.cycle_id)

    def _first(self, conflict_type: str) -> dict:
        return next(row for row in self._conflicts() if row["conflict_type"] == conflict_type)

    def test_staffing_shortage_root_cause(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_demand(self.cycle_id, self.start, self.day_shift, "热线", 2)
            conn.execute("UPDATE employee SET status = 'inactive' WHERE id = ?", (self.e2,))
            repo.replace_auto_schedule(
                self.cycle_id,
                [Assignment(date=self.start, employee_id=self.e1, shift_id=self.day_shift, position_name="热线")],
                [],
            )
        conflict = self._first("demand_shortage")
        self.assertEqual(conflict["root_cause_category"], "staffing_shortage")
        self.assertEqual(conflict["required_count"], 2)
        self.assertEqual(conflict["assigned_count"], 1)
        self.assertEqual(conflict["gap_count"], 1)
        self.assertEqual(conflict["metadata"]["root_cause_category"], "staffing_shortage")
        self.assertTrue(conflict["repair_options"])

    def test_skill_shortage_root_cause(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_demand(self.cycle_id, self.start, self.day_shift, "热线", 1)
            conn.execute("UPDATE employee SET primary_position = '售后' WHERE id IN (?, ?)", (self.e1, self.e2))
        conflict = self._first("demand_shortage")
        self.assertEqual(conflict["root_cause_category"], "skill_shortage")
        self.assertEqual(conflict["metadata"]["root_cause_category"], "skill_shortage")
        self.assertTrue(any(item["reason_code"] == "position_mismatch" for item in conflict["excluded_candidates"]))

    def test_request_conflict_root_cause(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_demand(self.cycle_id, self.start, self.day_shift, "热线", 1)
            repo.add_requests(self.cycle_id, [Request(employee_id=self.e1, request_date=self.start, request_type="leave", leave_type="年假")])
        conflict = self._first("demand_shortage")
        self.assertEqual(conflict["root_cause_category"], "request_conflict")
        self.assertEqual(conflict["metadata"]["root_cause_category"], "request_conflict")
        self.assertTrue(any(item["reason_code"] == "leave_or_unavailable" for item in conflict["excluded_candidates"]))

    def test_locked_assignment_root_cause(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_demand(self.cycle_id, self.start, self.day_shift, "热线", 1)
            repo.replace_auto_schedule(
                self.cycle_id,
                [Assignment(date=self.start, employee_id=self.e1, shift_id=self.late_shift, position_name="热线")],
                [],
            )
            repo.set_assignment_lock(self.cycle_id, self.start, self.e1, True, "固定晚班")
        conflict = self._first("demand_shortage")
        self.assertEqual(conflict["root_cause_category"], "locked_assignment")
        self.assertEqual(conflict["metadata"]["root_cause_category"], "locked_assignment")
        self.assertTrue(any(item["reason_code"] == "locked_other_shift" for item in conflict["excluded_candidates"]))

    def test_rest_rule_root_cause(self) -> None:
        next_day = self.start + timedelta(days=1)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_demand(self.cycle_id, next_day, self.early_shift, "热线", 1)
            repo.replace_auto_schedule(
                self.cycle_id,
                [Assignment(date=self.start, employee_id=self.e1, shift_id=self.late_shift, position_name="热线")],
                [],
            )
        conflict = self._first("demand_shortage")
        self.assertEqual(conflict["root_cause_category"], "rest_rule")
        self.assertTrue(any(item["reason_code"] == "rest_interval" for item in conflict["excluded_candidates"]))

    def test_conflict_keeps_generation_name_after_employee_rename(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.insert_conflicts(
                self.cycle_id,
                [
                    Conflict(
                        date=self.start,
                        employee_id=self.e1,
                        shift_id=self.day_shift,
                        conflict_type="consecutive_work",
                        severity="error",
                        message="甲连续工作7天。",
                    )
                ],
            )
            repo.upsert_employee({"employee_code": "E1", "name": "甲-新姓名", "primary_position": "热线"})

        conflict = ScheduleService(self.db).conflict_rows(self.cycle_id)[0]
        self.assertEqual(conflict["employee_name"], "甲")
        self.assertEqual(conflict["current_employee_name"], "甲-新姓名")
        self.assertEqual(conflict["message"], "甲连续工作7天。")
        self.assertEqual(conflict["metadata"]["employee_name_snapshot"], "甲")


if __name__ == "__main__":
    unittest.main()
