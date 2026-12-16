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

from local_scheduler.importers.values import column_index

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


class ImportMasterDataMixin:
    def preview_mapped_rows(
        self,
        path: Path | str,
        import_type: str,
        sheet_name: str | int = 0,
        header_row: int = 1,
        mapping: dict[str, str] | None = None,
    ) -> list[dict]:
        mapping = mapping or self.suggest_mapping(
            self.excel.read_preview(path, sheet_name, header_row).columns,
            import_type,
            sheet_name,
        )
        df = self.excel.read_mapped_dataframe(path, import_type, mapping, sheet_name, header_row)
        rows = df.to_dict(orient="records")
        if import_type == "employee":
            for row in rows:
                row["primary_position"] = _clean_text(row.get("primary_position"))
        elif import_type == "productivity":
            for row in rows:
                row["position_name"] = _clean_text(row.get("position_name"))
        return rows

    def import_employees(
        self,
        path: Path | str,
        sheet_name: str | int = 0,
        header_row: int = 1,
        mapping: dict[str, str] | None = None,
    ) -> ImportResult:
        mapping = mapping or self.suggest_mapping(self.preview(path, sheet_name, header_row).columns, "employee", sheet_name)
        rows = self.preview_mapped_rows(path, "employee", sheet_name, header_row, mapping)
        return self.save_employee_rows(rows, mapping, sheet_name)

    def save_employee_rows(
        self,
        rows: list[dict],
        mapping: dict[str, str] | None = None,
        sheet_name: str | int = "",
        header_row: int = 1,
    ) -> ImportResult:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            existing_rows = [dict(row) for row in repo.list_employee_rows(active_only=False)]
            existing_positions = set(repo.position_defaults())
            _validate_unique_aliases(rows, existing_rows)
            existing_statuses = {
                _clean_text(existing.get("employee_code")): _clean_text(existing.get("status")) or "active"
                for existing in existing_rows
            }
            warnings: list[str] = []
            imported = 0
            for row_index, row in enumerate(rows, start=1):
                code = _clean_text(row.get("employee_code"))
                name = _clean_text(row.get("name"))
                if not code or not name:
                    warnings.append(f"第 {row_index} 行缺少工号或姓名，已跳过。")
                    continue
                primary_position = _clean_text(row.get("primary_position"))
                imported_status = _clean_text(row.get("status"))
                status = _normalize_status(imported_status) if imported_status else existing_statuses.get(code, "active")
                employee_id = repo.upsert_employee(
                    {
                        "employee_code": code,
                        "name": name,
                        "alias": _clean_text(row.get("alias")),
                        "primary_position": primary_position,
                        "status": status,
                        "hire_date": _clean_date(row.get("hire_date")),
                        "leave_date": _clean_date(row.get("leave_date")),
                        "default_cpd": None,
                        "notes": _clean_text(row.get("notes")),
                    }
                )
                if primary_position and primary_position not in existing_positions:
                    repo.upsert_position(primary_position, None)
                    existing_positions.add(primary_position)
                repo.set_backup_capabilities(employee_id, [item for item in _backup_columns(row) if item])
                imported += 1
            if mapping:
                AppRepository(conn).save_mapping("employee", str(sheet_name), mapping)
            return ImportResult(imported, warnings, mapping or {})

    def import_shifts(
        self,
        path: Path | str,
        sheet_name: str | int = 0,
        header_row: int = 1,
        mapping: dict[str, str] | None = None,
    ) -> ImportResult:
        mapping = mapping or self.suggest_mapping(self.preview(path, sheet_name, header_row).columns, "shift", sheet_name)
        rows = self.preview_mapped_rows(path, "shift", sheet_name, header_row, mapping)
        return self.save_shift_rows(rows, mapping, sheet_name)

    def save_shift_rows(
        self,
        rows: list[dict],
        mapping: dict[str, str] | None = None,
        sheet_name: str | int = "",
        header_row: int = 1,
    ) -> ImportResult:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            existing_codes = {shift.shift_code for shift in repo.list_shifts(work_only=False)}
            warnings: list[str] = []
            imported = 0
            for row_index, row in enumerate(rows, start=1):
                code = _clean_text(row.get("shift_code"))
                name = _clean_text(row.get("name"))
                if not name:
                    warnings.append(f"第 {row_index} 行缺少班次名称，已跳过。")
                    continue
                if not code:
                    code = _auto_shift_code(name, existing_codes)
                else:
                    existing_codes.add(code)
                start_time = _normalize_time(row.get("start_time"), "09:00")
                repo.upsert_shift(
                    {
                        "shift_code": code,
                        "name": name,
                        "start_time": start_time,
                        "end_time": _end_time_from_hours(start_time, row.get("paid_hours"), row.get("end_time")),
                        "is_night": row.get("is_night"),
                        "position_name": _clean_text(row.get("position_name")),
                        "min_rest_hours": 10,
                        "paid_hours": _clean_float(row.get("paid_hours")) or 8,
                        "is_work_shift": row.get("is_work_shift", 1),
                        "color_hex": _clean_color(row.get("color_hex") or row.get("颜色") or row.get("班次颜色") or row.get("color")),
                        "notes": _clean_text(row.get("notes")),
                    }
                )
                imported += 1
            if mapping:
                AppRepository(conn).save_mapping("shift", str(sheet_name), mapping)
            return ImportResult(imported, warnings, mapping or {})

    def import_simple_demand(
        self,
        cycle_id: int,
        path: Path | str,
        sheet_name: str | int = 0,
        header_row: int = 1,
        mapping: dict[str, str] | None = None,
    ) -> ImportResult:
        with self.db.session() as conn:
            app_repo = AppRepository(conn)
            sheet_key = str(sheet_name)
            preview = self.excel.read_preview(path, sheet_name, header_row)
            mapping = mapping or self.excel.guess_mapping(
                preview.columns,
                "demand",
                app_repo.load_mapping("demand", sheet_key),
            )
            rows = self.preview_mapped_rows(path, "demand", sheet_name, header_row, mapping)
            count = ScheduleRepository(conn).save_demand_rows(cycle_id, rows)
            app_repo.save_mapping("demand", sheet_key, mapping)
            return ImportResult(count, [], mapping)

    def import_demand_matrix(
        self,
        cycle_id: int,
        path: Path | str,
        options: DemandSheetOptions,
    ) -> ImportResult:
        rows, warnings = self.preview_demand_matrix(path, options)
        count = self._save_demand_matrix_rows(cycle_id, rows)
        self.save_axis_preferences("demand_matrix", options.sheet_name, options.header_row, options.row_axis, options.column_axis)
        return ImportResult(count, warnings, {})

    def preview_demand_matrix(self, path: Path | str, options: DemandSheetOptions) -> tuple[list[dict], list[str]]:
        if {options.row_axis, options.column_axis} != {"date", "shift"}:
            return [], ["最低人数需求矩阵只支持日期和班次两个轴互换。"]
        df = pd.read_excel(path, sheet_name=options.sheet_name, header=options.header_row - 1, dtype=object)
        df = df.dropna(how="all")
        columns = [str(column).strip() for column in df.columns]
        row_key_idx = 0
        if options.row_key_column is not None:
            if isinstance(options.row_key_column, int):
                row_key_idx = options.row_key_column
            elif str(options.row_key_column).strip() in columns:
                row_key_idx = columns.index(str(options.row_key_column).strip())
        start_idx = 1
        if options.employee_start_column:
            start_idx = column_index(columns, options.employee_start_column) or start_idx
        end_idx = len(columns) - 1
        if options.employee_end_column:
            end_idx = column_index(columns, options.employee_end_column) or end_idx
        rows: list[dict] = []
        warnings: list[str] = []
        for row_number, (_, row) in enumerate(df.iterrows(), start=options.header_row + 1):
            row_key = _clean_text(row.iloc[row_key_idx])
            if not row_key:
                continue
            for col_idx in range(start_idx, end_idx + 1):
                amount = _clean_int(row.iloc[col_idx])
                if amount is None:
                    continue
                if options.row_axis == "date":
                    demand_date = _clean_date(row_key)
                    shift_name = columns[col_idx]
                else:
                    demand_date = _clean_date(columns[col_idx])
                    shift_name = row_key
                if not demand_date:
                    warnings.append(f"第 {row_number} 行或列“{columns[col_idx]}”日期无法识别，已跳过。")
                    continue
                rows.append(
                    {
                        "demand_date": demand_date,
                        "shift_name": shift_name,
                        "position_name": "",
                        "minimum_staff": amount,
                        "source": "demand_matrix",
                    }
                )
        return rows, warnings

    def _save_demand_matrix_rows(self, cycle_id: int, rows: list[dict]) -> int:
        with self.db.session() as conn:
            return ScheduleRepository(conn).save_demand_rows(cycle_id, rows)

    def import_productivity(
        self,
        path: Path | str,
        sheet_name: str | int = 0,
        header_row: int = 1,
        mapping: dict[str, str] | None = None,
    ) -> ImportResult:
        mapping = mapping or self.suggest_mapping(self.preview(path, sheet_name, header_row).columns, "productivity", sheet_name)
        rows = self.preview_mapped_rows(path, "productivity", sheet_name, header_row, mapping)
        return self.save_productivity_rows(rows, mapping, sheet_name)

    def save_productivity_rows(
        self,
        rows: list[dict],
        mapping: dict[str, str] | None = None,
        sheet_name: str | int = "",
        header_row: int = 1,
    ) -> ImportResult:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            employee_lookup = repo.employee_name_to_id()
            warnings: list[str] = []
            imported = 0
            for row_index, row in enumerate(rows, start=1):
                employee_id = _clean_int(row.get("employee_id"))
                employee_key = _clean_text(row.get("employee_code")) or _clean_text(row.get("name")) or _clean_text(row.get("alias")) or _clean_text(row.get("english_name")) or _clean_text(row.get("employee_name"))
                if employee_id is None and employee_key:
                    employee_id = employee_lookup.get(employee_key)
                position_name = _clean_text(row.get("position_name"))
                if not employee_id and not position_name:
                    warnings.append(f"第 {row_index} 行缺少员工或岗位，已跳过。")
                    continue
                mode_text = _clean_text(row.get("cpd_mode")).lower()
                percent = _clean_float(str(row.get("cpd_percent") or "").replace("%", ""))
                cpd = _clean_float(row.get("cpd"))
                cpd_mode = "percent" if mode_text in {"percent", "百分比", "岗位默认百分比"} or (cpd is None and percent is not None) else "fixed"
                if cpd_mode == "percent":
                    if not valid_personal_cpd_percent(percent):
                        warnings.append(f"第 {row_index} 行 CPD 百分比需在 10% 到 200% 之间，已跳过。")
                        continue
                    default_cpd = repo.configured_cpd_for_position(position_name)
                    if not employee_id:
                        warnings.append(f"第 {row_index} 行是岗位默认 CPD，不能使用百分比模式，已跳过。")
                        continue
                    if default_cpd is None or default_cpd <= 0:
                        warnings.append(f"第 {row_index} 行缺少有效岗位默认 CPD 或百分比，已跳过。")
                        continue
                    cpd = default_cpd * percent / 100
                if cpd is None or cpd <= 0:
                    warnings.append(f"第 {row_index} 行 CPD 无法识别，已跳过。")
                    continue
                repo.upsert_productivity(
                    employee_id=employee_id,
                    position_name=position_name,
                    cpd=cpd,
                    cpd_mode=cpd_mode,
                    cpd_percent=percent if cpd_mode == "percent" else None,
                    source="excel",
                    effective_from=_clean_date(row.get("effective_from")),
                    effective_to=_clean_date(row.get("effective_to")),
                    notes=_clean_text(row.get("notes")),
                )
                imported += 1
            if mapping:
                AppRepository(conn).save_mapping("productivity", str(sheet_name), mapping)
            return ImportResult(imported, warnings, mapping or {})

    def import_forecast(
        self,
        cycle_id: int,
        path: Path | str,
        sheet_name: str | int = 0,
        header_row: int = 1,
        mapping: dict[str, str] | None = None,
    ) -> ImportResult:
        with self.db.session() as conn:
            app_repo = AppRepository(conn)
            sheet_key = str(sheet_name)
            preview = self.excel.read_preview(path, sheet_name, header_row)
            mapping = mapping or self.excel.guess_mapping(
                preview.columns,
                "forecast",
                app_repo.load_mapping("forecast", sheet_key),
            )
            rows = self.preview_mapped_rows(path, "forecast", sheet_name, header_row, mapping)
        return self.save_forecast_rows(cycle_id, rows, mapping, sheet_name)

    def preview_forecast_intervals(
        self,
        cycle_id: int,
        path: Path | str,
        sheet_name: str | int = 0,
        header_row: int = 1,
        mapping: dict[str, str] | None = None,
        correction_mode: str = "preserve",
    ) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            preview = self.excel.read_preview(path, sheet_name, header_row)
            mapping = mapping or self.excel.guess_mapping(
                preview.columns,
                "forecast",
                AppRepository(conn).load_mapping("forecast", str(sheet_name)),
            )
            rows = self.preview_mapped_rows(path, "forecast", sheet_name, header_row, mapping)
            shifts = repo.list_shifts(work_only=True)
            shift_lookup: dict[str, Shift] = {}
            for shift in shifts:
                shift_lookup[shift.name] = shift
                shift_lookup[shift.shift_code] = shift
            staffing_rows = [
                row
                for row in repo.staffing_defaults()
                if row.get("is_active") not in (0, False, "0", "否")
            ]
            existing_corrections = repo.forecast_corrections_by_key(cycle_id) if correction_mode == "preserve" else {}

            normalized: list[dict] = []
            warnings: list[str] = []
            for index, row in enumerate(rows, start=header_row + 1):
                forecast_date = _clean_date(row.get("forecast_date"))
                volume = _clean_float(row.get("forecast_volume"))
                position_name = _clean_text(row.get("position_name"))
                time_text = _clean_text(row.get("forecast_hour"))
                shift_name = _clean_text(row.get("shift_name"))
                if not forecast_date or volume is None or volume <= 0:
                    warnings.append(f"第 {index} 行缺少有效日期或正数流入量。")
                    continue
                start_minute, end_minute = _forecast_range(time_text)
                fixed_shift = shift_lookup.get(shift_name)
                if not time_text and fixed_shift is None:
                    warnings.append(f"第 {index} 行请映射时段/开始时间，或填写可识别的班次。")
                    continue
                if fixed_shift is not None and start_minute is None:
                    start_minute = _time_to_minutes(fixed_shift.start_time)
                    end_minute = _time_to_minutes(fixed_shift.end_time)
                    if start_minute is None or end_minute is None or end_minute <= start_minute:
                        warnings.append(f"第 {index} 行班次“{shift_name}”跨天或时间无效，请填写明确的当日时段。")
                        continue
                normalized.append(
                    {
                        "row_number": index,
                        "forecast_date": forecast_date,
                        "forecast_volume": volume,
                        "position_name": position_name,
                        "start_minute": start_minute,
                        "end_minute": end_minute,
                        "shift_name": shift_name,
                    }
                )

            groups: dict[tuple[str, str, str], list[dict]] = {}
            for item in normalized:
                if item["end_minute"] is not None:
                    continue
                groups.setdefault(
                    (str(item["forecast_date"]), str(item["position_name"]), str(item["shift_name"])), []
                ).append(item)
            for items in groups.values():
                items.sort(key=lambda item: int(item["start_minute"] or -1))
                for current, following in zip(items, items[1:]):
                    current["end_minute"] = following["start_minute"]

            result_rows: list[dict] = []
            for item in normalized:
                start = item["start_minute"]
                end = item["end_minute"]
                if start is None or end is None or not 0 <= int(start) < int(end) <= 1440:
                    warnings.append(f"第 {item['row_number']} 行无法推断结束时间；请填写如 09:00-10:00 的时段。")
                    continue
                position_name = str(item["position_name"])
                covered_shifts = [
                    shift for shift in shifts
                    if _shift_overlaps_interval(shift, int(start), int(end))
                    and (not position_name or _shift_supports_position(shift, position_name))
                ]
                if item["shift_name"]:
                    fixed = shift_lookup.get(str(item["shift_name"]))
                    covered_shifts = [fixed] if fixed and _shift_overlaps_interval(fixed, int(start), int(end)) else []
                if not covered_shifts:
                    warnings.append(f"第 {item['row_number']} 行时段没有匹配到已启用且适用的班次。")
                    continue
                if position_name:
                    position_name = _canonical_position_for_shift(covered_shifts[0], position_name)
                if not position_name:
                    candidates = {
                        position
                        for shift in covered_shifts
                        for position in _split_positions(shift.position_name)
                    }
                    if len(candidates) != 1:
                        warnings.append(f"第 {item['row_number']} 行覆盖多个岗位，请映射岗位列。")
                        continue
                    position_name = next(iter(candidates))
                eligible_cpd = [
                    repo.cpd_for_assignment(employee.id, position_name, str(item["forecast_date"]))
                    for employee in repo.list_employees(active_only=True)
                ]
                if not any(value and value > 0 for value in eligible_cpd):
                    warnings.append(f"第 {item['row_number']} 行岗位“{position_name}”没有可用个人或岗位默认 CPD。")
                    continue
                matched_staffing = [
                    row
                    for row in staffing_rows
                    if _clean_text(row.get("position_name")) in {"", position_name}
                    and any(int(row.get("shift_id") or -1) == shift.id for shift in covered_shifts)
                ]
                staffing_minimum = sum(int(row.get("minimum_staff") or 0) for row in matched_staffing)
                staffing_maximum = (
                    sum(int(row["maximum_staff"]) for row in matched_staffing)
                    if matched_staffing and all(row.get("maximum_staff") not in (None, "") for row in matched_staffing)
                    else None
                )
                correction_percent = existing_corrections.get((str(item["forecast_date"]), int(start), int(end), position_name), 0)
                effective_volume = round(max(0.0, float(item["forecast_volume"]) * (1 + correction_percent / 100)), 4)
                cpd = repo.cpd_for_position(position_name)
                required_staff = max(staffing_minimum, ceil(effective_volume / cpd) if cpd > 0 else 0)
                result_rows.append(
                    {
                        "forecast_date": item["forecast_date"],
                        "start_minute": int(start),
                        "end_minute": int(end),
                        "time_range": f"{_minute_label(int(start))}-{_minute_label(int(end))}",
                        "position_name": position_name,
                        "forecast_volume": float(item["forecast_volume"]),
                        "raw_forecast_volume": float(item["forecast_volume"]),
                        "correction_percent": correction_percent,
                        "effective_forecast_volume": effective_volume,
                        "forecast_cpd": cpd,
                        "required_staff": required_staff,
                        "covered_shifts": "、".join(shift.name for shift in covered_shifts),
                        "minimum_staff": staffing_minimum,
                        "staffing_minimum_staff": staffing_minimum,
                        "staffing_maximum_staff": staffing_maximum,
                        "over_maximum_risk": staffing_maximum is not None and required_staff > staffing_maximum,
                        "maximum_risk_label": "超过岗位上限" if staffing_maximum is not None and required_staff > staffing_maximum else "未超过",
                    }
                )
            return {
                "columns": preview.columns,
                "mapping": mapping,
                "sample_rows": preview.rows,
                "rows": result_rows,
                "warnings": warnings,
                "ready": bool(result_rows) and not warnings,
            }

    def confirm_forecast_intervals(
        self,
        cycle_id: int,
        rows: list[dict],
        mapping: dict[str, str] | None = None,
        sheet_name: str | int = "",
        correction_mode: str = "preserve",
    ) -> ImportResult:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            if correction_mode not in {"preserve", "reset"}:
                raise ValueError("预测修正处理方式无效。")
            count = repo.replace_forecast_intervals(cycle_id, rows, preserve_corrections=correction_mode == "preserve")
            if mapping:
                AppRepository(conn).save_mapping("forecast", str(sheet_name), mapping)
            return ImportResult(count, [], mapping or {})

    def save_forecast_rows(
        self,
        cycle_id: int,
        rows: list[dict],
        mapping: dict[str, str] | None = None,
        sheet_name: str | int = "",
    ) -> ImportResult:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            app_repo = AppRepository(conn)
            shifts = repo.list_shifts(work_only=True)
            shifts_by_name: dict[str, list[Shift]] = {}
            for shift in shifts:
                shifts_by_name.setdefault(shift.name, []).append(shift)
                shifts_by_name.setdefault(shift.shift_code, []).append(shift)
            aggregated: dict[tuple[str, int, str], dict[str, object]] = {}
            warnings: list[str] = []
            for index, row in enumerate(rows, start=1):
                forecast_date = _clean_date(row.get("forecast_date"))
                volume = _clean_float(row.get("forecast_volume"))
                if not forecast_date:
                    warnings.append(f"第 {index} 行预测日期无法识别，已跳过。")
                    continue
                if volume is None:
                    warnings.append(f"第 {index} 行流入量无法识别，已跳过。")
                    continue
                minimum_staff = _clean_float(row.get("minimum_staff"))
                position_name = _clean_text(row.get("position_name"))
                forecast_hour = _clean_text(row.get("forecast_hour"))
                shift_name = _clean_text(row.get("shift_name"))
                if shift_name:
                    matched_shifts = [
                        shift for shift in shifts_by_name.get(shift_name, [])
                        if _shift_supports_position(shift, position_name)
                    ]
                    if not matched_shifts:
                        warnings.append(f"第 {index} 行班次“{shift_name}”未在岗位页匹配到已启用班次，已跳过。")
                        continue
                else:
                    minute = _forecast_start_minute(forecast_hour)
                    if minute is None:
                        warnings.append(f"第 {index} 行未填写班次，且时间段无法识别；请填写 09:00 或 09:00-09:15 这类时间。")
                        continue
                    matched_shifts = [
                        shift for shift in shifts
                        if _shift_covers_minute(shift, minute) and _shift_supports_position(shift, position_name)
                    ]
                    if not matched_shifts:
                        warnings.append(
                            f"第 {index} 行时间段“{forecast_hour}”没有落入任何已启用班次；请先维护班次开始/结束时间，或在表中填写班次。"
                        )
                        continue
                    matched_shifts = [max(matched_shifts, key=lambda shift: _shift_start_for_minute(shift, minute))]

                for shift in matched_shifts:
                    save_position = _canonical_position_for_shift(shift, position_name)
                    staff = (
                        int(minimum_staff)
                        if minimum_staff is not None
                        else max(1, int(ceil(volume / repo.cpd_for_position(save_position))))
                    )
                    key = (forecast_date, shift.id, save_position)
                    current = aggregated.get(key)
                    if current is None or staff > int(current["minimum_staff"]):
                        aggregated[key] = {
                            "forecast_date": forecast_date,
                            "shift_id": shift.id,
                            "position_name": save_position,
                            "minimum_staff": staff,
                            "forecast_volume": volume,
                            "forecast_hour": forecast_hour or None,
                        }
                    elif staff == int(current["minimum_staff"]) and volume > float(current["forecast_volume"] or 0):
                        current["forecast_volume"] = volume
                        current["forecast_hour"] = forecast_hour or None

            imported = 0
            for item in aggregated.values():
                repo.upsert_demand(
                    cycle_id,
                    str(item["forecast_date"]),
                    int(item["shift_id"]),
                    str(item["position_name"]),
                    int(item["minimum_staff"]),
                    source="forecast",
                    forecast_volume=float(item["forecast_volume"]),
                    forecast_hour=str(item["forecast_hour"]) if item["forecast_hour"] else None,
                )
                imported += 1
            if mapping:
                app_repo.save_mapping("forecast", str(sheet_name), mapping)
            return ImportResult(imported, warnings, mapping or {})
