from __future__ import annotations

import sqlite3
from datetime import date

from local_scheduler.repositories.schedule_repository_values import (
    date_text as _date_text,
    int_or_none as _int_or_none,
    none_if_blank as _none_if_blank,
)


class ScheduleAdjustmentRepositoryMixin:
    @staticmethod
    def _schedule_adjustment_request_row_to_dict(row: sqlite3.Row | dict) -> dict:
        item = dict(row)
        for key in (
            "request_id",
            "cycle_id",
            "publication_id",
            "execution_version_id",
            "base_version_id",
            "employee_a_id",
            "target_shift_id",
        ):
            item[key] = int(item[key])
        item["employee_b_id"] = _int_or_none(item.get("employee_b_id"))
        item["origin_shift_id"] = _int_or_none(item.get("origin_shift_id"))
        item["communication_confirmed"] = bool(int(item.get("communication_confirmed") or 0))
        return item

    def create_schedule_adjustment_request(self, payload: dict) -> dict:
        cursor = self.conn.execute(
            """
            INSERT INTO schedule_adjustment_request(
                cycle_id, request_kind, publication_id, execution_version_id, base_version_id,
                employee_a_id, employee_b_id, origin_date, origin_shift_id, origin_position_name,
                target_date, target_shift_id, target_position_name, communication_confirmed,
                note, facts_fingerprint
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(payload["cycle_id"]),
                str(payload["request_kind"]),
                int(payload["publication_id"]),
                int(payload["execution_version_id"]),
                int(payload["base_version_id"]),
                int(payload["employee_a_id"]),
                _int_or_none(payload.get("employee_b_id")),
                _none_if_blank(payload.get("origin_date")),
                _int_or_none(payload.get("origin_shift_id")),
                str(payload.get("origin_position_name") or ""),
                str(payload["target_date"]),
                int(payload["target_shift_id"]),
                str(payload.get("target_position_name") or ""),
                1 if payload.get("communication_confirmed") else 0,
                str(payload.get("note") or ""),
                str(payload.get("facts_fingerprint") or ""),
            ),
        )
        request_id = int(cursor.lastrowid)
        self.create_schedule_adjustment_request_event(request_id, "recorded")
        item = self.get_schedule_adjustment_request(int(payload["cycle_id"]), request_id)
        if item is None:
            raise ValueError("补班/换班登记失败。")
        return item

    def _schedule_adjustment_request_select(self) -> str:
        return """
            SELECT r.*,
                   ea.employee_code AS employee_a_code, ea.name AS employee_a_name,
                   eb.employee_code AS employee_b_code, eb.name AS employee_b_name,
                   os.shift_code AS origin_shift_code, os.name AS origin_shift_name,
                   ts.shift_code AS target_shift_code, ts.name AS target_shift_name
            FROM schedule_adjustment_request r
            JOIN employee ea ON ea.id = r.employee_a_id
            LEFT JOIN employee eb ON eb.id = r.employee_b_id
            LEFT JOIN shift os ON os.id = r.origin_shift_id
            JOIN shift ts ON ts.id = r.target_shift_id
        """

    def get_schedule_adjustment_request(self, cycle_id: int, request_id: int) -> dict | None:
        row = self.conn.execute(
            self._schedule_adjustment_request_select()
            + " WHERE r.cycle_id = ? AND r.request_id = ?",
            (cycle_id, request_id),
        ).fetchone()
        if row is None:
            return None
        item = self._schedule_adjustment_request_row_to_dict(row)
        item["events"] = self.list_schedule_adjustment_request_events(request_id)
        return item

    def list_schedule_adjustment_requests(
        self,
        cycle_id: int,
        schedule_date: date | str | None = None,
        shift_id: int | None = None,
        employee_id: int | None = None,
    ) -> list[dict]:
        rows = self.conn.execute(
            self._schedule_adjustment_request_select()
            + " WHERE r.cycle_id = ? ORDER BY r.request_id DESC",
            (cycle_id,),
        ).fetchall()
        result = []
        day_text = _date_text(schedule_date) if schedule_date not in (None, "") else None
        for row in rows:
            item = self._schedule_adjustment_request_row_to_dict(row)
            if day_text and day_text not in {str(item.get("origin_date") or ""), str(item.get("target_date") or "")}:
                continue
            if shift_id is not None and int(shift_id) not in {
                int(item.get("origin_shift_id") or 0),
                int(item.get("target_shift_id") or 0),
            }:
                continue
            if employee_id is not None and int(employee_id) not in {
                int(item.get("employee_a_id") or 0),
                int(item.get("employee_b_id") or 0),
            }:
                continue
            item["events"] = self.list_schedule_adjustment_request_events(int(item["request_id"]))
            result.append(item)
        return result

    def list_schedule_adjustment_request_events(self, request_id: int) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT event_id, request_id, action, result_version_id, created_at
            FROM schedule_adjustment_request_event
            WHERE request_id = ?
            ORDER BY event_id
            """,
            (request_id,),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["event_id"] = int(item["event_id"])
            item["request_id"] = int(item["request_id"])
            item["result_version_id"] = _int_or_none(item.get("result_version_id"))
            result.append(item)
        return result

    def create_schedule_adjustment_request_event(
        self,
        request_id: int,
        action: str,
        result_version_id: int | None = None,
    ) -> dict:
        if action not in {"recorded", "not_adopted", "cancelled", "applied"}:
            raise ValueError("登记状态仅支持已登记、暂不采用、已取消或已应用。")
        cursor = self.conn.execute(
            """
            INSERT INTO schedule_adjustment_request_event(request_id, action, result_version_id)
            VALUES(?, ?, ?)
            """,
            (request_id, action, result_version_id),
        )
        row = self.conn.execute(
            "SELECT * FROM schedule_adjustment_request_event WHERE event_id = ?",
            (int(cursor.lastrowid),),
        ).fetchone()
        if row is None:
            raise ValueError("登记状态记录失败。")
        item = dict(row)
        item["event_id"] = int(item["event_id"])
        item["request_id"] = int(item["request_id"])
        item["result_version_id"] = _int_or_none(item.get("result_version_id"))
        return item
