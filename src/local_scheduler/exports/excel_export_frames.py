from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.workbook.defined_name import DefinedName

from local_scheduler.db import Database
from local_scheduler.importers.standard_request_template import (
    EMPLOYEE_START_ROW,
    HEADER_ROW,
    IDENTITY_HEADERS,
    METADATA_SHEET_NAME,
    OPTIONS_SHEET_NAME,
    REMARK_HEADER,
    REQUEST_SHEET_NAME,
    STANDARD_REQUEST_TEMPLATE_KIND,
    STANDARD_REQUEST_TEMPLATE_VERSION,
)
from local_scheduler.repositories import ExcelTemplateRepository, ScheduleRepository

from .excel_export_values import (
    LOCK_MARKER,
    _clean_color_hex,
    _font_color_for_fill,
    _duty_date_labels,
    _strip_lock_marker,
    _fallback_shift_color,
)


class ExcelFrameMixin:
    def _request_template_frame(self, repo: ScheduleRepository, cycle_id: int) -> pd.DataFrame:
        cycle = repo.get_cycle(cycle_id)
        employees = repo.list_employees(active_only=True)
        dates = []
        day = cycle.start_date
        while day <= cycle.end_date:
            dates.append(f"{day.month}月{day.day}日")
            day += timedelta(days=1)
        rows = []
        for employee in employees:
            row = {"员工": employee.name, "主岗位": employee.primary_position}
            for day_text in dates:
                row[day_text] = ""
            row["休息天数"] = ""
            row["备注"] = ""
            rows.append(row)
        return pd.DataFrame(rows)

    def _schedule_rows(self, repo: ScheduleRepository, cycle_id: int, version_id: int | None = None) -> list[dict]:
        if version_id is None:
            return [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        return repo.list_schedule_version_assignment_rows(cycle_id, version_id)

    def _detail_frame(self, rows: list[dict]) -> pd.DataFrame:
        columns = ["日期", "员工编码", "员工姓名", "班次", "岗位", "是否支援", "来源", "是否锁定", "说明"]
        if not rows:
            return pd.DataFrame(columns=columns)
        return pd.DataFrame(
            [
                {
                    "日期": row["schedule_date"],
                    "员工编码": row["employee_code"],
                    "员工姓名": row["employee_name"],
                    "班次": row["shift_name"] or "",
                    "岗位": row["position_name"] or "",
                    "是否支援": "是" if row["is_backup"] else "否",
                    "来源": row["source"],
                    "是否锁定": "是" if row["is_locked"] else "否",
                    "说明": row["explanation"],
                }
                for row in rows
            ],
            columns=columns,
        )

    def _matrix_frame(self, repo: ScheduleRepository, cycle_id: int, row_axis: str, version_id: int | None = None) -> pd.DataFrame:
        cycle = repo.get_cycle(cycle_id)
        employees = repo.list_employees(active_only=False)
        rows = self._schedule_rows(repo, cycle_id, version_id)
        dates = []
        day = cycle.start_date
        while day <= cycle.end_date:
            dates.append(day.isoformat())
            day += timedelta(days=1)
        values: dict[tuple[str, int], str] = {}
        for row in rows:
            value = row["shift_name"] or ""
            if value and row["is_locked"]:
                value = f"{value}{LOCK_MARKER}"
            values[(row["schedule_date"], row["employee_id"])] = value
        if row_axis == "employee":
            data = []
            for employee in employees:
                item = {"员工": employee.name}
                for day_text in dates:
                    item[day_text] = values.get((day_text, employee.id), "")
                data.append(item)
            return pd.DataFrame(data)
        data = []
        for day_text in dates:
            item = {"日期": day_text}
            for employee in employees:
                item[employee.name] = values.get((day_text, employee.id), "")
            data.append(item)
        return pd.DataFrame(data)

    def _change_log_frame(self, rows: list[dict]) -> pd.DataFrame:
        columns = ["时间", "日期", "员工编码", "员工姓名", "原班次", "新班次", "原内容", "新内容", "操作人", "原因"]
        if not rows:
            return pd.DataFrame(columns=columns)
        return pd.DataFrame(
            [
                {
                    "时间": row["created_at"],
                    "日期": row["schedule_date"],
                    "员工编码": row["employee_code"],
                    "员工姓名": row["employee_name"],
                    "原班次": row["old_shift_name"] or "",
                    "新班次": row["new_shift_name"] or "",
                    "原内容": row.get("old_content") or row["old_shift_name"] or "",
                    "新内容": row.get("new_content") or row["new_shift_name"] or "",
                    "操作人": row["operator_name"],
                    "原因": row["reason"],
                }
                for row in rows
            ],
            columns=columns,
        )

    def _fairness_frame(self, rows: list[dict]) -> pd.DataFrame:
        columns = ["员工编码", "员工姓名", "排班天数", "支援次数", "锁定次数"]
        stats: dict[int, dict] = {}
        for row in rows:
            employee_id = int(row["employee_id"])
            item = stats.setdefault(
                employee_id,
                {
                    "员工编码": row["employee_code"],
                    "员工姓名": row["employee_name"],
                    "排班天数": 0,
                    "支援次数": 0,
                    "锁定次数": 0,
                },
            )
            if row.get("shift_id") is not None:
                item["排班天数"] += 1
            if row.get("is_backup"):
                item["支援次数"] += 1
            if row.get("is_locked"):
                item["锁定次数"] += 1
        return pd.DataFrame(list(stats.values()), columns=columns)

    def _fairness_ledger_frame(self, rows: list[dict]) -> pd.DataFrame:
        columns = [
            "周期",
            "周期开始",
            "周期结束",
            "员工编码",
            "员工姓名",
            "员工状态",
            "工作天数",
            "周末工作天数",
            "晚班次数",
            "Backup次数",
            "单休次数",
            "最长连续工作",
            "需求总数",
            "需求满足",
            "需求满足率",
            "本周期欠休变化",
            "累计欠休",
            "负担分",
            "公平分",
            "说明",
        ]
        if not rows:
            return pd.DataFrame(columns=columns)

        def notes_text(row: dict) -> str:
            raw = row.get("fairness_notes") or "[]"
            if isinstance(raw, list):
                notes = raw
            else:
                try:
                    parsed = json.loads(str(raw))
                except json.JSONDecodeError:
                    parsed = []
                notes = parsed if isinstance(parsed, list) else []
            return "；".join(str(note) for note in notes)

        return pd.DataFrame(
            [
                {
                    "周期": row.get("cycle_name") or "",
                    "周期开始": row.get("cycle_start_date") or "",
                    "周期结束": row.get("cycle_end_date") or "",
                    "员工编码": row.get("employee_code") or "",
                    "员工姓名": row.get("employee_name") or "",
                    "员工状态": row.get("current_employee_status") or row.get("employee_status") or "",
                    "工作天数": row.get("total_work_days") or 0,
                    "周末工作天数": row.get("weekend_work_days") or 0,
                    "晚班次数": row.get("night_shift_count") or 0,
                    "Backup次数": row.get("backup_assignment_count") or 0,
                    "单休次数": row.get("single_rest_count") or 0,
                    "最长连续工作": row.get("consecutive_work_max") or 0,
                    "需求总数": row.get("request_total") or 0,
                    "需求满足": row.get("request_satisfied") or 0,
                    "需求满足率": row.get("request_satisfaction_rate") or 0,
                    "本周期欠休变化": row.get("rest_debt_delta") or 0,
                    "累计欠休": row.get("rest_debt_cumulative") or 0,
                    "负担分": row.get("burden_score") or 0,
                    "公平分": row.get("fairness_score") or 0,
                    "说明": notes_text(row),
                }
                for row in rows
            ],
            columns=columns,
        )

    def _conflict_frame(self, rows: list[dict]) -> pd.DataFrame:
        columns = ["级别", "规则", "日期", "班次", "员工", "类型", "根因分类", "需求", "已排", "缺口", "业务解释", "下一步", "修复方案", "建议"]
        if not rows:
            return pd.DataFrame(columns=columns)

        def metadata_for(row: dict) -> dict:
            raw = row.get("metadata") if isinstance(row.get("metadata"), dict) else row.get("metadata_json") or "{}"
            try:
                metadata = json.loads(raw) if isinstance(raw, str) else raw
            except json.JSONDecodeError:
                metadata = {}
            return metadata if isinstance(metadata, dict) else {}

        def rule_id(row: dict, metadata: dict) -> str:
            if isinstance(metadata, dict) and metadata.get("rule"):
                return str(metadata["rule"])
            text = str(row.get("conflict_type") or "")
            return text.split("_", 1)[0] if text[:1] in {"H", "S"} else ""

        def option_summary(metadata: dict) -> str:
            options = metadata.get("repair_options") or []
            if not isinstance(options, list):
                return ""
            return "；".join(str(item.get("description") or "") for item in options[:3] if isinstance(item, dict) and item.get("description"))

        return pd.DataFrame(
            [
                {
                    **(
                        lambda metadata: {
                            "级别": row.get("severity") or "",
                            "规则": rule_id(row, metadata),
                            "日期": row.get("conflict_date") or "",
                            "班次": row.get("shift_name") or "",
                            "员工": row.get("employee_name") or "",
                            "类型": row.get("conflict_type") or "",
                            "根因分类": metadata.get("root_cause_category") or "unknown",
                            "需求": metadata.get("required_count") if metadata.get("required_count") is not None else "",
                            "已排": metadata.get("assigned_count") if metadata.get("assigned_count") is not None else "",
                            "缺口": metadata.get("gap_count") if metadata.get("gap_count") is not None else "",
                            "业务解释": metadata.get("explain_text") or row.get("message") or "",
                            "下一步": metadata.get("next_best_action") or row.get("suggestion") or "",
                            "修复方案": option_summary(metadata),
                            "建议": row.get("suggestion") or "",
                        }
                    )(metadata_for(row))
                }
                for row in rows
            ],
            columns=columns,
        )
