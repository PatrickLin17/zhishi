from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("code_health_report", ROOT / "scripts" / "code_health_report.py")
assert SPEC and SPEC.loader
CODE_HEALTH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CODE_HEALTH)


DUPLICATE_BODY = """\
def duplicated(value):
    result = value
    result += 1
    result += 2
    result += 3
    result += 4
    result += 5
    result += 6
    result += 7
    result += 8
    result += 9
    result += 10
    return result
"""


class CodeHealthReportTest(unittest.TestCase):
    def test_full_and_incremental_reports_keep_dependency_context(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "a.py").write_text("import b\n\n" + DUPLICATE_BODY, encoding="utf-8")
            (root / "b.py").write_text("import a\n", encoding="utf-8")
            (root / "c.py").write_text(DUPLICATE_BODY, encoding="utf-8")
            (root / "d.ts").write_text("export const unused = 1;\n", encoding="utf-8")
            config = {
                "size_thresholds": {".py": 100},
                "oversized_files": [],
                "dependency_cycles": [],
                "duplicate_blocks": [],
                "unused_exports": [],
            }

            full = CODE_HEALTH.build_report(root, config, [])

            self.assertEqual(full["scope"]["mode"], "full")
            self.assertEqual(full["scope"]["total_owned_files"], 4)
            self.assertFalse(full["passed"])
            self.assertEqual(full["dependency_cycles"][0]["members"], ["a.py", "b.py"])
            self.assertEqual(len(full["duplicate_blocks"]), 1)
            self.assertEqual(full["suspected_unused_exports"][0]["symbol"], "unused")

            config["dependency_cycles"] = [
                {"members": ["a.py", "b.py"], "reason": "Fixture verifies a documented cycle exception."}
            ]
            incremental = CODE_HEALTH.build_report(root, config, ["a.py"])

            self.assertTrue(incremental["passed"])
            self.assertEqual(incremental["scope"]["mode"], "incremental")
            self.assertEqual(incremental["scope"]["selected_files"], ["a.py", "b.py"])
            self.assertEqual(incremental["dependency_cycles"][0]["status"], "exception")


if __name__ == "__main__":
    unittest.main()
