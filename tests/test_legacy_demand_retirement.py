from __future__ import annotations

import tempfile
import unittest
import sys
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


class LegacyDemandRetirementTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.day = date(2026, 8, 25)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position("客服", default_minimum_staff=0)
            self.shift_id = repo.upsert_shift(
                {
                    "shift_code": "D",
                    "name": "白班",
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "position_name": "客服",
                }
            )
            repo.save_position_shift_staffing_rows(
                [{"position_name": "客服", "shift_id": self.shift_id, "minimum_staff": 2, "maximum_staff": 4, "is_active": True}]
            )
            self.cycle_id = repo.create_cycle("旧周期人数迁移", self.day, self.day)
            repo.upsert_demand(self.cycle_id, self.day, self.shift_id, "客服", 3, maximum_staff=3)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_preview_and_apply_keep_legacy_rows_traceable_and_switch_solver_to_position_bounds(self) -> None:
        service = ScheduleService(self.db)
        preview = service.legacy_demand_retirement_preview(self.cycle_id)
        self.assertEqual(preview["row_count"], 1)
        self.assertTrue(preview["can_apply"])
        self.assertEqual(preview["rows"][0]["minimum_staff"], 3)
        self.assertEqual(preview["rows"][0]["fallback_minimum_staff"], 2)

        applied = service.retire_legacy_demands(self.cycle_id, preview["write_guard"])
        self.assertEqual(applied["retired"], 1)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            self.assertEqual(repo.list_demands(self.cycle_id), [])
            saved = [dict(row) for row in repo.list_demand_rows(self.cycle_id, include_retired=True)]
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["minimum_staff"], 3)
            self.assertEqual(saved[0]["is_retired"], 1)
            self.assertTrue(saved[0]["retired_at"])
            data = service._load_input(repo, self.cycle_id)
            self.assertEqual(data.demands[0].minimum_staff, 2)
            self.assertEqual(data.demands[0].maximum_staff, 4)

    def test_apply_rechecks_fingerprint_and_draft_status(self) -> None:
        service = ScheduleService(self.db)
        preview = service.legacy_demand_retirement_preview(self.cycle_id)
        with self.db.session() as conn:
            conn.execute("UPDATE demand_forecast SET notes = 'changed' WHERE cycle_id = ?", (self.cycle_id,))
        with self.assertRaisesRegex(ValueError, "重新预览"):
            service.retire_legacy_demands(self.cycle_id, preview["write_guard"])

        fresh = service.legacy_demand_retirement_preview(self.cycle_id)
        with self.db.session() as conn:
            conn.execute("UPDATE schedule_cycle SET status = 'confirmed' WHERE id = ?", (self.cycle_id,))
        with self.assertRaisesRegex(ValueError, "只有草稿周期"):
            service.retire_legacy_demands(self.cycle_id, fresh["write_guard"])

    def test_legacy_write_and_import_routes_are_retired(self) -> None:
        with TestClient(create_app(self.db_path, token="test-token"), headers={"x-scheduler-token": "test-token"}) as client:
            write = client.put(f"/demand/{self.cycle_id}", json=[])
            preview = client.post("/imports/demand/validate", json={"path": "unused.xlsx", "cycle_id": self.cycle_id})
        self.assertEqual(write.status_code, 410)
        self.assertEqual(preview.status_code, 410)


if __name__ == "__main__":
    unittest.main()
