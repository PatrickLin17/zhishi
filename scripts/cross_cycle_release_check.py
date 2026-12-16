from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.models import Assignment
from local_scheduler.repositories import AppRepository, ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


POSITION = "客服"
PROTECTED_TABLES = (
    "schedule_detail",
    "schedule_conflict",
    "schedule_version",
    "schedule_scorecard",
    "fairness_ledger",
    "rest_debt",
    "rest_debt_detail",
    "schedule_publication",
    "schedule_publication_delivery",
    "schedule_publication_delivery_event",
)
OPERATIONAL_TABLES = PROTECTED_TABLES[:7]
TERMINAL_BATCH_STATUSES = {"succeeded", "partial", "failed", "cancelled", "stale", "interrupted", "applied"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="跨周期、正式发布与安全调班集成验收")
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=ROOT / "tmp" / "cross_cycle_release_acceptance",
        help="必须为空或不存在的临时工作目录",
    )
    parser.add_argument("--batch-timeout-seconds", type=float, default=90.0)
    return parser.parse_args()


def response_json(response, expected_status: int = 200) -> dict[str, Any] | list[Any]:
    if response.status_code != expected_status:
        raise AssertionError(f"HTTP {response.status_code}, expected {expected_status}: {response.text}")
    return response.json()


def table_rows(conn: sqlite3.Connection, table: str, cycle_id: int) -> list[dict[str, Any]]:
    columns = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
    if table == "schedule_publication_delivery_event":
        rows = conn.execute(
            """
            SELECT event.*
            FROM schedule_publication_delivery_event event
            JOIN schedule_publication_delivery delivery ON delivery.delivery_id = event.delivery_id
            WHERE delivery.cycle_id = ?
            ORDER BY event.event_id
            """,
            (cycle_id,),
        ).fetchall()
    elif "cycle_id" in columns:
        rows = conn.execute(f"SELECT * FROM {table} WHERE cycle_id = ? ORDER BY rowid", (cycle_id,)).fetchall()
    else:
        rows = []
    return [dict(row) for row in rows]


