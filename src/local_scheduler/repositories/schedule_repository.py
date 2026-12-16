from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from typing import Iterable

from local_scheduler.models import Assignment, Conflict, Cycle, LockedAssignment
from local_scheduler.position_scope import position_scope_contract
from local_scheduler.repositories.schedule_adjustment_repository import ScheduleAdjustmentRepositoryMixin
from local_scheduler.repositories.schedule_candidate_repository import ScheduleCandidateRepositoryMixin
from local_scheduler.repositories.schedule_fairness_repository import ScheduleFairnessRepositoryMixin
from local_scheduler.repositories.schedule_job_repository import ScheduleJobRepositoryMixin
from local_scheduler.repositories.schedule_input_repository import ScheduleInputRepositoryMixin
from local_scheduler.repositories.schedule_master_data_repository import ScheduleMasterDataRepositoryMixin
from local_scheduler.repositories.schedule_publication_repository import SchedulePublicationRepositoryMixin
from local_scheduler.repositories.schedule_request_repository import (
    HARD_REQUEST_TYPES,
    SOFT_REQUEST_TYPES,
    ScheduleRequestRepositoryMixin,
    _parse_date,
)
from local_scheduler.repositories.schedule_version_repository import ScheduleVersionRepositoryMixin
from local_scheduler.repositories.schedule_repository_values import (
    PERSONAL_CPD_PERCENT_MAX,
    PERSONAL_CPD_PERCENT_MIN,
    date_text as _date_text,
    int_or_none as _int_or_none,
    position_in_scope as _position_in_scope,
    split_positions as _split_positions,
    truthy as _truthy,
    valid_personal_cpd_percent,
)


