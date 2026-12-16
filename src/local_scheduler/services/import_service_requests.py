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


class ImportRequestMixin:
    def import_request_matrix(
        self,
        cycle_id: int,
        path: Path | str,
        options: DemandSheetOptions,
        clear_previous: bool = True,
    ) -> ImportResult:
        rows, warnings = self.preview_request_matrix(path, options)
        result = self.save_request_rows(cycle_id, rows, clear_previous)
        self.save_axis_preferences("request_matrix", options.sheet_name, options.header_row, options.row_axis, options.column_axis)
        result.warnings.extend(warnings)
        return result

    def preview_request_matrix(self, path: Path | str, options: DemandSheetOptions) -> tuple[list[dict], list[str]]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            parsed = RequestMatrixParser().parse_excel(
                path,
                options,
                employee_name_to_id=repo.employee_name_to_id(),
                shift_name_to_id=repo.shift_name_to_id(),
            )
            employee_names = repo.employee_id_to_name()
            rows = []
            for request in parsed.requests:
                rows.append(
                    {
                        "request_date": request.request_date.isoformat(),
                        "employee_id": request.employee_id or "",
                        "employee_name": employee_names.get(request.employee_id or -1, ""),
                        "request_type": request.request_type,
                        "target_shift_name": request.target_shift_name,
                        "leave_type": request.leave_type,
                        "raw_value": request.raw_value,
                        "remarks": request.remarks,
                    }
                )
            return rows, parsed.warnings

    def save_request_rows(
        self,
        cycle_id: int,
        rows: list[dict],
        clear_previous: bool = True,
        source: str = "request_matrix",
    ) -> ImportResult:
        requests: list[Request] = []
        warnings: list[str] = []
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            shift_lookup = repo.shift_name_to_id()
            employee_lookup = repo.employee_name_to_id()
            for index, row in enumerate(rows, start=1):
                request_type = _clean_text(row.get("request_type"))
                if not request_type:
                    continue
                request_date = _clean_date(row.get("request_date"))
                if not request_date:
                    warnings.append(f"第 {index} 行日期无法识别，已跳过。")
                    continue
                employee_id = _clean_int(row.get("employee_id"))
                if employee_id is None and _clean_text(row.get("employee_name")):
                    employee_id = employee_lookup.get(_clean_text(row.get("employee_name")))
                target_shift_name = _clean_text(row.get("target_shift_name"))
                requests.append(
                    Request(
                        employee_id=employee_id,
                        request_date=date.fromisoformat(request_date),
                        request_type=request_type,
                        target_shift_id=shift_lookup.get(target_shift_name) if target_shift_name else None,
                        target_shift_name=target_shift_name,
                        leave_type=_clean_text(row.get("leave_type")),
                        raw_value=_clean_text(row.get("raw_value")),
                        remarks=_clean_text(row.get("remarks")),
                        source=source,
                    )
                )
            count = repo.add_requests(cycle_id, requests, clear_source=source if clear_previous else None)
            return ImportResult(count, warnings, {})

    def preview_standard_request_collection(
        self,
        cycle_id: int,
        path: Path | str,
        position_scope: object | None = None,
    ) -> ImportPreflightReport:
        from local_scheduler.services.schedule_service import ScheduleService

        metadata = standard_request_workbook_metadata(path)
        scope_from_request = position_scope is not None
        if position_scope is None:
            try:
                position_scope = json.loads(str(metadata.get("position_scope") or "[]"))
            except (TypeError, ValueError, json.JSONDecodeError):
                position_scope = None
            if not isinstance(position_scope, list) or not position_scope:
                position_scope = None
        schedule_service = ScheduleService(self.db)
        try:
            context = schedule_service.request_collection_context(cycle_id, position_scope)
        except ValueError:
            if scope_from_request:
                raise
            context = schedule_service.request_collection_context(cycle_id, None)
        with self.db.session() as conn:
            profile = ExcelTemplateRepository(conn).get_profile(None, STANDARD_REQUEST_TEMPLATE_KIND)
            current_rows = [
                dict(row)
                for row in ScheduleRepository(conn).list_request_rows(cycle_id, include_inactive=True)
            ]
            current_requests = ScheduleRepository(conn).list_requests(cycle_id)
        expected_version = str((profile.style or {}).get("template_version") or "")
        parsed = StandardRequestTemplateParser().parse(path, context, expected_version)
        enriched_rows = self._standard_request_actions(parsed.rows, current_rows)
        projected_requests = self._project_standard_requests(current_requests, enriched_rows)

        issue_employee_ids = {
            int(issue.employee_id)
            for issue in parsed.issues
            if issue.employee_id is not None
        }
        template_wide_issue = any(issue.category in {"template", "date"} and issue.employee_id is None for issue in parsed.issues)
        if template_wide_issue:
            issue_employee_ids.update(int(item["employee_id"]) for item in context["employees"])
        context_employee_ids = {int(item["employee_id"]) for item in context["employees"]}
        extra_unrecognized = sum(
            1
            for issue in parsed.issues
            if issue.category == "employee" and (issue.employee_id is None or int(issue.employee_id) not in context_employee_ids)
        )
        status_summary, status_rows = schedule_service.request_status_snapshot(
            cycle_id,
            context["position_scope"],
            projected_requests,
            issue_employee_ids,
            extra_unrecognized,
        )
        action_counts = {
            "added": sum(1 for row in enriched_rows if row["action"] == "add"),
            "modified": sum(1 for row in enriched_rows if row["action"] == "update"),
            "withdrawn": sum(1 for row in enriched_rows if row["action"] == "withdraw" and row["previous_count"] > 0),
            "unchanged": sum(1 for row in enriched_rows if row["action"] == "unchanged"),
        }
        invalid_dates = [issue.as_dict() for issue in parsed.issues if issue.category == "date"]
        unknown_employees = [issue.as_dict() for issue in parsed.issues if issue.category == "employee"]
        invalid_cells = [issue.as_dict() for issue in parsed.issues if issue.category not in {"date", "employee"}]
        recommended_fixes = _dedupe_text(issue.suggestion for issue in parsed.issues)
        return ImportPreflightReport(
            import_type="request_collection",
            total_rows=len(enriched_rows),
            valid_rows=len(enriched_rows),
            error_rows=len(parsed.issues),
            warning_rows=0,
            field_mapping_used={},
            unmapped_columns=[],
            unknown_employees=unknown_employees,
            unknown_positions=[],
            unknown_shifts=[],
            invalid_dates=invalid_dates,
            invalid_cells=invalid_cells,
            duplicate_records=[],
            recommended_fixes=recommended_fixes,
            rows=enriched_rows,
            warnings=[],
            ready=not parsed.issues,
            impact_summary={
                **action_counts,
                "submitted_cells": len(enriched_rows),
                "employee_rows": parsed.employee_row_count,
                "position_scope": list(context["position_scope"]),
                "request_status_summary": status_summary,
                "request_status_rows": status_rows,
            },
        )

    def commit_standard_request_collection(
        self,
        cycle_id: int,
        rows: list[dict],
        position_scope: object | None = None,
    ) -> ImportResult:
        from local_scheduler.services.schedule_service import ScheduleService

        if not rows:
            return ImportResult(0, [], {}, {})
        row_scope = rows[0].get("position_scope") or []
        selected_scope = position_scope if position_scope is not None else row_scope
        schedule_service = ScheduleService(self.db)
        context = schedule_service.request_collection_context(cycle_id, selected_scope)
        if list(row_scope) != list(context["position_scope"]):
            raise ValueError("个人需求预览的岗位范围已变化，请重新预检。")
        employees = {int(item["employee_id"]): item for item in context["employees"]}
        changed = 0
        action_counts = {"added": 0, "modified": 0, "withdrawn": 0, "unchanged": 0}
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            profile = ExcelTemplateRepository(conn).get_profile(None, STANDARD_REQUEST_TEMPLATE_KIND)
            expected_version = str((profile.style or {}).get("template_version") or "")
            for row in rows:
                if str(row.get("template_format") or "") != STANDARD_REQUEST_TEMPLATE_FORMAT:
                    raise ValueError("个人需求预览格式不正确，请重新预检。")
                if str(row.get("template_version") or "") != expected_version:
                    raise ValueError("个人需求模板版本已变化，请重新下载并预检。")
                employee_id = _clean_int(row.get("employee_id"))
                employee = employees.get(employee_id or -1)
                if employee is None:
                    raise ValueError("个人需求中的员工已不在本次岗位范围，请重新预检。")
                expected_identity = (
                    employee["employee_code"], employee["name"], employee["alias"], employee["primary_position"]
                )
                actual_identity = (
                    _clean_text(row.get("employee_code")), _clean_text(row.get("employee_name")),
                    _clean_text(row.get("alias")), _clean_text(row.get("primary_position")),
                )
                if actual_identity != tuple(str(value or "").strip() for value in expected_identity):
                    raise ValueError(f"{employee['name']} 的身份信息已变化，请重新预检。")
                request_date = _clean_date(row.get("request_date"))
                if not request_date or request_date not in context["dates"]:
                    raise ValueError("个人需求日期不在当前周期，请重新预检。")
                remark = str(row.get("cell_kind") or "") == "remark"
                current = self._current_request_cell_rows(repo, cycle_id, employee_id, request_date, remark)
                if _request_signature(current) != str(row.get("previous_fingerprint") or ""):
                    raise ValueError(f"{employee['name']} {request_date} 的个人需求已变化，请重新预检。")
                current_not_cancelled = [
                    item for item in current if _clean_text(item.get("decision_status")) != "cancelled"
                ]

                operation = str(row.get("operation") or "upsert")
                request: Request | None = None
                if not remark and operation == "withdraw":
                    action = "withdraw" if current_not_cancelled else "unchanged"
                else:
                    if remark:
                        expected_fields = {
                            "operation": "upsert",
                            "request_type": "note",
                            "target_shift_id": None,
                            "target_shift_name": "",
                            "leave_type": "",
                            "remarks": _clean_text(row.get("raw_value")),
                        }
                    else:
                        raw_value = _clean_text(row.get("raw_value"))
                        allowed = employee["options_by_date"].get(request_date) or []
                        if raw_value not in allowed:
                            raise ValueError(f"{employee['name']} {request_date} 的选项已不适用于当前岗位，请重新预检。")
                        expected_fields = request_fields_for_option(
                            raw_value,
                            employee["shift_ids_by_date"].get(request_date, {}),
                        )
                    for field in ("request_type", "target_shift_id", "target_shift_name", "leave_type", "remarks"):
                        expected = expected_fields.get(field)
                        actual = _clean_int(row.get(field)) if field == "target_shift_id" else _clean_text(row.get(field))
                        normalized_expected = _clean_int(expected) if field == "target_shift_id" else _clean_text(expected)
                        if actual != normalized_expected:
                            raise ValueError(f"{employee['name']} {request_date} 的预览内容已变化，请重新预检。")
                    request = Request(
                        employee_id=employee_id,
                        request_date=date.fromisoformat(request_date),
                        request_type=str(expected_fields["request_type"]),
                        target_shift_id=_clean_int(expected_fields.get("target_shift_id")),
                        target_shift_name=_clean_text(expected_fields.get("target_shift_name")),
                        leave_type=_clean_text(expected_fields.get("leave_type")),
                        raw_value=_clean_text(row.get("raw_value")),
                        remarks=_clean_text(expected_fields.get("remarks")),
                        source="standard_request_template_remark" if remark else "standard_request_template",
                    )
                    action = (
                        "unchanged"
                        if len(current_not_cancelled) == 1
                        and _request_semantic(current_not_cancelled[0]) == _request_semantic(row)
                        else ("update" if current_not_cancelled else "add")
                    )
                if action != "unchanged":
                    repo.replace_request_cell(
                        cycle_id,
                        employee_id,
                        request_date,
                        request,
                        remark=remark,
                    )
                    changed += 1
                action_counts[{"add": "added", "update": "modified", "withdraw": "withdrawn", "unchanged": "unchanged"}[action]] += 1

        status_summary, status_rows = schedule_service.request_status_snapshot(cycle_id, context["position_scope"])
        return ImportResult(
            changed,
            [],
            {},
            {
                **action_counts,
                "position_scope": list(context["position_scope"]),
                "request_status_summary": status_summary,
                "request_status_rows": status_rows,
            },
        )

    def _standard_request_actions(self, rows: list[dict], current_rows: list[dict]) -> list[dict]:
        result: list[dict] = []
        for row in rows:
            next_row = dict(row)
            remark = str(row.get("cell_kind") or "") == "remark"
            current = self._matching_request_rows(current_rows, row, remark)
            current_not_cancelled = [
                item for item in current if _clean_text(item.get("decision_status")) != "cancelled"
            ]
            next_row["previous_count"] = len(current_not_cancelled)
            next_row["previous_values"] = [
                _clean_text(item.get("raw_value")) or _clean_text(item.get("request_type"))
                for item in current_not_cancelled
            ]
            next_row["previous_fingerprint"] = _request_signature(current)
            if not remark and str(row.get("operation") or "") == "withdraw":
                action = "withdraw"
                label = "将撤回" if current_not_cancelled else "无需撤回"
            elif len(current_not_cancelled) == 1 and _request_semantic(current_not_cancelled[0]) == _request_semantic(row):
                action = "unchanged"
                label = "保持不变"
            elif current_not_cancelled:
                action = "update"
                label = "将修改"
            else:
                action = "add"
                label = "将新增"
            next_row["action"] = action
            next_row["action_label"] = label
            result.append(next_row)
        return result

    def _project_standard_requests(self, requests: list[Request], rows: list[dict]) -> list[Request]:
        projected = list(requests)
        for row in rows:
            employee_id = _clean_int(row.get("employee_id"))
            request_date = date.fromisoformat(str(row["request_date"]))
            remark = str(row.get("cell_kind") or "") == "remark"
            if remark:
                projected = [item for item in projected if not (item.employee_id == employee_id and item.request_type == "note")]
            else:
                projected = [
                    item for item in projected
                    if not (item.employee_id == employee_id and item.request_date == request_date and item.request_type != "note")
                ]
            if not remark and str(row.get("operation") or "") == "withdraw":
                continue
            projected.append(
                Request(
                    employee_id=employee_id,
                    request_date=request_date,
                    request_type=_clean_text(row.get("request_type")),
                    target_shift_id=_clean_int(row.get("target_shift_id")),
                    target_shift_name=_clean_text(row.get("target_shift_name")),
                    leave_type=_clean_text(row.get("leave_type")),
                    raw_value=_clean_text(row.get("raw_value")),
                    remarks=_clean_text(row.get("remarks")),
                    source="standard_request_template_remark" if remark else "standard_request_template",
                )
            )
        return projected

    def _current_request_cell_rows(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        employee_id: int,
        request_date: str,
        remark: bool,
    ) -> list[dict]:
        rows = [dict(row) for row in repo.list_request_rows(cycle_id, include_inactive=True)]
        probe = {"employee_id": employee_id, "request_date": request_date}
        return self._matching_request_rows(rows, probe, remark)

    @staticmethod
    def _matching_request_rows(rows: list[dict], probe: dict, remark: bool) -> list[dict]:
        employee_id = _clean_int(probe.get("employee_id"))
        request_date = _clean_date(probe.get("request_date"))
        return [
            row for row in rows
            if _clean_int(row.get("employee_id")) == employee_id
            and (
                (_clean_text(row.get("request_type")) == "note")
                if remark
                else (_clean_text(row.get("request_type")) != "note" and _clean_date(row.get("request_date")) == request_date)
            )
        ]

    def preview_request_collection_template(
        self,
        cycle_id: int,
        path: Path | str,
        profile_id: int | None = None,
    ) -> tuple[list[dict], list[str]]:
        from local_scheduler.services.excel_template_service import ExcelTemplateService

        rows, _, warnings = ExcelTemplateService(self.db).parse_request_collection(path, profile_id, cycle_id)
        return rows, warnings

    def import_request_collection_template(
        self,
        cycle_id: int,
        path: Path | str,
        profile_id: int | None = None,
        clear_previous: bool = True,
        position_scope: object | None = None,
    ) -> ImportResult:
        from local_scheduler.services.excel_template_service import ExcelTemplateService

        if is_standard_request_workbook(path):
            report = self.preview_standard_request_collection(cycle_id, path, position_scope)
            if not report.ready:
                return ImportResult(0, report.recommended_fixes or ["标准个人需求收集表需要处理后才能导入。"], {}, report.impact_summary)
            if not report.rows:
                return ImportResult(0, [], {}, report.impact_summary)
            return self.commit_standard_request_collection(cycle_id, report.rows, position_scope)
        rows, requests, warnings = ExcelTemplateService(self.db).parse_request_collection(path, profile_id, cycle_id)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            if clear_previous:
                repo.delete_requests_by_sources(cycle_id, ["existing_request_template", "existing_request_template_remark"])
            count = ScheduleRepository(conn).add_requests(
                cycle_id,
                requests,
                clear_source=None,
            )
        return ImportResult(count, warnings, {})
