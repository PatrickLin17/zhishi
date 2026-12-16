from __future__ import annotations

import json
import sys
from pathlib import Path

from local_scheduler.db import Database
from local_scheduler.runtime_io import write_json_atomic as _write_json_atomic
from local_scheduler.services.schedule_job_service import normalize_performance_profile
from local_scheduler.services.staffing_comparison_engine import run_staffing_comparison


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 6:
        print(
            "Usage: staffing_comparison_runner <db_path> <cycle_id> <result_path> <progress_path> <performance_profile> <request_path>",
            file=sys.stderr,
        )
        return 2
    db_path = Path(args[0])
    cycle_id = int(args[1])
    result_path = Path(args[2])
    progress_path = Path(args[3])
    normalize_performance_profile(args[4])
    request_path = Path(args[5])
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("临时比较缺少有效的输入。") from exc
    if not isinstance(request, dict):
        raise ValueError("临时比较输入格式无效。")

    def progress(percent: int, message: str) -> None:
        phase = "计算中"
        if percent <= 8:
            phase = "读取当前情况"
        _write_json_atomic(
            progress_path,
            {"percent": int(percent), "phase": phase, "message": str(message)},
        )

    try:
        payload = run_staffing_comparison(
            Database(db_path),
            cycle_id,
            list(request.get("scenarios") or []),
            str(request.get("source_fingerprint") or ""),
            [str(item) for item in request.get("position_scope") or []],
            progress_callback=progress,
        )
        _write_json_atomic(result_path, {"ok": True, **payload})
        return 0
    except Exception as exc:
        _write_json_atomic(result_path, {"ok": False, "error": str(exc)})
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
