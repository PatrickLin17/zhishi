from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from typing import Iterable

from local_scheduler.models import Request
from local_scheduler.repositories.schedule_repository_values import date_text as _date_text


HARD_REQUEST_TYPES = {"leave", "training", "unavailable", "only", "lastday"}
SOFT_REQUEST_TYPES = {"rest_prefer", "must_work", "prefer", "avoid"}
PENDING_REQUEST_SOURCES = {
    "standard_request_template",
    "existing_request_template",
    "request_matrix",
}


def _parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def _request_default_status(request: Request) -> str:
    if request.request_type in HARD_REQUEST_TYPES or request.request_type == "note":
        return "applied"
    if request.request_type in SOFT_REQUEST_TYPES and request.source in PENDING_REQUEST_SOURCES:
        return "pending"
    return "adopted" if request.request_type in SOFT_REQUEST_TYPES else "applied"


class ScheduleRequestRepositoryMixin:
    def _request_version_id(self, cycle_id: int) -> int | None:
        version = self.current_schedule_version(cycle_id)
        return int(version["version_id"]) if version else None

    def _log_request_event(
        self,
        request_id: int,
        cycle_id: int,
        bound_version_id: int | None,
        action: str,
        before: dict | None,
        after: dict | None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO schedule_request_event(
                request_id, cycle_id, bound_version_id, action, before_json, after_json
            )
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                request_id,
                cycle_id,
                bound_version_id,
                action,
                json.dumps(before or {}, ensure_ascii=False, default=str),
                json.dumps(after or {}, ensure_ascii=False, default=str),
            ),
        )

    def _request_row(self, cycle_id: int, request_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM schedule_request WHERE cycle_id = ? AND id = ?",
            (cycle_id, request_id),
        ).fetchone()

    def add_requests(
        self,
        cycle_id: int,
        requests: Iterable[Request],
        clear_source: str | None = None,
        *,
        decision_status: str | None = None,
    ) -> int:
        if clear_source:
            self.reopen_repayments_for_request_sources(cycle_id, [clear_source])
            self.conn.execute(
                "DELETE FROM schedule_request WHERE cycle_id = ? AND source = ?",
                (cycle_id, clear_source),
            )
        count = 0
        bound_version_id = self._request_version_id(cycle_id)
        for req in requests:
            status = decision_status or _request_default_status(req)
            cursor = self.conn.execute(
                """
                INSERT INTO schedule_request(
                    cycle_id, employee_id, request_date, request_type, target_shift_id,
                    target_shift_name, target_employee_id, leave_type, raw_value, remarks, source,
                    decision_status, bound_version_id
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle_id,
                    req.employee_id,
                    req.request_date.isoformat(),
                    req.request_type,
                    req.target_shift_id,
                    req.target_shift_name,
                    req.target_employee_id,
                    req.leave_type,
                    req.raw_value,
                    req.remarks,
                    req.source,
                    status,
                    bound_version_id,
                ),
            )
            request_id = int(cursor.lastrowid)
            row = self._request_row(cycle_id, request_id)
            self._log_request_event(
                request_id,
                cycle_id,
                bound_version_id,
                "registered",
                {},
                dict(row) if row else {},
            )
            count += 1
        return count

    def replace_request_cell(
        self,
        cycle_id: int,
        employee_id: int,
        request_date: date | str,
        request: Request | None,
        *,
        remark: bool = False,
    ) -> tuple[int, int]:
        if remark:
            rows = self.conn.execute(
                "SELECT * FROM schedule_request WHERE cycle_id = ? AND employee_id = ? AND request_type = 'note'",
                (cycle_id, employee_id),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT *
                FROM schedule_request
                WHERE cycle_id = ? AND employee_id = ? AND request_date = ? AND request_type <> 'note'
                """,
                (cycle_id, employee_id, _date_text(request_date)),
            ).fetchall()
        request_ids = [int(row["id"]) for row in rows]
        self.reopen_repayments_for_request_ids(request_ids)
        bound_version_id = self._request_version_id(cycle_id)
        if request is None:
            changed = 0
            for row in rows:
                if str(row["decision_status"] or "") == "cancelled":
                    continue
                before = dict(row)
                self.conn.execute(
                    """
                    UPDATE schedule_request
                    SET decision_status = 'cancelled', bound_version_id = ?,
                        revision = revision + 1, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (bound_version_id, int(row["id"])),
                )
                after = self._request_row(cycle_id, int(row["id"]))
                self._log_request_event(
                    int(row["id"]), cycle_id, bound_version_id, "cancelled",
                    before, dict(after) if after else {},
                )
                changed += 1
            return changed, 0

        if not rows:
            return 0, self.add_requests(cycle_id, [request])

        primary = max(rows, key=lambda item: int(item["id"]))
        for row in rows:
            if int(row["id"]) == int(primary["id"]):
                continue
            self._log_request_event(
                int(row["id"]), cycle_id, bound_version_id, "superseded", dict(row), {},
            )
            self.conn.execute("DELETE FROM schedule_request WHERE id = ?", (int(row["id"]),))
        request_id = int(primary["id"])
        status = _request_default_status(request)
        self.conn.execute(
            """
            UPDATE schedule_request
            SET employee_id = ?, request_date = ?, request_type = ?, target_shift_id = ?,
                target_shift_name = ?, target_employee_id = ?, leave_type = ?, raw_value = ?,
                remarks = ?, source = ?, decision_status = ?, bound_version_id = ?,
                revision = revision + 1, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                request.employee_id,
                request.request_date.isoformat(),
                request.request_type,
                request.target_shift_id,
                request.target_shift_name,
                request.target_employee_id,
                request.leave_type,
                request.raw_value,
                request.remarks,
                request.source,
                status,
                bound_version_id,
                request_id,
            ),
        )
        after = self._request_row(cycle_id, request_id)
        self._log_request_event(
            request_id, cycle_id, bound_version_id, "modified", dict(primary), dict(after) if after else {},
        )
        return len(rows), 0

    def delete_requests_by_sources(self, cycle_id: int, sources: Iterable[str]) -> int:
        source_values = [str(source).strip() for source in sources if str(source).strip()]
        if not source_values:
            return 0
        placeholders = ", ".join("?" for _ in source_values)
        self.reopen_repayments_for_request_sources(cycle_id, source_values)
        cursor = self.conn.execute(
            f"DELETE FROM schedule_request WHERE cycle_id = ? AND source IN ({placeholders})",
            (cycle_id, *source_values),
        )
        return cursor.rowcount

    def list_requests(self, cycle_id: int, *, include_inactive: bool = False) -> list[Request]:
        status_filter = "" if include_inactive else "AND decision_status IN ('applied', 'adopted')"
        rows = self.conn.execute(
            f"""
            SELECT employee_id, request_date, request_type, target_shift_id, target_shift_name,
                   target_employee_id, leave_type, raw_value, remarks, source
            FROM schedule_request
            WHERE cycle_id = ? {status_filter}
            ORDER BY request_date, id
            """,
            (cycle_id,),
        ).fetchall()
        return [
            Request(
                employee_id=row["employee_id"],
                request_date=_parse_date(row["request_date"]),
                request_type=row["request_type"],
                target_shift_id=row["target_shift_id"],
                target_shift_name=row["target_shift_name"],
                target_employee_id=row["target_employee_id"],
                leave_type=row["leave_type"],
                raw_value=row["raw_value"],
                remarks=row["remarks"],
                source=row["source"],
            )
            for row in rows
        ]

    def list_request_rows(self, cycle_id: int, *, include_inactive: bool = True) -> list[sqlite3.Row]:
        status_filter = "" if include_inactive else "AND r.decision_status IN ('applied', 'adopted')"
        return self.conn.execute(
            f"""
            SELECT r.id,
                   r.cycle_id,
                   r.request_date,
                   COALESCE(e.name, '') AS employee_name,
                   COALESCE(e.employee_code, '') AS employee_code,
                   COALESCE(e.alias, '') AS alias,
                   r.request_type,
                   r.target_shift_id,
                   r.target_shift_name,
                   r.leave_type,
                   r.raw_value,
                   r.remarks,
                   r.source,
                   r.decision_status,
                   r.bound_version_id,
                   r.revision,
                   r.created_at,
                   r.updated_at,
                   COALESCE(r.employee_id, '') AS employee_id
            FROM schedule_request r
            LEFT JOIN employee e ON e.id = r.employee_id
            WHERE r.cycle_id = ?
            {status_filter}
            ORDER BY r.id
            """,
            (cycle_id,),
        ).fetchall()

    def request_workflow_row(self, cycle_id: int, request_id: int) -> sqlite3.Row | None:
        rows = self.conn.execute(
            """
            SELECT r.*, COALESCE(e.name, '') AS employee_name,
                   COALESCE(e.employee_code, '') AS employee_code,
                   COALESCE(e.alias, '') AS alias
            FROM schedule_request r
            LEFT JOIN employee e ON e.id = r.employee_id
            WHERE r.cycle_id = ? AND r.id = ?
            """,
            (cycle_id, request_id),
        ).fetchone()
        return rows

    def update_request_decision(
        self,
        cycle_id: int,
        request_id: int,
        decision_status: str,
    ) -> sqlite3.Row:
        before_row = self.request_workflow_row(cycle_id, request_id)
        if before_row is None:
            raise ValueError("这条员工需求已不存在，请刷新后重试。")
        bound_version_id = self._request_version_id(cycle_id)
        self.conn.execute(
            """
            UPDATE schedule_request
            SET decision_status = ?, bound_version_id = ?, revision = revision + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE cycle_id = ? AND id = ?
            """,
            (decision_status, bound_version_id, cycle_id, request_id),
        )
        after_row = self.request_workflow_row(cycle_id, request_id)
        if after_row is None:
            raise ValueError("这条员工需求已不存在，请刷新后重试。")
        self._log_request_event(
            request_id,
            cycle_id,
            bound_version_id,
            "decision_changed",
            dict(before_row),
            dict(after_row),
        )
        return after_row

    def request_history_rows(self, cycle_id: int, request_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT event_id, request_id, cycle_id, bound_version_id, action,
                   before_json, after_json, created_at
            FROM schedule_request_event
            WHERE cycle_id = ? AND request_id = ?
            ORDER BY event_id DESC
            """,
            (cycle_id, request_id),
        ).fetchall()
