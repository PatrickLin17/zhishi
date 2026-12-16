from __future__ import annotations

import json
import sqlite3
from typing import Iterable

from local_scheduler.position_scope import position_scope_contract
from local_scheduler.repositories.schedule_repository_values import (
    int_or_none as _int_or_none,
    json_array as _json_array,
    json_object as _json_object,
    none_if_blank as _none_if_blank,
)


class ScheduleVersionRepositoryMixin:
    def _version_row_to_dict(self, row: sqlite3.Row | dict) -> dict:
        item = dict(row)
        item["version_id"] = int(item["version_id"])
        item["cycle_id"] = int(item["cycle_id"])
        item["base_version_id"] = _int_or_none(item.get("base_version_id"))
        item["is_current"] = bool(int(item.get("is_current") or 0))
        item["assignment_count"] = int(item.get("assignment_count") or 0)
        item["rule_template"] = _json_object(item.get("rule_template_json"))
        item["rule_snapshot"] = _json_object(item.get("rule_snapshot_json"))
        item["score_snapshot"] = _json_object(item.get("score_snapshot_json"))
        item["conflict_snapshot"] = _json_array(item.get("conflict_snapshot_json"))
        item["fairness_snapshot"] = _json_array(item.get("fairness_snapshot_json"))
        item["policy_snapshot"] = _json_object(item.get("policy_snapshot_json"))
        item["forecast_snapshot"] = _json_array(item.get("forecast_snapshot_json"))
        item["upstream_cycle_id"] = _int_or_none(item.get("upstream_cycle_id"))
        item["upstream_publication_id"] = _int_or_none(item.get("upstream_publication_id"))
        item["upstream_version_id"] = _int_or_none(item.get("upstream_version_id"))
        item["upstream_status"] = str(item.get("upstream_status") or "")
        item["upstream_basis_fingerprint"] = str(item.get("upstream_basis_fingerprint") or "")
        item["upstream_fingerprint"] = str(item.get("upstream_fingerprint") or "")
        item["upstream_schedule"] = {
            "status": item["upstream_status"],
            "cycle_id": item["upstream_cycle_id"],
            "publication_id": item["upstream_publication_id"],
            "version_id": item["upstream_version_id"],
            "basis_fingerprint": item["upstream_basis_fingerprint"],
            "fingerprint": item["upstream_fingerprint"],
        }
        item.update(position_scope_contract(_json_array(item.get("position_scope_json")), item.get("backup_mode")))
        return item

    def list_schedule_versions(self, cycle_id: int) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT v.*,
                   COUNT(a.employee_id) AS assignment_count
            FROM schedule_version v
            LEFT JOIN schedule_version_assignment a ON a.version_id = v.version_id
            WHERE v.cycle_id = ?
            GROUP BY v.version_id
            ORDER BY v.created_at DESC, v.version_id DESC
            """,
            (cycle_id,),
        ).fetchall()
        return [self._version_row_to_dict(row) for row in rows]

    def get_schedule_version(self, cycle_id: int, version_id: int) -> dict | None:
        row = self.conn.execute(
            """
            SELECT v.*,
                   COUNT(a.employee_id) AS assignment_count
            FROM schedule_version v
            LEFT JOIN schedule_version_assignment a ON a.version_id = v.version_id
            WHERE v.cycle_id = ? AND v.version_id = ?
            GROUP BY v.version_id
            """,
            (cycle_id, version_id),
        ).fetchone()
        return self._version_row_to_dict(row) if row else None

    def current_schedule_version(self, cycle_id: int) -> dict | None:
        row = self.conn.execute(
            """
            SELECT v.*,
                   COUNT(a.employee_id) AS assignment_count
            FROM schedule_version v
            LEFT JOIN schedule_version_assignment a ON a.version_id = v.version_id
            WHERE v.cycle_id = ? AND v.is_current = 1
            GROUP BY v.version_id
            """,
            (cycle_id,),
        ).fetchone()
        return self._version_row_to_dict(row) if row else None

    def create_schedule_version(
        self,
        cycle_id: int,
        version_name: str,
        created_by_action: str,
        base_version_id: int | None,
        rule_template: dict | None,
        rule_snapshot: dict | None,
        score_snapshot: dict | None,
        conflict_snapshot: list[dict] | None,
        fairness_snapshot: list[dict] | None,
        note: str = "",
        is_current: bool = True,
        policy_snapshot: dict | None = None,
        forecast_snapshot: list[dict] | None = None,
        position_scope: list[str] | None = None,
        backup_mode: str | None = None,
        upstream_schedule: dict | None = None,
    ) -> dict:
        scope_contract = position_scope_contract(position_scope or [], backup_mode)
        upstream = dict(upstream_schedule or {})
        if is_current:
            self.conn.execute(
                "UPDATE schedule_version SET is_current = 0 WHERE cycle_id = ?",
                (cycle_id,),
            )
        cursor = self.conn.execute(
            """
            INSERT INTO schedule_version(
                cycle_id, version_name, created_by_action, base_version_id,
                rule_template_json, rule_snapshot_json, score_snapshot_json, conflict_snapshot_json,
                fairness_snapshot_json, policy_snapshot_json, forecast_snapshot_json,
                note, is_current, position_scope_json, backup_mode,
                upstream_cycle_id, upstream_publication_id, upstream_version_id,
                upstream_status, upstream_basis_fingerprint, upstream_fingerprint
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cycle_id,
                version_name,
                created_by_action,
                base_version_id,
                json.dumps(rule_template or {}, ensure_ascii=False, default=str),
                json.dumps(rule_snapshot or {}, ensure_ascii=False, default=str),
                json.dumps(score_snapshot or {}, ensure_ascii=False, default=str),
                json.dumps(conflict_snapshot or [], ensure_ascii=False, default=str),
                json.dumps(fairness_snapshot or [], ensure_ascii=False, default=str),
                json.dumps(policy_snapshot or {}, ensure_ascii=False, default=str),
                json.dumps(forecast_snapshot or [], ensure_ascii=False, default=str),
                note,
                1 if is_current else 0,
                json.dumps(scope_contract["position_scope"], ensure_ascii=False),
                scope_contract["backup_mode"],
                _int_or_none(upstream.get("cycle_id")),
                _int_or_none(upstream.get("publication_id")),
                _int_or_none(upstream.get("version_id")),
                str(upstream.get("status") or ""),
                str(upstream.get("basis_fingerprint") or ""),
                str(upstream.get("fingerprint") or ""),
            ),
        )
        version_id = int(cursor.lastrowid)
        self.conn.execute(
            """
            INSERT INTO schedule_version_assignment(
                version_id, schedule_date, employee_id, employee_code, employee_name,
                shift_id, shift_code, shift_name, position_name, is_backup, source,
                is_locked, status, explanation
            )
            SELECT ?, sd.schedule_date, sd.employee_id, e.employee_code, e.name,
                   sd.shift_id, COALESCE(s.shift_code, ''), COALESCE(s.name, ''),
                   sd.position_name, sd.is_backup, sd.source, sd.is_locked,
                   sd.status, sd.explanation
            FROM schedule_detail sd
            JOIN employee e ON e.id = sd.employee_id
            LEFT JOIN shift s ON s.id = sd.shift_id
            WHERE sd.cycle_id = ?
            ORDER BY sd.schedule_date, e.employee_code
            """,
            (version_id, cycle_id),
        )
        version = self.get_schedule_version(cycle_id, version_id)
        if version is None:
            raise ValueError("版本创建失败。")
        return version


    def update_schedule_version_name(self, cycle_id: int, version_id: int, version_name: str, note: str | None = None) -> dict:
        if not self.get_schedule_version(cycle_id, version_id):
            raise ValueError("找不到指定班表版本。")
        if note is None:
            self.conn.execute(
                """
                UPDATE schedule_version
                SET version_name = ?
                WHERE cycle_id = ? AND version_id = ?
                """,
                (version_name, cycle_id, version_id),
            )
        else:
            self.conn.execute(
                """
                UPDATE schedule_version
                SET version_name = ?, note = ?
                WHERE cycle_id = ? AND version_id = ?
                """,
                (version_name, note, cycle_id, version_id),
            )
        version = self.get_schedule_version(cycle_id, version_id)
        if version is None:
            raise ValueError("找不到指定班表版本。")
        return version

    def set_current_schedule_version(self, cycle_id: int, version_id: int) -> None:
        if not self.get_schedule_version(cycle_id, version_id):
            raise ValueError("找不到指定班表版本。")
        self.conn.execute("UPDATE schedule_version SET is_current = 0 WHERE cycle_id = ?", (cycle_id,))
        self.conn.execute(
            "UPDATE schedule_version SET is_current = 1 WHERE cycle_id = ? AND version_id = ?",
            (cycle_id, version_id),
        )

    def list_schedule_version_assignment_rows(self, cycle_id: int, version_id: int) -> list[dict]:
        if not self.get_schedule_version(cycle_id, version_id):
            raise ValueError("找不到指定班表版本。")
        rows = self.conn.execute(
            """
            SELECT va.*, v.cycle_id
            FROM schedule_version_assignment va
            JOIN schedule_version v ON v.version_id = va.version_id
            WHERE v.cycle_id = ? AND va.version_id = ?
            ORDER BY va.schedule_date, va.shift_code, va.employee_code
            """,
            (cycle_id, version_id),
        ).fetchall()
        return [dict(row) for row in rows]

    def restore_schedule_version_assignments(self, cycle_id: int, version_id: int) -> int:
        if not self.get_schedule_version(cycle_id, version_id):
            raise ValueError("找不到指定班表版本。")
        missing = self.conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_version_assignment va
            LEFT JOIN employee e ON e.id = va.employee_id
            LEFT JOIN shift s ON s.id = va.shift_id
            WHERE va.version_id = ?
              AND (e.id IS NULL OR (va.shift_id IS NOT NULL AND s.id IS NULL))
            """,
            (version_id,),
        ).fetchone()["count"]
        if missing:
            raise ValueError("版本快照引用的员工或班次已不存在，无法回滚。")
        self.conn.execute("DELETE FROM schedule_detail WHERE cycle_id = ?", (cycle_id,))
        cursor = self.conn.execute(
            """
            INSERT INTO schedule_detail(
                cycle_id, schedule_date, employee_id, shift_id, position_name,
                is_backup, source, is_locked, status, explanation,
                created_at, updated_at
            )
            SELECT ?, schedule_date, employee_id, shift_id, position_name,
                   is_backup, source, is_locked, status, explanation,
                   CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            FROM schedule_version_assignment
            WHERE version_id = ?
            ORDER BY schedule_date, employee_id
            """,
            (cycle_id, version_id),
        )
        return int(cursor.rowcount or 0)

    def replace_conflict_rows_from_snapshot(self, cycle_id: int, rows: list[dict]) -> None:
        self.conn.execute("DELETE FROM schedule_conflict WHERE cycle_id = ?", (cycle_id,))
        for row in rows:
            metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else _json_object(row.get("metadata_json"))
            self.conn.execute(
                """
                INSERT INTO schedule_conflict(
                    cycle_id, conflict_date, shift_id, employee_id, conflict_type,
                    severity, message, suggestion, resolution_status,
                    resolution_note, resolved_by, resolved_at, metadata_json
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle_id,
                    _none_if_blank(row.get("conflict_date") or row.get("date")),
                    _int_or_none(row.get("shift_id")),
                    _int_or_none(row.get("employee_id")),
                    str(row.get("conflict_type") or ""),
                    str(row.get("severity") or "warning"),
                    str(row.get("message") or ""),
                    str(row.get("suggestion") or ""),
                    str(row.get("resolution_status") or "open"),
                    str(row.get("resolution_note") or ""),
                    str(row.get("resolved_by") or ""),
                    _none_if_blank(row.get("resolved_at")),
                    json.dumps(metadata, ensure_ascii=False, default=str),
                ),
            )

    def link_change_logs_to_version(self, cycle_id: int, change_log_ids: Iterable[int], version_id: int) -> None:
        ids = [int(item) for item in change_log_ids if item not in (None, "")]
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        self.conn.execute(
            f"""
            UPDATE schedule_change_log
            SET version_id = ?
            WHERE cycle_id = ? AND id IN ({placeholders})
            """,
            (version_id, cycle_id, *ids),
        )
