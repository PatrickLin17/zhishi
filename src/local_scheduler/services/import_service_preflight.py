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


class ImportPreflightMixin:
    def preview_import(
        self,
        import_type: str,
        path: Path | str,
        cycle_id: int | None = None,
        sheet_name: str | int = 0,
        header_row: int = 1,
        mapping: dict[str, str] | None = None,
        options: dict | None = None,
        profile_id: int | None = None,
        mode: str = "matrix",
        position_scope: object | None = None,
    ) -> ImportPreflightReport:
        import_type = _normalize_import_type(import_type)
        if import_type in {"employee", "shift", "productivity", "demand"}:
            return self._preview_tabular_import(import_type, path, cycle_id, sheet_name, header_row, mapping)
        if import_type == "attendance_exception":
            if cycle_id is None:
                return self._empty_report(import_type, ["实际出勤检查需要先选择排班周期。"])
            return self._preview_attendance_exception_import(cycle_id, path, sheet_name, header_row, mapping)
        if import_type == "forecast":
            if cycle_id is None:
                return self._empty_report(import_type, ["流入量预测预检需要先选择排班周期。"])
            forecast_preview = self.preview_forecast_intervals(cycle_id, path, sheet_name, header_row, mapping)
            report = self._report_from_rows(
                import_type,
                forecast_preview.get("rows", []),
                forecast_preview.get("warnings", []),
                forecast_preview.get("mapping", {}),
                [column for column in forecast_preview.get("columns", []) if not forecast_preview.get("mapping", {}).get(column)],
                cycle_id=cycle_id,
            )
            report.ready = bool(forecast_preview.get("ready")) and report.error_rows == 0
            return report
        if import_type == "demand_matrix":
            matrix_options = DemandSheetOptions(**(options or {"sheet_name": sheet_name, "header_row": header_row}))
            rows, warnings = self.preview_demand_matrix(path, matrix_options)
            return self._report_from_rows(import_type, rows, warnings, {}, [], cycle_id=cycle_id)
        if import_type == "request_matrix":
            matrix_options = DemandSheetOptions(**(options or {"sheet_name": sheet_name, "header_row": header_row}))
            rows, warnings = self.preview_request_matrix(path, matrix_options)
            return self._report_from_rows(import_type, rows, warnings, {}, [], cycle_id=cycle_id)
        if import_type == "request_collection":
            if cycle_id is None:
                return self._empty_report(import_type, ["个人需求收集表预检需要先选择排班周期。"])
            if is_standard_request_workbook(path):
                return self.preview_standard_request_collection(cycle_id, path, position_scope)
            rows, warnings = self.preview_request_collection_template(cycle_id, path, profile_id)
            return self._report_from_rows(import_type, rows, warnings, {}, [], cycle_id=cycle_id)
        if import_type in {"schedule_adjustment", "schedule_template_adjustment"}:
            if cycle_id is None:
                return self._empty_report(import_type, ["排班调整预检需要先选择排班周期。"])
            if import_type == "schedule_template_adjustment":
                rows, warnings = self.preview_schedule_template_adjustments(cycle_id, path, profile_id)
            else:
                rows, warnings = self.preview_schedule_adjustments(
                    path,
                    mode=mode,
                    row_axis=str((options or {}).get("row_axis") or "date"),
                    column_axis=str((options or {}).get("column_axis") or "employee"),
                    sheet_name=sheet_name,
                    header_row=header_row,
                )
            return self._report_from_rows(import_type, rows, warnings, {}, [], cycle_id=cycle_id)
        return self._empty_report(import_type, [f"暂不支持该导入类型的预检：{import_type}。"])

    def confirm_import(
        self,
        import_type: str,
        rows: list[dict],
        cycle_id: int | None = None,
        mapping: dict[str, str] | None = None,
        sheet_name: str | int = "",
        clear_previous: bool = True,
        operator_name: str = "本机用户",
        position_scope: object | None = None,
    ) -> ImportResult:
        import_type = _normalize_import_type(import_type)
        if import_type == "employee":
            result = self.save_employee_rows(rows, mapping, sheet_name)
            if cycle_id is not None:
                from local_scheduler.services.schedule_service import ScheduleService

                ScheduleService(self.db).record_employee_import_effects(cycle_id, rows, operator_name)
            return result
        if import_type == "shift":
            return self.save_shift_rows(rows, mapping, sheet_name)
        if import_type == "productivity":
            return self.save_productivity_rows(rows, mapping, sheet_name)
        if cycle_id is None:
            return ImportResult(0, ["该导入类型确认导入需要先选择排班周期。"], mapping or {})
        if import_type == "demand":
            return ImportResult(self._save_demand_matrix_rows(cycle_id, rows), [], mapping or {})
        if import_type == "forecast":
            return self.confirm_forecast_intervals(cycle_id, rows, mapping, sheet_name)
        if import_type == "demand_matrix":
            return ImportResult(self._save_demand_matrix_rows(cycle_id, rows), [], mapping or {})
        if import_type in {"request_matrix", "request_collection"}:
            if import_type == "request_collection" and any(
                str(row.get("template_format") or "") == STANDARD_REQUEST_TEMPLATE_FORMAT for row in rows
            ):
                return self.commit_standard_request_collection(cycle_id, rows, position_scope)
            return self.save_request_rows(cycle_id, rows, clear_previous, source="request_matrix" if import_type == "request_matrix" else "existing_request_template")
        if import_type in {"schedule_adjustment", "schedule_template_adjustment"}:
            return self.save_schedule_adjustment_rows(cycle_id, rows, operator_name)
        if import_type == "attendance_exception":
            from local_scheduler.services.attendance_service import AttendanceService

            result = AttendanceService(self.db).confirm_rows(cycle_id, rows, source="excel")
            return ImportResult(
                imported=int(result["imported"]),
                warnings=list(result.get("warnings") or []),
                mapping=mapping or {},
                impact_summary=dict(result.get("impact_summary") or {}),
            )
        return ImportResult(0, [f"暂不支持该导入类型的确认导入：{import_type}。"], mapping or {})

    def _preview_attendance_exception_import(
        self,
        cycle_id: int,
        path: Path | str,
        sheet_name: str | int,
        header_row: int,
        mapping: dict[str, str] | None,
    ) -> ImportPreflightReport:
        from local_scheduler.services.attendance_service import AttendanceService, AttendanceValidationError

        with self.db.session() as conn:
            app_repo = AppRepository(conn)
            preview = self.excel.read_preview(path, sheet_name, header_row)
            mapping = mapping or self.excel.guess_mapping(
                preview.columns,
                "attendance_exception",
                app_repo.load_mapping("attendance_exception", str(sheet_name)),
            )
        rows = self.preview_mapped_rows(path, "attendance_exception", sheet_name, header_row, mapping)
        for index, row in enumerate(rows, start=header_row + 1):
            row["row_number"] = index
        try:
            report = AttendanceService(self.db).preview_rows(cycle_id, rows, source="excel")
        except AttendanceValidationError as error:
            return self._empty_report("attendance_exception", [str(error)])
        return ImportPreflightReport(
            import_type="attendance_exception",
            total_rows=int(report["total_rows"]),
            valid_rows=int(report["valid_rows"]),
            error_rows=int(report["error_rows"]),
            warning_rows=int(report["warning_rows"]),
            field_mapping_used=mapping,
            unmapped_columns=[column for column in preview.columns if not mapping.get(column)],
            unknown_employees=list(report["unknown_employees"]),
            unknown_positions=list(report["unknown_positions"]),
            unknown_shifts=list(report["unknown_shifts"]),
            invalid_dates=list(report["invalid_dates"]),
            invalid_cells=list(report["invalid_cells"]),
            duplicate_records=list(report["duplicate_records"]),
            recommended_fixes=list(report["recommended_fixes"]),
            rows=list(report["rows"]),
            warnings=list(report["warnings"]),
            ready=bool(report["ready"]),
            impact_summary=dict(report["impact_summary"]),
        )

    def _empty_report(self, import_type: str, warnings: list[str]) -> ImportPreflightReport:
        return ImportPreflightReport(
            import_type=import_type,
            total_rows=0,
            valid_rows=0,
            error_rows=0,
            warning_rows=len(warnings),
            field_mapping_used={},
            unmapped_columns=[],
            unknown_employees=[],
            unknown_positions=[],
            unknown_shifts=[],
            invalid_dates=[],
            invalid_cells=[],
            duplicate_records=[],
            recommended_fixes=warnings,
            rows=[],
            warnings=warnings,
            ready=False,
        )

    def _alias_maps(self, app_repo: AppRepository) -> dict[str, dict[str, str]]:
        raw = app_repo.get_json("import_aliases", {}) or {}
        result: dict[str, dict[str, str]] = {"employees": {}, "positions": {}, "shifts": {}}
        for group in result:
            values = raw.get(group, {})
            if isinstance(values, dict):
                for alias, canonical in values.items():
                    alias_text = _clean_text(alias)
                    canonical_text = _clean_text(canonical)
                    if alias_text and canonical_text:
                        result[group][alias_text] = canonical_text
                        result[group][alias_text.lower()] = canonical_text
        return result

    def _preview_tabular_import(
        self,
        import_type: str,
        path: Path | str,
        cycle_id: int | None,
        sheet_name: str | int,
        header_row: int,
        mapping: dict[str, str] | None,
    ) -> ImportPreflightReport:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            app_repo = AppRepository(conn)
            preview = self.excel.read_preview(path, sheet_name, header_row)
            mapping = mapping or self.excel.guess_mapping(preview.columns, import_type, app_repo.load_mapping(import_type, str(sheet_name)))
            aliases = self._alias_maps(app_repo)
            raw_df = pd.read_excel(path, sheet_name=sheet_name, header=header_row - 1, dtype=object)
            total_rows = len(raw_df.index)
            blank_rows = [
                _issue(header_row + index + 1, "", "", "空白行已忽略。", "可以删除空白行，让导入范围更清晰。")
                for index, row in raw_df.iterrows()
                if row.isna().all() or all(_clean_text(value) == "" for value in row.tolist())
            ]
            rows = self.preview_mapped_rows(path, import_type, sheet_name, header_row, mapping)
            for index, row in enumerate(rows, start=header_row + 1):
                row["row_number"] = index
            return self._build_tabular_report(
                import_type=import_type,
                rows=rows,
                total_rows=total_rows,
                mapping=mapping,
                unmapped_columns=[column for column in preview.columns if not mapping.get(column)],
                blank_rows=blank_rows,
                repo=repo,
                aliases=aliases,
                cycle_id=cycle_id,
            )

    def _build_tabular_report(
        self,
        import_type: str,
        rows: list[dict],
        total_rows: int,
        mapping: dict[str, str],
        unmapped_columns: list[str],
        blank_rows: list[dict],
        repo: ScheduleRepository,
        aliases: dict[str, dict[str, str]],
        cycle_id: int | None,
    ) -> ImportPreflightReport:
        unknown_employees: list[dict] = []
        unknown_positions: list[dict] = []
        unknown_shifts: list[dict] = []
        invalid_dates: list[dict] = []
        invalid_cells: list[dict] = list(blank_rows)
        duplicate_records: list[dict] = []
        row_errors: dict[int, int] = {}
        row_warnings: dict[int, int] = {int(item["row_number"]): 1 for item in blank_rows if item.get("row_number")}

        employee_lookup = self._employee_lookup(repo, aliases["employees"])
        position_lookup = self._position_lookup(repo, aliases["positions"])
        shift_lookup = self._shift_lookup(repo, aliases["shifts"])

        def mark_error(issue: dict, target: list[dict]) -> None:
            target.append(issue)
            row_number = issue.get("row_number")
            if row_number:
                row_errors[int(row_number)] = row_errors.get(int(row_number), 0) + 1

        def mark_warning(issue: dict, target: list[dict]) -> None:
            target.append(issue)
            row_number = issue.get("row_number")
            if row_number:
                row_warnings[int(row_number)] = row_warnings.get(int(row_number), 0) + 1

        seen: dict[tuple, int] = {}
        normalized_rows: list[dict] = []
        for index, row in enumerate(rows, start=1):
            row_number = int(row.get("row_number") or index)
            next_row = dict(row)
            if import_type in {"employee", "productivity"}:
                employee = self._resolve_employee(row, employee_lookup)
                if import_type == "productivity" and self._employee_key_text(row) and employee is None:
                    mark_error(
                        _issue(row_number, "employee", self._employee_key_text(row), "员工无法识别。", "请使用员工ID、工号、姓名、花名或英文名；也可以在导入别名中维护映射。"),
                        unknown_employees,
                    )
                if employee is not None:
                    next_row["employee_id"] = employee
            if import_type in {"employee", "productivity", "demand", "forecast"}:
                for field in self._position_fields(import_type):
                    position_name = _clean_text(row.get(field))
                    if not position_name:
                        continue
                    canonical = _canonical_with_alias(position_name, position_lookup)
                    next_row[field] = canonical
                    if canonical not in position_lookup.values() and import_type != "employee":
                        mark_error(
                            _issue(row_number, field, position_name, f"岗位“{position_name}”没有匹配到已维护岗位。", "请在岗位页维护该岗位，或在导入别名里把它映射到已有岗位。"),
                            unknown_positions,
                        )
            if import_type in {"shift", "demand", "forecast"}:
                shift_name = _clean_text(row.get("shift_name") or row.get("name"))
                if shift_name and import_type != "shift":
                    canonical_shift = _canonical_with_alias(shift_name, shift_lookup)
                    next_row["shift_name"] = canonical_shift
                    if canonical_shift not in shift_lookup.values():
                        mark_error(
                            _issue(row_number, "shift_name", shift_name, f"班次“{shift_name}”没有匹配到已维护班次。", "请在班次页维护该班次，或在导入别名里把它映射到已有班次。"),
                            unknown_shifts,
                        )
            for field in self._date_fields(import_type):
                value = row.get(field)
                if _clean_text(value) and _clean_date(value) is None:
                    mark_error(
                        _issue(row_number, field, value, "日期格式无法识别。", "请改成 2026-07-01、2026/7/1 或 Excel 日期格式。"),
                        invalid_dates,
                    )
                elif _clean_date(value):
                    next_row[field] = _clean_date(value)
            cell_errors = self._required_cell_errors(import_type, row, row_number)
            for issue in cell_errors:
                mark_error(issue, invalid_cells)
            duplicate_key = self._duplicate_key(import_type, next_row)
            if duplicate_key:
                previous = seen.get(duplicate_key)
                if previous:
                    mark_warning(
                        _issue(row_number, "", " / ".join(str(part) for part in duplicate_key), f"与第 {previous} 行重复，后导入可能覆盖前一条。", "请保留一条记录，或确认重复记录是否代表更新。"),
                        duplicate_records,
                    )
                else:
                    seen[duplicate_key] = row_number
            normalized_rows.append(next_row)

        error_row_numbers = set(row_errors)
        warning_row_numbers = set(row_warnings) | {int(item["row_number"]) for item in duplicate_records if item.get("row_number")}
        valid_rows = max(0, len([row for row in normalized_rows if int(row.get("row_number") or 0) not in error_row_numbers]))
        warnings = [item["message"] for item in blank_rows]
        recommended_fixes = self._recommended_fixes(
            unknown_employees,
            unknown_positions,
            unknown_shifts,
            invalid_dates,
            invalid_cells,
            duplicate_records,
            unmapped_columns,
        )
        report = ImportPreflightReport(
            import_type=import_type,
            total_rows=total_rows,
            valid_rows=valid_rows,
            error_rows=len(error_row_numbers),
            warning_rows=len(warning_row_numbers - error_row_numbers),
            field_mapping_used=mapping,
            unmapped_columns=unmapped_columns,
            unknown_employees=_dedupe_issues(unknown_employees),
            unknown_positions=_dedupe_issues(unknown_positions),
            unknown_shifts=_dedupe_issues(unknown_shifts),
            invalid_dates=_dedupe_issues(invalid_dates),
            invalid_cells=_dedupe_issues(invalid_cells),
            duplicate_records=_dedupe_issues(duplicate_records),
            recommended_fixes=recommended_fixes,
            rows=[row for row in normalized_rows if int(row.get("row_number") or 0) not in error_row_numbers],
            warnings=warnings,
            ready=valid_rows > 0 and not error_row_numbers,
        )
        if import_type == "employee" and cycle_id is not None:
            report.impact_summary = self._employee_import_impact(repo, cycle_id, report.rows)
            if report.impact_summary.get("affected_assignments"):
                report.warnings.append(
                    f"本次人员导入会影响未来安排 {report.impact_summary['affected_assignments']} 条、锁定冲突 {report.impact_summary['locked_conflicts']} 条、直接缺口 {report.impact_summary['staffing_gaps']} 处；确认前不会改写班表。"
                )
        return report

    def _employee_import_impact(self, repo: ScheduleRepository, cycle_id: int, rows: list[dict]) -> dict:
        cycle = repo.get_cycle(cycle_id)
        employee_by_code = {employee.employee_code: employee for employee in repo.list_employees(active_only=False)}
        changed: dict[int, date] = {}
        for row in rows:
            employee = employee_by_code.get(_clean_text(row.get("employee_code")))
            leave_date = _clean_date(row.get("leave_date"))
            if employee is None or not leave_date:
                continue
            effective = date.fromisoformat(leave_date)
            if effective <= cycle.end_date and (not employee.leave_date or effective < date.fromisoformat(employee.leave_date)):
                changed[employee.id] = effective
        if not changed:
            return {"affected_assignments": 0, "locked_conflicts": 0, "staffing_gaps": 0, "items": []}
        schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        impacted = [
            row for row in schedule_rows
            if int(row["employee_id"]) in changed and date.fromisoformat(str(row["schedule_date"])[:10]) >= changed[int(row["employee_id"])]
        ]
        demand_keys = {(item.date.isoformat(), item.shift_id, item.position_name) for item in repo.list_demands(cycle_id)}
        gap_keys = {
            (str(row["schedule_date"]), row.get("shift_id"), str(row.get("position_name") or ""))
            for row in impacted
            if (str(row["schedule_date"]), row.get("shift_id"), str(row.get("position_name") or "")) in demand_keys
        }
        return {
            "affected_assignments": len(impacted),
            "locked_conflicts": sum(1 for row in impacted if int(row.get("is_locked") or 0)),
            "staffing_gaps": len(gap_keys),
            "items": [
                {"date": str(row["schedule_date"]), "employee_name": str(row.get("employee_name") or ""), "shift_name": str(row.get("shift_name") or ""), "locked": bool(int(row.get("is_locked") or 0))}
                for row in impacted[:8]
            ],
        }

    def _report_from_rows(
        self,
        import_type: str,
        rows: list[dict],
        warnings: list[str],
        mapping: dict[str, str],
        unmapped_columns: list[str],
        cycle_id: int | None = None,
    ) -> ImportPreflightReport:
        invalid_dates: list[dict] = []
        unknown_employees: list[dict] = []
        unknown_shifts: list[dict] = []
        invalid_cells: list[dict] = []
        duplicate_records: list[dict] = []
        row_errors: set[int] = set()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            aliases = self._alias_maps(AppRepository(conn))
            employee_lookup = self._employee_lookup(repo, aliases["employees"])
            shift_lookup = self._shift_lookup(repo, aliases["shifts"])
        seen: dict[tuple, int] = {}
        normalized_rows: list[dict] = []
        for index, row in enumerate(rows, start=1):
            row_number = int(row.get("row_number") or index)
            next_row = dict(row)
            for field in ("request_date", "schedule_date", "demand_date", "forecast_date"):
                if field in row and _clean_text(row.get(field)) and _clean_date(row.get(field)) is None:
                    invalid_dates.append(_issue(row_number, field, row.get(field), "日期格式无法识别。", "请改成 2026-07-01、2026/7/1 或 Excel 日期格式。"))
                    row_errors.add(row_number)
            if import_type in {"request_matrix", "request_collection", "schedule_adjustment", "schedule_template_adjustment"}:
                employee_key = self._employee_key_text(row)
                employee_id = _clean_int(row.get("employee_id"))
                if employee_id is None and employee_key:
                    employee_id = employee_lookup.get(employee_key) or employee_lookup.get(employee_key.lower())
                if employee_key and employee_id is None:
                    unknown_employees.append(_issue(row_number, "employee", employee_key, "员工无法识别。", "请使用员工ID、工号、姓名、花名或英文名，或维护导入别名。"))
                    row_errors.add(row_number)
                elif employee_id is not None:
                    next_row["employee_id"] = employee_id
                shift_name = _clean_text(row.get("target_shift_name") or row.get("shift_name"))
                if shift_name:
                    canonical_shift = _canonical_with_alias(shift_name, shift_lookup)
                    if canonical_shift not in shift_lookup.values():
                        unknown_shifts.append(_issue(row_number, "shift_name", shift_name, "班次无法识别。", "请在班次页维护该班次，或在导入别名中配置映射。"))
                        row_errors.add(row_number)
                    elif "shift_name" in next_row:
                        next_row["shift_name"] = canonical_shift
                    elif "target_shift_name" in next_row:
                        next_row["target_shift_name"] = canonical_shift
            duplicate_key = self._duplicate_key(import_type, next_row)
            if duplicate_key:
                previous = seen.get(duplicate_key)
                if previous:
                    duplicate_records.append(
                        _issue(row_number, "", " / ".join(str(part) for part in duplicate_key), f"与第 {previous} 行重复。", "请保留一条记录，或确认重复记录是否代表更新。")
                    )
                else:
                    seen[duplicate_key] = row_number
            normalized_rows.append(next_row)

        invalid_cells.extend(_issue(None, "", "", warning, "按提示修正 Excel 后重新预检。") for warning in warnings)
        recommended_fixes = self._recommended_fixes(
            unknown_employees,
            [],
            unknown_shifts,
            invalid_dates,
            invalid_cells,
            duplicate_records,
            unmapped_columns,
        )
        warning_rows = {int(item["row_number"]) for item in duplicate_records if item.get("row_number")}
        return ImportPreflightReport(
            import_type=import_type,
            total_rows=len(rows),
            valid_rows=max(0, len(rows) - len(row_errors)),
            error_rows=len(row_errors),
            warning_rows=len(warning_rows - row_errors) + len(warnings),
            field_mapping_used=mapping,
            unmapped_columns=unmapped_columns,
            unknown_employees=_dedupe_issues(unknown_employees),
            unknown_positions=[],
            unknown_shifts=_dedupe_issues(unknown_shifts),
            invalid_dates=_dedupe_issues(invalid_dates),
            invalid_cells=_dedupe_issues(invalid_cells),
            duplicate_records=_dedupe_issues(duplicate_records),
            recommended_fixes=recommended_fixes,
            rows=[row for row in normalized_rows if int(row.get("row_number") or 0) not in row_errors],
            warnings=warnings,
            ready=bool(rows) and not row_errors,
        )

    def _employee_lookup(self, repo: ScheduleRepository, aliases: dict[str, str]) -> dict[str, int]:
        rows = [dict(row) for row in repo.list_employee_rows(active_only=False)]
        result: dict[str, int] = {}
        code_to_id: dict[str, int] = {}
        for row in rows:
            employee_id = int(row["id"])
            code = _clean_text(row.get("employee_code"))
            if code:
                code_to_id[code] = employee_id
            for field in ("id", "employee_code", "name", "alias"):
                value = _clean_text(row.get(field))
                if value:
                    result[value] = employee_id
                    result[value.lower()] = employee_id
        for alias, canonical in aliases.items():
            employee_id = code_to_id.get(canonical) or result.get(canonical) or result.get(canonical.lower())
            if employee_id is not None:
                result[alias] = employee_id
        return result

    def _position_lookup(self, repo: ScheduleRepository, aliases: dict[str, str]) -> dict[str, str]:
        rows = [dict(row) for row in repo.list_position_rows()]
        names = {
            _clean_text(row.get("position_name"))
            for row in rows
            if _clean_text(row.get("position_name")) and row.get("is_active") not in (0, False, "0", "否")
        }
        result: dict[str, str] = {}
        for name in names:
            result[name] = name
            result[name.lower()] = name
        for alias, canonical in aliases.items():
            if canonical in names:
                result[alias] = canonical
                result[alias.lower()] = canonical
        return result

    def _shift_lookup(self, repo: ScheduleRepository, aliases: dict[str, str]) -> dict[str, str]:
        shifts = repo.list_shifts(work_only=False)
        names = {shift.name for shift in shifts} | {shift.shift_code for shift in shifts}
        canonical_by_code_or_name: dict[str, str] = {}
        for shift in shifts:
            canonical_by_code_or_name[shift.name] = shift.name
            canonical_by_code_or_name[shift.shift_code] = shift.name
        result: dict[str, str] = {}
        for name in names:
            canonical = canonical_by_code_or_name.get(name, name)
            result[name] = canonical
            result[name.lower()] = canonical
        for alias, canonical in aliases.items():
            mapped = canonical_by_code_or_name.get(canonical, canonical)
            if mapped in canonical_by_code_or_name.values():
                result[alias] = mapped
                result[alias.lower()] = mapped
        return result

    def _resolve_employee(self, row: dict, employee_lookup: dict[str, int]) -> int | None:
        employee_id = _clean_int(row.get("employee_id"))
        if employee_id is not None:
            return employee_lookup.get(str(employee_id))
        for field in ("employee_code", "name", "alias", "nickname", "english_name", "employee_name"):
            value = _clean_text(row.get(field))
            if value:
                matched = employee_lookup.get(value) or employee_lookup.get(value.lower())
                if matched is not None:
                    return matched
        return None

    def _employee_key_text(self, row: dict) -> str:
        for field in ("employee_id", "employee_code", "name", "alias", "nickname", "english_name", "employee_name", "employee"):
            value = _clean_text(row.get(field))
            if value:
                return value
        return ""

    def _position_fields(self, import_type: str) -> list[str]:
        if import_type == "employee":
            return ["primary_position", "backup_position_1", "backup_position_2", "backup_position_3"]
        return ["position_name"]

    def _date_fields(self, import_type: str) -> list[str]:
        return {
            "employee": ["hire_date", "leave_date"],
            "productivity": ["effective_from", "effective_to"],
            "demand": ["demand_date"],
            "forecast": ["forecast_date"],
        }.get(import_type, [])

    def _required_cell_errors(self, import_type: str, row: dict, row_number: int) -> list[dict]:
        required = {
            "employee": [("employee_code", "工号"), ("name", "姓名")],
            "shift": [("name", "班次名称"), ("start_time", "开始时间"), ("end_time", "结束时间")],
            "productivity": [],
            "demand": [("demand_date", "日期"), ("shift_name", "班次"), ("minimum_staff", "最低人数")],
            "forecast": [("forecast_date", "日期"), ("forecast_volume", "流入量")],
        }.get(import_type, [])
        result: list[dict] = []
        for field, label in required:
            if not _clean_text(row.get(field)):
                result.append(_issue(row_number, field, "", f"缺少必要字段：{label}。", "请补齐该字段后重新预检。"))
        if import_type == "productivity":
            cpd_mode = _clean_text(row.get("cpd_mode")).lower()
            cpd = _clean_float(row.get("cpd"))
            cpd_percent = _clean_float(str(row.get("cpd_percent") or "").replace("%", ""))
            if cpd_mode in {"percent", "百分比", "岗位默认百分比"} or (cpd is None and cpd_percent is not None):
                if not valid_personal_cpd_percent(cpd_percent):
                    result.append(_issue(row_number, "cpd_percent", row.get("cpd_percent"), "CPD 百分比必须在 10% 到 200% 之间。", "请填写如 80%、100% 或 125%。"))
            elif cpd is None or cpd <= 0:
                result.append(_issue(row_number, "cpd", row.get("cpd"), "CPD 必须是正数。", "请填写固定 CPD，或填写岗位默认 CPD 百分比。"))
        if import_type == "demand" and _clean_int(row.get("minimum_staff")) is None:
            result.append(_issue(row_number, "minimum_staff", row.get("minimum_staff"), "最低人数必须是整数。", "请填写 0、1、2 这样的数字。"))
        if import_type == "forecast" and _clean_float(row.get("forecast_volume")) is None:
            result.append(_issue(row_number, "forecast_volume", row.get("forecast_volume"), "流入量必须是数字。", "请填写预测会话量或工单量数字。"))
        return result

    def _duplicate_key(self, import_type: str, row: dict) -> tuple | None:
        if import_type == "employee":
            code = _clean_text(row.get("employee_code"))
            return ("employee", code) if code else None
        if import_type == "shift":
            code = _clean_text(row.get("shift_code")) or _clean_text(row.get("name"))
            return ("shift", code) if code else None
        if import_type == "productivity":
            return (
                "productivity",
                _clean_text(row.get("employee_id") or row.get("employee_code") or row.get("name")),
                _clean_text(row.get("position_name")),
                _clean_date(row.get("effective_from")) or "",
            )
        if import_type in {"demand", "demand_matrix"}:
            return ("demand", _clean_date(row.get("demand_date")) or _clean_text(row.get("demand_date")), _clean_text(row.get("shift_name")), _clean_text(row.get("position_name")))
        if import_type == "forecast":
            return ("forecast", _clean_date(row.get("forecast_date")) or _clean_text(row.get("forecast_date")), _clean_text(row.get("forecast_hour")), _clean_text(row.get("position_name")))
        if import_type in {"request_matrix", "request_collection"}:
            return ("request", _clean_date(row.get("request_date")) or _clean_text(row.get("request_date")), _clean_text(row.get("employee_id") or row.get("employee_name")), _clean_text(row.get("request_type")), _clean_text(row.get("raw_value")))
        if import_type in {"schedule_adjustment", "schedule_template_adjustment"}:
            return ("adjustment", _clean_date(row.get("schedule_date")) or _clean_text(row.get("schedule_date")), _clean_text(row.get("employee_id") or row.get("employee_name")))
        return None

    def _recommended_fixes(
        self,
        unknown_employees: list[dict],
        unknown_positions: list[dict],
        unknown_shifts: list[dict],
        invalid_dates: list[dict],
        invalid_cells: list[dict],
        duplicate_records: list[dict],
        unmapped_columns: list[str],
    ) -> list[str]:
        fixes: list[str] = []
        if unmapped_columns:
            fixes.append("检查未映射列；如果这些列要导入，请在字段映射中选择对应含义。")
        if unknown_employees:
            fixes.append("把未知员工改成系统中的工号/姓名/花名，或在导入别名里维护英文名、昵称到员工的映射。")
        if unknown_positions:
            fixes.append("把未知岗位改成岗位页已有名称，或在岗位页新增岗位并维护岗位别名。")
        if unknown_shifts:
            fixes.append("把未知班次改成班次页已有名称/编号，或维护班次别名。")
        if invalid_dates:
            fixes.append("统一日期格式，推荐使用 2026-07-01 或 Excel 原生日期。")
        if invalid_cells:
            fixes.append("补齐必要字段并修正数字类单元格，例如最低人数、流入量、CPD。")
        if duplicate_records:
            fixes.append("检查重复记录；同一员工/日期/班次/岗位的多条记录可能会覆盖或重复导入。")
        return _dedupe_text(fixes)
