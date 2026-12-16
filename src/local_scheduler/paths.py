from __future__ import annotations

import os
import sys
from pathlib import Path


APP_NAME = "LocalScheduler"


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return project_root()


def state_root() -> Path:
    """Writable state is independent of the installed files in frozen releases."""
    configured = os.environ.get("LOCAL_SCHEDULER_HOME")
    if configured:
        return Path(configured).expanduser().resolve()
    if getattr(sys, "frozen", False):
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            raise RuntimeError("LOCALAPPDATA is unavailable; set LOCAL_SCHEDULER_HOME to a writable directory.")
        return Path(local_app_data) / APP_NAME
    return runtime_root()


def data_dir() -> Path:
    path = state_root() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_db_path() -> Path:
    configured = os.environ.get("LOCAL_SCHEDULER_DB")
    if configured:
        return Path(configured).expanduser().resolve()
    return data_dir() / "scheduler.db"


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

