from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tests.rule_setting_evidence import build_evidence


class RuleSettingDifferenceTest(unittest.TestCase):
    def test_every_registered_witness_has_an_observable_conclusion(self) -> None:
        rows = build_evidence()
        self.assertGreaterEqual(len(rows), 25)
        self.assertEqual(len(rows), len({row["scenario_id"] for row in rows}))
        self.assertTrue(all(row["conclusion"] == "pass" for row in rows))
        self.assertTrue(all(row["baseline"] for row in rows))
        self.assertTrue(all(row["actual_difference"] for row in rows))


if __name__ == "__main__":
    unittest.main()
