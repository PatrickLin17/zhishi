from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.runtime_io import write_json_atomic


class RuntimeIoTest(unittest.TestCase):
    def test_atomic_json_write_retries_transient_windows_permission_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "progress.json"
            real_replace = os.replace
            calls = 0

            def flaky_replace(source: Path, destination: Path) -> None:
                nonlocal calls
                calls += 1
                if calls < 3:
                    raise PermissionError(5, "temporary reader collision")
                real_replace(source, destination)

            with patch("local_scheduler.runtime_io.os.replace", side_effect=flaky_replace):
                write_json_atomic(target, {"phase": "求解中", "percent": 40}, retry_delay_seconds=0)

            self.assertEqual(calls, 3)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"phase": "求解中", "percent": 40})
            self.assertEqual(list(target.parent.glob(".progress.json.*.tmp")), [])
