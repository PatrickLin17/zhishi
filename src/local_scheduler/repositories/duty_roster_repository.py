from __future__ import annotations

import json
import sqlite3
from typing import Iterable


def _as_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    try:
        parsed = json.loads(str(value or "[]"))
    except (TypeError, json.JSONDecodeError):
        parsed = []
    return [str(item).strip() for item in parsed if str(item).strip()] if isinstance(parsed, list) else []


def _as_dict(value: object) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(str(value or "{}"))
    except (TypeError, json.JSONDecodeError):
        parsed = {}
    return parsed if isinstance(parsed, dict) else {}


class DutyRosterRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def list_plans(self, cycle_id: int) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT p.*, COUNT(a.id) AS assignment_count
            FROM duty_roster_plan p
            LEFT JOIN duty_roster_assignment a ON a.plan_id = p.id
            WHERE p.cycle_id = ?
            GROUP BY p.id
            ORDER BY p.updated_at DESC, p.id DESC
            """,
            (cycle_id,),
        ).fetchall()
        return [self._plan(row) for row in rows]

    def get_plan(self, cycle_id: int, plan_id: int) -> dict | None:
        row = self.conn.execute(
            """
            SELECT p.*, COUNT(a.id) AS assignment_count
            FROM duty_roster_plan p
            LEFT JOIN duty_roster_assignment a ON a.plan_id = p.id
            WHERE p.cycle_id = ? AND p.id = ?
            GROUP BY p.id
            """,
            (cycle_id, plan_id),
        ).fetchone()
        return self._plan(row) if row else None

    def create_plan(self, cycle_id: int, values: dict) -> dict:
        cursor = self.conn.execute(
            """
            INSERT INTO duty_roster_plan(
                cycle_id, name, task_groups_json, window_start, window_end,
                max_people_per_cell, name_separator, role_name, prefer_even,
                max_consecutive_days, display_options_json, status
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft')
            """,
            (
                cycle_id, values["name"], json.dumps([], ensure_ascii=False),
                values["window_start"], values["window_end"], values["max_people_per_cell"],
                values["name_separator"], values["role_name"], 1 if values["prefer_even"] else 0,
                values["max_consecutive_days"], json.dumps(values["display_options"], ensure_ascii=False),
            ),
        )
        self.replace_slots(int(cursor.lastrowid), values["slots"])
        self.log(int(cursor.lastrowid), "created", "新建值班方案")
        return self.get_plan(cycle_id, int(cursor.lastrowid)) or {}

    def update_plan(self, cycle_id: int, plan_id: int, values: dict) -> dict:
        self.conn.execute(
            """
            UPDATE duty_roster_plan
            SET name = ?, task_groups_json = ?, window_start = ?, window_end = ?,
                max_people_per_cell = ?, name_separator = ?, role_name = ?,
                prefer_even = ?, max_consecutive_days = ?, display_options_json = ?,
                base_version_id = NULL, status = 'draft',
                updated_at = CURRENT_TIMESTAMP
            WHERE cycle_id = ? AND id = ?
            """,
            (
                values["name"], json.dumps([], ensure_ascii=False), values["window_start"],
                values["window_end"], values["max_people_per_cell"], values["name_separator"],
                values["role_name"], 1 if values["prefer_even"] else 0, values["max_consecutive_days"],
                json.dumps(values["display_options"], ensure_ascii=False), cycle_id, plan_id,
            ),
        )
        self.replace_slots(plan_id, values["slots"])
        self.log(plan_id, "settings_updated", "已更新方案设置；需重新预览后发布")
        plan = self.get_plan(cycle_id, plan_id)
        if not plan:
            raise ValueError("找不到指定值班方案。")
        return plan

    def replace_slots(self, plan_id: int, slots: Iterable[dict]) -> None:
        existing_ids = {
            int(row["id"])
            for row in self.conn.execute("SELECT id FROM duty_roster_slot WHERE plan_id = ?", (plan_id,)).fetchall()
        }
        retained_ids: set[int] = set()
        for index, slot in enumerate(slots):
            slot_id = int(slot["id"]) if slot.get("id") not in (None, "") else None
            values = (slot["task_group_name"], json.dumps(slot["eligible_positions"], ensure_ascii=False), slot["window_start"], slot["window_end"], slot["role_name"], slot["max_people_per_cell"], slot["name_separator"], slot["max_consecutive_days"], index)
            if slot_id in existing_ids:
                self.conn.execute(
                    """UPDATE duty_roster_slot SET task_group_name = ?, eligible_positions_json = ?,
                        window_start = ?, window_end = ?, role_name = ?, max_people_per_cell = ?,
                        name_separator = ?, max_consecutive_days = ?, sort_order = ? WHERE id = ?""",
                    (*values, slot_id),
                )
                retained_ids.add(slot_id)
            else:
                cursor = self.conn.execute(
                    """INSERT INTO duty_roster_slot(
                        plan_id, task_group_name, eligible_positions_json, window_start, window_end,
                        role_name, max_people_per_cell, name_separator, max_consecutive_days, sort_order
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (plan_id, *values),
                )
                retained_ids.add(int(cursor.lastrowid))
        removed = existing_ids - retained_ids
        if removed:
            self.conn.executemany("DELETE FROM duty_roster_slot WHERE id = ?", [(slot_id,) for slot_id in removed])

    def list_slots(self, plan_id: int) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM duty_roster_slot WHERE plan_id = ? ORDER BY sort_order, id", (plan_id,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["id"] = int(item["id"])
            item["eligible_positions"] = _as_list(item.pop("eligible_positions_json", "[]"))
            result.append(item)
        return result

    def replace_exclusions(self, plan_id: int, rows: Iterable[dict]) -> None:
        self.conn.execute("DELETE FROM duty_roster_exclusion WHERE plan_id = ?", (plan_id,))
        for row in rows:
            self.conn.execute(
                "INSERT INTO duty_roster_exclusion(plan_id, employee_id, start_date, end_date, reason) VALUES(?, ?, ?, ?, ?)",
                (plan_id, int(row["employee_id"]), row["start_date"], row["end_date"], row.get("reason", "")),
            )

    def list_exclusions(self, plan_id: int) -> list[dict]:
        rows = self.conn.execute(
            """SELECT x.*, e.name AS employee_name, e.employee_code
               FROM duty_roster_exclusion x JOIN employee e ON e.id = x.employee_id
               WHERE x.plan_id = ? ORDER BY x.start_date, e.employee_code""",
            (plan_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def list_assignments(self, plan_id: int) -> list[dict]:
        rows = self.conn.execute(
            """SELECT a.*, e.name AS employee_name, e.employee_code, s.task_group_name
               FROM duty_roster_assignment a JOIN employee e ON e.id = a.employee_id
               JOIN duty_roster_slot s ON s.id = a.slot_id
               WHERE a.plan_id = ? ORDER BY a.duty_date, e.employee_code""",
            (plan_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def replace_preview_assignments(self, plan_id: int, rows: Iterable[dict], base_version_id: int | None) -> None:
        self.conn.execute("DELETE FROM duty_roster_assignment WHERE plan_id = ? AND is_locked = 0", (plan_id,))
        for row in rows:
            self.conn.execute(
                """
                INSERT INTO duty_roster_assignment(plan_id, slot_id, duty_date, employee_id, role_name, duty_hours, source, explanation)
                VALUES(?, ?, ?, ?, ?, ?, 'preview', ?)
                ON CONFLICT(plan_id, slot_id, duty_date, employee_id) DO UPDATE SET
                    role_name = excluded.role_name, duty_hours = excluded.duty_hours,
                    source = 'preview', explanation = excluded.explanation, updated_at = CURRENT_TIMESTAMP
                """,
                (plan_id, row["slot_id"], row["duty_date"], row["employee_id"], row["role_name"], row["duty_hours"], row["explanation"]),
            )
        self.conn.execute(
            "UPDATE duty_roster_plan SET base_version_id = ?, status = 'draft', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (base_version_id, plan_id),
        )
        self.log(plan_id, "previewed", "已生成值班预览")

    def set_published(self, plan_id: int) -> None:
        self.conn.execute("UPDATE duty_roster_plan SET status = 'published', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (plan_id,))
        self.conn.execute("UPDATE duty_roster_assignment SET source = 'published', updated_at = CURRENT_TIMESTAMP WHERE plan_id = ?", (plan_id,))
        self.log(plan_id, "published", "已发布值班表")

    def set_assignment_lock(self, plan_id: int, slot_id: int, duty_date: str, employee_id: int, locked: bool) -> None:
        cursor = self.conn.execute(
            "UPDATE duty_roster_assignment SET is_locked = ?, updated_at = CURRENT_TIMESTAMP WHERE plan_id = ? AND slot_id = ? AND duty_date = ? AND employee_id = ?",
            (1 if locked else 0, plan_id, slot_id, duty_date, employee_id),
        )
        if not cursor.rowcount:
            raise ValueError("找不到指定值班人员记录。")
        self.log(plan_id, "lock_changed", "已锁定值班人员" if locked else "已解除值班人员锁定")

    def add_manual_assignment(self, plan_id: int, slot: dict, duty_date: str, employee_id: int, employee_name: str, duty_hours: float) -> None:
        self.conn.execute(
            """
            INSERT INTO duty_roster_assignment(
                plan_id, slot_id, duty_date, employee_id, role_name, duty_hours,
                source, is_locked, explanation
            ) VALUES(?, ?, ?, ?, ?, ?, 'manual', 0, '手工增员')
            """,
            (plan_id, int(slot["id"]), duty_date, employee_id, slot["role_name"], duty_hours),
        )
        self._mark_draft(plan_id)
        self.log(plan_id, "assignment_added", f"{duty_date} {slot['task_group_name']} 增员：{employee_name}")

    def remove_manual_assignment(self, plan_id: int, slot: dict, duty_date: str, employee_id: int, employee_name: str) -> None:
        cursor = self.conn.execute(
            """DELETE FROM duty_roster_assignment
               WHERE plan_id = ? AND slot_id = ? AND duty_date = ? AND employee_id = ?""",
            (plan_id, int(slot["id"]), duty_date, employee_id),
        )
        if not cursor.rowcount:
            raise ValueError("找不到要移除的值班人员。")
        self._mark_draft(plan_id)
        self.log(plan_id, "assignment_removed", f"{duty_date} {slot['task_group_name']} 减员：{employee_name}")

    def replace_manual_assignment(
        self,
        plan_id: int,
        slot: dict,
        duty_date: str,
        employee_id: int,
        employee_name: str,
        replacement_employee_id: int,
        replacement_employee_name: str,
        duty_hours: float,
    ) -> None:
        cursor = self.conn.execute(
            """DELETE FROM duty_roster_assignment
               WHERE plan_id = ? AND slot_id = ? AND duty_date = ? AND employee_id = ?""",
            (plan_id, int(slot["id"]), duty_date, employee_id),
        )
        if not cursor.rowcount:
            raise ValueError("找不到要替换的值班人员。")
        self.conn.execute(
            """
            INSERT INTO duty_roster_assignment(
                plan_id, slot_id, duty_date, employee_id, role_name, duty_hours,
                source, is_locked, explanation
            ) VALUES(?, ?, ?, ?, ?, ?, 'manual', 0, '手工替换')
            """,
            (plan_id, int(slot["id"]), duty_date, replacement_employee_id, slot["role_name"], duty_hours),
        )
        self._mark_draft(plan_id)
        self.log(
            plan_id,
            "assignment_replaced",
            f"{duty_date} {slot['task_group_name']} 替换：{employee_name} -> {replacement_employee_name}",
        )

    def _mark_draft(self, plan_id: int) -> None:
        self.conn.execute(
            "UPDATE duty_roster_plan SET status = 'draft', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (plan_id,),
        )

    def log(self, plan_id: int, action: str, detail: str) -> None:
        self.conn.execute("INSERT INTO duty_roster_change_log(plan_id, action, detail) VALUES(?, ?, ?)", (plan_id, action, detail))

    def _plan(self, row: sqlite3.Row) -> dict:
        plan = dict(row)
        plan["id"] = int(plan["id"])
        plan["task_groups"] = _as_list(plan.pop("task_groups_json", "[]"))
        plan["display_options"] = _as_dict(plan.pop("display_options_json", "{}"))
        plan["prefer_even"] = bool(int(plan["prefer_even"] or 0))
        plan["assignment_count"] = int(plan.get("assignment_count") or 0)
        return plan
