from __future__ import annotations

import json
import sqlite3


class AttendanceRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    @staticmethod
    def _hydrate(row: sqlite3.Row | dict | None) -> dict | None:
        if row is None:
            return None
        item = dict(row)
        try:
            planned = json.loads(str(item.get("planned_assignment_json") or "{}"))
        except json.JSONDecodeError:
            planned = {}
        item["planned_assignment"] = planned if isinstance(planned, dict) else {}
        item.pop("planned_assignment_json", None)
        return item

    def get(self, cycle_id: int, exception_id: int) -> dict | None:
        row = self.conn.execute(
            """
            SELECT ae.*,
                   employee.employee_code,
                   employee.name AS employee_name,
                   employee.alias AS employee_alias,
                   actual.employee_code AS actual_employee_code,
                   actual.name AS actual_employee_name,
                   actual.alias AS actual_employee_alias,
                   shift.shift_code AS actual_shift_code,
                   shift.name AS actual_shift_name
            FROM attendance_exception ae
            JOIN employee ON employee.id = ae.employee_id
            LEFT JOIN employee actual ON actual.id = ae.actual_employee_id
            LEFT JOIN shift ON shift.id = ae.actual_shift_id
            WHERE ae.cycle_id = ? AND ae.exception_id = ?
            """,
            (cycle_id, exception_id),
        ).fetchone()
        return self._hydrate(row)

    def list(self, cycle_id: int, include_revoked: bool = False) -> list[dict]:
        status_clause = "" if include_revoked else "AND ae.status = 'active'"
        rows = self.conn.execute(
            f"""
            SELECT ae.*,
                   employee.employee_code,
                   employee.name AS employee_name,
                   employee.alias AS employee_alias,
                   actual.employee_code AS actual_employee_code,
                   actual.name AS actual_employee_name,
                   actual.alias AS actual_employee_alias,
                   shift.shift_code AS actual_shift_code,
                   shift.name AS actual_shift_name
            FROM attendance_exception ae
            JOIN employee ON employee.id = ae.employee_id
            LEFT JOIN employee actual ON actual.id = ae.actual_employee_id
            LEFT JOIN shift ON shift.id = ae.actual_shift_id
            WHERE ae.cycle_id = ? {status_clause}
            ORDER BY ae.attendance_date DESC, ae.exception_id DESC
            """,
            (cycle_id,),
        ).fetchall()
        return [item for row in rows if (item := self._hydrate(row)) is not None]

    def find_active(self, publication_id: int, employee_id: int, attendance_date: str, exception_type: str) -> dict | None:
        row = self.conn.execute(
            """
            SELECT * FROM attendance_exception
            WHERE publication_id = ? AND employee_id = ? AND attendance_date = ?
              AND exception_type = ? AND status = 'active'
            LIMIT 1
            """,
            (publication_id, employee_id, attendance_date, exception_type),
        ).fetchone()
        return self._hydrate(row)

    def create(self, payload: dict) -> dict:
        cursor = self.conn.execute(
            """
            INSERT INTO attendance_exception(
                cycle_id, publication_id, version_id, publication_fingerprint,
                employee_id, attendance_date, exception_type, actual_at,
                actual_employee_id, actual_position_name, actual_shift_id,
                reason, note, source, planned_assignment_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["cycle_id"], payload["publication_id"], payload["version_id"],
                payload["publication_fingerprint"], payload["employee_id"],
                payload["attendance_date"], payload["exception_type"], payload.get("actual_at", ""),
                payload.get("actual_employee_id"), payload.get("actual_position_name", ""),
                payload.get("actual_shift_id"), payload.get("reason", ""), payload.get("note", ""),
                payload["source"], json.dumps(payload.get("planned_assignment") or {}, ensure_ascii=False, sort_keys=True),
            ),
        )
        exception_id = int(cursor.lastrowid)
        created = self.get(int(payload["cycle_id"]), exception_id)
        assert created is not None
        self.add_event(exception_id, "recorded", {}, created)
        return created

    def correct(self, current: dict, payload: dict) -> dict:
        self.conn.execute(
            """
            UPDATE attendance_exception SET
                employee_id = ?, attendance_date = ?, exception_type = ?, actual_at = ?,
                actual_employee_id = ?, actual_position_name = ?, actual_shift_id = ?,
                reason = ?, note = ?, planned_assignment_json = ?, revision = revision + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE exception_id = ? AND revision = ? AND status = 'active'
            """,
            (
                payload["employee_id"], payload["attendance_date"], payload["exception_type"],
                payload.get("actual_at", ""), payload.get("actual_employee_id"),
                payload.get("actual_position_name", ""), payload.get("actual_shift_id"),
                payload.get("reason", ""), payload.get("note", ""),
                json.dumps(payload.get("planned_assignment") or {}, ensure_ascii=False, sort_keys=True),
                current["exception_id"], current["revision"],
            ),
        )
        updated = self.get(int(current["cycle_id"]), int(current["exception_id"]))
        assert updated is not None
        self.add_event(int(current["exception_id"]), "corrected", current, updated)
        return updated

    def revoke(self, current: dict) -> dict:
        self.conn.execute(
            """
            UPDATE attendance_exception SET status = 'revoked', revision = revision + 1,
                updated_at = CURRENT_TIMESTAMP, revoked_at = CURRENT_TIMESTAMP
            WHERE exception_id = ? AND revision = ? AND status = 'active'
            """,
            (current["exception_id"], current["revision"]),
        )
        updated = self.get(int(current["cycle_id"]), int(current["exception_id"]))
        assert updated is not None
        self.add_event(int(current["exception_id"]), "revoked", current, updated)
        return updated

    def add_event(self, exception_id: int, action: str, before: dict, after: dict) -> None:
        def clean(value: dict) -> dict:
            return {key: item for key, item in value.items() if key not in {"events"}}

        self.conn.execute(
            """
            INSERT INTO attendance_exception_event(exception_id, action, before_json, after_json)
            VALUES(?, ?, ?, ?)
            """,
            (
                exception_id,
                action,
                json.dumps(clean(before), ensure_ascii=False, sort_keys=True, default=str),
                json.dumps(clean(after), ensure_ascii=False, sort_keys=True, default=str),
            ),
        )

    def events(self, exception_id: int) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT event_id, action, before_json, after_json, created_at
            FROM attendance_exception_event
            WHERE exception_id = ? ORDER BY event_id
            """,
            (exception_id,),
        ).fetchall()
        result: list[dict] = []
        for row in rows:
            item = dict(row)
            for source, target in (("before_json", "before"), ("after_json", "after")):
                try:
                    parsed = json.loads(str(item.pop(source) or "{}"))
                except json.JSONDecodeError:
                    parsed = {}
                item[target] = parsed if isinstance(parsed, dict) else {}
            result.append(item)
        return result
