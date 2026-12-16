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


LOCK_MARKER = "[锁]"


def _clean_color_hex(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if not text.startswith("#"):
        text = f"#{text}"
    if len(text) == 7 and all(char in "0123456789ABCDEFabcdef" for char in text[1:]):
        return text.upper()
    return ""


def _font_color_for_fill(color_hex: str) -> str:
    color = color_hex.lstrip("#")
    if len(color) != 6:
        return "000000"
    red = int(color[0:2], 16)
    green = int(color[2:4], 16)
    blue = int(color[4:6], 16)
    luminance = 0.299 * red + 0.587 * green + 0.114 * blue
    return "FFFFFF" if luminance < 142 else "000000"


def _duty_date_labels(date_text: str, date_format: str) -> tuple[str, str]:
    value = date.fromisoformat(date_text)
    compact = f"{value.month:02d}-{value.day:02d}"
    month_day = f"{value.month}月{value.day}日"
    weekday = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[value.weekday()]
    if date_format == "month_day":
        return month_day, weekday
    if date_format == "weekday":
        return f"{weekday} {compact}", weekday
    if date_format == "month_day_weekday":
        return f"{month_day} {weekday}", weekday
    return compact, weekday


def _strip_lock_marker(value: object) -> str:
    return str(value or "").replace(LOCK_MARKER, "").replace("[LOCK]", "").replace("[lock]", "").strip()


def _fallback_shift_color(value: object) -> tuple[str, str] | None:
    text = str(value or "")
    if "晚" in text:
        return "00A6D6", "FFFFFF"
    if "中" in text:
        return "E86A00", "FFFFFF"
    if "早" in text and ("在线" in text or "0.5" in text or "10" in text):
        return "F8CBAD", "000000"
    if "早" in text:
        return "92D050", "000000"
    if "休" in text or "OF" in text.upper():
        return "FFFFFF", "FF0000"
    if text.strip():
        return "9DC3E6", "000000"
    return None
