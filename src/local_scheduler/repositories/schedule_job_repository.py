from __future__ import annotations

import json
import sqlite3

from local_scheduler.position_scope import position_scope_contract
from local_scheduler.repositories.schedule_repository_values import (
    int_or_none as _int_or_none,
    json_object as _json_object,
)


class ScheduleJobRepositoryMixin:
    def replace_schedule_run_config(
        self,
        cycle_id: int,
        template: dict,
        rule_snapshot: dict,
        policy_snapshot: dict | None = None,
        position_scope: list[str] | None = None,
        backup_mode: str | None = None,
    ) -> dict:
        current = self.get_schedule_run_config(cycle_id) or {}
        scope_contract = position_scope_contract(
            position_scope if position_scope is not None else current.get("position_scope") or [],
            backup_mode if backup_mode is not None else current.get("backup_mode"),
        )
        template_id = str(template.get("template_id") or "balanced")
        template_name = str(template.get("template_name") or "平衡模式")
        template_json = json.dumps(template, ensure_ascii=False, default=str)
        rule_snapshot_json = json.dumps(rule_snapshot, ensure_ascii=False, default=str)
        policy_snapshot_json = json.dumps(policy_snapshot or {}, ensure_ascii=False, default=str)
        self.conn.execute(
            """
            INSERT INTO schedule_run_history(
                cycle_id, template_id, template_name,
                template_snapshot_json, rule_snapshot_json, policy_snapshot_json,
                position_scope_json, backup_mode, created_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (
                cycle_id, template_id, template_name, template_json, rule_snapshot_json,
                policy_snapshot_json, json.dumps(scope_contract["position_scope"], ensure_ascii=False),
                scope_contract["backup_mode"],
            ),
        )
        self.conn.execute(
            """
            INSERT INTO schedule_run_config(
                cycle_id, template_id, template_name,
                template_snapshot_json, rule_snapshot_json, policy_snapshot_json,
                position_scope_json, backup_mode, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(cycle_id) DO UPDATE SET
                template_id = excluded.template_id,
                template_name = excluded.template_name,
                template_snapshot_json = excluded.template_snapshot_json,
                rule_snapshot_json = excluded.rule_snapshot_json,
                policy_snapshot_json = excluded.policy_snapshot_json,
                position_scope_json = excluded.position_scope_json,
                backup_mode = excluded.backup_mode,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                cycle_id,
                template_id,
                template_name,
                template_json,
                rule_snapshot_json,
                policy_snapshot_json,
                json.dumps(scope_contract["position_scope"], ensure_ascii=False),
                scope_contract["backup_mode"],
            ),
        )
        return self.get_schedule_run_config(cycle_id) or {
            "cycle_id": cycle_id,
            "template_id": template_id,
            "template_name": template_name,
            "template": template,
            "rule_snapshot": rule_snapshot,
            "policy_snapshot": policy_snapshot or {},
            **scope_contract,
            "updated_at": "",
        }

    def get_schedule_run_config(self, cycle_id: int) -> dict | None:
        row = self.conn.execute(
            """
            SELECT cycle_id, template_id, template_name,
                   template_snapshot_json, rule_snapshot_json, policy_snapshot_json,
                   position_scope_json, backup_mode, updated_at
            FROM schedule_run_config
            WHERE cycle_id = ?
            """,
            (cycle_id,),
        ).fetchone()
        if not row:
            return None
        try:
            template = json.loads(row["template_snapshot_json"] or "{}")
        except json.JSONDecodeError:
            template = {}
        try:
            rule_snapshot = json.loads(row["rule_snapshot_json"] or "{}")
        except json.JSONDecodeError:
            rule_snapshot = {}
        try:
            policy_snapshot = json.loads(row["policy_snapshot_json"] or "{}")
        except json.JSONDecodeError:
            policy_snapshot = {}
        try:
            position_scope = json.loads(row["position_scope_json"] or "[]")
        except json.JSONDecodeError:
            position_scope = []
        scope_contract = position_scope_contract(
            position_scope if isinstance(position_scope, list) else [],
            row["backup_mode"],
        )
        return {
            "cycle_id": int(row["cycle_id"]),
            "template_id": row["template_id"],
            "template_name": row["template_name"],
            "template": template if isinstance(template, dict) else {},
            "rule_snapshot": rule_snapshot if isinstance(rule_snapshot, dict) else {},
            "policy_snapshot": policy_snapshot if isinstance(policy_snapshot, dict) else {},
            **scope_contract,
            "updated_at": row["updated_at"],
        }

    def _schedule_job_row_to_dict(self, row: sqlite3.Row | dict) -> dict:
        item = dict(row)
        try:
            result = json.loads(item.get("result_json") or "{}")
        except json.JSONDecodeError:
            result = {}
        item["cycle_id"] = int(item["cycle_id"])
        item["base_version_id"] = _int_or_none(item.get("base_version_id"))
        item["job_kind"] = str(item.get("job_kind") or "auto_schedule")
        item["max_time_seconds"] = int(item.get("max_time_seconds") or 0)
        item["performance_profile"] = str(item.get("performance_profile") or "balanced")
        item["progress_percent"] = int(item.get("progress_percent") or 0)
        item["process_id"] = _int_or_none(item.get("process_id"))
        item["result"] = result if isinstance(result, dict) else {}
        item["write_guard"] = _json_object(item.get("write_guard_json"))
        try:
            position_scope = json.loads(item.get("position_scope_json") or "[]")
        except json.JSONDecodeError:
            position_scope = []
        item.update(position_scope_contract(position_scope if isinstance(position_scope, list) else [], item.get("backup_mode")))
        item.pop("result_json", None)
        item.pop("write_guard_json", None)
        item.pop("position_scope_json", None)
        item.pop("active_slot", None)
        return item

    def create_schedule_job(
        self,
        job_id: str,
        cycle_id: int,
        base_version_id: int | None,
        performance_profile: str,
        job_kind: str = "auto_schedule",
        position_scope: list[str] | None = None,
        backup_mode: str | None = None,
        write_guard: dict | None = None,
    ) -> dict:
        scope_contract = position_scope_contract(position_scope or [], backup_mode)
        self.conn.execute(
            """
            INSERT INTO schedule_job(
                job_id, cycle_id, job_kind, status, active_slot, base_version_id,
                performance_profile, position_scope_json, backup_mode,
                write_guard_json, max_time_seconds, phase, message
            )
            VALUES(?, ?, ?, 'queued', 1, ?, ?, ?, ?, ?, 0, '排队中', '等待本机求解进程启动')
            """,
            (
                job_id, cycle_id, job_kind, base_version_id, performance_profile,
                json.dumps(scope_contract["position_scope"], ensure_ascii=False), scope_contract["backup_mode"],
                json.dumps(write_guard or {}, ensure_ascii=False, default=str),
            ),
        )
        job = self.get_schedule_job(job_id)
        if job is None:
            raise ValueError("创建排班任务失败。")
        return job

    def get_schedule_job(self, job_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM schedule_job WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        return self._schedule_job_row_to_dict(row) if row else None

    def list_schedule_jobs(self, cycle_id: int, limit: int = 20, job_kind: str | None = "auto_schedule") -> list[dict]:
        where = "WHERE cycle_id = ?"
        params: list[object] = [cycle_id]
        if job_kind is not None:
            where += " AND job_kind = ?"
            params.append(job_kind)
        params.append(max(1, int(limit)))
        rows = self.conn.execute(
            f"""
            SELECT * FROM schedule_job
            {where}
            ORDER BY created_at DESC, job_id DESC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()
        return [self._schedule_job_row_to_dict(row) for row in rows]

    def active_schedule_job(self) -> dict | None:
        row = self.conn.execute(
            """
            SELECT * FROM schedule_job
            WHERE active_slot = 1
            ORDER BY created_at DESC, job_id DESC
            LIMIT 1
            """
        ).fetchone()
        return self._schedule_job_row_to_dict(row) if row else None

    def update_schedule_job(self, job_id: str, **values) -> dict | None:
        allowed = {
            "status",
            "active_slot",
            "progress_percent",
            "phase",
            "message",
            "result_json",
            "error_message",
            "process_id",
            "started_at",
            "finished_at",
        }
        updates = [(key, value) for key, value in values.items() if key in allowed]
        if not updates:
            return self.get_schedule_job(job_id)
        columns = [f"{key} = ?" for key, _ in updates]
        params = [value for _, value in updates]
        columns.append("updated_at = CURRENT_TIMESTAMP")
        params.append(job_id)
        self.conn.execute(
            f"UPDATE schedule_job SET {', '.join(columns)} WHERE job_id = ?",
            tuple(params),
        )
        return self.get_schedule_job(job_id)

    def delete_schedule_job(self, job_id: str, job_kind: str | None = None) -> int:
        if job_kind is None:
            cursor = self.conn.execute("DELETE FROM schedule_job WHERE job_id = ?", (job_id,))
        else:
            cursor = self.conn.execute(
                "DELETE FROM schedule_job WHERE job_id = ? AND job_kind = ?",
                (job_id, job_kind),
            )
        return int(cursor.rowcount)

    def delete_schedule_jobs_by_kind(self, job_kind: str) -> int:
        cursor = self.conn.execute("DELETE FROM schedule_job WHERE job_kind = ?", (job_kind,))
        return int(cursor.rowcount)

    def interrupt_active_schedule_jobs(self, message: str) -> int:
        cursor = self.conn.execute(
            """
            UPDATE schedule_job
            SET status = 'interrupted',
                active_slot = NULL,
                phase = '已中断',
                message = ?,
                result_json = ?,
                finished_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE active_slot = 1
            """,
            (message, json.dumps({"termination_reason": "interrupted", "summary": message}, ensure_ascii=False)),
        )
        return int(cursor.rowcount)
