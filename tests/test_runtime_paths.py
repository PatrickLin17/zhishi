from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from local_scheduler import paths


class RuntimePathsTest(unittest.TestCase):
    def test_frozen_state_does_not_follow_executable_location(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {"LOCALAPPDATA": temporary}, clear=True), patch.object(sys, "frozen", True, create=True):
                expected = Path(temporary) / "LocalScheduler"
                self.assertEqual(paths.state_root(), expected)
                self.assertEqual(paths.default_db_path(), expected / "data" / "scheduler.db")
                self.assertFalse(paths.default_db_path().exists())

    def test_explicit_database_is_respected_without_creating_default_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "运行目录 (test)"
            database = Path(temporary) / "other" / "scheduler.db"
            with patch.dict(os.environ, {"LOCAL_SCHEDULER_HOME": str(home), "LOCAL_SCHEDULER_DB": str(database)}, clear=True):
                # Windows CI can expose TEMP through an 8.3 short name; compare resolved paths.
                self.assertEqual(paths.state_root(), home.resolve())
                self.assertEqual(paths.default_db_path(), database.resolve())
                self.assertFalse(home.exists())

    def test_development_keeps_existing_database_location(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(sys, "frozen", False, create=True):
            self.assertEqual(paths.state_root(), paths.project_root())


if __name__ == "__main__":
    unittest.main()
