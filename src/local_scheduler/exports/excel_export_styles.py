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


class ExcelStyleMixin:
    def _shift_colors(self, repo: ScheduleRepository) -> dict[str, str]:
        return {
            shift.name: _clean_color_hex(shift.color_hex)
            for shift in repo.list_shifts(work_only=False)
            if _clean_color_hex(shift.color_hex)
        }

    def _color_for_shift_value(self, value: object, shift_colors: dict[str, str]) -> tuple[str, str] | None:
        text = _strip_lock_marker(value)
        configured = _clean_color_hex(shift_colors.get(text))
        if configured:
            return configured.lstrip("#"), _font_color_for_fill(configured)
        return _fallback_shift_color(text)

    def _style_frame_shift_columns(self, ws, shift_colors: dict[str, str], headers: set[str]) -> None:
        target_columns = [
            cell.column
            for cell in ws[1]
            if str(cell.value or "").strip() in headers
        ]
        for row in ws.iter_rows(min_row=2):
            for column in target_columns:
                self._style_shift_cell(row[column - 1], str(row[column - 1].value or ""), shift_colors)

    def _style_matrix_sheet(self, ws, shift_colors: dict[str, str]) -> None:
        for row in ws.iter_rows(min_row=2, min_col=2):
            for cell in row:
                self._style_shift_cell(cell, str(cell.value or ""), shift_colors)

    def _write_existing_style_sheet(self, ws, title: str, employees, dates, values: dict[tuple[str, int], str], shift_colors: dict[str, str]) -> None:
        navy = "002B66"
        left_blue = "B8CCE4"
        left_yellow = "FFF2CC"
        left_orange = "F8CBAD"
        left_gray = "D9E2F3"
        thin = Side(style="thin", color="D9D9D9")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center")

        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=4)
        ws.cell(1, 1, title).fill = PatternFill("solid", fgColor=navy)
        ws.cell(1, 1).font = Font(color="FFFFFF", bold=True, size=14)
        ws.cell(1, 1).alignment = center
        headers = ["真名", "花名", "技能", "上线组"]
        for col, header in enumerate(headers, start=1):
            cell = ws.cell(2, col, header)
            cell.fill = PatternFill("solid", fgColor=navy)
            cell.font = Font(color="FFFFFF", bold=True)
            cell.alignment = center
            cell.border = border

        for offset, day in enumerate(dates, start=5):
            top = ws.cell(1, offset, f"{day.month}月{day.day}日")
            bottom = ws.cell(2, offset, day.strftime("%a"))
            for cell in (top, bottom):
                cell.fill = PatternFill("solid", fgColor=navy)
                cell.font = Font(color="FFFFFF", bold=True)
                cell.alignment = center
                cell.border = border

        stat_col = len(dates) + 5
        remark_col = stat_col + 1
        for col, label in ((stat_col, "休息天数"), (remark_col, "备注")):
            cell = ws.cell(1, col, label)
            ws.merge_cells(start_row=1, start_column=col, end_row=2, end_column=col)
            cell.fill = PatternFill("solid", fgColor="F8CBAD")
            cell.font = Font(color="000000", bold=True)
            cell.alignment = center
            cell.border = border

        for row_idx, employee in enumerate(employees, start=3):
            left_fill = [left_blue, left_yellow, left_orange, "9DC3E6"][((row_idx - 3) // 6) % 4]
            left_values = [
                employee.name,
                employee.alias or employee.employee_code,
                employee.primary_position,
                employee.primary_position,
            ]
            for col, value in enumerate(left_values, start=1):
                cell = ws.cell(row_idx, col, value)
                cell.fill = PatternFill("solid", fgColor=left_fill if col in {1, 2, 3} else left_gray)
                cell.font = Font(color="000000")
                cell.alignment = center
                cell.border = border
            rest_count = 0
            for offset, day in enumerate(dates, start=5):
                value = values.get((day.isoformat(), employee.id), "")
                if not value:
                    value = "休息"
                if "休" in value or "OF" in value.upper():
                    rest_count += 1
                cell = ws.cell(row_idx, offset, value)
                self._style_shift_cell(cell, value, shift_colors)
                cell.alignment = center
                cell.border = border
            stat = ws.cell(row_idx, stat_col, rest_count)
            stat.fill = PatternFill("solid", fgColor="FCE4D6")
            stat.alignment = center
            stat.border = border
            remark = ws.cell(row_idx, remark_col, "")
            remark.border = border

        widths = {1: 10, 2: 14, 3: 18, 4: 12, stat_col: 10, remark_col: 28}
        for col in range(5, stat_col):
            widths[col] = 10
        for col, width in widths.items():
            ws.column_dimensions[get_column_letter(col)].width = width
        ws.freeze_panes = "E3"
        ws.sheet_view.showGridLines = False

    def _autosize_sheet(self, ws) -> None:
        for column_cells in ws.columns:
            width = 10
            column_letter = get_column_letter(column_cells[0].column)
            for cell in column_cells:
                width = max(width, min(len(str(cell.value or "")) + 2, 28))
            ws.column_dimensions[column_letter].width = width
        ws.freeze_panes = "A2"

    def _style_shift_cell(self, cell, value: str, shift_colors: dict[str, str] | None = None) -> None:
        colors = self._color_for_shift_value(value, shift_colors or {})
        if not colors:
            return
        fill_color, font_color = colors
        cell.fill = PatternFill("solid", fgColor=fill_color)
        cell.font = Font(color=font_color)

    def _write_detail_sheet(self, ws, rows: list[dict]) -> None:
        frame = self._detail_frame(rows)
        for col_idx, header in enumerate(frame.columns, start=1):
            cell = ws.cell(1, col_idx, header)
            cell.fill = PatternFill("solid", fgColor="002B66")
            cell.font = Font(color="FFFFFF", bold=True)
        for row_idx, row in enumerate(frame.itertuples(index=False), start=2):
            for col_idx, value in enumerate(row, start=1):
                ws.cell(row_idx, col_idx, value)
        ws.freeze_panes = "A2"
