from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.models import Assignment
from local_scheduler.repositories import AppRepository, ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService
from local_scheduler.staffing_policy import expected_weekly_rest_days, weekly_rest_eligible_days


POSITION = "客服"


class StaffingPolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.holiday = date(2026, 10, 1)
        self.normal_day = date(2026, 10, 2)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            self.shift_id = repo.upsert_shift(
                {
                    "shift_code": "D",
                    "name": "白班",
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "position_name": POSITION,
                    "paid_hours": 8,
                }
            )
            repo.save_position_shift_staffing_rows(
                [{"position_name": POSITION, "shift_id": self.shift_id, "minimum_staff": 2, "maximum_staff": 4, "is_active": True}]
            )
            self.employee_ids = [
                repo.upsert_employee({"employee_code": f"E{index}", "name": f"员工{index}", "primary_position": POSITION})
                for index in range(1, 5)
            ]
            self.cycle_id = repo.create_cycle("策略测试", self.holiday, self.normal_day)
            repo.upsert_demand(self.cycle_id, self.holiday, self.shift_id, POSITION, 1, maximum_staff=4, buffer_staff=1)
            repo.upsert_demand(self.cycle_id, self.normal_day, self.shift_id, POSITION, 1, maximum_staff=4, buffer_staff=0)
            AppRepository(conn).save_staffing_policy(
                [{"holiday_date": self.holiday.isoformat(), "holiday_name": "国庆", "day_type": "holiday", "staffing_mode": "normal"}],
            )
        self.service = ScheduleService(self.db)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _snapshot(self, strategy: str) -> dict:
        with self.db.session() as conn:
            return self.service.staffing_policy_snapshot(ScheduleRepository(conn), strategy)

    def _set_current_policy(self, snapshot: dict) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_schedule_run_config(self.cycle_id, {}, {}, policy_snapshot=snapshot)

    def _seed_schedule(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).replace_auto_schedule(
                self.cycle_id,
                [
                    Assignment(self.holiday, self.employee_ids[0], self.shift_id, POSITION),
                    Assignment(self.holiday, self.employee_ids[1], self.shift_id, POSITION),
                    Assignment(self.normal_day, self.employee_ids[2], self.shift_id, POSITION),
                ],
                [],
            )

    def test_three_strategies_apply_only_the_requested_buffer(self) -> None:
        expected_targets = {"cost_control": 1, "balanced": 2, "service_guarantee": 2}
        for strategy, expected_target in expected_targets.items():
            with self.subTest(strategy=strategy), self.db.session() as conn:
                data = self.service._load_input(
                    ScheduleRepository(conn),
                    self.cycle_id,
                    policy_snapshot=self._snapshot(strategy),
                )
                holiday_demand = next(demand for demand in data.demands if demand.date == self.holiday)
                self.assertEqual(holiday_demand.minimum_staff, 1)
                self.assertEqual(holiday_demand.buffer_staff, 1)
                self.assertEqual(holiday_demand.target_staff, expected_target)

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_demand(self.cycle_id, self.holiday, self.shift_id, POSITION, 1, maximum_staff=5, buffer_staff=3)
            data = self.service._load_input(repo, self.cycle_id, policy_snapshot=self._snapshot("balanced"))
            self.assertEqual(next(demand for demand in data.demands if demand.date == self.holiday).target_staff, 3)
            data = self.service._load_input(repo, self.cycle_id, policy_snapshot=self._snapshot("service_guarantee"))
            self.assertEqual(next(demand for demand in data.demands if demand.date == self.holiday).target_staff, 4)

    def test_buffer_only_demand_is_loaded_into_the_selected_strategy_target(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            saved = repo.save_demand_rows(
                self.cycle_id,
                [
                    {
                        "demand_date": self.normal_day.isoformat(),
                        "shift_name": "白班",
                        "position_name": "缓冲专用岗位",
                        "minimum_staff": 0,
                        "buffer_staff": 2,
                    }
                ],
            )
            self.assertEqual(saved, 1)
            data = self.service._load_input(repo, self.cycle_id, policy_snapshot=self._snapshot("balanced"))
        demand = next(demand for demand in data.demands if demand.position_name == "缓冲专用岗位")
        self.assertEqual(demand.minimum_staff, 0)
        self.assertEqual(demand.buffer_staff, 2)
        self.assertEqual(demand.target_staff, 1)

    def test_demand_rows_show_one_effective_source_without_adding_defaults(self) -> None:
        adjustment_day = date(2026, 10, 3)
        default_day = date(2026, 10, 4)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle_id = repo.create_cycle("人数来源", adjustment_day, default_day)
            repo.upsert_demand(cycle_id, adjustment_day, self.shift_id, POSITION, 3, maximum_staff=5, source="manual")

        rows = self.service.demand_rows(cycle_id)
        self.assertEqual(len(rows), 2)
        adjustment = next(row for row in rows if row["demand_date"] == adjustment_day.isoformat())
        default = next(row for row in rows if row["demand_date"] == default_day.isoformat())
        self.assertEqual((adjustment["staffing_source"], adjustment["minimum_staff"], adjustment["maximum_staff"]), ("period_adjustment", 3, 5))
        self.assertEqual((default["staffing_source"], default["minimum_staff"], default["maximum_staff"]), ("position_default", 2, 4))

        self.assertEqual(self.service.save_demands(cycle_id, [default]), 0)
        with self.db.session() as conn:
            self.assertEqual(len(ScheduleRepository(conn).list_demand_rows(cycle_id)), 1)

    def test_scorecard_reports_work_volume_without_money_fields(self) -> None:
        self._set_current_policy(self._snapshot("service_guarantee"))
        self._seed_schedule()
        score = self.service.scorecard(self.cycle_id)

        self.assertEqual(score["staffing_policy"]["strategy"], "service_guarantee")
        self.assertEqual(score["buffer_staff_planned"], 1)
        self.assertEqual(score["buffer_staff_actual"], 1)
        self.assertEqual(score["buffer_staff_unmet"], 0)
        self.assertEqual(score["scheduled_paid_hours"], 24)
        self.assertEqual(score["scheduled_assignment_count"], 3)
        self.assertEqual(score["metrics"]["holiday_assignment_count"], 2)
        self.assertNotIn("estimated_total_cost", score)

    def test_holiday_staffing_mode_overrides_run_strategy_but_makeup_day_does_not(self) -> None:
        cases = [
            ("holiday", "minimum", "service_guarantee", 1),
            ("holiday", "buffer", "cost_control", 2),
            ("makeup_workday", "buffer", "cost_control", 1),
        ]
        for day_type, staffing_mode, strategy, expected_target in cases:
            with self.subTest(day_type=day_type, staffing_mode=staffing_mode, strategy=strategy), self.db.session() as conn:
                AppRepository(conn).save_staffing_policy(
                    [{"holiday_date": self.holiday.isoformat(), "holiday_name": "日期规则", "day_type": day_type, "staffing_mode": staffing_mode}]
                )
                snapshot = self.service.staffing_policy_snapshot(ScheduleRepository(conn), strategy)
                data = self.service._load_input(ScheduleRepository(conn), self.cycle_id, policy_snapshot=snapshot)
                holiday_demand = next(demand for demand in data.demands if demand.date == self.holiday)
                self.assertEqual(holiday_demand.target_staff, expected_target)

    def test_holiday_off_does_not_replace_weekly_rest_and_makeup_day_stays_eligible(self) -> None:
        week = [self.holiday + timedelta(days=offset) for offset in range(7)]
        policy = {
            "holidays": [
                {"holiday_date": week[0].isoformat(), "holiday_name": "法定休假", "day_type": "holiday", "staffing_mode": "normal"},
                {"holiday_date": week[5].isoformat(), "holiday_name": "周六补班", "day_type": "makeup_workday", "staffing_mode": "normal"},
            ]
        }
        eligible = weekly_rest_eligible_days(week, policy)
        self.assertNotIn(week[0], eligible)
        self.assertIn(week[5], eligible)
        self.assertEqual(expected_weekly_rest_days(2, len(eligible), len(week)), 2)
        tail = weekly_rest_eligible_days(week[:6], policy)
        self.assertEqual(expected_weekly_rest_days(2, len(tail), 6), 2)

    def test_auto_schedule_uses_each_strategy_target(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).upsert_demand(
                self.cycle_id,
                self.holiday,
                self.shift_id,
                POSITION,
                1,
                maximum_staff=4,
                buffer_staff=3,
            )
        for strategy, expected_holiday_count in {"cost_control": 1, "balanced": 3, "service_guarantee": 4}.items():
            with self.subTest(strategy=strategy):
                result = self.service.auto_schedule(self.cycle_id, staffing_strategy=strategy)
                self.assertIn(result.status, {"optimal", "feasible"})
                with self.db.session() as conn:
                    holiday_count = sum(
                        1
                        for row in ScheduleRepository(conn).list_schedule_rows(self.cycle_id)
                        if str(row["schedule_date"]) == self.holiday.isoformat() and row["shift_id"] == self.shift_id
                    )
                self.assertEqual(holiday_count, expected_holiday_count)

    def test_version_and_current_scorecard_do_not_drift_after_settings_change(self) -> None:
        self._set_current_policy(self._snapshot("service_guarantee"))
        self._seed_schedule()
        before = self.service.scorecard(self.cycle_id)
        version = self.service.create_version_from_current(self.cycle_id, "manual_adjust", note="保存策略快照")

        with self.db.session() as conn:
            AppRepository(conn).save_staffing_policy(
                [{"holiday_date": self.holiday.isoformat(), "holiday_name": "国庆", "day_type": "holiday", "staffing_mode": "minimum"}],
            )
            saved = ScheduleRepository(conn).get_schedule_version(self.cycle_id, version["version_id"])
        self.assertEqual(saved["policy_snapshot"]["holidays"][0]["staffing_mode"], "normal")
        self.assertEqual(saved["score_snapshot"]["scheduled_paid_hours"], 24)
        self.assertEqual(self.service.scorecard(self.cycle_id)["staffing_policy"], before["staffing_policy"])

    def test_adjustment_and_local_reschedule_reuse_frozen_policy_after_settings_change(self) -> None:
        with self.db.session() as conn:
            ScheduleRepository(conn).upsert_demand(
                self.cycle_id,
                self.holiday,
                self.shift_id,
                POSITION,
                1,
                maximum_staff=4,
                buffer_staff=2,
            )
        result = self.service.auto_schedule(self.cycle_id, staffing_strategy="service_guarantee")
        self.assertIn(result.status, {"optimal", "feasible"})

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            run_config = repo.get_schedule_run_config(self.cycle_id) or {}
            self.assertEqual(run_config["policy_snapshot"]["strategy"], "service_guarantee")
            schedule_rows = [dict(row) for row in repo.list_schedule_rows(self.cycle_id)]
            normal_row = next(row for row in schedule_rows if str(row["schedule_date"]) == self.normal_day.isoformat())
            replacement_employee_id = next(employee_id for employee_id in self.employee_ids if employee_id != normal_row["employee_id"])
            AppRepository(conn).save_staffing_policy(
                [{"holiday_date": self.holiday.isoformat(), "holiday_name": "国庆", "day_type": "holiday", "staffing_mode": "minimum"}],
            )

        manual_body = {
            "schedule_date": self.normal_day.isoformat(),
            "employee_id": replacement_employee_id,
            "shift_id": self.shift_id,
            "current_employee_id": normal_row["employee_id"],
            "position_name": POSITION,
        }
        original_load_input = self.service._load_input

        def capture_loaded_policy(*args, **kwargs):
            data = original_load_input(*args, **kwargs)
            holiday_demand = next(demand for demand in data.demands if demand.date == self.holiday)
            captured_policies.append((dict(data.staffing_policy), holiday_demand.target_staff))
            return data

        def assert_frozen_policy(captured: list[tuple[dict, int]]) -> None:
            self.assertTrue(captured)
            for policy, holiday_target in captured:
                self.assertEqual(policy["strategy"], "service_guarantee")
                self.assertEqual(policy["holidays"][0]["staffing_mode"], "normal")
                self.assertEqual(holiday_target, 3)

        captured_policies: list[tuple[dict, int]] = []
        with patch.object(self.service, "_load_input", side_effect=capture_loaded_policy):
            self.service.preview_manual_adjust(self.cycle_id, manual_body)
        assert_frozen_policy(captured_policies)

        captured_policies = []
        with patch.object(self.service, "_load_input", side_effect=capture_loaded_policy):
            applied = self.service.apply_manual_adjust(self.cycle_id, manual_body)
        assert_frozen_policy(captured_policies)
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["scorecard"]["staffing_policy"]["strategy"], "service_guarantee")
        self.assertGreater(applied["scorecard"]["scheduled_paid_hours"], 0)

        local_body = {
            "date_range": {"start_date": self.holiday.isoformat(), "end_date": self.holiday.isoformat()},
            "employee_ids": [replacement_employee_id],
            "preserve_manual_adjustments": False,
            "objective_mode": "coverage_first",
        }
        captured_policies = []
        with patch.object(self.service, "_load_input", side_effect=capture_loaded_policy):
            self.service.local_reschedule_preview(self.cycle_id, local_body)
        assert_frozen_policy(captured_policies)

        captured_policies = []
        with patch.object(self.service, "_load_input", side_effect=capture_loaded_policy):
            local_applied = self.service.apply_local_reschedule(self.cycle_id, local_body)
        assert_frozen_policy(captured_policies)
        self.assertEqual(local_applied["scorecard"]["staffing_policy"]["strategy"], "service_guarantee")
        self.assertGreater(local_applied["scorecard"]["scheduled_paid_hours"], 0)

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.replace_schedule_run_config(self.cycle_id, {}, {}, policy_snapshot={})
            legacy_data = self.service._load_input(repo, self.cycle_id)
        current_holiday_demand = next(demand for demand in legacy_data.demands if demand.date == self.holiday)
        self.assertEqual(legacy_data.staffing_policy["strategy"], "balanced")
        self.assertEqual(legacy_data.staffing_policy["holidays"][0]["staffing_mode"], "minimum")
        self.assertEqual(current_holiday_demand.target_staff, 1)

    def test_policy_and_buffer_validation_are_business_readable(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            with self.assertRaisesRegex(ValueError, "缓冲人数"):
                repo.upsert_demand(self.cycle_id, self.holiday, self.shift_id, POSITION, 1, maximum_staff=2, buffer_staff=2)
            settings = AppRepository(conn).save_staffing_policy(
                [{"holiday_date": "2026-10-03", "holiday_name": "默认安排"}],
            )
            self.assertEqual(settings["holidays"][0]["staffing_mode"], "normal")
            with self.assertRaisesRegex(ValueError, "日期类型"):
                AppRepository(conn).save_staffing_policy([{"holiday_date": "2026-10-03", "holiday_name": "无效", "day_type": "weekend"}])
            with self.assertRaisesRegex(ValueError, "人数倾向"):
                AppRepository(conn).save_staffing_policy([{"holiday_date": "2026-10-03", "holiday_name": "无效", "staffing_mode": "unknown"}])

    def test_api_exposes_settings_and_rejects_invalid_strategy(self) -> None:
        with TestClient(create_app(self.db_path)) as client:
            response = client.get("/staffing-policy")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(set(response.json()), {"holidays"})
            self.assertEqual(response.json()["holidays"][0]["day_type"], "holiday")
            invalid = client.post(f"/schedule/{self.cycle_id}/run", json={"staffing_strategy": "unknown"})
            self.assertEqual(invalid.status_code, 400)
            self.assertIn("人力策略", invalid.json()["detail"])


class StaffingPolicyMigrationTest(unittest.TestCase):
    def test_legacy_database_gains_buffer_and_policy_snapshot_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(path)
            try:
                conn.executescript(
                    """
                    CREATE TABLE demand_forecast (
                        id INTEGER PRIMARY KEY,
                        cycle_id INTEGER NOT NULL,
                        demand_date TEXT NOT NULL,
                        shift_id INTEGER NOT NULL,
                        position_name TEXT NOT NULL DEFAULT '',
                        minimum_staff INTEGER NOT NULL DEFAULT 0,
                        maximum_staff INTEGER,
                        forecast_volume REAL,
                        forecast_hour TEXT,
                        source TEXT NOT NULL DEFAULT 'manual',
                        notes TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE forecast_interval (
                        id INTEGER PRIMARY KEY,
                        cycle_id INTEGER NOT NULL,
                        forecast_date TEXT NOT NULL,
                        start_minute INTEGER NOT NULL,
                        end_minute INTEGER NOT NULL,
                        position_name TEXT NOT NULL DEFAULT '',
                        forecast_volume REAL NOT NULL,
                        source TEXT NOT NULL DEFAULT 'forecast_interval',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE schedule_version (
                        version_id INTEGER PRIMARY KEY,
                        cycle_id INTEGER NOT NULL,
                        version_name TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        created_by_action TEXT NOT NULL,
                        base_version_id INTEGER,
                        rule_template_json TEXT NOT NULL DEFAULT '{}',
                        score_snapshot_json TEXT NOT NULL DEFAULT '{}',
                        conflict_snapshot_json TEXT NOT NULL DEFAULT '[]',
                        fairness_snapshot_json TEXT NOT NULL DEFAULT '[]',
                        note TEXT NOT NULL DEFAULT '',
                        is_current INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE schedule_run_config (
                        cycle_id INTEGER PRIMARY KEY,
                        template_id TEXT NOT NULL DEFAULT 'balanced',
                        template_name TEXT NOT NULL DEFAULT '平衡模式',
                        template_snapshot_json TEXT NOT NULL DEFAULT '{}',
                        rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE schedule_run_history (
                        id INTEGER PRIMARY KEY,
                        cycle_id INTEGER NOT NULL,
                        template_id TEXT NOT NULL DEFAULT 'balanced',
                        template_name TEXT NOT NULL DEFAULT '平衡模式',
                        template_snapshot_json TEXT NOT NULL DEFAULT '{}',
                        rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE local_holiday (
                        id INTEGER PRIMARY KEY,
                        holiday_date TEXT NOT NULL UNIQUE,
                        holiday_name TEXT NOT NULL,
                        multiplier REAL NOT NULL DEFAULT 3,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

            db = Database(path)
            db.initialize()
            with db.session() as migrated:
                demand_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(demand_forecast)")}
                forecast_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(forecast_interval)")}
                version_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(schedule_version)")}
                run_config_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(schedule_run_config)")}
                run_history_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(schedule_run_history)")}
                holiday_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(local_holiday)")}
                self.assertIn("buffer_staff", demand_columns)
                self.assertIn("correction_percent", forecast_columns)
                self.assertIn("policy_snapshot_json", version_columns)
                self.assertIn("forecast_snapshot_json", version_columns)
                self.assertIn("policy_snapshot_json", run_config_columns)
                self.assertIn("policy_snapshot_json", run_history_columns)
                self.assertIn("day_type", holiday_columns)
                self.assertIn("staffing_mode", holiday_columns)
                self.assertIsNotNone(migrated.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'local_holiday'").fetchone())


if __name__ == "__main__":
    unittest.main()
