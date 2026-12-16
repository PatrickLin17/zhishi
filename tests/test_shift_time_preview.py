from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app


class ShiftTimePreviewTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.client = TestClient(create_app(Path(self.tmp.name) / "scheduler.db"))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def preview(self, **values: object) -> dict[str, object]:
        response = self.client.post("/shifts/time-preview", json=values)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_unambiguous_names_are_recognized_without_changing_save_fields(self) -> None:
        examples = {"早八": "08:00", "中13": "13:00", "晚15": "15:00"}
        for name, expected in examples.items():
            with self.subTest(name=name):
                result = self.preview(
                    name=name,
                    start_time="09:00",
                    end_time="18:00",
                    paid_hours=8,
                    allow_name_inference=True,
                )
                self.assertEqual(result["start_time"], expected)
                self.assertEqual(result["inference"], "applied")

    def test_ambiguous_name_preserves_selected_start_time(self) -> None:
        result = self.preview(
            name="晚3",
            start_time="18:30",
            end_time="02:30",
            paid_hours=8,
            allow_name_inference=True,
        )
        self.assertEqual(result["start_time"], "18:30")
        self.assertEqual(result["end_time"], "02:30")
        self.assertEqual(result["inference"], "ambiguous")

    def test_start_and_hours_are_authoritative_across_midnight(self) -> None:
        result = self.preview(
            name="夜班",
            start_time="23:30",
            end_time="18:00",
            paid_hours=2,
            allow_name_inference=False,
        )
        self.assertEqual(result["start_time"], "23:30")
        self.assertEqual(result["end_time"], "01:30")
        self.assertTrue(result["valid_hours"])


if __name__ == "__main__":
    unittest.main()
