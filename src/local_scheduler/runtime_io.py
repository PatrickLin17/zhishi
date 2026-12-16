from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


def utc_now() -> datetime:
    """Return the shared seconds-precision timestamp used by background jobs."""
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_time(value: datetime) -> str:
    return value.isoformat()


def parse_iso_time(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def read_json_object(path: Path) -> dict:
    """Read a worker's JSON state, treating missing or invalid files as empty."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def write_json_atomic(path: Path, payload: dict, *, attempts: int = 8, retry_delay_seconds: float = 0.02) -> None:
    """Write runner state without exposing a partial file to desktop polling."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}.tmp"
    )
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
    try:
        for attempt in range(max(1, attempts)):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt + 1 >= max(1, attempts):
                    raise
                time.sleep(max(0.0, retry_delay_seconds))
    finally:
        tmp_path.unlink(missing_ok=True)
