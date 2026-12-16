from __future__ import annotations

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
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


POSITION = "客服"


class ForecastAdjustmentTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_cpd=50, default_minimum_staff=0)
            self.shift_id = repo.upsert_shift({"shift_code": "D", "name": "白班", "start_time": "09:00", "end_time": "17:00", "position_name": POSITION})
            repo.save_position_shift_staffing_rows(
                [{"position_name": POSITION, "shift_id": self.shift_id, "minimum_staff": 3, "maximum_staff": 4, "is_active": True}]
            )
            self.cycle_id = repo.create_cycle("预测修正", date(2026, 7, 1), date(2026, 7, 1))
            repo.replace_forecast_intervals(
                self.cycle_id,
                [{"forecast_date": "2026-07-01", "start_minute": 540, "end_minute": 1020, "position_name": POSITION, "forecast_volume": 100}],
            )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_correction_changes_effective_forecast_without_lowering_position_minimum(self) -> None:
        client = TestClient(create_app(self.db_path))
        before = client.get(f"/forecast/{self.cycle_id}")
        self.assertEqual(before.status_code, 200, before.text)
        row = before.json()[0]
        self.assertEqual(row["raw_forecast_volume"], 100)
        self.assertEqual(row["effective_forecast_volume"], 100)
        self.assertEqual(row["required_staff"], 3)
        self.assertEqual(row["staffing_minimum_staff"], 3)
        self.assertEqual(row["staffing_maximum_staff"], 4)
        self.assertFalse(row["over_maximum_risk"])

        saved = client.put(
            f"/forecast/{self.cycle_id}/corrections",
            json={"rows": [{"id": row["id"], "correction_percent": -50}]},
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        after = client.get(f"/forecast/{self.cycle_id}").json()[0]
        self.assertEqual(after["raw_forecast_volume"], 100)
        self.assertEqual(after["correction_percent"], -50)
        self.assertEqual(after["effective_forecast_volume"], 50)
        self.assertEqual(after["required_staff"], 3)
        with self.db.session() as conn:
            interval = ScheduleRepository(conn).list_forecast_intervals(self.cycle_id)[0]
        self.assertEqual(interval.forecast_volume, 50)
        self.assertEqual(interval.raw_forecast_volume, 100)

    def test_reimport_can_preserve_or_reset_matching_corrections(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            interval_id = dict(repo.list_forecast_interval_rows(self.cycle_id)[0])["id"]
            repo.update_forecast_corrections(self.cycle_id, [{"id": interval_id, "correction_percent": 20}])
            replacement = [{"forecast_date": "2026-07-01", "start_minute": 540, "end_minute": 1020, "position_name": POSITION, "forecast_volume": 200}]
            repo.replace_forecast_intervals(self.cycle_id, replacement, preserve_corrections=True)
            preserved = dict(repo.list_forecast_interval_rows(self.cycle_id)[0])
            self.assertEqual(preserved["forecast_volume"], 200)
            self.assertEqual(preserved["correction_percent"], 20)
            repo.replace_forecast_intervals(self.cycle_id, replacement, preserve_corrections=False)
            reset = dict(repo.list_forecast_interval_rows(self.cycle_id)[0])
            self.assertEqual(reset["correction_percent"], 0)

    def test_version_snapshot_keeps_forecast_inputs(self) -> None:
        service = ScheduleService(self.db)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            interval_id = dict(repo.list_forecast_interval_rows(self.cycle_id)[0])["id"]
            repo.update_forecast_corrections(self.cycle_id, [{"id": interval_id, "correction_percent": 10}])
            version = service._create_version_from_current(repo, self.cycle_id, "baseline", base_version_id=None)
        snapshot = version["forecast_snapshot"]
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(snapshot[0]["raw_forecast_volume"], 100)
        self.assertEqual(snapshot[0]["correction_percent"], 10)
        self.assertEqual(snapshot[0]["effective_forecast_volume"], 110)


if __name__ == "__main__":
    unittest.main()
