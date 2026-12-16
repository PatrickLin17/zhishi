from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    suite = unittest.TestSuite()
    suite.addTests(unittest.defaultTestLoader.loadTestsFromName("tests.test_schedule_versions"))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromName("tests.test_schedule_publications"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print("version management check passed.")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
