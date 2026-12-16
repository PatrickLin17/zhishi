from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_isolated(script: str) -> subprocess.CompletedProcess[str]:
    code = f"import sys\nsys.path.insert(0, {str(ROOT / 'src')!r})\n{script}"
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


HEAVY_MODULES = (
    "loaded = [name for name in sys.modules "
    "if name.split('.', 1)[0] in ('ortools', 'pandas', 'openpyxl')]\n"
)


class ImportBoundaryTest(unittest.TestCase):
    def test_schedule_service_import_does_not_load_ortools(self) -> None:
        completed = run_isolated(
            "from local_scheduler.services.schedule_service import ScheduleService\n"
            "loaded = [name for name in sys.modules if name == 'ortools' or name.startswith('ortools.')]\n"
            "assert not loaded, loaded\n"
            "print('ok')\n"
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "ok")

    def test_api_server_import_does_not_load_heavy_runtimes(self) -> None:
        completed = run_isolated(
            "import local_scheduler.api.server\n"
            + HEAVY_MODULES
            + "assert not loaded, loaded\n"
            "print('ok')\n"
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "ok")

    def test_missing_ortools_only_fails_when_solving(self) -> None:
        completed = run_isolated(
            "import importlib.abc\n"
            "from datetime import date\n"
            "class BlockOrtools(importlib.abc.MetaPathFinder):\n"
            "    def find_spec(self, fullname, path=None, target=None):\n"
            "        if fullname == 'ortools' or fullname.startswith('ortools.'):\n"
            "            raise ModuleNotFoundError(fullname)\n"
            "        return None\n"
            "sys.meta_path.insert(0, BlockOrtools())\n"
            "from local_scheduler.models import Cycle, Demand, Employee, Shift\n"
            "from local_scheduler.solver import ScheduleInput, Scheduler\n"
            "day = date(2026, 7, 1)\n"
            "data = ScheduleInput(\n"
            "    cycle=Cycle(1, 'missing ortools', day, day),\n"
            "    employees=[Employee(1, 'E001', '甲', primary_position='客服')],\n"
            "    shifts=[Shift(1, 'D', '白班', '09:00', '18:00', position_name='客服')],\n"
            "    demands=[Demand(day, 1, '客服', 1)],\n"
            "    requests=[],\n"
            "    backup_positions={1: set()},\n"
            "    locked_assignments=[],\n"
            ")\n"
            "result = Scheduler().solve(data)\n"
            "print(result.status, result.termination_reason)\n"
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "missing_ortools missing_ortools")


if __name__ == "__main__":
    unittest.main()