class ScheduleRepository(
    ScheduleMasterDataRepositoryMixin,
    ScheduleInputRepositoryMixin,
    SchedulePublicationRepositoryMixin,
    ScheduleAdjustmentRepositoryMixin,
    ScheduleJobRepositoryMixin,
    ScheduleCandidateRepositoryMixin,
    ScheduleVersionRepositoryMixin,
    ScheduleFairnessRepositoryMixin,
    ScheduleRequestRepositoryMixin,
):
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def log_schedule_event(self, cycle_id: int, schedule_date: date | str, employee_id: int, operator_name: str, reason: str, old_content: str = "", new_content: str = "") -> int:
        return self._insert_change_log(cycle_id, _date_text(schedule_date), employee_id, None, None, operator_name, reason, old_content=old_content, new_content=new_content)

    def locked_assignments(self, cycle_id: int) -> list[LockedAssignment]:
        rows = self.conn.execute(
            """
            SELECT schedule_date, employee_id, shift_id, position_name
            FROM schedule_detail
            WHERE cycle_id = ? AND is_locked = 1
            """,
            (cycle_id,),
        ).fetchall()
        return [
            LockedAssignment(
                date=_parse_date(row["schedule_date"]),
                employee_id=row["employee_id"],
                shift_id=row["shift_id"],
                position_name=row["position_name"],
            )
            for row in rows
        ]

    def get_schedule_row(self, cycle_id: int, schedule_date: date | str, employee_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            """
            SELECT sd.*, e.employee_code, e.name AS employee_name, s.shift_code, s.name AS shift_name
            FROM schedule_detail sd
            JOIN employee e ON e.id = sd.employee_id
            LEFT JOIN shift s ON s.id = sd.shift_id
            WHERE sd.cycle_id = ? AND sd.schedule_date = ? AND sd.employee_id = ?
            """,
            (cycle_id, _date_text(schedule_date), employee_id),
        ).fetchone()

    def manual_adjust(
        self,
        cycle_id: int,
        schedule_date: date | str,
        employee_id: int,
        new_shift_id: int | None,
        is_locked: bool = False,
        reason: str = "",
        operator_name: str = "本机用户",
        position_name: str = "",
        change_log_ids: list[int] | None = None,
    ) -> None:
        schedule_date_text = _date_text(schedule_date)
        current = self.get_schedule_row(cycle_id, schedule_date_text, employee_id)
        old_shift_id = current["shift_id"] if current else None
        if new_shift_id is None:
            if current:
                self.conn.execute(
                    """
                    DELETE FROM schedule_detail
                    WHERE cycle_id = ? AND schedule_date = ? AND employee_id = ?
                    """,
                    (cycle_id, schedule_date_text, employee_id),
                )
                change_id = self._insert_change_log(cycle_id, schedule_date_text, employee_id, old_shift_id, None, operator_name, reason)
                if change_log_ids is not None:
                    change_log_ids.append(change_id)
            return

        shift = self.conn.execute("SELECT * FROM shift WHERE id = ?", (new_shift_id,)).fetchone()
        employee = self.conn.execute("SELECT * FROM employee WHERE id = ?", (employee_id,)).fetchone()
        if not shift:
            raise ValueError("找不到要调整到的班次。")
        if not employee:
            raise ValueError("找不到要调整的员工。")
        shift_positions = _split_positions(shift["position_name"])
        employee_backups = {
            row["position_name"]
            for row in self.conn.execute(
                "SELECT position_name FROM backup_capability WHERE employee_id = ? AND is_active = 1",
                (employee_id,),
            ).fetchall()
        }
        requested_position = str(position_name or "").strip()
        if requested_position:
            position_name = requested_position
        elif employee["primary_position"] in shift_positions:
            position_name = employee["primary_position"]
        else:
            backup_match = next((position for position in shift_positions if position in employee_backups), "")
            position_name = backup_match or (shift_positions[0] if shift_positions else employee["primary_position"] or "")
        is_backup = bool(position_name and employee["primary_position"] != position_name)
        old_locked = int(current["is_locked"]) if current else 0
        new_locked = 1 if is_locked else 0
        self.conn.execute(
            """
            INSERT INTO schedule_detail(
                cycle_id, schedule_date, employee_id, shift_id, position_name,
                is_backup, source, is_locked, status, explanation, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, 'manual', ?, 'draft', ?, CURRENT_TIMESTAMP)
            ON CONFLICT(cycle_id, schedule_date, employee_id) DO UPDATE SET
                shift_id = excluded.shift_id,
                position_name = excluded.position_name,
                is_backup = excluded.is_backup,
                source = 'manual',
                is_locked = excluded.is_locked,
                explanation = excluded.explanation,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                cycle_id,
                schedule_date_text,
                employee_id,
                new_shift_id,
                position_name,
                1 if is_backup else 0,
                new_locked,
                reason or "人工调整",
            ),
        )
        if old_shift_id != new_shift_id or old_locked != new_locked or reason:
            log_reason = reason or "人工调整"
            if old_locked != new_locked:
                log_reason = f"{log_reason}；{'锁定' if new_locked else '解锁'}"
            change_id = self._insert_change_log(
                cycle_id,
                schedule_date_text,
                employee_id,
                old_shift_id,
                new_shift_id,
                operator_name,
                log_reason,
            )
            if change_log_ids is not None:
                change_log_ids.append(change_id)

    def set_assignment_lock(
        self,
        cycle_id: int,
        schedule_date: date | str,
        employee_id: int,
        is_locked: bool,
        reason: str = "",
        operator_name: str = "本机用户",
        change_log_ids: list[int] | None = None,
    ) -> None:
        schedule_date_text = _date_text(schedule_date)
        current = self.get_schedule_row(cycle_id, schedule_date_text, employee_id)
        if not current or current["shift_id"] is None:
            raise ValueError("请先指定班次后再锁定。")
        old_locked = int(current["is_locked"])
        new_locked = 1 if is_locked else 0
        if old_locked == new_locked:
            return
        self.conn.execute(
            """
            UPDATE schedule_detail
            SET is_locked = ?, source = 'manual', explanation = ?, updated_at = CURRENT_TIMESTAMP
            WHERE cycle_id = ? AND schedule_date = ? AND employee_id = ?
            """,
            (new_locked, reason or ("锁定" if new_locked else "解锁"), cycle_id, schedule_date_text, employee_id),
        )
        change_id = self._insert_change_log(
            cycle_id,
            schedule_date_text,
            employee_id,
            current["shift_id"],
            current["shift_id"],
            operator_name,
            reason or ("锁定单元格" if new_locked else "解锁单元格"),
        )
        if change_log_ids is not None:
            change_log_ids.append(change_id)

    def _insert_change_log(
        self,
        cycle_id: int,
        schedule_date: str,
        employee_id: int,
        old_shift_id: int | None,
        new_shift_id: int | None,
        operator_name: str,
        reason: str,
        old_content: str | None = None,
        new_content: str | None = None,
    ) -> int:
        def shift_label(shift_id: int | None) -> str:
            if shift_id is None:
                return "休息/空班"
            row = self.conn.execute("SELECT name FROM shift WHERE id = ?", (shift_id,)).fetchone()
            return str(row["name"] if row else shift_id)

        cursor = self.conn.execute(
            """
            INSERT INTO schedule_change_log(
                cycle_id, schedule_date, employee_id, old_shift_id, new_shift_id,
                old_content, new_content, operator_name, reason
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cycle_id,
                schedule_date,
                employee_id,
                old_shift_id,
                new_shift_id,
                old_content if old_content is not None else shift_label(old_shift_id),
                new_content if new_content is not None else shift_label(new_shift_id),
                operator_name,
                reason or "",
            ),
        )
        return int(cursor.lastrowid)

    def apply_local_reschedule_cells(
        self,
        cycle_id: int,
        cells: Iterable[dict],
        operator_name: str = "本机用户",
        reason: str = "局部重排",
        change_log_ids: list[int] | None = None,
    ) -> int:
        applied = 0
        for cell in cells:
            raw_date = cell.get("date") or cell.get("schedule_date")
            if raw_date in (None, ""):
                continue
            schedule_date_text = _date_text(raw_date)
            employee_id = _int_or_none(cell.get("employee_id"))
            if employee_id is None:
                continue
            current = self.get_schedule_row(cycle_id, schedule_date_text, employee_id)
            old_shift_id = current["shift_id"] if current else None
            new_shift_id = _int_or_none(cell.get("new_shift_id"))
            old_position = str(current["position_name"] if current else cell.get("old_position_name") or "")
            new_position = str(cell.get("new_position_name") or "")
            old_source = str(current["source"] if current else cell.get("old_source") or "")
            new_source = str(cell.get("new_source") or "auto").strip() or "auto"
            old_locked = int(current["is_locked"]) if current else 0
            if old_locked:
                continue
            if new_shift_id is None:
                if current:
                    self.conn.execute(
                        """
                        DELETE FROM schedule_detail
                        WHERE cycle_id = ? AND schedule_date = ? AND employee_id = ?
                        """,
                        (cycle_id, schedule_date_text, employee_id),
                    )
                    change_id = self._insert_change_log(
                        cycle_id,
                        schedule_date_text,
                        employee_id,
                        old_shift_id,
                        None,
                        operator_name,
                        reason,
                        old_content=self._local_cell_content(old_shift_id, old_position, old_source),
                        new_content="休息/空班",
                    )
                    if change_log_ids is not None:
                        change_log_ids.append(change_id)
                    applied += 1
                continue

            shift = self.conn.execute("SELECT * FROM shift WHERE id = ?", (new_shift_id,)).fetchone()
            employee = self.conn.execute("SELECT * FROM employee WHERE id = ?", (employee_id,)).fetchone()
            if not shift or not employee:
                continue
            if not new_position:
                shift_positions = _split_positions(shift["position_name"])
                new_position = employee["primary_position"] if employee["primary_position"] in shift_positions else (shift_positions[0] if shift_positions else employee["primary_position"] or "")
            has_backup_flag = "new_is_backup" in cell
            is_backup = 1 if _truthy(cell.get("new_is_backup")) else 0
            if not has_backup_flag and new_position and employee["primary_position"] != new_position:
                is_backup = 1
            self.conn.execute(
                """
                INSERT INTO schedule_detail(
                    cycle_id, schedule_date, employee_id, shift_id, position_name,
                    is_backup, source, is_locked, status, explanation, updated_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, 0, 'draft', ?, CURRENT_TIMESTAMP)
                ON CONFLICT(cycle_id, schedule_date, employee_id) DO UPDATE SET
                    shift_id = excluded.shift_id,
                    position_name = excluded.position_name,
                    is_backup = excluded.is_backup,
                    source = excluded.source,
                    is_locked = 0,
                    explanation = excluded.explanation,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    cycle_id,
                    schedule_date_text,
                    employee_id,
                    new_shift_id,
                    new_position,
                    is_backup,
                    new_source,
                    str(cell.get("explanation") or reason),
                ),
            )
            change_id = self._insert_change_log(
                cycle_id,
                schedule_date_text,
                employee_id,
                old_shift_id,
                new_shift_id,
                operator_name,
                reason,
                old_content=self._local_cell_content(old_shift_id, old_position, old_source),
                new_content=self._local_cell_content(new_shift_id, new_position, new_source),
            )
            if change_log_ids is not None:
                change_log_ids.append(change_id)
            applied += 1
        return applied

    def _local_cell_content(self, shift_id: int | None, position_name: str, source: str) -> str:
        if shift_id is None:
            return "休息/空班"
        row = self.conn.execute("SELECT name FROM shift WHERE id = ?", (shift_id,)).fetchone()
        shift_name = str(row["name"] if row else shift_id)
        parts = [shift_name]
        if position_name:
            parts.append(position_name)
        if source:
            parts.append(source)
        return " / ".join(parts)

    def replace_auto_schedule(
        self,
        cycle_id: int,
        assignments: list[Assignment],
        conflicts: list[Conflict],
        position_scope: list[str] | None = None,
    ) -> None:
        existing_rows = self.conn.execute(
            "SELECT id, schedule_date, employee_id, position_name, source, is_locked FROM schedule_detail WHERE cycle_id = ?",
            (cycle_id,),
        ).fetchall()
        if position_scope:
            selected_positions = {str(item).strip() for item in position_scope if str(item).strip()}
            mutable_rows = [
                row
                for row in existing_rows
                if not int(row["is_locked"] or 0)
                and str(row["source"] or "") == "auto"
                and _position_in_scope(row["position_name"], selected_positions)
            ]
            self.conn.executemany(
                "DELETE FROM schedule_detail WHERE id = ?",
                [(int(row["id"]),) for row in mutable_rows],
            )
            mutable_ids = {int(row["id"]) for row in mutable_rows}
            protected_keys = {
                (str(row["schedule_date"]), int(row["employee_id"]))
                for row in existing_rows
                if int(row["id"]) not in mutable_ids
            }
            assignments = [
                item
                for item in assignments
                if _position_in_scope(item.position_name, selected_positions)
            ]
        else:
            protected_keys = {
                (str(row["schedule_date"]), int(row["employee_id"]))
                for row in existing_rows
                if int(row["is_locked"] or 0)
            }
            self.conn.execute(
                "DELETE FROM schedule_detail WHERE cycle_id = ? AND is_locked = 0 AND source = 'auto'",
                (cycle_id,),
            )
        self.conn.execute("DELETE FROM schedule_conflict WHERE cycle_id = ?", (cycle_id,))
        for item in assignments:
            if (item.date.isoformat(), item.employee_id) in protected_keys:
                continue
            self.conn.execute(
                """
                INSERT INTO schedule_detail(
                    cycle_id, schedule_date, employee_id, shift_id, position_name,
                    is_backup, source, is_locked, status, explanation, updated_at
                )
                VALUES(?, ?, ?, ?, ?, ?, 'auto', 0, 'draft', ?, CURRENT_TIMESTAMP)
                ON CONFLICT(cycle_id, schedule_date, employee_id) DO UPDATE SET
                    shift_id = excluded.shift_id,
                    position_name = excluded.position_name,
                    is_backup = excluded.is_backup,
                    source = 'auto',
                    explanation = excluded.explanation,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    cycle_id,
                    item.date.isoformat(),
                    item.employee_id,
                    item.shift_id,
                    item.position_name,
                    1 if item.is_backup else 0,
                    item.explanation,
                ),
            )
        self.insert_conflicts(cycle_id, conflicts)

    def replace_conflicts(self, cycle_id: int, conflicts: list[Conflict]) -> None:
        self.conn.execute("DELETE FROM schedule_conflict WHERE cycle_id = ?", (cycle_id,))
        self.insert_conflicts(cycle_id, conflicts)

    def insert_conflicts(self, cycle_id: int, conflicts: list[Conflict]) -> None:
        for conflict in conflicts:
            metadata = dict(conflict.metadata or {})
            if conflict.employee_id is not None and not metadata.get("employee_name_snapshot"):
                employee_row = self.conn.execute(
                    "SELECT name FROM employee WHERE id = ?",
                    (conflict.employee_id,),
                ).fetchone()
                if employee_row:
                    metadata["employee_name_snapshot"] = str(employee_row["name"] or "")
            metadata["root_cause_category"] = conflict.root_cause_category if conflict.root_cause_category != "unknown" else metadata.get("root_cause_category", "unknown")
            metadata["required_count"] = conflict.required_count if conflict.required_count is not None else metadata.get("required_count")
            metadata["assigned_count"] = conflict.assigned_count if conflict.assigned_count is not None else metadata.get("assigned_count")
            metadata["gap_count"] = conflict.gap_count if conflict.gap_count is not None else metadata.get("gap_count")
            metadata["excluded_candidates"] = conflict.excluded_candidates or metadata.get("excluded_candidates", [])
            metadata["repair_options"] = conflict.repair_options or metadata.get("repair_options", [])
            metadata["explain_text"] = conflict.explain_text or metadata.get("explain_text", conflict.message)
            metadata["next_best_action"] = conflict.next_best_action or metadata.get("next_best_action", conflict.suggestion)
            self.conn.execute(
                """
                INSERT INTO schedule_conflict(
                    cycle_id, conflict_date, shift_id, employee_id, conflict_type,
                    severity, message, suggestion, metadata_json
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle_id,
                    conflict.date.isoformat() if conflict.date else None,
                    conflict.shift_id,
                    conflict.employee_id,
                    conflict.conflict_type,
                    conflict.severity,
                    conflict.message,
                    conflict.suggestion,
                    json.dumps(metadata, ensure_ascii=False),
                ),
            )

    def list_schedule_rows(self, cycle_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT sd.*, e.employee_code, e.name AS employee_name, s.shift_code, s.name AS shift_name
            FROM schedule_detail sd
            JOIN employee e ON e.id = sd.employee_id
            LEFT JOIN shift s ON s.id = sd.shift_id
            WHERE sd.cycle_id = ?
            ORDER BY sd.schedule_date, s.shift_code, e.employee_code
            """,
            (cycle_id,),
        ).fetchall()

    def list_conflict_rows(self, cycle_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT c.*, s.name AS shift_name,
                   COALESCE(json_extract(c.metadata_json, '$.employee_name_snapshot'), e.name, '') AS employee_name,
                   COALESCE(e.name, '') AS current_employee_name
            FROM schedule_conflict c
            LEFT JOIN shift s ON s.id = c.shift_id
            LEFT JOIN employee e ON e.id = c.employee_id
            WHERE c.cycle_id = ?
            ORDER BY c.severity DESC, c.conflict_date, c.id
            """,
            (cycle_id,),
        ).fetchall()

    def list_change_log_rows(self, cycle_id: int, version_id: int | None = None) -> list[sqlite3.Row]:
        where = "WHERE cl.cycle_id = ?"
        params: tuple[object, ...] = (cycle_id,)
        if version_id is not None:
            where += " AND cl.version_id = ?"
            params = (cycle_id, version_id)
        return self.conn.execute(
            f"""
            SELECT cl.id,
                   cl.cycle_id,
                   cl.version_id,
                   cl.schedule_date,
                   cl.employee_id,
                   e.employee_code,
                   e.name AS employee_name,
                   old_s.name AS old_shift_name,
                   new_s.name AS new_shift_name,
                   cl.old_content,
                   cl.new_content,
                   cl.operator_name,
                   cl.reason,
                   cl.created_at
            FROM schedule_change_log cl
            JOIN employee e ON e.id = cl.employee_id
            LEFT JOIN shift old_s ON old_s.id = cl.old_shift_id
            LEFT JOIN shift new_s ON new_s.id = cl.new_shift_id
            {where}
            ORDER BY cl.created_at, cl.id
            """,
            params,
        ).fetchall()


def cycle_dates(cycle: Cycle) -> list[date]:
    return [cycle.start_date + timedelta(days=i) for i in range((cycle.end_date - cycle.start_date).days + 1)]
