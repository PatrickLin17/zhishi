from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict

from local_scheduler.importers.template_parser import ExcelTemplateProfile
from local_scheduler.importers.standard_request_template import (
    STANDARD_REQUEST_TEMPLATE_KIND,
    STANDARD_REQUEST_TEMPLATE_VERSION,
)


DEFAULT_TOKEN_MAPPING = {
    "休": "leave",
    "休息": "leave",
    "请假": "leave",
    "病假": "leave",
    "年假": "leave",
    "婚假": "leave",
    "产假": "leave",
    "育儿假": "leave",
    "还休": "leave",
    "OF": "leave",
    "of": "leave",
    "OFF": "leave",
    "off": "leave",
    "不可排": "unavailable",
    "不能排": "unavailable",
    "lastday": "lastday",
    "上班": "must_work",
}


DEFAULT_STYLE = {
    "title": "热线-跨境",
    "night_fill": "00A6D6",
    "middle_fill": "E86A00",
    "morning_fill": "92D050",
    "special_fill": "F8CBAD",
    "rest_font": "FF0000",
}


class ExcelTemplateRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.ensure_defaults()

    def ensure_defaults(self) -> None:
        # Upgrade the builtin standard profile in-place so existing databases
        # cannot keep exporting the retired v1 semantics after restart.
        legacy = self.conn.execute(
            "SELECT id FROM excel_template_profile WHERE kind = ? AND name = ?",
            (STANDARD_REQUEST_TEMPLATE_KIND, "标准个人需求收集表-v1"),
        ).fetchone()
        current = self.conn.execute(
            "SELECT id FROM excel_template_profile WHERE kind = ? AND name = ?",
            (STANDARD_REQUEST_TEMPLATE_KIND, "标准个人需求收集表-v2"),
        ).fetchone()
        if legacy and not current:
            self.conn.execute(
                "UPDATE excel_template_profile SET name = ? WHERE id = ?",
                ("标准个人需求收集表-v2", int(legacy["id"])),
            )
        elif legacy and current:
            self.conn.execute(
                "UPDATE excel_template_profile SET kind = ? WHERE id = ?",
                ("standard_request_collection_legacy", int(legacy["id"])),
            )
        defaults = [
            ExcelTemplateProfile(
                id=None,
                name="标准个人需求收集表-v2",
                kind=STANDARD_REQUEST_TEMPLATE_KIND,
                sheet_name="个人需求",
                title_row=1,
                date_row=4,
                weekday_row=3,
                employee_start_row=5,
                employee_key_column="A",
                employee_name_column="C",
                employee_alias_column="D",
                skill_column="E",
                schedule_start_column="F",
                remark_column="",
                token_mapping={},
                style={
                    "template_version": STANDARD_REQUEST_TEMPLATE_VERSION,
                    "header_fill": "1F4E78",
                    "identity_fill": "D9EAF7",
                    "input_fill": "FFF2CC",
                },
                is_builtin=True,
            ),
            ExcelTemplateProfile(
                id=None,
                name="现有需求收集表-截图版",
                kind="request_collection",
                sheet_name="排班表",
                title_row=1,
                date_row=1,
                weekday_row=2,
                employee_start_row=3,
                employee_key_column="A",
                employee_name_column="A",
                employee_alias_column="B",
                skill_column="C",
                schedule_start_column="D",
                stat_column="Y",
                remark_column="Z",
                token_mapping=DEFAULT_TOKEN_MAPPING,
                style=DEFAULT_STYLE,
                is_builtin=True,
            ),
            ExcelTemplateProfile(
                id=None,
                name="现有最终班表-截图版",
                kind="schedule_workbook",
                sheet_name="Sheet1",
                title_row=1,
                date_row=1,
                weekday_row=2,
                employee_start_row=3,
                employee_key_column="B",
                employee_name_column="A",
                employee_alias_column="B",
                skill_column="C",
                group_column="D",
                schedule_start_column="E",
                token_mapping=DEFAULT_TOKEN_MAPPING,
                style=DEFAULT_STYLE,
                is_builtin=True,
            ),
        ]
        for profile in defaults:
            self.save_profile(profile)

    def list_profiles(self, kind: str | None = None) -> list[ExcelTemplateProfile]:
        if kind:
            rows = self.conn.execute(
                "SELECT * FROM excel_template_profile WHERE kind = ? ORDER BY is_builtin DESC, id",
                (kind,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM excel_template_profile ORDER BY kind, is_builtin DESC, id"
            ).fetchall()
        return [self._row_to_profile(row) for row in rows]

    def get_profile(self, profile_id: int | None, kind: str | None = None) -> ExcelTemplateProfile:
        if profile_id:
            row = self.conn.execute("SELECT * FROM excel_template_profile WHERE id = ?", (profile_id,)).fetchone()
        elif kind:
            row = self.conn.execute(
                """
                SELECT * FROM excel_template_profile
                WHERE kind = ?
                ORDER BY is_builtin DESC, id
                LIMIT 1
                """,
                (kind,),
            ).fetchone()
        else:
            row = None
        if not row:
            raise ValueError("找不到 Excel 模板配置。")
        return self._row_to_profile(row)

    def save_profile(self, profile: ExcelTemplateProfile) -> int:
        data = asdict(profile)
        self.conn.execute(
            """
            INSERT INTO excel_template_profile(
                name, kind, sheet_name, title_row, date_row, weekday_row,
                employee_start_row, employee_key_column, employee_name_column,
                employee_alias_column, skill_column, group_column,
                schedule_start_column, schedule_end_column, stat_column, remark_column,
                token_mapping_json, style_json, is_builtin, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(name, kind) DO UPDATE SET
                sheet_name = excluded.sheet_name,
                title_row = excluded.title_row,
                date_row = excluded.date_row,
                weekday_row = excluded.weekday_row,
                employee_start_row = excluded.employee_start_row,
                employee_key_column = excluded.employee_key_column,
                employee_name_column = excluded.employee_name_column,
                employee_alias_column = excluded.employee_alias_column,
                skill_column = excluded.skill_column,
                group_column = excluded.group_column,
                schedule_start_column = excluded.schedule_start_column,
                schedule_end_column = excluded.schedule_end_column,
                stat_column = excluded.stat_column,
                remark_column = excluded.remark_column,
                token_mapping_json = excluded.token_mapping_json,
                style_json = excluded.style_json,
                is_builtin = excluded.is_builtin,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                data["name"],
                data["kind"],
                data["sheet_name"],
                data["title_row"],
                data["date_row"],
                data["weekday_row"],
                data["employee_start_row"],
                data["employee_key_column"],
                data["employee_name_column"],
                data["employee_alias_column"],
                data["skill_column"],
                data["group_column"],
                data["schedule_start_column"],
                data["schedule_end_column"],
                data["stat_column"],
                data["remark_column"],
                json.dumps(profile.token_mapping, ensure_ascii=False),
                json.dumps(profile.style, ensure_ascii=False),
                1 if profile.is_builtin else 0,
            ),
        )
        row = self.conn.execute(
            "SELECT id FROM excel_template_profile WHERE name = ? AND kind = ?",
            (profile.name, profile.kind),
        ).fetchone()
        return int(row["id"])

    def _row_to_profile(self, row: sqlite3.Row) -> ExcelTemplateProfile:
        return ExcelTemplateProfile(
            id=row["id"],
            name=row["name"],
            kind=row["kind"],
            sheet_name=row["sheet_name"],
            title_row=row["title_row"],
            date_row=row["date_row"],
            weekday_row=row["weekday_row"],
            employee_start_row=row["employee_start_row"],
            employee_key_column=row["employee_key_column"],
            employee_name_column=row["employee_name_column"],
            employee_alias_column=row["employee_alias_column"],
            skill_column=row["skill_column"],
            group_column=row["group_column"],
            schedule_start_column=row["schedule_start_column"],
            schedule_end_column=row["schedule_end_column"],
            stat_column=row["stat_column"],
            remark_column=row["remark_column"],
            token_mapping=json.loads(row["token_mapping_json"] or "{}"),
            style=json.loads(row["style_json"] or "{}"),
            is_builtin=bool(row["is_builtin"]),
        )
