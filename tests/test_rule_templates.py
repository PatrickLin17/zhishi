from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.api.app import create_app
from local_scheduler.rules import RETIRED_RULE_KEYS, RULE_PRIORITY_LAYERS, RULE_TEMPLATES, apply_rule_template_to_rows, default_rule_rows, rule_configs_from_rows
from local_scheduler.services.rule_service import RuleService


class RuleTemplateTest(unittest.TestCase):
    def _configs_for_template(self, template_id: str):
        return rule_configs_from_rows(apply_rule_template_to_rows(default_rule_rows(), template_id))

    def test_templates_change_weights_or_rule_parameters(self) -> None:
        baseline = self._configs_for_template("balanced")
        for template in RULE_TEMPLATES:
            if template.template_id == "balanced":
                continue
            with self.subTest(template_id=template.template_id):
                configs = self._configs_for_template(template.template_id)
                changed = [
                    key
                    for key, config in configs.items()
                    if (
                        config.is_enabled != baseline[key].is_enabled
                        or config.weight != baseline[key].weight
                        or config.params != baseline[key].params
                    )
                ]
                self.assertTrue(changed, f"{template.template_id} should alter at least one rule")

    def test_only_three_product_templates_remain(self) -> None:
        self.assertEqual(
            [(template.template_id, template.template_name) for template in RULE_TEMPLATES],
            [
                ("balanced", "日常平衡"),
                ("coverage_first", "保障人手"),
                ("preference_first", "优先照顾员工需求"),
            ],
        )

    def test_three_templates_have_distinct_employee_and_experience_tradeoffs(self) -> None:
        balanced = self._configs_for_template("balanced")
        coverage = self._configs_for_template("coverage_first")
        preference = self._configs_for_template("preference_first")

        self.assertTrue(balanced["S01"].is_enabled)
        self.assertFalse(coverage["S01"].is_enabled)
        self.assertGreater(preference["S01"].weight, balanced["S01"].weight)
        self.assertGreater(coverage["S09"].weight, coverage["S11"].weight)
        self.assertGreater(balanced["S11"].weight, balanced["S09"].weight)

    def test_template_application_does_not_inherit_previous_manual_values(self) -> None:
        polluted = apply_rule_template_to_rows(default_rule_rows(), "preference_first")
        for row in polluted:
            if row["rule_key"] == "S08":
                row["weight"] = 9999
        coverage = rule_configs_from_rows(apply_rule_template_to_rows(polluted, "coverage_first"))
        clean_coverage = self._configs_for_template("coverage_first")
        self.assertEqual(coverage, clean_coverage)

    def test_retired_special_rules_stay_disabled_for_every_template(self) -> None:
        for template in RULE_TEMPLATES:
            configs = self._configs_for_template(template.template_id)
            with self.subTest(template_id=template.template_id):
                self.assertTrue(all(not configs[key].is_enabled for key in RETIRED_RULE_KEYS))

    def test_server_priority_layers_are_complete_and_unique_for_visible_rules(self) -> None:
        layered = [key for layer in RULE_PRIORITY_LAYERS for key in layer["rule_keys"]]
        visible = [row["rule_key"] for row in default_rule_rows() if row["rule_key"] not in RETIRED_RULE_KEYS]
        self.assertEqual(len(layered), len(set(layered)))
        self.assertEqual(set(layered), set(visible))

    def test_manual_save_marks_template_as_custom_and_rejects_silent_zero_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "scheduler.db")
            db.initialize()
            service = RuleService(db)
            service.apply_template("preference_first")
            rows = service.rule_rows()
            for row in rows:
                if row["rule_key"] == "S08":
                    row["weight"] = 1
            service.save_rule_rows(rows)
            self.assertEqual(service.template_payload()["active_template_id"], "")
            self.assertIsNone(service.template_payload()["active_template"])
            for row in rows:
                if row["rule_key"] == "H03":
                    row["params_json"] = '{"min_hours": 0}'
            with self.assertRaisesRegex(ValueError, "至少为 1 小时"):
                service.save_rule_rows(rows)

    def test_template_preview_is_read_only_and_atomic_save_keeps_exact_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "scheduler.db")
            db.initialize()
            service = RuleService(db)
            before = service.settings_payload()

            preview = service.preview_template("preference_first")
            after_preview = service.settings_payload()
            self.assertEqual(before["rows"], after_preview["rows"])
            self.assertEqual(before["active_template_id"], after_preview["active_template_id"])

            saved = service.save_settings(preview["rows"], "preference_first")
            self.assertEqual(saved["active_template_id"], "preference_first")
            custom_rows = [dict(row) for row in saved["rows"]]
            for row in custom_rows:
                if row["rule_key"] == "S11":
                    row["weight"] = 300
                    row["weight_level"] = "lower"
            custom = service.save_settings(custom_rows, "preference_first")
            self.assertEqual(custom["active_template_id"], "")
            self.assertIsNone(custom["active_template"])

    def test_rule_settings_api_previews_without_write_then_saves_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "scheduler.db"
            with TestClient(create_app(db_path)) as client:
                before = client.get("/rule-settings").json()
                preview = client.post("/rule-templates/preview", json={"template_id": "coverage_first"})
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(client.get("/rule-settings").json()["rows"], before["rows"])
                saved = client.put("/rule-settings", json={"rows": preview.json()["rows"], "template_id": "coverage_first"})
                self.assertEqual(saved.status_code, 200)
                self.assertEqual(saved.json()["active_template_id"], "coverage_first")


if __name__ == "__main__":
    unittest.main()
