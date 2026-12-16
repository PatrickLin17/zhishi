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


class ExcelTemplateExportMixin:
    def export_duty_roster(self, cycle_id: int, plan_id: int, path: Path | str) -> Path:
        """Export only the independent contact roster, never the formal schedule."""
        from local_scheduler.services.duty_roster_service import DutyRosterService

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        plan = DutyRosterService(self.db).get_plan(cycle_id, plan_id)
        display = plan.get("display_options") or {}
        date_format = str(display.get("date_format") or "compact")
        date_colors = {str(key): _clean_color_hex(value) for key, value in (display.get("date_colors") or {}).items()}
        dates = [cell["date"] for cell in (plan["matrix"][0]["cells"] if plan["matrix"] else [])]
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "值班表"
        header_fill = "263D70"
        header_font = Font(color="FFFFFF", bold=True)
        header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        body_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        for column, label in enumerate(("联络安排", "值班时段"), start=1):
            cell = sheet.cell(1, column, label)
            cell.fill = PatternFill("solid", fgColor=header_fill)
            cell.font = header_font
            cell.alignment = header_alignment
            sheet.merge_cells(start_row=1, start_column=column, end_row=2, end_column=column)
        for column, duty_date in enumerate(dates, start=3):
            color = date_colors.get(duty_date) or f"#{header_fill}"
            fill = _clean_color_hex(color).lstrip("#") or header_fill
            title, weekday = _duty_date_labels(duty_date, date_format)
            for row, value in ((1, title), (2, weekday)):
                cell = sheet.cell(row, column, value)
                cell.fill = PatternFill("solid", fgColor=fill)
                cell.font = Font(color=_font_color_for_fill(f"#{fill}"), bold=True)
                cell.alignment = header_alignment

        for row_index, slot in enumerate(plan["matrix"], start=3):
            sheet.cell(row_index, 1, f"{slot['task_group_name']}\n{slot['role_name']}").alignment = body_alignment
            sheet.cell(row_index, 2, f"{slot['window_start']}-{slot['window_end']}").alignment = body_alignment
            for column, cell_data in enumerate(slot["cells"], start=3):
                names = str(cell_data.get("names") or "")
                gap = int(cell_data.get("gap") or 0)
                value = names if not gap else f"{names}\n缺 {gap}".strip()
                cell = sheet.cell(row_index, column, value)
                cell.alignment = body_alignment
                if gap:
                    cell.font = Font(color="9A5A00", bold=True)

        sheet.freeze_panes = "C3"
        sheet.row_dimensions[1].height = 24
        sheet.row_dimensions[2].height = 20
        sheet.column_dimensions["A"].width = 20
        sheet.column_dimensions["B"].width = 15
        for column in range(3, len(dates) + 3):
            sheet.column_dimensions[get_column_letter(column)].width = 14
        self._autosize_sheet(sheet)

        detail = workbook.create_sheet("值班明细")
        detail_headers = ("日期", "人员", "表中身份", "值班小时", "已锁定", "说明")
        for column, label in enumerate(detail_headers, start=1):
            cell = detail.cell(1, column, label)
            cell.fill = PatternFill("solid", fgColor=header_fill)
            cell.font = header_font
            cell.alignment = header_alignment
        for row_index, row in enumerate(plan["assignments"], start=2):
            values = (row["duty_date"], row["employee_name"], row["role_name"], row["duty_hours"], "是" if row["is_locked"] else "否", row["explanation"])
            for column, value in enumerate(values, start=1):
                detail.cell(row_index, column, value).alignment = body_alignment
        self._autosize_sheet(detail)
        workbook.save(path)
        return path

    def export_existing_style_schedule(self, cycle_id: int, path: Path | str, profile_id: int | None = None, version_id: int | None = None) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            employees = repo.list_employees(active_only=False)
            schedule_rows = self._schedule_rows(repo, cycle_id, version_id)
            detail_rows = list(schedule_rows)
            shift_colors = self._shift_colors(repo)

        dates = []
        day = cycle.start_date
        while day <= cycle.end_date:
            dates.append(day)
            day += timedelta(days=1)

        values: dict[tuple[str, int], str] = {}
        for row in schedule_rows:
            value = row["shift_name"] or ""
            if value and row["is_locked"]:
                value = f"{value}{LOCK_MARKER}"
            values[(row["schedule_date"], row["employee_id"])] = value

        wb = Workbook()
        ws = wb.active
        ws.title = "最终班表"
        detail_ws = wb.create_sheet("最终班表-明细")
        self._write_existing_style_sheet(ws, cycle.name or "热线-跨境", employees, dates, values, shift_colors)
        self._write_detail_sheet(detail_ws, detail_rows)
        self._style_frame_shift_columns(detail_ws, shift_colors, {"班次"})
        wb.save(path)
        return path

    def export_request_template(
        self,
        cycle_id: int,
        path: Path | str,
        position_scope: object | None = None,
    ) -> Path:
        """Generate the protected, versioned request-collection workbook."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        from local_scheduler.services.schedule_service import ScheduleService

        context = ScheduleService(self.db).request_collection_context(cycle_id, position_scope)
        with self.db.session() as conn:
            profile = ExcelTemplateRepository(conn).get_profile(None, STANDARD_REQUEST_TEMPLATE_KIND)

        style = dict(profile.style or {})
        version = str(style.get("template_version") or STANDARD_REQUEST_TEMPLATE_VERSION)
        header_fill = str(style.get("header_fill") or "1F4E78")
        identity_fill = str(style.get("identity_fill") or "D9EAF7")
        input_fill = str(style.get("input_fill") or "FFF2CC")
        dates = [date.fromisoformat(item) for item in context["dates"]]

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = REQUEST_SHEET_NAME
        metadata_sheet = workbook.create_sheet(METADATA_SHEET_NAME)
        options_sheet = workbook.create_sheet(OPTIONS_SHEET_NAME)

        last_column = len(IDENTITY_HEADERS) + len(dates) + 1
        sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_column)
        sheet.cell(1, 1, f"{context['cycle_name']} 个人需求收集表")
        sheet.cell(1, 1).font = Font(size=14, bold=True, color="FFFFFF")
        sheet.cell(1, 1).fill = PatternFill("solid", fgColor=header_fill)
        sheet.cell(1, 1).alignment = Alignment(horizontal="center", vertical="center")
        sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=last_column)
        sheet.cell(2, 1, f"岗位：{'、'.join(context['position_scope'])}")
        sheet.cell(2, 1).alignment = Alignment(horizontal="left", vertical="center")

        for column, label in enumerate(IDENTITY_HEADERS, start=1):
            cell = sheet.cell(HEADER_ROW, column, label)
            cell.fill = PatternFill("solid", fgColor=identity_fill)
            cell.font = Font(bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for offset, day in enumerate(dates, start=len(IDENTITY_HEADERS) + 1):
            cell = sheet.cell(HEADER_ROW, offset, day)
            cell.number_format = "m月d日"
            cell.fill = PatternFill("solid", fgColor=header_fill)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.alignment = Alignment(horizontal="center", vertical="center")
        remark_column = last_column
        sheet.cell(HEADER_ROW, remark_column, REMARK_HEADER)
        sheet.cell(HEADER_ROW, remark_column).fill = PatternFill("solid", fgColor=input_fill)
        sheet.cell(HEADER_ROW, remark_column).font = Font(bold=True)
        sheet.cell(HEADER_ROW, remark_column).alignment = Alignment(horizontal="center", vertical="center")

        option_validations: dict[tuple[str, ...], DataValidation] = {}
        for row_number, employee in enumerate(context["employees"], start=EMPLOYEE_START_ROW):
            identity_values = (
                employee["employee_id"],
                employee["employee_code"],
                employee["name"],
                employee["alias"],
                employee["primary_position"],
            )
            for column, value in enumerate(identity_values, start=1):
                cell = sheet.cell(row_number, column, value)
                cell.fill = PatternFill("solid", fgColor=identity_fill)
                cell.alignment = Alignment(vertical="center")
            for date_index, day in enumerate(dates):
                day_text = day.isoformat()
                column = len(IDENTITY_HEADERS) + 1 + date_index
                cell = sheet.cell(row_number, column)
                cell.fill = PatternFill("solid", fgColor=input_fill)
                cell.protection = Protection(locked=False)
                cell.alignment = Alignment(horizontal="center", vertical="center")
                options = tuple(employee["options_by_date"][day_text])
                validation = option_validations.get(options)
                if validation is None:
                    option_column = len(option_validations) + 1
                    range_name = f"RequestOptions{option_column}"
                    for option_row, option in enumerate(options, start=1):
                        options_sheet.cell(option_row, option_column, option)
                    reference = f"'{OPTIONS_SHEET_NAME}'!${get_column_letter(option_column)}$1:${get_column_letter(option_column)}${len(options)}"
                    defined_name = DefinedName(range_name, attr_text=reference)
                    if hasattr(workbook.defined_names, "add"):
                        workbook.defined_names.add(defined_name)
                    else:
                        workbook.defined_names.append(defined_name)
                    validation = DataValidation(type="list", formula1=f"={range_name}", allow_blank=True)
                    validation.error = "请使用下拉选项；如选项不正确，请联系排班负责人重新下载模板。"
                    validation.errorTitle = "请选择标准需求"
                    validation.prompt = "留空表示本次不提交，不会清除已提交需求。"
                    validation.promptTitle = "个人需求"
                    validation.showErrorMessage = True
                    validation.showInputMessage = True
                    sheet.add_data_validation(validation)
                    option_validations[options] = validation
                validation.add(cell)
            remark_cell = sheet.cell(row_number, remark_column)
            remark_cell.fill = PatternFill("solid", fgColor=input_fill)
            remark_cell.protection = Protection(locked=False)
            remark_cell.alignment = Alignment(vertical="top", wrap_text=True)

        metadata_rows = (
            ("template_kind", STANDARD_REQUEST_TEMPLATE_KIND),
            ("template_version", version),
            ("profile_id", profile.id),
            ("cycle_id", context["cycle_id"]),
            ("cycle_start", date.fromisoformat(context["cycle_start"])),
            ("cycle_end", date.fromisoformat(context["cycle_end"])),
            ("position_scope", json.dumps(context["position_scope"], ensure_ascii=False)),
        )
        for row_number, (key, value) in enumerate(metadata_rows, start=1):
            metadata_sheet.cell(row_number, 1, key)
            metadata_sheet.cell(row_number, 2, value)

        sheet.column_dimensions["A"].hidden = True
        for column, width in (("B", 14), ("C", 12), ("D", 12), ("E", 18)):
            sheet.column_dimensions[column].width = width
        for column in range(len(IDENTITY_HEADERS) + 1, len(IDENTITY_HEADERS) + len(dates) + 1):
            sheet.column_dimensions[get_column_letter(column)].width = 14
        sheet.column_dimensions[get_column_letter(remark_column)].width = 28
        sheet.freeze_panes = f"F{EMPLOYEE_START_ROW}"
        for selection in sheet.sheet_view.selection:
            if selection.pane == "bottomRight":
                selection.activeCell = f"F{EMPLOYEE_START_ROW}"
                selection.sqref = selection.activeCell
        sheet.auto_filter.ref = f"B{HEADER_ROW}:{get_column_letter(last_column)}{max(HEADER_ROW, EMPLOYEE_START_ROW + len(context['employees']) - 1)}"
        sheet.protection.sheet = True
        sheet.protection.password = "scheduler"
        # These flags prohibit selection; they are not Excel's permission checkboxes.
        sheet.protection.selectLockedCells = True
        sheet.protection.selectUnlockedCells = False
        metadata_sheet.sheet_state = "veryHidden"
        options_sheet.sheet_state = "veryHidden"
        workbook.save(path)
        return path
