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
from .excel_export_frames import ExcelFrameMixin
from .excel_export_reports import ExcelReportExportMixin
from .excel_export_styles import ExcelStyleMixin
from .excel_export_templates import ExcelTemplateExportMixin


class ExcelExporter(
    ExcelReportExportMixin,
    ExcelTemplateExportMixin,
    ExcelFrameMixin,
    ExcelStyleMixin,
):
    def __init__(self, db: Database) -> None:
        self.db = db
