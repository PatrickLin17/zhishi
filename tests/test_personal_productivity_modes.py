from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from local_scheduler.db import Database
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.import_service import ImportService
from local_scheduler.services.master_data_service import MasterDataService
from local_scheduler.services.schedule_service import ScheduleService


POSITION = "热线"


class PersonalProductivityModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp_dir.name) / "scheduler.db")
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_cpd=80)
            repo.upsert_productivity(None, POSITION, 80)
            self.employee_id = repo.upsert_employee(
                {"employee_code": "E001", "name": "张晴", "primary_position": POSITION}
            )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_percent_mode_tracks_position_default_while_fixed_mode_does_not(self) -> None:
        service = MasterDataService(self.db)
        saved, warnings = service.save_personal_productivity(
            [{"employee_code": "E001", "position_name": POSITION, "cpd_mode": "percent", "cpd_percent": 125}]
        )
        self.assertEqual(saved, 1)
        self.assertEqual(warnings, [])

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            self.assertEqual(repo.cpd_for_assignment(self.employee_id, POSITION, "2026-08-04"), 100)
            repo.upsert_position(POSITION, default_cpd=120)
            repo.upsert_productivity(None, POSITION, 120)
            self.assertEqual(repo.cpd_for_assignment(self.employee_id, POSITION, "2026-08-04"), 150)

        row = service.personal_productivity_rows()[0]
        self.assertEqual(row["cpd_mode"], "percent")
        self.assertEqual(row["cpd_percent"], "125")
        self.assertEqual(row["position_default_cpd"], "120")
        self.assertEqual(row["effective_cpd"], "150")

        saved, warnings = service.save_personal_productivity(
            [{"employee_code": "E001", "position_name": POSITION, "cpd_mode": "fixed", "cpd": 88}]
        )
        self.assertEqual(saved, 1)
        self.assertEqual(warnings, [])
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_cpd=160)
            repo.upsert_productivity(None, POSITION, 160)
            self.assertEqual(repo.cpd_for_assignment(self.employee_id, POSITION, "2026-08-04"), 88)

    def test_percent_mode_requires_a_configured_position_default(self) -> None:
        with self.db.session() as conn:
            conn.execute("DELETE FROM productivity WHERE employee_id IS NULL AND position_name = ?", (POSITION,))
            conn.execute("UPDATE position SET default_cpd = NULL WHERE position_name = ?", (POSITION,))

        saved, warnings = MasterDataService(self.db).save_personal_productivity(
            [{"employee_code": "E001", "position_name": POSITION, "cpd_mode": "percent", "cpd_percent": 100}]
        )
        self.assertEqual(saved, 0)
        self.assertTrue(any("没有有效的岗位默认 CPD" in warning for warning in warnings))

    def test_percent_mode_rejects_values_outside_slider_range(self) -> None:
        service = MasterDataService(self.db)
        for percent in (9, 201):
            saved, warnings = service.save_personal_productivity(
                [{"employee_code": "E001", "position_name": POSITION, "cpd_mode": "percent", "cpd_percent": percent}]
            )
            self.assertEqual(saved, 0)
            self.assertTrue(any("10% 到 200%" in warning for warning in warnings))

    def test_unsaved_personal_cpd_draft_does_not_reach_forecast_or_next_schedule_input(self) -> None:
        schedule_day = date(2026, 8, 4)
        master = MasterDataService(self.db)
        schedule = ScheduleService(self.db)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_cpd=100)
            repo.upsert_productivity(None, POSITION, 100)
            repo.upsert_shift({
                "shift_code": "D",
                "name": "白班",
                "start_time": "09:00",
                "end_time": "17:00",
                "position_name": POSITION,
            })
            cycle_id = repo.create_cycle("个人 CPD 边界", schedule_day, schedule_day)
            repo.replace_forecast_intervals(cycle_id, [{
                "forecast_date": schedule_day.isoformat(),
                "start_minute": 540,
                "end_minute": 1020,
                "position_name": POSITION,
                "forecast_volume": 180,
            }])

        saved, warnings = master.save_personal_productivity([{
            "employee_code": "E001",
            "position_name": POSITION,
            "cpd_mode": "fixed",
            "cpd": 40,
        }])
        self.assertEqual((saved, warnings), (1, []))

        def downstream_values() -> tuple[float, int, float]:
            forecast = schedule.forecast_rows(cycle_id)[0]
            with self.db.session() as conn:
                schedule_input = schedule._load_input(ScheduleRepository(conn), cycle_id)
            schedule_cpd = schedule_input.cpd_by_assignment[(self.employee_id, POSITION, schedule_day)]
            return float(forecast["forecast_cpd"]), int(forecast["required_staff"]), schedule_cpd

        unsaved_draft = {
            "employee_code": "E001",
            "position_name": POSITION,
            "cpd_mode": "fixed",
            "cpd": 80,
        }
        self.assertEqual(downstream_values(), (40, 5, 40))

        saved, warnings = master.save_personal_productivity([unsaved_draft])
        self.assertEqual((saved, warnings), (1, []))
        self.assertEqual(downstream_values(), (80, 3, 80))

        restored_default_draft = {
            "employee_code": "E001",
            "position_name": POSITION,
            "cpd_mode": "fixed",
            "cpd": 100,
        }
        self.assertEqual(downstream_values(), (80, 3, 80))
        saved, warnings = master.save_personal_productivity([restored_default_draft])
        self.assertEqual((saved, warnings), (1, []))
        self.assertEqual(downstream_values(), (100, 2, 100))

    def test_productivity_import_keeps_fixed_rows_compatible_and_accepts_percent_rows(self) -> None:
        service = ImportService(self.db)
        fixed = service.save_productivity_rows(
            [{"employee_code": "E001", "position_name": POSITION, "cpd": 88}]
        )
        self.assertEqual(fixed.imported, 1)
        self.assertEqual(fixed.warnings, [])
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT cpd, cpd_mode, cpd_percent FROM productivity WHERE employee_id = ? AND position_name = ?",
                (self.employee_id, POSITION),
            ).fetchone()
            self.assertEqual((row["cpd"], row["cpd_mode"], row["cpd_percent"]), (88.0, "fixed", None))

        percent = service.save_productivity_rows(
            [{"employee_code": "E001", "position_name": POSITION, "cpd_mode": "岗位默认百分比", "cpd_percent": "125%"}]
        )
        self.assertEqual(percent.imported, 1)
        self.assertEqual(percent.warnings, [])
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT cpd, cpd_mode, cpd_percent FROM productivity WHERE employee_id = ? AND position_name = ?",
                (self.employee_id, POSITION),
            ).fetchone()
            self.assertEqual((row["cpd"], row["cpd_mode"], row["cpd_percent"]), (100.0, "percent", 125.0))


class PersonalProductivityMigrationTests(unittest.TestCase):
    def test_existing_productivity_rows_migrate_as_fixed_values(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "legacy.db"
            conn = sqlite3.connect(path)
            conn.execute(
                """
                CREATE TABLE productivity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    employee_id INTEGER,
                    position_name TEXT NOT NULL DEFAULT '',
                    cpd REAL NOT NULL,
                    source TEXT NOT NULL DEFAULT 'manual',
                    effective_from TEXT,
                    effective_to TEXT,
                    notes TEXT NOT NULL DEFAULT '',
                    UNIQUE(employee_id, position_name, effective_from)
                )
                """
            )
            conn.execute("INSERT INTO productivity(employee_id, position_name, cpd) VALUES(NULL, ?, 80)", (POSITION,))
            conn.commit()
            conn.close()

            Database(path).initialize()
            conn = sqlite3.connect(path)
            row = conn.execute("SELECT cpd, cpd_mode, cpd_percent FROM productivity").fetchone()
            conn.close()
            self.assertEqual(row, (80.0, "fixed", None))


if __name__ == "__main__":
    unittest.main()
