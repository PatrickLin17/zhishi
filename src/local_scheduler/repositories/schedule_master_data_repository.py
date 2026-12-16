from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Iterable

from local_scheduler.models import Employee, PositionAssignment, Shift
from local_scheduler.repositories.schedule_repository_values import (
    clean_color as _clean_color,
    date_text as _date_text,
    falsey as _falsey,
    float_or_none as _float_or_none,
    int_or_none as _int_or_none,
    normalize_status as _normalize_status,
    truthy as _truthy,
)
from local_scheduler.repositories.schedule_request_repository import _parse_date
from local_scheduler.rules import ALWAYS_ON_RULE_KEYS, DEFAULT_RULE_MAP, RETIRED_RULE_KEYS, default_rule_rows


class ScheduleMasterDataRepositoryMixin:
    def list_rule_rows(self) -> list[dict]:
        saved = {
            row["rule_key"]: dict(row)
            for row in self.conn.execute(
                """
                SELECT rule_key, is_enabled, params_json, weight, updated_at
                FROM rule_config
                ORDER BY rule_key
                """
            ).fetchall()
        }
        rows: list[dict] = []
        for default in default_rule_rows():
            saved_row = saved.get(default["rule_key"], {})
            key = default["rule_key"]
            enabled = int(saved_row.get("is_enabled", default["is_enabled"]))
            if key in RETIRED_RULE_KEYS:
                enabled = 0
            elif key in ALWAYS_ON_RULE_KEYS:
                enabled = 1
            rows.append(
                {
                    **default,
                    "is_enabled": enabled,
                    "params_json": saved_row.get("params_json", default["params_json"]),
                    "weight": int(saved_row.get("weight", default["weight"])),
                    "updated_at": saved_row.get("updated_at", ""),
                }
            )
        return rows

    def save_rule_rows(self, rows: Iterable[dict]) -> int:
        count = 0
        for row in rows:
            key = str(row.get("rule_key") or "").strip()
            if not key or key not in DEFAULT_RULE_MAP:
                continue
            params_json = str(row.get("params_json") or "{}").strip() or "{}"
            try:
                json.loads(params_json)
            except json.JSONDecodeError:
                params_json = "{}"
            self.conn.execute(
                """
                INSERT INTO rule_config(rule_key, is_enabled, params_json, weight, updated_at)
                VALUES(?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(rule_key) DO UPDATE SET
                    is_enabled = excluded.is_enabled,
                    params_json = excluded.params_json,
                    weight = excluded.weight,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    key,
                    0 if key in RETIRED_RULE_KEYS else 1 if key in ALWAYS_ON_RULE_KEYS else 0 if _falsey(row.get("is_enabled")) else 1,
                    params_json,
                    int(float(row.get("weight") or 0)),
                ),
            )
            count += 1
        return count

    def reset_rule_rows_to_defaults(self) -> int:
        self.conn.execute("DELETE FROM rule_config")
        count = 0
        for row in default_rule_rows():
            self.conn.execute(
                """
                INSERT INTO rule_config(rule_key, is_enabled, params_json, weight, updated_at)
                VALUES(?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (row["rule_key"], row["is_enabled"], row["params_json"], row["weight"]),
            )
            count += 1
        return count

    def upsert_position(
        self,
        position_name: str,
        default_cpd: float | None = None,
        default_minimum_staff: int | None = None,
        use_forecast_capacity: bool | None = None,
        is_active: bool = True,
    ) -> int:
        default_minimum_staff_value = int(default_minimum_staff or 0)
        has_default_minimum_staff = default_minimum_staff is not None
        use_forecast_capacity_value = 1 if (True if use_forecast_capacity is None else use_forecast_capacity) else 0
        has_use_forecast_capacity = use_forecast_capacity is not None
        self.conn.execute(
            """
            INSERT INTO position(
                position_name, default_cpd, default_minimum_staff,
                use_forecast_capacity, is_active, updated_at
            )
            VALUES(?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(position_name) DO UPDATE SET
                default_cpd = COALESCE(excluded.default_cpd, position.default_cpd),
                default_minimum_staff = CASE WHEN ? THEN excluded.default_minimum_staff ELSE position.default_minimum_staff END,
                use_forecast_capacity = CASE WHEN ? THEN excluded.use_forecast_capacity ELSE position.use_forecast_capacity END,
                is_active = excluded.is_active,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                position_name or "",
                default_cpd,
                default_minimum_staff_value,
                use_forecast_capacity_value,
                1 if is_active else 0,
                1 if has_default_minimum_staff else 0,
                1 if has_use_forecast_capacity else 0,
            ),
        )
        row = self.conn.execute(
            "SELECT id FROM position WHERE position_name = ?",
            (position_name or "",),
        ).fetchone()
        return int(row["id"])

    def list_position_rows(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT position_name,
                   COALESCE(
                       default_cpd,
                       (
                           SELECT p.cpd
                           FROM productivity p
                           WHERE p.employee_id IS NULL
                             AND p.position_name = position.position_name
                           ORDER BY COALESCE(p.effective_from, '') DESC, p.id DESC
                           LIMIT 1
                       )
                   ) AS default_cpd,
                   default_minimum_staff,
                   use_forecast_capacity,
                   is_active,
                   updated_at
            FROM position
            UNION ALL
            SELECT p.position_name,
                   p.cpd AS default_cpd,
                   0 AS default_minimum_staff,
                   1 AS use_forecast_capacity,
                   1 AS is_active,
                   '' AS updated_at
            FROM productivity p
            WHERE p.employee_id IS NULL
              AND p.position_name <> ''
              AND NOT EXISTS (
                  SELECT 1 FROM position pos WHERE pos.position_name = p.position_name
              )
            ORDER BY is_active DESC, position_name
            """
        ).fetchall()

    def position_defaults(self) -> dict[str, dict]:
        rows = self.conn.execute(
            """
            SELECT position_name, default_minimum_staff, use_forecast_capacity, is_active
            FROM position
            WHERE position_name <> ''
            """
        ).fetchall()
        return {
            str(row["position_name"]): {
                "default_minimum_staff": int(row["default_minimum_staff"] or 0),
                "use_forecast_capacity": bool(row["use_forecast_capacity"]),
                "is_active": bool(row["is_active"]),
            }
            for row in rows
        }

    def get_position_name_by_id(self, position_id: int) -> str | None:
        row = self.conn.execute(
            "SELECT position_name FROM position WHERE id = ?",
            (position_id,),
        ).fetchone()
        return str(row["position_name"]) if row else None

    def list_position_shift_staffing_rows(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT pss.id,
                   pss.position_name,
                   pss.shift_id,
                   s.shift_code,
                   s.name AS shift_name,
                   s.start_time,
                   s.end_time,
                   s.color_hex,
                   pss.minimum_staff,
                   pss.maximum_staff,
                   pss.is_active
            FROM position_shift_staffing pss
            JOIN shift s ON s.id = pss.shift_id
            ORDER BY pss.position_name, s.start_time, s.shift_code
            """
        ).fetchall()

    def staffing_defaults(self) -> list[dict]:
        return [dict(row) for row in self.list_position_shift_staffing_rows()]

    def save_position_shift_staffing_rows(self, rows: Iterable[dict]) -> int:
        shift_lookup = self.shift_name_to_id()
        count = 0
        for row in rows:
            position_name = str(row.get("position_name") or "").strip()
            shift_id = _int_or_none(row.get("shift_id"))
            if shift_id is None:
                shift_key = str(row.get("shift_name") or row.get("shift_code") or "").strip()
                shift_id = shift_lookup.get(shift_key)
            if not position_name or shift_id is None:
                continue
            minimum_staff = max(0, _int_or_none(row.get("minimum_staff")) or 0)
            maximum_staff = _int_or_none(row.get("maximum_staff"))
            if maximum_staff is not None and maximum_staff < minimum_staff:
                maximum_staff = minimum_staff
            self.conn.execute(
                """
                INSERT INTO position_shift_staffing(
                    position_name, shift_id, minimum_staff, maximum_staff, is_active, updated_at
                )
                VALUES(?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(position_name, shift_id) DO UPDATE SET
                    minimum_staff = excluded.minimum_staff,
                    maximum_staff = excluded.maximum_staff,
                    is_active = excluded.is_active,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    position_name,
                    shift_id,
                    minimum_staff,
                    maximum_staff,
                    0 if _falsey(row.get("is_active")) else 1,
                ),
            )
            count += 1
        return count

    def upsert_employee(self, data: dict) -> int:
        self.conn.execute(
            """
            INSERT INTO employee(
                employee_code, name, alias, primary_position,
                status, hire_date, leave_date, default_cpd, notes, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(employee_code) DO UPDATE SET
                name = excluded.name,
                alias = excluded.alias,
                primary_position = excluded.primary_position,
                status = excluded.status,
                hire_date = excluded.hire_date,
                leave_date = excluded.leave_date,
                default_cpd = excluded.default_cpd,
                notes = excluded.notes,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                str(data.get("employee_code", "")).strip(),
                str(data.get("name", "")).strip(),
                str(data.get("alias", "") or "").strip(),
                str(data.get("primary_position", "") or "").strip(),
                _normalize_status(data.get("status")),
                data.get("hire_date") or None,
                data.get("leave_date") or None,
                _float_or_none(data.get("default_cpd")),
                str(data.get("notes", "") or ""),
            ),
        )
        row = self.conn.execute(
            "SELECT id FROM employee WHERE employee_code = ?",
            (str(data.get("employee_code", "")).strip(),),
        ).fetchone()
        return int(row["id"])

    def set_backup_capabilities(self, employee_id: int, positions: Iterable[str]) -> None:
        cleaned = list(dict.fromkeys(item.strip() for item in positions if item and item.strip()))[:3]
        existing = {
            row["position_name"]
            for row in self.conn.execute(
                "SELECT position_name FROM backup_capability WHERE employee_id = ?",
                (employee_id,),
            ).fetchall()
        }
        for position_name in cleaned:
            self.conn.execute(
                """
                INSERT INTO backup_capability(employee_id, position_name, priority, is_active)
                VALUES(?, ?, ?, 1)
                ON CONFLICT(employee_id, position_name) DO UPDATE SET
                    priority = excluded.priority,
                    is_active = 1
                """,
                (employee_id, position_name, cleaned.index(position_name) + 1),
            )
        for position_name in existing - set(cleaned):
            self.conn.execute(
                "UPDATE backup_capability SET is_active = 0 WHERE employee_id = ? AND position_name = ?",
                (employee_id, position_name),
            )

    def delete_employees(self, employee_ids: Iterable[int]) -> int:
        ids = list(dict.fromkeys(int(employee_id) for employee_id in employee_ids))
        count = 0
        for employee_id in ids:
            cursor = self.conn.execute("DELETE FROM employee WHERE id = ?", (employee_id,))
            count += cursor.rowcount
        return count

    def upsert_shift(self, data: dict) -> int:
        shift_id = _int_or_none(data.get("id"))
        if shift_id is not None:
            current = self.conn.execute("SELECT shift_code FROM shift WHERE id = ?", (shift_id,)).fetchone()
            if current:
                self.conn.execute(
                    """
                    UPDATE shift
                    SET name = ?,
                        start_time = ?,
                        end_time = ?,
                        is_night = ?,
                        position_name = ?,
                        min_rest_hours = ?,
                        paid_hours = ?,
                        is_work_shift = ?,
                        color_hex = ?,
                        notes = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (
                        str(data.get("name", "")).strip(),
                        str(data.get("start_time", "09:00") or "09:00"),
                        str(data.get("end_time", "18:00") or "18:00"),
                        1 if _truthy(data.get("is_night")) else 0,
                        str(data.get("position_name", "") or ""),
                        float(data.get("min_rest_hours") or 10),
                        float(data.get("paid_hours") or 8),
                        0 if _falsey(data.get("is_work_shift")) else 1,
                        _clean_color(data.get("color_hex")),
                        str(data.get("notes", "") or ""),
                        shift_id,
                    ),
                )
                return shift_id
        self.conn.execute(
            """
            INSERT INTO shift(
                shift_code, name, start_time, end_time, is_night,
                position_name, min_rest_hours, paid_hours, is_work_shift, color_hex, notes, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(shift_code) DO UPDATE SET
                name = excluded.name,
                start_time = excluded.start_time,
                end_time = excluded.end_time,
                is_night = excluded.is_night,
                position_name = excluded.position_name,
                min_rest_hours = excluded.min_rest_hours,
                paid_hours = excluded.paid_hours,
                is_work_shift = excluded.is_work_shift,
                color_hex = excluded.color_hex,
                notes = excluded.notes,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                str(data.get("shift_code", "")).strip(),
                str(data.get("name", "")).strip(),
                str(data.get("start_time", "09:00") or "09:00"),
                str(data.get("end_time", "18:00") or "18:00"),
                1 if _truthy(data.get("is_night")) else 0,
                str(data.get("position_name", "") or ""),
                float(data.get("min_rest_hours") or 10),
                float(data.get("paid_hours") or 8),
                0 if _falsey(data.get("is_work_shift")) else 1,
                _clean_color(data.get("color_hex")),
                str(data.get("notes", "") or ""),
            ),
        )
        row = self.conn.execute(
            "SELECT id FROM shift WHERE shift_code = ?",
            (str(data.get("shift_code", "")).strip(),),
        ).fetchone()
        return int(row["id"])

    def list_employees(self, active_only: bool = False) -> list[Employee]:
        where = "WHERE status = 'active'" if active_only else ""
        rows = self.conn.execute(
            f"""
            SELECT id, employee_code, name, alias, primary_position,
                   status, hire_date, leave_date, default_cpd, notes
            FROM employee {where}
            ORDER BY employee_code
            """
        ).fetchall()
        return [Employee(**dict(row)) for row in rows]

    def list_employee_rows(self, active_only: bool = False) -> list[sqlite3.Row]:
        where = "WHERE e.status = 'active'" if active_only else ""
        return self.conn.execute(
            f"""
            SELECT e.id,
                   e.employee_code,
                   e.name,
                   e.alias,
                   e.primary_position,
                   e.status,
                   e.hire_date,
                   e.leave_date,
                   e.default_cpd,
                   COALESCE((
                       SELECT GROUP_CONCAT(position_name, '、')
                       FROM (
                           SELECT position_name
                           FROM backup_capability
                           WHERE employee_id = e.id AND is_active = 1
                           ORDER BY priority, id
                       )
                   ), '') AS backup_positions,
                   e.notes,
                   e.updated_at
            FROM employee e
            {where}
            ORDER BY e.employee_code
            """
        ).fetchall()

    def employee_name_to_id(self) -> dict[str, int]:
        rows = self.conn.execute("SELECT id, name, alias, employee_code FROM employee").fetchall()
        result: dict[str, int] = {}
        for row in rows:
            for key in (row["name"], row["alias"], row["employee_code"]):
                text = str(key or "").strip()
                if text:
                    result[text] = row["id"]
        return result

    def employee_id_to_name(self) -> dict[int, str]:
        rows = self.conn.execute("SELECT id, name FROM employee").fetchall()
        return {row["id"]: row["name"] for row in rows}

    def shift_name_to_id(self) -> dict[str, int]:
        rows = self.conn.execute("SELECT id, name, shift_code FROM shift").fetchall()
        result: dict[str, int] = {}
        for row in rows:
            result[row["name"]] = row["id"]
            result[row["shift_code"]] = row["id"]
        return result

    def list_shifts(self, work_only: bool = False) -> list[Shift]:
        where = "WHERE is_work_shift = 1" if work_only else ""
        rows = self.conn.execute(f"SELECT * FROM shift {where} ORDER BY start_time, shift_code").fetchall()
        return [
            Shift(
                id=row["id"],
                shift_code=row["shift_code"],
                name=row["name"],
                start_time=row["start_time"],
                end_time=row["end_time"],
                is_night=bool(row["is_night"]),
                position_name=row["position_name"],
                min_rest_hours=float(row["min_rest_hours"]),
                paid_hours=float(row["paid_hours"] or 8),
                is_work_shift=bool(row["is_work_shift"]),
                color_hex=row["color_hex"] or "",
                notes=row["notes"],
            )
            for row in rows
        ]

    def backup_positions_by_employee(self) -> dict[int, set[str]]:
        rows = self.conn.execute(
            "SELECT employee_id, position_name FROM backup_capability WHERE is_active = 1"
        ).fetchall()
        result: dict[int, set[str]] = {}
        for row in rows:
            result.setdefault(row["employee_id"], set()).add(row["position_name"])
        return result

    def position_assignments_by_employee(self) -> dict[int, list[PositionAssignment]]:
        rows = self.conn.execute(
            "SELECT employee_id, position_name, effective_from, effective_to, reason FROM position_assignment ORDER BY employee_id, effective_from, id"
        ).fetchall()
        result: dict[int, list[PositionAssignment]] = {}
        for row in rows:
            result.setdefault(int(row["employee_id"]), []).append(PositionAssignment(
                employee_id=int(row["employee_id"]),
                position_name=str(row["position_name"]),
                effective_from=_parse_date(row["effective_from"]),
                effective_to=_parse_date(row["effective_to"]) if row["effective_to"] else None,
                reason=str(row["reason"] or ""),
            ))
        return result

    def upsert_position_assignment(self, employee_id: int, position_name: str, effective_from: date | str, reason: str = "") -> None:
        position_name = str(position_name).strip()
        effective_from = _date_text(effective_from)
        current = self.conn.execute(
            "SELECT id FROM position_assignment WHERE employee_id = ? AND position_name = ? AND effective_from = ? ORDER BY id DESC LIMIT 1",
            (employee_id, position_name, effective_from),
        ).fetchone()
        if current:
            self.conn.execute("UPDATE position_assignment SET effective_to = NULL, reason = ? WHERE id = ?", (reason, current["id"]))
            return
        self.conn.execute(
            "INSERT INTO position_assignment(employee_id, position_name, effective_from, effective_to, reason) VALUES(?, ?, ?, NULL, ?)",
            (employee_id, position_name, effective_from, reason),
        )
