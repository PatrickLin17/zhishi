from __future__ import annotations

import sqlite3
from datetime import date
from typing import Iterable

from local_scheduler.models import Cycle, Demand, ForecastInterval
from local_scheduler.repositories.schedule_repository_values import (
    date_text as _date_text,
    float_or_none as _float_or_none,
    int_or_none as _int_or_none,
    non_negative_int as _non_negative_int,
    none_if_blank as _none_if_blank,
    valid_personal_cpd_percent,
)
from local_scheduler.repositories.schedule_request_repository import _parse_date


class ScheduleInputRepositoryMixin:
    def create_cycle(self, name: str, start_date: date | str, end_date: date | str) -> int:
        self.conn.execute(
            """
            INSERT INTO schedule_cycle(name, start_date, end_date, updated_at)
            VALUES(?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(name, start_date, end_date) DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            """,
            (name, _date_text(start_date), _date_text(end_date)),
        )
        row = self.conn.execute(
            "SELECT id FROM schedule_cycle WHERE name = ? AND start_date = ? AND end_date = ?",
            (name, _date_text(start_date), _date_text(end_date)),
        ).fetchone()
        return int(row["id"])

    def get_cycle(self, cycle_id: int) -> Cycle:
        row = self.conn.execute("SELECT * FROM schedule_cycle WHERE id = ?", (cycle_id,)).fetchone()
        if not row:
            raise ValueError(f"找不到排班周期：{cycle_id}")
        return Cycle(
            id=row["id"],
            name=row["name"],
            start_date=_parse_date(row["start_date"]),
            end_date=_parse_date(row["end_date"]),
            status=row["status"],
        )

    def list_cycles(self) -> list[Cycle]:
        rows = self.conn.execute("SELECT * FROM schedule_cycle ORDER BY start_date DESC, id DESC").fetchall()
        return [
            Cycle(
                id=row["id"],
                name=row["name"],
                start_date=_parse_date(row["start_date"]),
                end_date=_parse_date(row["end_date"]),
                status=row["status"],
            )
            for row in rows
        ]

    def upsert_demand(
        self,
        cycle_id: int,
        demand_date: date | str,
        shift_id: int,
        position_name: str,
        minimum_staff: int,
        maximum_staff: int | None = None,
        source: str = "manual",
        forecast_volume: float | None = None,
        forecast_hour: str | None = None,
        buffer_staff: int = 0,
    ) -> None:
        minimum_staff = int(minimum_staff)
        buffer_staff = _non_negative_int(buffer_staff, "缓冲人数")
        if maximum_staff is not None and maximum_staff < minimum_staff:
            maximum_staff = minimum_staff
        if maximum_staff is not None and buffer_staff > int(maximum_staff) - minimum_staff:
            raise ValueError("缓冲人数不能使最低人数加缓冲超过最高人数。")
        self.conn.execute(
            """
            INSERT INTO demand_forecast(
                cycle_id, demand_date, shift_id, position_name, minimum_staff,
                buffer_staff, maximum_staff, forecast_volume, forecast_hour, source
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cycle_id, demand_date, shift_id, position_name) DO UPDATE SET
                minimum_staff = excluded.minimum_staff,
                buffer_staff = excluded.buffer_staff,
                maximum_staff = excluded.maximum_staff,
                forecast_volume = excluded.forecast_volume,
                forecast_hour = excluded.forecast_hour,
                source = excluded.source,
                is_retired = 0,
                retired_at = NULL,
                retirement_reason = ''
            """,
            (
                cycle_id,
                _date_text(demand_date),
                shift_id,
                position_name or "",
                minimum_staff,
                buffer_staff,
                maximum_staff,
                forecast_volume,
                forecast_hour,
                source,
            ),
        )

    def list_demands(self, cycle_id: int) -> list[Demand]:
        rows = self.conn.execute(
            """
            SELECT demand_date, shift_id, position_name, minimum_staff, buffer_staff, maximum_staff, forecast_volume
            FROM demand_forecast
            WHERE cycle_id = ?
              AND is_retired = 0
              AND (minimum_staff > 0 OR buffer_staff > 0 OR maximum_staff IS NOT NULL)
            ORDER BY demand_date, shift_id, position_name
            """,
            (cycle_id,),
        ).fetchall()
        return [
            Demand(
                date=_parse_date(row["demand_date"]),
                shift_id=row["shift_id"],
                position_name=row["position_name"],
                minimum_staff=row["minimum_staff"],
                maximum_staff=row["maximum_staff"],
                forecast_volume=row["forecast_volume"],
                buffer_staff=int(row["buffer_staff"] or 0),
            )
            for row in rows
        ]

    def list_demand_rows(self, cycle_id: int, include_retired: bool = False) -> list[sqlite3.Row]:
        return self.conn.execute(
            f"""
            SELECT df.*, s.shift_code, s.name AS shift_name
            FROM demand_forecast df
            JOIN shift s ON s.id = df.shift_id
            WHERE df.cycle_id = ? {'' if include_retired else 'AND df.is_retired = 0'}
            ORDER BY df.demand_date, s.shift_code, df.position_name
            """,
            (cycle_id,),
        ).fetchall()

    def retire_demand_rows(self, cycle_id: int, reason: str) -> int:
        cursor = self.conn.execute(
            """
            UPDATE demand_forecast
            SET is_retired = 1,
                retired_at = CURRENT_TIMESTAMP,
                retirement_reason = ?
            WHERE cycle_id = ? AND is_retired = 0
            """,
            (reason, cycle_id),
        )
        return int(cursor.rowcount)

    def save_demand_rows(self, cycle_id: int, rows: Iterable[dict]) -> int:
        shift_lookup = self.shift_name_to_id()
        count = 0
        for row in rows:
            demand_date = row.get("demand_date") or row.get("日期")
            shift_key = row.get("shift_name") or row.get("shift_code") or row.get("班次")
            minimum_staff = row.get("minimum_staff")
            if minimum_staff in (None, ""):
                minimum_staff = row.get("最低人数")
            if not demand_date or not shift_key or minimum_staff in (None, ""):
                continue
            shift_id = shift_lookup.get(str(shift_key).strip())
            if not shift_id:
                continue
            maximum_staff = row.get("maximum_staff")
            if maximum_staff in (None, ""):
                maximum_staff = row.get("最高人数")
            self.upsert_demand(
                cycle_id=cycle_id,
                demand_date=str(demand_date).strip(),
                shift_id=shift_id,
                position_name=str(row.get("position_name") or row.get("岗位") or "").strip(),
                minimum_staff=int(float(minimum_staff)),
                maximum_staff=_int_or_none(maximum_staff),
                source=str(row.get("source") or "manual"),
                forecast_volume=_float_or_none(row.get("forecast_volume")),
                forecast_hour=str(row.get("forecast_hour") or "").strip() or None,
                buffer_staff=row.get("buffer_staff", row.get("缓冲人数", row.get("需求缓冲", 0))),
            )
            count += 1
        return count

    def replace_forecast_intervals(self, cycle_id: int, rows: Iterable[dict], preserve_corrections: bool = True) -> int:
        existing_corrections = self.forecast_corrections_by_key(cycle_id) if preserve_corrections else {}
        self.conn.execute(
            "DELETE FROM forecast_interval WHERE cycle_id = ? AND source = 'forecast_interval'",
            (cycle_id,),
        )
        count = 0
        for row in rows:
            forecast_date = _date_text(row["forecast_date"])
            start_minute = int(row["start_minute"])
            end_minute = int(row["end_minute"])
            volume = float(row["forecast_volume"])
            if not 0 <= start_minute < end_minute <= 1440 or volume <= 0:
                continue
            position_name = str(row.get("position_name") or "").strip()
            correction_percent = float(row.get("correction_percent") or 0)
            if preserve_corrections:
                correction_percent = existing_corrections.get((forecast_date, start_minute, end_minute, position_name), correction_percent)
            if correction_percent < -100:
                raise ValueError("预测修正不能低于 -100%。")
            self.conn.execute(
                """
                INSERT INTO forecast_interval(
                    cycle_id, forecast_date, start_minute, end_minute,
                    position_name, forecast_volume, correction_percent, source
                ) VALUES(?, ?, ?, ?, ?, ?, ?, 'forecast_interval')
                """,
                (
                    cycle_id,
                    forecast_date,
                    start_minute,
                    end_minute,
                    position_name,
                    volume,
                    correction_percent,
                ),
            )
            count += 1
        return count

    def delete_employee_removable_records(self, employee_ids: Iterable[int], remove_fairness_ledger: bool) -> None:
        ids = list(dict.fromkeys(int(employee_id) for employee_id in employee_ids))
        if not ids:
            return
        placeholders = ", ".join("?" for _ in ids)
        self.conn.execute(f"DELETE FROM productivity WHERE employee_id IN ({placeholders})", tuple(ids))
        if remove_fairness_ledger:
            self.conn.execute(f"DELETE FROM fairness_ledger WHERE employee_id IN ({placeholders})", tuple(ids))

    def forecast_corrections_by_key(self, cycle_id: int) -> dict[tuple[str, int, int, str], float]:
        rows = self.conn.execute(
            """
            SELECT forecast_date, start_minute, end_minute, position_name, correction_percent
            FROM forecast_interval
            WHERE cycle_id = ? AND source = 'forecast_interval'
            """,
            (cycle_id,),
        ).fetchall()
        return {
            (str(row["forecast_date"]), int(row["start_minute"]), int(row["end_minute"]), str(row["position_name"] or "")): float(row["correction_percent"] or 0)
            for row in rows
        }

    def update_forecast_corrections(self, cycle_id: int, rows: Iterable[dict]) -> int:
        count = 0
        for row in rows:
            interval_id = _int_or_none(row.get("id"))
            if interval_id is None:
                raise ValueError("预测修正缺少记录编号。")
            try:
                correction_percent = float(row.get("correction_percent"))
            except (TypeError, ValueError) as exc:
                raise ValueError("预测修正必须是数字。") from exc
            if correction_percent < -100:
                raise ValueError("预测修正不能低于 -100%。")
            cursor = self.conn.execute(
                "UPDATE forecast_interval SET correction_percent = ? WHERE id = ? AND cycle_id = ? AND source = 'forecast_interval'",
                (correction_percent, interval_id, cycle_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("预测记录已变化，请重新读取后再保存。")
            count += 1
        return count

    def list_forecast_intervals(self, cycle_id: int) -> list[ForecastInterval]:
        rows = self.conn.execute(
            """
            SELECT forecast_date, start_minute, end_minute, position_name, forecast_volume, correction_percent, source
            FROM forecast_interval
            WHERE cycle_id = ?
            ORDER BY forecast_date, start_minute, end_minute, position_name, id
            """,
            (cycle_id,),
        ).fetchall()
        return [
            ForecastInterval(
                date=_parse_date(row["forecast_date"]),
                start_minute=int(row["start_minute"]),
                end_minute=int(row["end_minute"]),
                position_name=str(row["position_name"] or ""),
                forecast_volume=round(max(0.0, float(row["forecast_volume"]) * (1 + float(row["correction_percent"] or 0) / 100)), 4),
                source=str(row["source"]),
                raw_forecast_volume=float(row["forecast_volume"]),
                correction_percent=float(row["correction_percent"] or 0),
            )
            for row in rows
        ]

    def list_forecast_interval_rows(self, cycle_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT id, forecast_date, start_minute, end_minute, position_name, forecast_volume, correction_percent, source
            FROM forecast_interval
            WHERE cycle_id = ?
            ORDER BY forecast_date, start_minute, end_minute, position_name, id
            """,
            (cycle_id,),
        ).fetchall()

    def upsert_productivity(
        self,
        employee_id: int | None,
        position_name: str,
        cpd: float,
        cpd_mode: str = "fixed",
        cpd_percent: float | None = None,
        source: str = "manual",
        effective_from: str | None = None,
        effective_to: str | None = None,
        notes: str = "",
    ) -> None:
        normalized_mode = "percent" if employee_id is not None and cpd_mode == "percent" else "fixed"
        normalized_percent = float(cpd_percent) if normalized_mode == "percent" and cpd_percent is not None else None
        if normalized_mode == "percent" and not valid_personal_cpd_percent(normalized_percent):
            raise ValueError("个人 CPD 百分比必须在 10% 到 200% 之间。")
        key_from = effective_from or ""
        if employee_id is None:
            existing = self.conn.execute(
                """
                SELECT id FROM productivity
                WHERE employee_id IS NULL
                  AND position_name = ?
                  AND COALESCE(effective_from, '') = ?
                """,
                (position_name or "", key_from),
            ).fetchone()
        else:
            existing = self.conn.execute(
                """
                SELECT id FROM productivity
                WHERE employee_id = ?
                  AND position_name = ?
                  AND COALESCE(effective_from, '') = ?
                """,
                (employee_id, position_name or "", key_from),
            ).fetchone()
        if existing:
            self.conn.execute(
                """
                UPDATE productivity
                SET cpd = ?, cpd_mode = ?, cpd_percent = ?, source = ?, effective_to = ?, notes = ?
                WHERE id = ?
                """,
                (float(cpd), normalized_mode, normalized_percent, source, effective_to, notes, existing["id"]),
            )
            return
        self.conn.execute(
            """
            INSERT INTO productivity(employee_id, position_name, cpd, cpd_mode, cpd_percent, source, effective_from, effective_to, notes)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (employee_id, position_name or "", float(cpd), normalized_mode, normalized_percent, source, effective_from, effective_to, notes),
        )

    def list_productivity_rows(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT p.id,
                   COALESCE(e.employee_code, '') AS employee_code,
                   COALESCE(e.name, '') AS employee_name,
                   COALESCE(e.alias, '') AS alias,
                   p.position_name,
                   p.cpd,
                   p.cpd_mode,
                   p.cpd_percent,
                   COALESCE(p.effective_from, '') AS effective_from,
                   COALESCE(p.effective_to, '') AS effective_to,
                   p.source,
                   p.notes
            FROM productivity p
            LEFT JOIN employee e ON e.id = p.employee_id
            ORDER BY COALESCE(e.employee_code, ''), p.position_name, COALESCE(p.effective_from, '')
            """
        ).fetchall()

    def save_productivity_rows(self, rows: Iterable[dict]) -> int:
        employee_lookup = self.employee_name_to_id()
        count = 0
        for row in rows:
            cpd = _float_or_none(row.get("cpd"))
            if cpd is None or cpd <= 0:
                continue
            employee_key = str(row.get("employee_code") or row.get("employee_name") or row.get("name") or "").strip()
            employee_id = employee_lookup.get(employee_key) if employee_key else None
            position_name = str(row.get("position_name") or "").strip()
            if not employee_id and not position_name:
                continue
            self.upsert_productivity(
                employee_id=employee_id,
                position_name=position_name,
                cpd=cpd,
                source=str(row.get("source") or "manual").strip() or "manual",
                effective_from=_none_if_blank(row.get("effective_from")),
                effective_to=_none_if_blank(row.get("effective_to")),
                notes=str(row.get("notes") or ""),
            )
            count += 1
        return count

    def cpd_for_position(self, position_name: str) -> float:
        personal_rows = self.conn.execute(
            """
            SELECT p.cpd, p.cpd_mode, p.cpd_percent
            FROM productivity p
            JOIN employee e ON e.id = p.employee_id
            WHERE e.status = 'active'
              AND p.position_name = ?
            """,
            (position_name or "",),
        ).fetchall()
        default_cpd = self.configured_cpd_for_position(position_name)
        personal_values = [self._effective_productivity_value(row, default_cpd) for row in personal_rows]
        personal_values = [value for value in personal_values if value is not None]
        if personal_values:
            return sum(personal_values) / len(personal_values)
        if default_cpd is not None:
            return default_cpd
        return 80.0

    def configured_cpd_for_position(self, position_name: str, day: date | str | None = None) -> float | None:
        day_text = _date_text(day) if day is not None else None
        if day_text is None:
            default = self.conn.execute(
                """
                SELECT cpd
                FROM productivity
                WHERE employee_id IS NULL
                  AND position_name = ?
                ORDER BY COALESCE(effective_from, '') DESC, id DESC
                LIMIT 1
                """,
                (position_name or "",),
            ).fetchone()
        else:
            default = self.conn.execute(
                """
                SELECT cpd
                FROM productivity
                WHERE employee_id IS NULL
                  AND position_name = ?
                  AND (effective_from IS NULL OR effective_from = '' OR effective_from <= ?)
                  AND (effective_to IS NULL OR effective_to = '' OR effective_to >= ?)
                ORDER BY COALESCE(effective_from, '') DESC, id DESC
                LIMIT 1
                """,
                (position_name or "", day_text, day_text),
            ).fetchone()
        if default and default["cpd"] is not None:
            return float(default["cpd"])
        position_default = self.conn.execute(
            """
            SELECT default_cpd
            FROM position
            WHERE position_name = ?
              AND default_cpd IS NOT NULL
            ORDER BY updated_at DESC, id DESC
            LIMIT 1
            """,
            (position_name or "",),
        ).fetchone()
        return float(position_default["default_cpd"]) if position_default else None

    @staticmethod
    def _effective_productivity_value(row: sqlite3.Row, default_cpd: float | None) -> float | None:
        if row["cpd_mode"] == "percent" and row["cpd_percent"] is not None and default_cpd is not None:
            return default_cpd * float(row["cpd_percent"]) / 100
        return float(row["cpd"]) if row["cpd"] is not None else None

    def cpd_for_assignment(self, employee_id: int, position_name: str, day: date | str) -> float | None:
        day_text = _date_text(day)
        personal = self.conn.execute(
            """
            SELECT cpd, cpd_mode, cpd_percent
            FROM productivity
            WHERE employee_id = ?
              AND position_name = ?
              AND (effective_from IS NULL OR effective_from = '' OR effective_from <= ?)
              AND (effective_to IS NULL OR effective_to = '' OR effective_to >= ?)
            ORDER BY COALESCE(effective_from, '') DESC, id DESC
            LIMIT 1
            """,
            (employee_id, position_name or "", day_text, day_text),
        ).fetchone()
        if personal and personal["cpd"] is not None:
            return self._effective_productivity_value(personal, self.configured_cpd_for_position(position_name, day_text))

        default = self.conn.execute(
            """
            SELECT cpd
            FROM productivity
            WHERE employee_id IS NULL
              AND position_name = ?
              AND (effective_from IS NULL OR effective_from = '' OR effective_from <= ?)
              AND (effective_to IS NULL OR effective_to = '' OR effective_to >= ?)
            ORDER BY COALESCE(effective_from, '') DESC, id DESC
            LIMIT 1
            """,
            (position_name or "", day_text, day_text),
        ).fetchone()
        if default and default["cpd"] is not None:
            return float(default["cpd"])

        position_default = self.conn.execute(
            "SELECT default_cpd FROM position WHERE position_name = ? AND default_cpd IS NOT NULL LIMIT 1",
            (position_name or "",),
        ).fetchone()
        return float(position_default["default_cpd"]) if position_default else None
