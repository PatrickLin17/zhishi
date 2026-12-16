from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from math import ceil
from pathlib import Path

import pandas as pd

from local_scheduler.db import Database
from local_scheduler.importers import (
    DemandSheetOptions,
    ExcelMappingImporter,
    RequestMatrixParser,
    STANDARD_REQUEST_TEMPLATE_FORMAT,
    STANDARD_REQUEST_TEMPLATE_KIND,
    StandardRequestTemplateParser,
    is_standard_request_workbook,
    request_fields_for_option,
    standard_request_workbook_metadata,
)
from local_scheduler.models import Request, Shift
from local_scheduler.repositories import AppRepository, ExcelTemplateRepository, ScheduleRepository, valid_personal_cpd_percent

from .import_service_values import (
    ImportResult,
    ImportIssue,
    ImportPreflightReport,
    _clean_text,
    _issue,
    _dedupe_issues,
    _dedupe_text,
    _normalize_import_type,
    _canonical_with_alias,
    _clean_float,
    _clean_int,
    _clean_date,
    _clean_bool,
    _request_signature,
    _request_semantic,
    _clean_color,
    _first_present,
    _strip_lock_marker,
    _split_positions,
    _position_key,
    _positions_match,
    _backup_columns,
    _validate_unique_aliases,
    _normalize_status,
    _normalize_time,
    _auto_shift_code,
    _end_time_from_hours,
    _time_to_minutes,
    _forecast_start_minute,
    _forecast_range,
    _minute_label,
    _shift_overlaps_interval,
    _shift_covers_minute,
    _shift_supports_position,
    _canonical_position_for_shift,
    _shift_start_for_minute,
)
from .import_service_master_data import ImportMasterDataMixin
from .import_service_preflight import ImportPreflightMixin
from .import_service_requests import ImportRequestMixin
from .import_service_schedule_adjustments import ImportScheduleAdjustmentMixin


class ImportService(
    ImportPreflightMixin,
    ImportMasterDataMixin,
    ImportRequestMixin,
    ImportScheduleAdjustmentMixin,
):
    def __init__(self, db: Database) -> None:
        self.db = db
        self.excel = ExcelMappingImporter()

    def preview(self, path: Path | str, sheet_name: str | int = 0, header_row: int = 1):
        return self.excel.read_preview(path, sheet_name, header_row)

    def suggest_mapping(self, columns: list[str], import_type: str, sheet_name: str | int = "") -> dict[str, str]:
        with self.db.session() as conn:
            saved = AppRepository(conn).load_mapping(import_type, str(sheet_name))
        return self.excel.guess_mapping(columns, import_type, saved)

    def save_mapping(self, import_type: str, sheet_name: str | int, mapping: dict[str, str]) -> None:
        with self.db.session() as conn:
            AppRepository(conn).save_mapping(import_type, str(sheet_name), mapping)

    def save_axis_preferences(
        self,
        import_type: str,
        sheet_name: str | int,
        header_row: int,
        row_axis: str,
        column_axis: str,
    ) -> None:
        with self.db.session() as conn:
            AppRepository(conn).set_json(
                f"matrix_options:{import_type}",
                {
                    "sheet_name": str(sheet_name),
                    "header_row": int(header_row),
                    "row_axis": row_axis,
                    "column_axis": column_axis,
                },
            )

    def load_axis_preferences(self, import_type: str) -> dict:
        with self.db.session() as conn:
            return AppRepository(conn).get_json(f"matrix_options:{import_type}", {}) or {}
