from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from local_scheduler.db import Database
from local_scheduler.runtime_io import write_json_atomic as _write_json_atomic
from local_scheduler.services.schedule_job_service import BACKGROUND_SOLVE_MAX_SECONDS, normalize_performance_profile
from local_scheduler.services.schedule_service import ScheduleService


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) not in {5, 6}:
        print("Usage: auto_schedule_runner <db_path> <cycle_id> <result_path> <progress_path> <performance_profile> [policy_snapshot_path]", file=sys.stderr)
        return 2

    db_path = Path(args[0])
    cycle_id = int(args[1])
    result_path = Path(args[2])
    progress_path = Path(args[3])
    normalize_performance_profile(args[4])
    policy_snapshot = None
    position_scope_snapshot = None
    policy_path_text = args[5] if len(args) == 6 else os.environ.get("LOCAL_SCHEDULER_POLICY_SNAPSHOT_PATH", "")
    if policy_path_text:
        policy_path = Path(policy_path_text)
        try:
            parsed = json.loads(policy_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("后台任务缺少有效的人力策略快照。") from exc
        if not isinstance(parsed, dict):
            raise ValueError("后台任务的人力策略快照格式无效。")
        if "policy_snapshot" in parsed:
            policy_snapshot = parsed.get("policy_snapshot")
            position_scope_snapshot = (
                {
                    "position_scope": parsed.get("position_scope") or [],
                    "backup_mode": parsed.get("backup_mode"),
                }
                if "position_scope" in parsed
                else None
            )
        else:
            position_scope_snapshot = (
                {
                    "position_scope": parsed.get("position_scope") or [],
                    "backup_mode": parsed.get("backup_mode"),
                }
                if "position_scope" in parsed
                else None
            )
            policy_snapshot = {
                key: value
                for key, value in parsed.items()
                if key not in {"position_scope", "backup_mode"}
            }
        if not isinstance(policy_snapshot, dict):
            raise ValueError("后台任务的人力策略快照格式无效。")

    def progress(percent: int, message: str) -> None:
        phase = "求解中"
        if percent <= 5:
            phase = "读取数据"
        elif percent <= 15:
            phase = "构建约束"
        _write_json_atomic(progress_path, {"percent": int(percent), "phase": phase, "message": str(message)})

    try:
        db = Database(db_path)
        payload = ScheduleService(db).solve_auto_schedule_snapshot(
            cycle_id,
            progress_callback=progress,
            require_optimal=True,
            max_time_seconds=BACKGROUND_SOLVE_MAX_SECONDS,
            policy_snapshot=policy_snapshot,
            position_scope_snapshot=position_scope_snapshot,
        )
        _write_json_atomic(result_path, {"ok": True, **payload})
        return 0
    except Exception as exc:
        _write_json_atomic(result_path, {"ok": False, "error": str(exc)})
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
