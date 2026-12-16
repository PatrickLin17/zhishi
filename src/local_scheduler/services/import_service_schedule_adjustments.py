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


class ImportScheduleAdjustmentMixin:
    def preview_schedule_template_adjustments(
        self,
        cycle_id: int,
        path: Path | str,
        profile_id: int | None = None,
    ) -> tuple[list[dict], list[str]]:
        from local_scheduler.services.excel_template_service import ExcelTemplateService

        rows, _, warnings = ExcelTemplateService(self.db).parse_schedule_workbook(path, profile_id, cycle_id)
        return rows, warnings

    def import_schedule_template_adjustments(
        self,
        cycle_id: int,
        path: Path | str,
        profile_id: int | None = None,
        operator_name: str = "本机用户",
    ) -> ImportResult:
        from local_scheduler.services.excel_template_service import ExcelTemplateService
        from local_scheduler.services.schedule_service import ScheduleService

        rows, requests, warnings = ExcelTemplateService(self.db).parse_schedule_workbook(path, profile_id, cycle_id)
        result = self.save_schedule_adjustment_rows(cycle_id, rows, operator_name)
        with self.db.session() as conn:
            ScheduleRepository(conn).add_requests(cycle_id, requests, clear_source="schedule_template")
        ScheduleService(self.db).validate_cycle(cycle_id)
        result.warnings.extend(warnings)
        return result

    def import_schedule_adjustments(
        self,
        cycle_id: int,
        path: Path | str,
        mode: str = "matrix",
        row_axis: str = "date",
        column_axis: str = "employee",
        sheet_name: str | int = 0,
        header_row: int = 1,
        operator_name: str = "本机用户",
    ) -> ImportResult:
        rows, warnings = self.preview_schedule_adjustments(path, mode, row_axis, column_axis, sheet_name, header_row)
        result = self.save_schedule_adjustment_rows(cycle_id, rows, operator_name)
        result.warnings.extend(warnings)
        self.save_axis_preferences("schedule_adjustment", sheet_name, header_row, row_axis, column_axis)
        return result

    def preview_schedule_adjustments(
        self,
        path: Path | str,
        mode: str = "matrix",
        row_axis: str = "date",
        column_axis: str = "employee",
        sheet_name: str | int = 0,
        header_row: int = 1,
    ) -> tuple[list[dict], list[str]]:
        if mode == "detail":
            return self._preview_schedule_adjustment_detail(path, sheet_name, header_row)
        return self._preview_schedule_adjustment_matrix(path, row_axis, column_axis, sheet_name, header_row)

    def _preview_schedule_adjustment_detail(
        self,
        path: Path | str,
        sheet_name: str | int,
        header_row: int,
    ) -> tuple[list[dict], list[str]]:
        df = pd.read_excel(path, sheet_name=sheet_name, header=header_row - 1, dtype=object).dropna(how="all")
        raw_rows = df.to_dict(orient="records")
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            employee_lookup = repo.employee_name_to_id()
            shift_lookup = repo.shift_name_to_id()
        rows: list[dict] = []
        warnings: list[str] = []
        for index, raw in enumerate(raw_rows, start=header_row + 1):
            schedule_date = _clean_date(_first_present(raw, ["schedule_date", "date", "日期"]))
            employee_key = _clean_text(_first_present(raw, ["employee_code", "employee_name", "employee", "员工编码", "员工姓名", "员工"]))
            shift_text, marker_locked = _strip_lock_marker(_first_present(raw, ["shift_name", "shift", "班次"]))
            if not schedule_date or not employee_key:
                warnings.append(f"第 {index} 行缺少日期或员工，已跳过。")
                continue
            employee_id = employee_lookup.get(employee_key)
            if employee_id is None:
                warnings.append(f"第 {index} 行员工“{employee_key}”没有匹配到员工，已跳过。")
                continue
            shift_id = shift_lookup.get(shift_text) if shift_text else None
            if shift_text and shift_id is None:
                warnings.append(f"第 {index} 行班次“{shift_text}”没有匹配到班次，已跳过。")
                continue
            rows.append(
                {
                    "schedule_date": schedule_date,
                    "employee_id": employee_id,
                    "employee_name": employee_key,
                    "shift_id": shift_id,
                    "shift_name": shift_text,
                    "is_locked": marker_locked or _clean_bool(_first_present(raw, ["is_locked", "locked", "锁定", "是否锁定"])),
                    "reason": _clean_text(_first_present(raw, ["reason", "调整原因", "原因", "备注"])),
                    "raw_value": shift_text,
                }
            )
        return rows, warnings

    def _preview_schedule_adjustment_matrix(
        self,
        path: Path | str,
        row_axis: str,
        column_axis: str,
        sheet_name: str | int,
        header_row: int,
    ) -> tuple[list[dict], list[str]]:
        if {row_axis, column_axis} != {"date", "employee"}:
            return [], ["调整班表矩阵只支持日期和员工两个轴互换。"]
        df = pd.read_excel(path, sheet_name=sheet_name, header=header_row - 1, dtype=object).dropna(how="all")
        columns = [str(column).strip() for column in df.columns]
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            employee_lookup = repo.employee_name_to_id()
            shift_lookup = repo.shift_name_to_id()
        rows: list[dict] = []
        warnings: list[str] = []
        for row_number, (_, raw) in enumerate(df.iterrows(), start=header_row + 1):
            row_key = _clean_text(raw.iloc[0])
            if not row_key:
                continue
            for col_idx in range(1, len(columns)):
                cell_text, is_locked = _strip_lock_marker(raw.iloc[col_idx])
                if row_axis == "date":
                    schedule_date = _clean_date(row_key)
                    employee_key = columns[col_idx]
                else:
                    schedule_date = _clean_date(columns[col_idx])
                    employee_key = row_key
                if not schedule_date:
                    warnings.append(f"第 {row_number} 行或列“{columns[col_idx]}”日期无法识别，已跳过。")
                    continue
                employee_id = employee_lookup.get(employee_key)
                if employee_id is None:
                    warnings.append(f"员工“{employee_key}”没有匹配到员工，已跳过。")
                    continue
                shift_id = shift_lookup.get(cell_text) if cell_text else None
                if cell_text and shift_id is None:
                    warnings.append(f"班次“{cell_text}”没有匹配到班次，已跳过。")
                    continue
                rows.append(
                    {
                        "schedule_date": schedule_date,
                        "employee_id": employee_id,
                        "employee_name": employee_key,
                        "shift_id": shift_id,
                        "shift_name": cell_text,
                        "is_locked": is_locked,
                        "reason": "Excel导入调整",
                        "raw_value": cell_text,
                    }
                )
        return rows, warnings

    def save_schedule_adjustment_rows(
        self,
        cycle_id: int,
        rows: list[dict],
        operator_name: str = "本机用户",
    ) -> ImportResult:
        warnings: list[str] = []
        imported = 0
        from local_scheduler.services.schedule_service import ScheduleService

        schedule_service = ScheduleService(self.db)
        base_version = schedule_service.ensure_baseline_version(cycle_id)
        base_version_id = int(base_version["version_id"]) if base_version else None
        change_log_ids: list[int] = []
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            for index, row in enumerate(rows, start=1):
                schedule_date = _clean_date(row.get("schedule_date"))
                employee_id = _clean_int(row.get("employee_id"))
                shift_id = _clean_int(row.get("shift_id"))
                if not schedule_date or employee_id is None:
                    warnings.append(f"第 {index} 行缺少日期或员工，已跳过。")
                    continue
                try:
                    repo.manual_adjust(
                        cycle_id,
                        schedule_date,
                        employee_id,
                        shift_id,
                        _clean_bool(row.get("is_locked")),
                        _clean_text(row.get("reason")) or "Excel导入调整",
                        operator_name,
                        change_log_ids=change_log_ids,
                    )
                    imported += 1
                except ValueError as exc:
                    warnings.append(f"第 {index} 行未保存：{exc}")
        schedule_service.validate_cycle(cycle_id)
        if imported > 0:
            schedule_service.create_version_from_current(
                cycle_id,
                "import_adjustment",
                base_version_id=base_version_id,
                note="Excel导入调整",
                change_log_ids=change_log_ids,
            )
        return ImportResult(imported, warnings, {})
