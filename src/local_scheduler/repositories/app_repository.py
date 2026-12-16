from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from typing import Any


class AppRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def get_config(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM app_config WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_config(self, key: str, value: str) -> None:
        self.conn.execute(
            """
            INSERT INTO app_config(key, value, updated_at)
            VALUES(?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = CURRENT_TIMESTAMP
            """,
            (key, value),
        )

    def save_mapping(self, import_type: str, sheet_name: str, mapping: dict[str, str]) -> None:
        for source_field, target_field in mapping.items():
            if not target_field:
                continue
            self.conn.execute(
                """
                INSERT INTO import_mapping(import_type, sheet_name, source_field, target_field, last_used_at)
                VALUES(?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(import_type, sheet_name, source_field) DO UPDATE SET
                    target_field = excluded.target_field,
                    last_used_at = CURRENT_TIMESTAMP
                """,
                (import_type, sheet_name or "", source_field, target_field),
            )

    def load_mapping(self, import_type: str, sheet_name: str = "") -> dict[str, str]:
        rows = self.conn.execute(
            """
            SELECT source_field, target_field
            FROM import_mapping
            WHERE import_type = ? AND sheet_name = ?
            ORDER BY last_used_at DESC
            """,
            (import_type, sheet_name or ""),
        ).fetchall()
        return {row["source_field"]: row["target_field"] for row in rows}

    def set_json(self, key: str, value: Any) -> None:
        self.set_config(key, json.dumps(value, ensure_ascii=False))

    def get_json(self, key: str, default: Any = None) -> Any:
        raw = self.get_config(key)
        if raw is None:
            return default
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return default

    def list_local_holidays(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT holiday_date, holiday_name, day_type, staffing_mode
            FROM local_holiday
            ORDER BY holiday_date, id
            """
        ).fetchall()
        return [
            {
                "holiday_date": str(row["holiday_date"]),
                "holiday_name": str(row["holiday_name"]),
                "day_type": str(row["day_type"] or "holiday"),
                "staffing_mode": str(row["staffing_mode"] or "normal"),
            }
            for row in rows
        ]

    def replace_local_holidays(self, holidays: object) -> list[dict[str, Any]]:
        if not isinstance(holidays, list):
            raise ValueError("节假日清单必须是列表。")
        normalized = [self._normalize_local_holiday(item, index) for index, item in enumerate(holidays, start=1)]
        dates = [item["holiday_date"] for item in normalized]
        if len(set(dates)) != len(dates):
            raise ValueError("节假日日期不能重复。")
        self.conn.execute("DELETE FROM local_holiday")
        self.conn.executemany(
            """
            INSERT INTO local_holiday(holiday_date, holiday_name, multiplier, day_type, staffing_mode, updated_at)
            VALUES(?, ?, 1, ?, ?, CURRENT_TIMESTAMP)
            """,
            [(item["holiday_date"], item["holiday_name"], item["day_type"], item["staffing_mode"]) for item in normalized],
        )
        return self.list_local_holidays()

    def staffing_policy(self) -> dict[str, Any]:
        return {"holidays": self.list_local_holidays()}

    def save_staffing_policy(self, holidays: object) -> dict[str, Any]:
        if not isinstance(holidays, list):
            raise ValueError("节假日与调休工作日清单必须是列表。")
        normalized = [self._normalize_local_holiday(item, index) for index, item in enumerate(holidays, start=1)]
        dates = [item["holiday_date"] for item in normalized]
        if len(set(dates)) != len(dates):
            raise ValueError("节假日日期不能重复。")
        self.conn.execute("DELETE FROM app_config WHERE key = ?", ("uniform_hourly_cost",))
        self.conn.execute("DELETE FROM local_holiday")
        self.conn.executemany(
            """
            INSERT INTO local_holiday(holiday_date, holiday_name, multiplier, day_type, staffing_mode, updated_at)
            VALUES(?, ?, 1, ?, ?, CURRENT_TIMESTAMP)
            """,
            [(item["holiday_date"], item["holiday_name"], item["day_type"], item["staffing_mode"]) for item in normalized],
        )
        return {"holidays": self.list_local_holidays()}

    @staticmethod
    def _normalize_local_holiday(item: object, index: int) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 条节假日必须是对象。")
        raw_date = item.get("holiday_date")
        if isinstance(raw_date, datetime):
            holiday_date = raw_date.date().isoformat()
        elif isinstance(raw_date, date):
            holiday_date = raw_date.isoformat()
        else:
            try:
                holiday_date = datetime.strptime(str(raw_date or "").strip(), "%Y-%m-%d").date().isoformat()
            except ValueError as exc:
                raise ValueError(f"第 {index} 条节假日日期必须为 YYYY-MM-DD。") from exc
        holiday_name = str(item.get("holiday_name") or "").strip()
        if not holiday_name:
            raise ValueError(f"第 {index} 条节假日需要名称。")
        day_type = str(item.get("day_type") or "holiday").strip()
        if day_type not in {"holiday", "makeup_workday"}:
            raise ValueError(f"第 {index} 条日期类型只支持法定节假日或调休工作日。")
        staffing_mode = str(item.get("staffing_mode") or "normal").strip()
        if staffing_mode not in {"minimum", "normal", "buffer"}:
            raise ValueError(f"第 {index} 条节假日人数倾向无效。")
        if day_type == "makeup_workday":
            staffing_mode = "normal"
        return {
            "holiday_date": holiday_date,
            "holiday_name": holiday_name,
            "day_type": day_type,
            "staffing_mode": staffing_mode,
        }
