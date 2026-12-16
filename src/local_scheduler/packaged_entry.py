"""Frozen executable entry point; dispatch the same workers used by source mode."""
from __future__ import annotations

import importlib
import pkgutil
import sys


WORKER_MODULES = {
    "local_scheduler.auto_schedule_runner",
    "local_scheduler.candidate_batch_runner",
    "local_scheduler.staffing_comparison_runner",
}


def main() -> int:
    args = sys.argv[1:]
    if args == ["--verify-imports"]:
        import local_scheduler
        import xlrd  # pandas discovers the legacy XLS reader dynamically.

        modules = [local_scheduler.__name__]
        modules.extend(item.name for item in pkgutil.walk_packages(local_scheduler.__path__, "local_scheduler."))
        for module in sorted(set(modules)):
            importlib.import_module(module)
        print(f"verified_local_scheduler_modules={len(set(modules))}")
        return 0
    if len(args) >= 2 and args[0] == "-m":
        module = args[1]
        if module not in WORKER_MODULES:
            raise SystemExit(f"Unsupported packaged module: {module}")
        sys.argv = [sys.argv[0], *args[2:]]
        return int(importlib.import_module(module).main())
    from local_scheduler.api.server import main as server_main

    return int(server_main())


if __name__ == "__main__":
    raise SystemExit(main())
