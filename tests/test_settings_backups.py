from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.services.rule_service import RuleService


LOCAL_LIGHT = {"theme": "light", "window_size": "1440x900"}
LOCAL_DARK = {"theme": "dark", "window_size": "1920x1080"}


class SettingsBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "scheduler.db"
        self.app = create_app(self.db_path)
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.client.close()
        self.temp_dir.cleanup()

    def _write(self, name: str, payload: object) -> Path:
        path = self.root / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def _preview(self, path: Path, local: dict | None = None):
        return self.client.post(
            "/settings-backups/preview",
            json={"path": str(path), "current_local_preferences": local or LOCAL_LIGHT},
        )

    def _apply(self, preview: dict, local: dict | None = None):
        return self.client.post(
            "/settings-backups/apply",
            json={
                "preview_id": preview["preview_id"],
                "content_digest": preview["content_digest"],
                "baseline_version": preview["baseline_version"],
                "current_local_preferences": local or LOCAL_LIGHT,
            },
        )

    def test_current_backup_round_trip_restores_server_and_local_settings(self) -> None:
        self.client.put(
            "/settings",
            json={"date_format": "yyyy/m/d", "employee_label_fields": ["alias", "employee_code"]},
        ).raise_for_status()
        self.client.put(
            "/staffing-policy",
            json={
                "holidays": [{"holiday_date": "2026-10-01", "holiday_name": "国庆节", "day_type": "holiday", "staffing_mode": "minimum"}],
            },
        ).raise_for_status()

        backup_path = self.root / "settings.json"
        exported = self.client.post(
            "/settings-backups/export",
            json={"path": str(backup_path), "local_preferences": LOCAL_DARK},
        )
        self.assertEqual(exported.status_code, 200, exported.text)
        package = json.loads(backup_path.read_text(encoding="utf-8"))
        self.assertEqual(package["format"], "local-scheduler-settings")
        self.assertEqual(package["version"], 3)
        self.assertEqual(set(package["sections"]), {"server", "local"})
        self.assertNotIn("employees", json.dumps(package, ensure_ascii=False))
        self.assertNotIn("path", json.dumps(package, ensure_ascii=False).lower())

        unchanged_preview_response = self._preview(backup_path, LOCAL_DARK)
        self.assertEqual(unchanged_preview_response.status_code, 200, unchanged_preview_response.text)
        unchanged_preview = unchanged_preview_response.json()
        self.assertFalse(unchanged_preview["has_changes"])
        self.assertEqual(unchanged_preview["warnings"], [])

        rules = self.client.get("/rule-settings").json()
        changed_rows = [dict(row) for row in rules["rows"]]
        next(row for row in changed_rows if row["rule_key"] == "S01")["weight"] = 1600
        saved = self.client.put("/rule-settings", json={"rows": changed_rows, "template_id": ""})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.client.put(
            "/settings",
            json={"date_format": "m月d日", "employee_label_fields": ["name", "alias"]},
        ).raise_for_status()

        preview_response = self._preview(backup_path)
        self.assertEqual(preview_response.status_code, 200, preview_response.text)
        preview = preview_response.json()
        self.assertTrue(preview["has_changes"])
        self.assertEqual({item["section"] for item in preview["changes"]}, {"display", "rules", "local"})

        applied_response = self._apply(preview)
        self.assertEqual(applied_response.status_code, 200, applied_response.text)
        applied = applied_response.json()
        self.assertTrue(applied["schedule_input_changed"])
        self.assertEqual(applied["local_preferences"], LOCAL_DARK)
        self.assertEqual(self.client.get("/settings").json()["date_format"], "yyyy/m/d")
        self.assertEqual(self.client.get("/staffing-policy").json()["holidays"][0]["staffing_mode"], "minimum")
        restored_s01 = next(row for row in self.client.get("/rule-settings").json()["rows"] if row["rule_key"] == "S01")
        self.assertNotEqual(restored_s01["weight"], 1600)

    def test_legacy_missing_unknown_and_deleted_template_are_normalized(self) -> None:
        legacy = {
            "format": "local-scheduler-settings",
            "version": 1,
            "settings": {
                "date_format": "yyyy/m/d",
                "template_id": "retired-template",
                "rules": [
                    {"rule_key": "H02", "enabled": True, "weight": 0, "params": {"max_days": 5}, "future_note": "skip"},
                    {"rule_key": "REMOVED", "enabled": True, "weight": 100, "params": {}},
                ],
                "theme": "dark",
                "window_size": "1920x1080",
                "future_display_option": "skip",
            },
        }
        path = self._write("legacy.json", legacy)
        preview_response = self._preview(path)
        self.assertEqual(preview_response.status_code, 200, preview_response.text)
        preview = preview_response.json()
        self.assertEqual(preview["migrated_from_version"], 1)
        warning_text = " ".join(preview["warnings"])
        self.assertIn("旧版", warning_text)
        self.assertIn("已不存在", warning_text)
        self.assertIn("未知规则", warning_text)
        self.assertIn("补齐", warning_text)

        applied_response = self._apply(preview)
        self.assertEqual(applied_response.status_code, 200, applied_response.text)
        rules = self.client.get("/rule-settings").json()
        self.assertEqual(rules["active_template_id"], "")
        self.assertEqual(next(row for row in rules["rows"] if row["rule_key"] == "H02")["params_json"], '{"max_days": 5}')
        self.assertGreater(len(rules["rows"]), 1)
        self.assertEqual(applied_response.json()["local_preferences"], LOCAL_DARK)

    def test_damaged_oversized_wrong_type_and_dangerous_keys_are_rejected(self) -> None:
        wrong_type = self.root / "settings.txt"
        wrong_type.write_text("{}", encoding="utf-8")
        self.assertEqual(self._preview(wrong_type).status_code, 400)

        damaged = self.root / "damaged.json"
        damaged.write_text("{not json", encoding="utf-8")
        self.assertEqual(self._preview(damaged).status_code, 400)

        oversized = self.root / "oversized.json"
        oversized.write_text(" " * (256 * 1024 + 1), encoding="utf-8")
        oversized_response = self._preview(oversized)
        self.assertEqual(oversized_response.status_code, 400)
        self.assertIn("256 KB", oversized_response.text)

        dangerous = {
            "format": "local-scheduler-settings",
            "version": 2,
            "sections": {
                "server": {
                    "display": {"date_format": "yyyy-mm-dd", "employee_label_fields": ["name", "employee_code"], "command": "run"},
                    "staffing_policy": {"holidays": []},
                    "scheduling_rules": {"template_hint": "", "rules": []},
                },
                "local": LOCAL_LIGHT,
            },
        }
        dangerous_response = self._preview(self._write("dangerous.json", dangerous))
        self.assertEqual(dangerous_response.status_code, 400)
        self.assertIn("不允许", dangerous_response.text)

    def test_baseline_change_rejects_apply_without_overwrite(self) -> None:
        backup_path = self.root / "baseline.json"
        self.client.post(
            "/settings-backups/export",
            json={"path": str(backup_path), "local_preferences": LOCAL_LIGHT},
        ).raise_for_status()
        preview = self._preview(backup_path).json()
        changed = {"date_format": "yyyy/m/d", "employee_label_fields": ["name", "alias"]}
        self.client.put("/settings", json=changed).raise_for_status()

        response = self._apply(preview)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.client.get("/settings").json(), changed)

    def test_server_apply_rolls_back_all_sections_when_rule_write_fails(self) -> None:
        baseline_settings = self.client.get("/settings").json()
        baseline_policy = self.client.get("/staffing-policy").json()
        package = {
            "format": "local-scheduler-settings",
            "version": 3,
            "sections": {
                "server": {
                    "display": {"date_format": "yyyy/m/d", "employee_label_fields": ["alias", "employee_code"]},
                    "staffing_policy": {
                        "holidays": [{"holiday_date": "2026-01-01", "holiday_name": "元旦", "day_type": "holiday", "staffing_mode": "buffer"}],
                    },
                    "scheduling_rules": {"template_hint": "", "rules": []},
                },
                "local": LOCAL_DARK,
            },
        }
        preview = self._preview(self._write("rollback.json", package)).json()
        service = self.app.state.settings_backups
        with patch.object(RuleService, "save_settings_with_conn", side_effect=RuntimeError("forced rollback")):
            with self.assertRaisesRegex(RuntimeError, "forced rollback"):
                service.apply_preview(
                    preview["preview_id"],
                    preview["content_digest"],
                    preview["baseline_version"],
                    LOCAL_LIGHT,
                )
        self.assertEqual(self.client.get("/settings").json(), baseline_settings)
        self.assertEqual(self.client.get("/staffing-policy").json(), baseline_policy)

    def test_version_two_cost_fields_are_ignored_while_holiday_dates_are_kept(self) -> None:
        legacy_v2 = {
            "format": "local-scheduler-settings",
            "version": 2,
            "sections": {
                "server": {
                    "display": {"date_format": "yyyy-mm-dd", "employee_label_fields": ["name", "employee_code"]},
                    "staffing_policy": {
                        "uniform_hourly_cost": 88.5,
                        "holidays": [{"holiday_date": "2026-10-01", "holiday_name": "国庆节", "multiplier": 3}],
                    },
                    "scheduling_rules": {"template_hint": "", "rules": []},
                },
                "local": LOCAL_LIGHT,
            },
        }
        preview_response = self._preview(self._write("legacy-v2.json", legacy_v2))
        self.assertEqual(preview_response.status_code, 200, preview_response.text)
        preview = preview_response.json()
        self.assertEqual(preview["migrated_from_version"], 2)
        warning_text = " ".join(preview["warnings"])
        self.assertIn("统一小时成本已移除", warning_text)
        self.assertIn("成本倍率已移除", warning_text)

        applied = self._apply(preview)
        self.assertEqual(applied.status_code, 200, applied.text)
        policy = self.client.get("/staffing-policy").json()
        self.assertEqual(policy, {"holidays": [{"holiday_date": "2026-10-01", "holiday_name": "国庆节", "day_type": "holiday", "staffing_mode": "normal"}]})


if __name__ == "__main__":
    unittest.main()
