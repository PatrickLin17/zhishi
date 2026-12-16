from __future__ import annotations

import json
import sqlite3
from typing import Iterable

from local_scheduler.position_scope import position_scope_contract
from local_scheduler.repositories.schedule_repository_values import (
    int_or_none as _int_or_none,
    json_array as _json_array,
    json_object as _json_object,
    truthy as _truthy,
)


class ScheduleCandidateRepositoryMixin:
    def _candidate_plan_row_to_dict(self, row: sqlite3.Row | dict) -> dict:
        item = dict(row)
        item["sequence"] = int(item.get("sequence") or 0)
        item["result"] = _json_object(item.get("result_json"))
        item["metrics"] = _json_object(item.get("metrics_json"))
        item["employee_deltas"] = _json_array(item.get("employee_deltas_json"))
        item.pop("result_json", None)
        item.pop("metrics_json", None)
        item.pop("employee_deltas_json", None)
        return item

    def _candidate_batch_row_to_dict(self, row: sqlite3.Row | dict) -> dict:
        item = dict(row)
        item["cycle_id"] = int(item.get("cycle_id") or 0)
        item["base_version_id"] = _int_or_none(item.get("base_version_id"))
        item["progress_percent"] = int(item.get("progress_percent") or 0)
        item["policy_snapshot"] = _json_object(item.get("policy_snapshot_json"))
        item["rule_template"] = _json_object(item.get("rule_template_json"))
        item["rule_snapshot"] = _json_object(item.get("rule_snapshot_json"))
        item["base_schedule"] = _json_array(item.get("base_schedule_json"))
        item["base_metrics"] = _json_object(item.get("base_metrics_json"))
        item["base_employee_loads"] = _json_array(item.get("base_employee_load_json"))
        item["write_guard"] = _json_object(item.get("write_guard_json"))
        item.update(position_scope_contract(_json_array(item.get("position_scope_json")), item.get("backup_mode")))
        for key in (
            "policy_snapshot_json",
            "rule_template_json",
            "rule_snapshot_json",
            "base_schedule_json",
            "base_metrics_json",
            "base_employee_load_json",
            "write_guard_json",
            "position_scope_json",
        ):
            item.pop(key, None)
        return item

    def create_candidate_batch(
        self,
        batch_id: str,
        worker_job_id: str,
        cycle_id: int,
        base_version_id: int | None,
        performance_profile: str,
        policy_snapshot: dict,
        rule_template: dict,
        rule_snapshot: dict,
        base_schedule: list[dict],
        base_metrics: dict,
        base_employee_loads: list[dict],
        profiles: list[str],
        position_scope: list[str] | None = None,
        backup_mode: str | None = None,
        write_guard: dict | None = None,
    ) -> dict:
        scope_contract = position_scope_contract(position_scope or [], backup_mode)
        self.conn.execute(
            """
            INSERT INTO schedule_candidate_batch(
                batch_id, worker_job_id, cycle_id, status, base_version_id,
                performance_profile, policy_snapshot_json, position_scope_json,
                backup_mode, rule_template_json,
                rule_snapshot_json, base_schedule_json, base_metrics_json,
                base_employee_load_json, write_guard_json, phase, message
            )
            VALUES(?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '排队中', '等待四份候选顺序求解')
            """,
            (
                batch_id,
                worker_job_id,
                cycle_id,
                base_version_id,
                performance_profile,
                json.dumps(policy_snapshot, ensure_ascii=False, default=str),
                json.dumps(scope_contract["position_scope"], ensure_ascii=False),
                scope_contract["backup_mode"],
                json.dumps(rule_template, ensure_ascii=False, default=str),
                json.dumps(rule_snapshot, ensure_ascii=False, default=str),
                json.dumps(base_schedule, ensure_ascii=False, default=str),
                json.dumps(base_metrics, ensure_ascii=False, default=str),
                json.dumps(base_employee_loads, ensure_ascii=False, default=str),
                json.dumps(write_guard or {}, ensure_ascii=False, default=str),
            ),
        )
        for sequence, profile in enumerate(profiles, start=1):
            self.conn.execute(
                """
                INSERT INTO schedule_candidate_plan(plan_id, batch_id, profile, sequence)
                VALUES(?, ?, ?, ?)
                """,
                (f"{batch_id}:{profile}", batch_id, profile, sequence),
            )
        batch = self.get_candidate_batch(batch_id)
        if batch is None:
            raise ValueError("创建候选批次失败。")
        return batch

    def get_candidate_batch(self, batch_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM schedule_candidate_batch WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        if row is None:
            return None
        item = self._candidate_batch_row_to_dict(row)
        item["plans"] = self.list_candidate_plans(batch_id)
        return item

    def list_candidate_batches(self, cycle_id: int, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT * FROM schedule_candidate_batch
            WHERE cycle_id = ?
            ORDER BY created_at DESC, batch_id DESC
            LIMIT ?
            """,
            (cycle_id, max(1, int(limit))),
        ).fetchall()
        result: list[dict] = []
        for row in rows:
            item = self._candidate_batch_row_to_dict(row)
            item["plans"] = self.list_candidate_plans(str(item["batch_id"]))
            result.append(item)
        return result

    def update_candidate_batch(self, batch_id: str, **values) -> dict | None:
        json_columns = {
            "policy_snapshot": "policy_snapshot_json",
            "rule_template": "rule_template_json",
            "rule_snapshot": "rule_snapshot_json",
            "base_schedule": "base_schedule_json",
            "base_metrics": "base_metrics_json",
            "base_employee_loads": "base_employee_load_json",
        }
        allowed = {
            "status",
            "progress_percent",
            "phase",
            "message",
            "error_message",
            "started_at",
            "finished_at",
            *json_columns.keys(),
        }
        updates: list[tuple[str, object]] = []
        for key, value in values.items():
            if key not in allowed:
                continue
            column = json_columns.get(key, key)
            if key in json_columns:
                value = json.dumps(value, ensure_ascii=False, default=str)
            updates.append((column, value))
        if not updates:
            return self.get_candidate_batch(batch_id)
        columns = [f"{column} = ?" for column, _ in updates]
        params = [value for _, value in updates]
        columns.append("updated_at = CURRENT_TIMESTAMP")
        params.append(batch_id)
        self.conn.execute(
            f"UPDATE schedule_candidate_batch SET {', '.join(columns)} WHERE batch_id = ?",
            tuple(params),
        )
        return self.get_candidate_batch(batch_id)

    def interrupt_active_candidate_batches(self, message: str) -> int:
        rows = self.conn.execute(
            "SELECT batch_id FROM schedule_candidate_batch WHERE status IN ('queued', 'running', 'cancelling')"
        ).fetchall()
        batch_ids = [str(row["batch_id"]) for row in rows]
        if batch_ids:
            placeholders = ", ".join("?" for _ in batch_ids)
            self.conn.execute(
                f"""
                UPDATE schedule_candidate_batch
                SET status = 'interrupted',
                    phase = '已中断',
                    message = ?,
                    error_message = ?,
                    finished_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE batch_id IN ({placeholders})
                """,
                (message, message, *batch_ids),
            )
            self.conn.execute(
                f"""
                UPDATE schedule_candidate_plan
                SET status = 'failed',
                    error_message = ?,
                    finished_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE batch_id IN ({placeholders})
                  AND status IN ('pending', 'running')
                """,
                (message, *batch_ids),
            )
        # Candidate batches own their worker process, so they must release the
        # shared active slot themselves instead of depending on the automatic
        # job service's startup order.
        self.conn.execute(
            """
            UPDATE schedule_job
            SET status = 'interrupted',
                active_slot = NULL,
                phase = '已中断',
                message = ?,
                result_json = ?,
                error_message = ?,
                finished_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE job_kind = 'candidate_batch' AND active_slot = 1
            """,
            (
                message,
                json.dumps({"termination_reason": "interrupted", "summary": message}, ensure_ascii=False),
                message,
            ),
        )
        return len(batch_ids)

    def finish_unresolved_candidate_plans(self, batch_id: str, status: str, error_message: str) -> int:
        cursor = self.conn.execute(
            """
            UPDATE schedule_candidate_plan
            SET status = ?,
                error_message = CASE WHEN error_message = '' THEN ? ELSE error_message END,
                finished_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE batch_id = ? AND status IN ('pending', 'running')
            """,
            (status, error_message, batch_id),
        )
        return int(cursor.rowcount)

    def get_candidate_plan(self, batch_id: str, plan_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM schedule_candidate_plan WHERE batch_id = ? AND plan_id = ?",
            (batch_id, plan_id),
        ).fetchone()
        return self._candidate_plan_row_to_dict(row) if row else None

    def get_candidate_plan_by_profile(self, batch_id: str, profile: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM schedule_candidate_plan WHERE batch_id = ? AND profile = ?",
            (batch_id, profile),
        ).fetchone()
        return self._candidate_plan_row_to_dict(row) if row else None

    def list_candidate_plans(self, batch_id: str) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT * FROM schedule_candidate_plan
            WHERE batch_id = ?
            ORDER BY sequence, plan_id
            """,
            (batch_id,),
        ).fetchall()
        return [self._candidate_plan_row_to_dict(row) for row in rows]

    def update_candidate_plan(self, batch_id: str, plan_id: str, **values) -> dict | None:
        json_columns = {
            "result": "result_json",
            "metrics": "metrics_json",
            "employee_deltas": "employee_deltas_json",
        }
        allowed = {
            "status",
            "solver_status",
            "summary",
            "error_message",
            "started_at",
            "finished_at",
            *json_columns.keys(),
        }
        updates: list[tuple[str, object]] = []
        for key, value in values.items():
            if key not in allowed:
                continue
            column = json_columns.get(key, key)
            if key in json_columns:
                value = json.dumps(value, ensure_ascii=False, default=str)
            updates.append((column, value))
        if not updates:
            return self.get_candidate_plan(batch_id, plan_id)
        columns = [f"{column} = ?" for column, _ in updates]
        params = [value for _, value in updates]
        columns.append("updated_at = CURRENT_TIMESTAMP")
        params.extend([batch_id, plan_id])
        self.conn.execute(
            f"UPDATE schedule_candidate_plan SET {', '.join(columns)} WHERE batch_id = ? AND plan_id = ?",
            tuple(params),
        )
        return self.get_candidate_plan(batch_id, plan_id)

    def replace_candidate_plan_assignments(self, batch_id: str, plan_id: str, rows: Iterable[dict]) -> int:
        self.conn.execute("DELETE FROM schedule_candidate_plan_assignment WHERE plan_id = ?", (plan_id,))
        count = 0
        for row in rows:
            schedule_date = str(row.get("schedule_date") or row.get("date") or "")[:10]
            employee_id = _int_or_none(row.get("employee_id"))
            if not schedule_date or employee_id is None:
                continue
            self.conn.execute(
                """
                INSERT INTO schedule_candidate_plan_assignment(
                    plan_id, schedule_date, employee_id, employee_code, employee_name,
                    shift_id, shift_code, shift_name, position_name, is_backup,
                    source, is_locked, status, explanation
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_id,
                    schedule_date,
                    employee_id,
                    str(row.get("employee_code") or ""),
                    str(row.get("employee_name") or ""),
                    _int_or_none(row.get("shift_id")),
                    str(row.get("shift_code") or ""),
                    str(row.get("shift_name") or ""),
                    str(row.get("position_name") or ""),
                    1 if _truthy(row.get("is_backup")) else 0,
                    str(row.get("source") or "auto"),
                    1 if _truthy(row.get("is_locked")) else 0,
                    str(row.get("status") or "draft"),
                    str(row.get("explanation") or ""),
                ),
            )
            count += 1
        return count

    def list_candidate_plan_assignment_rows(self, batch_id: str, plan_id: str) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT a.*
            FROM schedule_candidate_plan_assignment a
            JOIN schedule_candidate_plan p ON p.plan_id = a.plan_id
            WHERE p.batch_id = ? AND a.plan_id = ?
            ORDER BY a.schedule_date, a.shift_code, a.employee_code, a.employee_id
            """,
            (batch_id, plan_id),
        ).fetchall()
        return [dict(row) for row in rows]