def database_snapshot(db_path: Path, cycle_id: int, tables: tuple[str, ...] = PROTECTED_TABLES) -> dict[str, list[dict[str, Any]]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return {table: table_rows(conn, table, cycle_id) for table in tables}
    finally:
        conn.close()


def snapshot_digest(snapshot: dict[str, Any]) -> str:
    payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def assert_unchanged(before: dict[str, Any], after: dict[str, Any], label: str) -> None:
    if before == after:
        return
    changed = [table for table in before if before.get(table) != after.get(table)]
    raise AssertionError(f"{label} 污染了受保护表：{', '.join(changed)}")


def record_phase(report: dict[str, Any], name: str, before: dict[str, Any], after: dict[str, Any], **details: Any) -> None:
    report["phases"].append(
        {
            "name": name,
            "before_digest": snapshot_digest(before),
            "after_digest": snapshot_digest(after),
            "unchanged": before == after,
            "before": before,
            "after": after,
            **details,
        }
    )


def publication_preview(client: TestClient, cycle_id: int) -> dict[str, Any]:
    return response_json(client.post(f"/schedule/{cycle_id}/publications/preview", json={}))  # type: ignore[return-value]


def publish_preview(client: TestClient, cycle_id: int, preview: dict[str, Any], note: str) -> dict[str, Any]:
    return response_json(
        client.post(
            f"/schedule/{cycle_id}/publications",
            json={
                "version_id": preview["target_version"]["version_id"],
                "write_guard": preview["write_guard"],
                "operator_name": "prompt7",
                "note": note,
            },
        )
    )  # type: ignore[return-value]


def poll_candidate_batch(client: TestClient, cycle_id: int, batch_id: str, timeout_seconds: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        batch = response_json(client.get(f"/schedule/{cycle_id}/candidate-batches/{batch_id}"))
        if str(batch.get("status")) in TERMINAL_BATCH_STATUSES:
            return batch  # type: ignore[return-value]
        time.sleep(0.25)
    raise TimeoutError(f"候选批次 {batch_id} 在 {timeout_seconds:.0f} 秒内未结束")


def first_successful_plan(batch: dict[str, Any]) -> dict[str, Any]:
    plan = next((item for item in batch.get("plans") or [] if item.get("status") == "succeeded"), None)
    if plan is None:
        raise AssertionError(f"候选批次没有可应用方案：{batch.get('status')} {batch.get('message')}")
    return plan


def current_day_assignment(db: Database, cycle_id: int, day: str) -> dict[str, Any]:
    with db.session() as conn:
        row = next(
            (dict(item) for item in ScheduleRepository(conn).list_schedule_rows(cycle_id) if str(item["schedule_date"]) == day),
            None,
        )
    if row is None:
        raise AssertionError(f"{day} 没有可用于调班验收的班次")
    return row


def candidate_target(client: TestClient, cycle_id: int, source: dict[str, Any], excluded_employee_id: int) -> dict[str, Any]:
    response = response_json(
        client.post(
            f"/schedule/{cycle_id}/candidates",
            json={
                "date": str(source["schedule_date"]),
                "shift_id": int(source["shift_id"]),
                "position_name": str(source["position_name"]),
                "current_employee_id": int(source["employee_id"]),
                "respect_locked": True,
            },
        )
    )
    choices = [
        item
        for item in response.get("candidates") or []
        if int(item["employee_id"]) != excluded_employee_id and item.get("candidate_status") != "unavailable"
    ]
    if not choices:
        raise AssertionError("没有可用于安全拖动验收的候选员工")
    return choices[0]


def run(args: argparse.Namespace) -> int:
    work_dir = args.work_dir.resolve()
    if work_dir.exists() and any(work_dir.iterdir()):
        raise FileExistsError(f"验收目录必须为空：{work_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)
    db_path = work_dir / "scheduler.db"
    report_path = work_dir / "cross_cycle_release_report.json"
    report: dict[str, Any] = {
        "status": "running",
        "database": str(db_path),
        "report": str(report_path),
        "phases": [],
        "batch_ids": [],
    }
    db = Database(db_path)
    try:
        db.initialize()
        previous_start = date(2026, 6, 25)
        previous_end = date(2026, 6, 30)
        current_start = date(2026, 7, 1)
        current_end = date(2026, 7, 2)
        with db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            day_shift = repo.upsert_shift(
                {
                    "shift_code": "D",
                    "name": "早班",
                    "start_time": "08:00",
                    "end_time": "16:00",
                    "paid_hours": 8,
                    "position_name": POSITION,
                }
            )
            night_shift = repo.upsert_shift(
                {
                    "shift_code": "N",
                    "name": "夜班",
                    "start_time": "22:00",
                    "end_time": "06:00",
                    "paid_hours": 8,
                    "is_night": 1,
                    "position_name": POSITION,
                }
            )
            alice = repo.upsert_employee({"employee_code": "E001", "name": "甲", "alias": "小甲", "primary_position": POSITION})
            bob = repo.upsert_employee({"employee_code": "E002", "name": "乙", "alias": "小乙", "primary_position": POSITION})
            carol = repo.upsert_employee({"employee_code": "E003", "name": "丙", "alias": "小丙", "primary_position": POSITION})
            previous_cycle_id = repo.create_cycle("上期正式班表", previous_start, previous_end)
            current_cycle_id = repo.create_cycle("本期集成验收", current_start, current_end)
            repo.replace_auto_schedule(
                previous_cycle_id,
                [Assignment(previous_start + timedelta(days=offset), alice, night_shift, POSITION) for offset in range(6)],
                [],
            )
            for day in (current_start, current_end):
                repo.upsert_demand(current_cycle_id, day, day_shift, POSITION, 1)
            AppRepository(conn).save_staffing_policy([])

        service = ScheduleService(db)
        service.validate_cycle(previous_cycle_id)
        service.create_version_from_current(previous_cycle_id, "auto_run", version_name="上期正式版本")

        with TestClient(create_app(db_path)) as client:
            previous_publication = publish_preview(client, previous_cycle_id, publication_preview(client, previous_cycle_id), "发布上期")
            report["previous_publication"] = {
                "publication_id": previous_publication["publication_id"],
                "version_id": previous_publication["version_id"],
            }

            auto = response_json(client.post(f"/schedule/{current_cycle_id}/run", json={"position_scope": [POSITION]}))
            if auto.get("status") not in {"optimal", "feasible"}:
                raise AssertionError(f"本期自动排班未成功：{auto.get('status')} {auto.get('summary')}")
            if int(auto["upstream_schedule"]["publication_id"]) != int(previous_publication["publication_id"]):
                raise AssertionError("自动排班没有绑定上期正式发布")
            report["auto_schedule"] = {
                "status": auto["status"],
                "upstream_publication_id": auto["upstream_schedule"]["publication_id"],
            }

            source = current_day_assignment(db, current_cycle_id, current_start.isoformat())
            choices = response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/candidates",
                    json={
                        "date": current_start.isoformat(),
                        "shift_id": day_shift,
                        "position_name": POSITION,
                        "current_employee_id": int(source["employee_id"]),
                        "respect_locked": True,
                    },
                )
            )
            alice_candidate = next(item for item in choices["candidates"] if int(item["employee_id"]) == alice)
            if alice_candidate["candidate_status"] != "risky":
                raise AssertionError("上期连续夜班员工在本期首日未被候选入口识别为高风险")
            if not any("实际休息 2 小时" in item for item in alice_candidate.get("risks") or []):
                raise AssertionError("人工调班候选未使用上期发布冻结时间计算精确休息小时")
            if not any("结合上期正式发布" in item for item in alice_candidate.get("risks") or []):
                raise AssertionError("人工调班候选未识别跨周期连续工作风险")
            if int(choices["upstream_schedule"]["publication_id"]) != int(previous_publication["publication_id"]):
                raise AssertionError("人工调班候选没有绑定上期正式发布依据")

            safe_candidate = candidate_target(client, current_cycle_id, source, int(source["employee_id"]))
            drag_body = {
                "schedule_date": current_start.isoformat(),
                "employee_id": int(safe_candidate["employee_id"]),
                "current_employee_id": int(source["employee_id"]),
                "shift_id": day_shift,
                "position_name": POSITION,
                "force": False,
                "reason": "安全拖动集成验收",
                "operator_name": "prompt7",
            }
            drag_preview = response_json(client.post(f"/schedule/{current_cycle_id}/adjust/preview", json=drag_body))
            before_stale_drag = database_snapshot(db_path, current_cycle_id)
            service.publish_schedule_version(previous_cycle_id, int(previous_publication["version_id"]), "prompt7", note="使拖动预览过期")
            stale_drag = client.post(
                f"/schedule/{current_cycle_id}/adjust/apply",
                json={**drag_body, "write_guard": drag_preview["write_guard"]},
            )
            if stale_drag.status_code != 409:
                raise AssertionError(f"过期拖动预览未被拒绝：{stale_drag.status_code} {stale_drag.text}")
            after_stale_drag = database_snapshot(db_path, current_cycle_id)
            assert_unchanged(before_stale_drag, after_stale_drag, "过期拖动预览")
            record_phase(report, "stale_drag_preview", before_stale_drag, after_stale_drag, http_status=409)

            before_drag_preview = database_snapshot(db_path, current_cycle_id)
            fresh_drag_preview = response_json(client.post(f"/schedule/{current_cycle_id}/adjust/preview", json=drag_body))
            after_drag_preview = database_snapshot(db_path, current_cycle_id)
            assert_unchanged(before_drag_preview, after_drag_preview, "拖动影响预览")
            drag_apply = response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/adjust/apply",
                    json={**drag_body, "write_guard": fresh_drag_preview["write_guard"]},
                )
            )
            if not drag_apply.get("applied") or not drag_apply.get("version"):
                raise AssertionError("安全拖动没有通过既有 preview/apply 生成正式版本")
            record_phase(
                report,
                "drag_preview_then_apply",
                before_drag_preview,
                after_drag_preview,
                preview_changed_cells=len(fresh_drag_preview.get("changed_cells") or []),
                applied_version_id=drag_apply["version"]["version_id"],
            )

            local_body = {
                "date_range": {"start_date": current_start.isoformat(), "end_date": current_end.isoformat()},
                "employee_ids": [alice, bob, carol],
                "positions": [POSITION],
                "include_locked": False,
                "preserve_manual_adjustments": False,
                "objective_mode": "balanced",
            }
            local_preview = response_json(client.post(f"/schedule/{current_cycle_id}/local-reschedule/preview", json=local_body))
            before_stale_local = database_snapshot(db_path, current_cycle_id)
            service.publish_schedule_version(previous_cycle_id, int(previous_publication["version_id"]), "prompt7", note="使局部重排过期")
            stale_local = client.post(
                f"/schedule/{current_cycle_id}/local-reschedule/apply",
                json={**local_body, "write_guard": local_preview["write_guard"]},
            )
            if stale_local.status_code != 409:
                raise AssertionError(f"过期局部重排未被拒绝：{stale_local.status_code} {stale_local.text}")
            after_stale_local = database_snapshot(db_path, current_cycle_id)
            assert_unchanged(before_stale_local, after_stale_local, "过期局部重排")
            record_phase(report, "stale_local_reschedule", before_stale_local, after_stale_local, http_status=409)

            fresh_local = response_json(client.post(f"/schedule/{current_cycle_id}/local-reschedule/preview", json=local_body))
            local_apply = response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/local-reschedule/apply",
                    json={**local_body, "write_guard": fresh_local["write_guard"]},
                )
            )
            report["local_reschedule"] = {
                "preview_changed_cells": len(fresh_local.get("changed_cells") or []),
                "applied": bool(local_apply.get("applied")),
                "applied_count": int(local_apply.get("applied_count") or 0),
            }

            started = response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/candidate-batches",
                    json={"position_scope": [POSITION], "performance_profile": "balanced"},
                ),
                202,
            )
            stale_batch_id = str(started["batch_id"])
            report["batch_ids"].append(stale_batch_id)
            completed = poll_candidate_batch(client, current_cycle_id, stale_batch_id, args.batch_timeout_seconds)
            stale_plan = first_successful_plan(completed)
            before_stale_candidate = database_snapshot(db_path, current_cycle_id)
            service.publish_schedule_version(previous_cycle_id, int(previous_publication["version_id"]), "prompt7", note="使候选过期")
            stale_batch = response_json(client.get(f"/schedule/{current_cycle_id}/candidate-batches/{stale_batch_id}"))
            if stale_batch.get("status") != "stale":
                raise AssertionError(f"上期发布变化后候选未过期：{stale_batch.get('status')}")
            stale_candidate = client.post(
                f"/schedule/{current_cycle_id}/candidate-batches/{stale_batch_id}/plans/{stale_plan['plan_id']}/apply",
                json={"operator_name": "prompt7"},
            )
            if stale_candidate.status_code != 409:
                raise AssertionError(f"过期候选未被拒绝：{stale_candidate.status_code} {stale_candidate.text}")
            after_stale_candidate = database_snapshot(db_path, current_cycle_id)
            assert_unchanged(before_stale_candidate, after_stale_candidate, "过期候选")
            record_phase(report, "stale_candidate", before_stale_candidate, after_stale_candidate, http_status=409)

            fresh_started = response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/candidate-batches",
                    json={"position_scope": [POSITION], "performance_profile": "balanced"},
                ),
                202,
            )
            fresh_batch_id = str(fresh_started["batch_id"])
            report["batch_ids"].append(fresh_batch_id)
            fresh_batch = poll_candidate_batch(client, current_cycle_id, fresh_batch_id, args.batch_timeout_seconds)
            fresh_plan = first_successful_plan(fresh_batch)
            candidate_apply = response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/candidate-batches/{fresh_batch_id}/plans/{fresh_plan['plan_id']}/apply",
                    json={"operator_name": "prompt7", "note": "应用新候选"},
                )
            )
            if candidate_apply["version"]["created_by_action"] != "candidate_plan_apply":
                raise AssertionError("候选应用没有创建唯一正式版本")
            report["candidate_apply"] = {
                "batch_id": fresh_batch_id,
                "plan_id": fresh_plan["plan_id"],
                "version_id": candidate_apply["version"]["version_id"],
            }

            before_publish = database_snapshot(db_path, current_cycle_id, OPERATIONAL_TABLES)
            first_current = publish_preview(client, current_cycle_id, publication_preview(client, current_cycle_id), "发布本期")
            after_publish = database_snapshot(db_path, current_cycle_id, OPERATIONAL_TABLES)
            assert_unchanged(before_publish, after_publish, "发布动作")
            record_phase(
                report,
                "publish_does_not_change_schedule",
                before_publish,
                after_publish,
                publication_id=first_current["publication_id"],
                version_id=first_current["version_id"],
            )
            deliveries = response_json(
                client.get(f"/schedule/{current_cycle_id}/publications/{first_current['publication_id']}/deliveries")
            )
            if deliveries["summary"]["delivered"] != 0 or deliveries["summary"]["pending"] == 0:
                raise AssertionError("发布被错误地当成已交付")
            delivered_row = deliveries["rows"][0]
            delivered = response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/publications/{first_current['publication_id']}/deliveries/status",
                    json={"delivery_ids": [delivered_row["delivery_id"]], "status": "delivered", "operator_name": "prompt7"},
                )
            )
            if delivered["delivery_summary"]["delivered"] != 1:
                raise AssertionError("独立交付动作没有记录已交付事实")
            confirmed = response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/publications/{first_current['publication_id']}/deliveries/status",
                    json={"delivery_ids": [delivered_row["delivery_id"]], "status": "confirmed", "operator_name": "prompt7"},
                )
            )
            if confirmed["delivery_summary"]["confirmed"] != 1:
                raise AssertionError("员工确认没有作为独立事件记录")

            post_publish_source = current_day_assignment(db, current_cycle_id, current_end.isoformat())
            change_body = {
                "schedule_date": current_end.isoformat(),
                "employee_id": int(post_publish_source["employee_id"]),
                "shift_id": night_shift,
                "position_name": POSITION,
                "force": False,
                "reason": "发布后改动",
                "operator_name": "prompt7",
            }
            change_preview = response_json(client.post(f"/schedule/{current_cycle_id}/adjust/preview", json=change_body))
            response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/adjust/apply",
                    json={**change_body, "write_guard": change_preview["write_guard"]},
                )
            )
            changed_status = response_json(client.get(f"/schedule/{current_cycle_id}/publication"))
            if changed_status["state"] != "changed_after_publication":
                raise AssertionError("发布后改动未进入“发布后有变更”")
            if int(changed_status["execution_version"]["version_id"]) != int(first_current["version_id"]):
                raise AssertionError("发布后改动静默覆盖了员工执行版本")

            before_withdraw = database_snapshot(db_path, current_cycle_id, OPERATIONAL_TABLES)
            withdrawn = response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/publications/{first_current['publication_id']}/withdraw",
                    json={"operator_name": "prompt7", "note": "撤回验收"},
                )
            )
            after_withdraw = database_snapshot(db_path, current_cycle_id, OPERATIONAL_TABLES)
            assert_unchanged(before_withdraw, after_withdraw, "撤回动作")
            if withdrawn["publication_status"]["state"] != "withdrawn" or withdrawn["publication_status"]["execution_version"] is not None:
                raise AssertionError("撤回后仍存在当前执行版本")
            record_phase(report, "withdraw_does_not_change_schedule", before_withdraw, after_withdraw)

            stale_delivery = client.post(
                f"/schedule/{current_cycle_id}/publications/{first_current['publication_id']}/deliveries/status",
                json={"delivery_ids": [delivered_row["delivery_id"]], "status": "confirmed", "operator_name": "prompt7"},
            )
            if stale_delivery.status_code != 409:
                raise AssertionError("撤回后的历史发布仍允许新增交付状态")

            republished = publish_preview(client, current_cycle_id, publication_preview(client, current_cycle_id), "撤回后重发")
            if int(republished["publication_id"]) == int(first_current["publication_id"]):
                raise AssertionError("重新发布覆盖了历史发布记录")
            if int(republished["version_id"]) == int(first_current["version_id"]):
                raise AssertionError("发布后改动没有绑定新的明确版本")
            republished_deliveries = response_json(
                client.get(f"/schedule/{current_cycle_id}/publications/{republished['publication_id']}/deliveries")
            )
            changed_delivery = next(
                item for item in republished_deliveries["rows"]
                if int(item["employee_id"]) == int(post_publish_source["employee_id"])
            )
            if changed_delivery["status"] != "pending" or not changed_delivery["needs_reconfirmation"]:
                raise AssertionError("班次变化员工没有重置为需要再次发送和确认")
            if int(delivered_row["employee_id"]) != int(post_publish_source["employee_id"]):
                inherited_delivery = next(
                    item for item in republished_deliveries["rows"]
                    if int(item["employee_id"]) == int(delivered_row["employee_id"])
                )
                if inherited_delivery["status"] != "confirmed" or not inherited_delivery["status_inherited"]:
                    raise AssertionError("班次未变化员工没有保留原确认记录")
            old_deliveries = response_json(
                client.get(f"/schedule/{current_cycle_id}/publications/{first_current['publication_id']}/deliveries")
            )
            old_delivered = next(item for item in old_deliveries["rows"] if item["delivery_id"] == delivered_row["delivery_id"])
            if old_delivered["status"] != "confirmed" or int(old_delivered["version_id"]) != int(first_current["version_id"]):
                raise AssertionError("重新发布破坏了旧交付件及其版本身份")

            preview_source = current_day_assignment(db, current_cycle_id, current_start.isoformat())
            preview_change_body = {
                "schedule_date": current_start.isoformat(),
                "employee_id": int(preview_source["employee_id"]),
                "shift_id": night_shift if int(preview_source["shift_id"]) != night_shift else day_shift,
                "position_name": POSITION,
                "reason": "生成待发布版本",
                "operator_name": "prompt7",
            }
            preview_change = response_json(client.post(f"/schedule/{current_cycle_id}/adjust/preview", json=preview_change_body))
            response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/adjust/apply",
                    json={**preview_change_body, "write_guard": preview_change["write_guard"]},
                )
            )
            stale_publication_preview = publication_preview(client, current_cycle_id)
            latest_source = current_day_assignment(db, current_cycle_id, current_start.isoformat())
            stale_change_body = {
                "schedule_date": current_start.isoformat(),
                "employee_id": int(latest_source["employee_id"]),
                "shift_id": night_shift if int(latest_source["shift_id"]) != night_shift else day_shift,
                "position_name": POSITION,
                "reason": "使发布预览过期",
                "operator_name": "prompt7",
            }
            stale_change_preview = response_json(client.post(f"/schedule/{current_cycle_id}/adjust/preview", json=stale_change_body))
            response_json(
                client.post(
                    f"/schedule/{current_cycle_id}/adjust/apply",
                    json={**stale_change_body, "write_guard": stale_change_preview["write_guard"]},
                )
            )
            before_stale_publication = database_snapshot(db_path, current_cycle_id)
            stale_publication = client.post(
                f"/schedule/{current_cycle_id}/publications",
                json={
                    "version_id": stale_publication_preview["target_version"]["version_id"],
                    "write_guard": stale_publication_preview["write_guard"],
                    "operator_name": "prompt7",
                },
            )
            if stale_publication.status_code != 409:
                raise AssertionError("过期发布预览未被拒绝")
            after_stale_publication = database_snapshot(db_path, current_cycle_id)
            assert_unchanged(before_stale_publication, after_stale_publication, "过期发布预览")
            record_phase(report, "stale_publication_preview", before_stale_publication, after_stale_publication, http_status=409)

            final_publication = publish_preview(client, current_cycle_id, publication_preview(client, current_cycle_id), "最终重新发布")
            final_status = response_json(client.get(f"/schedule/{current_cycle_id}/publication"))
            if final_status["state"] != "published":
                raise AssertionError("最终状态不是已发布")
            if int(final_status["execution_version"]["version_id"]) != int(final_publication["version_id"]):
                raise AssertionError("最终员工执行版本与重新发布版本不一致")
            history = response_json(client.get(f"/schedule/{current_cycle_id}/publications"))
            report["final"] = {
                "publication_state": final_status["state"],
                "execution_version_id": final_status["execution_version"]["version_id"],
                "publication_history": [
                    {"publication_id": item["publication_id"], "version_id": item["version_id"], "action": item["action"]}
                    for item in history
                ],
                "delivery_summary": final_status["delivery_summary"],
                "protected_snapshot_digest": snapshot_digest(database_snapshot(db_path, current_cycle_id)),
            }

        report["status"] = "passed"
        return 0
    except Exception as exc:
        report["status"] = "failed"
        report["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        for batch_id in report.get("batch_ids") or []:
            batch_dir = ROOT / "tmp" / "schedule_candidate_batches" / str(batch_id)
            if batch_dir.parent == ROOT / "tmp" / "schedule_candidate_batches" and batch_dir.exists():
                shutil.rmtree(batch_dir)


def main() -> int:
    args = parse_args()
    result = run(args)
    print(f"cross-cycle release check passed: {(args.work_dir.resolve() / 'cross_cycle_release_report.json')}")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
