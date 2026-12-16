from __future__ import annotations

import json
import sys
from pathlib import Path

from local_scheduler.db import Database
from local_scheduler.runtime_io import write_json_atomic as _write_json_atomic
from local_scheduler.services.schedule_job_service import normalize_performance_profile
from local_scheduler.services.schedule_service import ScheduleService


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 6:
        print(
            "Usage: candidate_batch_runner <db_path> <cycle_id> <result_path> <progress_path> <performance_profile> <snapshot_path>",
            file=sys.stderr,
        )
        return 2

    db_path = Path(args[0])
    cycle_id = int(args[1])
    result_path = Path(args[2])
    progress_path = Path(args[3])
    normalize_performance_profile(args[4])
    snapshot_path = Path(args[5])
    try:
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("候选批次缺少有效的输入快照。") from exc
    if not isinstance(snapshot, dict):
        raise ValueError("候选批次输入快照格式无效。")
    # Flat policy JSON is accepted for an already-queued batch created by an
    # earlier desktop build; new batches freeze the rule/template snapshots too.
    if "policy_snapshot" in snapshot:
        policy_snapshot = snapshot.get("policy_snapshot")
        rule_template_snapshot = snapshot.get("rule_template")
        rule_snapshot = snapshot.get("rule_snapshot")
        position_scope_snapshot = (
            {
                "position_scope": snapshot.get("position_scope") or [],
                "backup_mode": snapshot.get("backup_mode"),
            }
            if "position_scope" in snapshot
            else None
        )
    else:
        policy_snapshot = snapshot
        rule_template_snapshot = None
        rule_snapshot = None
        position_scope_snapshot = None
    if not isinstance(policy_snapshot, dict):
        raise ValueError("候选批次的人力策略快照格式无效。")
    if rule_template_snapshot is not None and not isinstance(rule_template_snapshot, dict):
        raise ValueError("候选批次的规则模板快照格式无效。")
    if rule_snapshot is not None and not isinstance(rule_snapshot, dict):
        raise ValueError("候选批次的规则快照格式无效。")

    plans: list[dict] = []

    def progress(percent: int, message: str) -> None:
        phase = "求解中"
        if percent <= 5:
            phase = "读取数据"
        elif percent <= 18:
            phase = "构建共同约束"
        _write_json_atomic(progress_path, {"percent": int(percent), "phase": phase, "message": str(message)})

    def completed(item: dict, completed_plans: list[dict]) -> None:
        plans[:] = [dict(plan) for plan in completed_plans]
        _write_json_atomic(result_path, {"ok": True, "plans": plans, "complete": False})

    try:
        payload = ScheduleService(Database(db_path)).solve_candidate_batch_snapshot(
            cycle_id,
            progress_callback=progress,
            plan_callback=completed,
            policy_snapshot=policy_snapshot,
            rule_template_snapshot=rule_template_snapshot,
            rule_snapshot=rule_snapshot,
            position_scope_snapshot=position_scope_snapshot,
        )
        plans[:] = [dict(plan) for plan in payload.get("plans") or []]
        _write_json_atomic(result_path, {"ok": True, "plans": plans, "complete": True})
        return 0
    except Exception as exc:
        _write_json_atomic(result_path, {"ok": False, "plans": plans, "complete": True, "error": str(exc)})
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
