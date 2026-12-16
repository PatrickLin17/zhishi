from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string

from local_scheduler.models import Request


@dataclass
class ExcelTemplateProfile:
    id: int | None
    name: str
    kind: str
    sheet_name: str = "Sheet1"
    title_row: int = 1
    date_row: int = 1
    weekday_row: int = 2
    employee_start_row: int = 3
    employee_key_column: str = "A"
    employee_name_column: str = "A"
    employee_alias_column: str = ""
    skill_column: str = ""
    group_column: str = ""
    schedule_start_column: str = ""
    schedule_end_column: str = ""
    stat_column: str = ""
    remark_column: str = ""
    token_mapping: dict[str, Any] = field(default_factory=dict)
    style: dict[str, Any] = field(default_factory=dict)
    is_builtin: bool = False


@dataclass
class ParsedTemplateRequests:
    rows: list[dict] = field(default_factory=list)
    requests: list[Request] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ParsedTemplateSchedule:
    adjustment_rows: list[dict] = field(default_factory=list)
    requests: list[Request] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


REST_PREFER_TOKENS = {"休", "休息", "OF", "of", "OFF", "off"}
LEAVE_TOKENS = {"请假", "病假", "年假", "其他假期", "婚假", "产假", "育儿假", "陪产假", "陪护假", "丧假", "事假", "还休"}
UNAVAILABLE_TOKENS = {"不可排", "不能排", "不排"}
MUST_WORK_TOKENS = {"上班"}
REST_TOKENS = REST_PREFER_TOKENS | LEAVE_TOKENS | {"空", ""}


def _clean(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _col_index(value: str | int | None, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return default
    if text.isdigit():
        return int(text)
    return column_index_from_string(text.upper())


def _cell_value(ws, row: int, col: int) -> object:
    value = ws.cell(row=row, column=col).value
    if value is not None:
        return value
    for merged in ws.merged_cells.ranges:
        if merged.min_row <= row <= merged.max_row and merged.min_col <= col <= merged.max_col:
            return ws.cell(row=merged.min_row, column=merged.min_col).value
    return None


def _configured_or_header_column(
    ws,
    configured: str | int | None,
    labels: set[str],
    header_rows: tuple[int, ...],
) -> int | None:
    col = _col_index(configured)
    if col and 1 <= col <= ws.max_column:
        header_values = {_clean(_cell_value(ws, row, col)) for row in header_rows}
        if not labels or header_values & labels:
            return col
    for candidate in range(1, ws.max_column + 1):
        header_values = {_clean(_cell_value(ws, row, candidate)) for row in header_rows}
        if header_values & labels:
            return candidate
    return col if col and 1 <= col <= ws.max_column else None


def _infer_date(value: object, cycle_start: date, cycle_end: date) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        parsed = value.date()
    elif isinstance(value, date):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        match = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日?", text)
        if match:
            month, day = int(match.group(1)), int(match.group(2))
            parsed = _with_best_year(month, day, cycle_start, cycle_end)
        else:
            match = re.search(r"(\d{1,2})[/-](\d{1,2})", text)
            if match:
                month, day = int(match.group(1)), int(match.group(2))
                parsed = _with_best_year(month, day, cycle_start, cycle_end)
            else:
                try:
                    parsed_dt = datetime.fromisoformat(text.replace("/", "-"))
                    parsed = parsed_dt.date()
                except ValueError:
                    return None
    if cycle_start <= parsed <= cycle_end:
        return parsed
    if parsed.year != cycle_start.year:
        candidate = date(cycle_start.year, parsed.month, parsed.day)
        if cycle_start <= candidate <= cycle_end:
            return candidate
    return parsed


def _with_best_year(month: int, day: int, cycle_start: date, cycle_end: date) -> date:
    for year in (cycle_start.year, cycle_end.year, cycle_start.year + 1, cycle_start.year - 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if cycle_start <= candidate <= cycle_end:
            return candidate
    return date(cycle_start.year, month, day)


def _split_tokens(value: str) -> list[str]:
    text = value.replace("：", ":").replace("[锁]", "").strip()
    return [token.strip() for token in re.split(r"[;；,\n]+", text) if token.strip()]


def _normalize_lookup(items: dict[str, int]) -> dict[str, int]:
    result: dict[str, int] = {}
    for key, value in items.items():
        text = str(key).strip()
        if text:
            result[text] = value
            result[text.lower()] = value
    return result


def _lookup_employee(
    row_number: int,
    key_value: str,
    name_value: str,
    alias_value: str,
    employee_lookup: dict[str, int],
) -> tuple[int | None, str, str | None]:
    display_name = name_value or alias_value or key_value
    candidates: dict[str, int] = {}
    for label, value in (("姓名", name_value), ("花名", alias_value), ("员工", key_value)):
        if not value:
            continue
        employee_id = employee_lookup.get(value) or employee_lookup.get(value.lower())
        if employee_id is not None:
            candidates[label] = employee_id
    matched_ids = set(candidates.values())
    if len(matched_ids) > 1:
        return (
            None,
            display_name,
            f"第 {row_number} 行姓名/花名与现有人员清单不符合，请核对后再导入。",
        )
    if matched_ids:
        return matched_ids.pop(), display_name, None
    return None, display_name, f"第 {row_number} 行员工“{display_name}”没有匹配到员工，已跳过。"


def _shift_id_for_token(token: str, shift_lookup: dict[str, int], token_mapping: dict[str, Any]) -> tuple[int | None, str]:
    mapped = token_mapping.get(token, token)
    if isinstance(mapped, dict):
        mapped = mapped.get("shift") or mapped.get("shift_name") or token
    if mapped in {"leave", "unavailable", "lastday", "must_work"}:
        return None, token
    mapped_text = str(mapped).strip()
    return shift_lookup.get(mapped_text) or shift_lookup.get(mapped_text.lower()), mapped_text


class ExistingExcelTemplateParser:
    def parse_request_collection(
        self,
        path: Path | str,
        profile: ExcelTemplateProfile,
        cycle_start: date,
        cycle_end: date,
        employee_name_to_id: dict[str, int],
        shift_name_to_id: dict[str, int],
    ) -> ParsedTemplateRequests:
        ws = self._sheet(path, profile)
        date_columns = self._date_columns(ws, profile, cycle_start, cycle_end)
        result = ParsedTemplateRequests()
        employee_lookup = _normalize_lookup(employee_name_to_id)
        shift_lookup = _normalize_lookup(shift_name_to_id)
        key_col = _col_index(profile.employee_key_column, 1) or 1
        name_col = _col_index(profile.employee_name_column, key_col) or key_col
        alias_col = _col_index(profile.employee_alias_column)
        remark_col = _configured_or_header_column(
            ws,
            profile.remark_column,
            {"备注"},
            (profile.date_row, profile.weekday_row),
        )
        blank_rows = 0
        for row in range(profile.employee_start_row, ws.max_row + 1):
            key_value = _clean(_cell_value(ws, row, key_col))
            name_value = _clean(_cell_value(ws, row, name_col))
            alias_value = _clean(_cell_value(ws, row, alias_col)) if alias_col else ""
            if not (key_value or name_value or alias_value):
                blank_rows += 1
                if blank_rows >= 5:
                    break
                continue
            blank_rows = 0
            employee_id, employee_name, warning = _lookup_employee(
                row,
                key_value,
                name_value,
                alias_value,
                employee_lookup,
            )
            if warning:
                result.warnings.append(warning)
                continue
            for col, schedule_date in date_columns:
                raw_value = _clean(_cell_value(ws, row, col))
                if not raw_value:
                    continue
                rows, requests = self._request_cell_rows(
                    request_date=schedule_date,
                    employee_id=employee_id,
                    employee_name=employee_name,
                    raw_value=raw_value,
                    shift_lookup=shift_lookup,
                    token_mapping=profile.token_mapping,
                )
                result.rows.extend(rows)
                result.requests.extend(requests)
            if remark_col:
                remark = _clean(_cell_value(ws, row, remark_col))
                if remark:
                    req = Request(
                        employee_id=employee_id,
                        request_date=cycle_start,
                        request_type="note",
                        raw_value=remark,
                        remarks=remark,
                        source="existing_request_template_remark",
                    )
                    result.requests.append(req)
                    result.rows.append(
                        {
                            "request_date": cycle_start.isoformat(),
                            "employee_id": employee_id,
                            "employee_name": employee_name,
                            "request_type": "note",
                            "target_shift_name": "",
                            "leave_type": "",
                            "raw_value": remark,
                            "remarks": remark,
                            "source": "existing_request_template_remark",
                        }
                    )
        return result

    def parse_schedule_workbook(
        self,
        path: Path | str,
        profile: ExcelTemplateProfile,
        cycle_start: date,
        cycle_end: date,
        employee_name_to_id: dict[str, int],
        shift_name_to_id: dict[str, int],
    ) -> ParsedTemplateSchedule:
        ws = self._sheet(path, profile)
        date_columns = self._date_columns(ws, profile, cycle_start, cycle_end)
        result = ParsedTemplateSchedule()
        employee_lookup = _normalize_lookup(employee_name_to_id)
        shift_lookup = _normalize_lookup(shift_name_to_id)
        key_col = _col_index(profile.employee_key_column, 1) or 1
        name_col = _col_index(profile.employee_name_column, key_col) or key_col
        alias_col = _col_index(profile.employee_alias_column)
        blank_rows = 0
        for row in range(profile.employee_start_row, ws.max_row + 1):
            key_value = _clean(_cell_value(ws, row, key_col))
            name_value = _clean(_cell_value(ws, row, name_col))
            alias_value = _clean(_cell_value(ws, row, alias_col)) if alias_col else ""
            if not (key_value or name_value or alias_value):
                blank_rows += 1
                if blank_rows >= 5:
                    break
                continue
            blank_rows = 0
            employee_id, employee_name, warning = _lookup_employee(
                row,
                key_value,
                name_value,
                alias_value,
                employee_lookup,
            )
            if warning:
                result.warnings.append(warning)
                continue
            for col, schedule_date in date_columns:
                raw_value = _clean(_cell_value(ws, row, col))
                cell_text = raw_value.replace("[锁]", "").strip()
                is_locked = "[锁]" in raw_value
                if cell_text in REST_TOKENS:
                    result.adjustment_rows.append(
                        self._adjustment_row(schedule_date, employee_id, employee_name, None, "", is_locked, raw_value)
                    )
                    if cell_text in LEAVE_TOKENS and cell_text:
                        result.requests.append(
                            Request(
                                employee_id=employee_id,
                                request_date=schedule_date,
                                request_type="leave",
                                leave_type=cell_text,
                                raw_value=raw_value,
                                source="schedule_template",
                            )
                        )
                    continue
                shift_id, shift_name = _shift_id_for_token(cell_text, shift_lookup, profile.token_mapping)
                if shift_id is None:
                    result.warnings.append(f"{schedule_date.isoformat()} 员工“{employee_name}”的班次“{raw_value}”未匹配到班次，已跳过。")
                    continue
                result.adjustment_rows.append(
                    self._adjustment_row(schedule_date, employee_id, employee_name, shift_id, shift_name, is_locked, raw_value)
                )
        return result

    def _request_cell_rows(
        self,
        request_date: date,
        employee_id: int,
        employee_name: str,
        raw_value: str,
        shift_lookup: dict[str, int],
        token_mapping: dict[str, Any],
    ) -> tuple[list[dict], list[Request]]:
        rows: list[dict] = []
        requests: list[Request] = []
        for token in _split_tokens(raw_value):
            lower = token.lower()
            request_type = "note"
            target_shift_id = None
            target_shift_name = ""
            leave_type = ""
            remarks = ""
            if token in REST_PREFER_TOKENS:
                request_type = "rest_prefer"
                leave_type = "休息"
            elif token in LEAVE_TOKENS:
                request_type = "leave"
                leave_type = token
            elif token in UNAVAILABLE_TOKENS:
                request_type = "unavailable"
            elif lower in {"lastday", "last day"} or "最后" in token or "离职" in token:
                request_type = "lastday"
            elif token in MUST_WORK_TOKENS:
                request_type = "must_work"
            elif token.startswith("偏好:") or token.startswith("喜欢:"):
                request_type = "prefer"
                target_shift_name = token.split(":", 1)[1].strip()
                target_shift_id = shift_lookup.get(target_shift_name) or shift_lookup.get(target_shift_name.lower())
            elif token.startswith("避免:") or token.startswith("不想:"):
                request_type = "avoid"
                target_shift_name = token.split(":", 1)[1].strip()
                target_shift_id = shift_lookup.get(target_shift_name) or shift_lookup.get(target_shift_name.lower())
            else:
                shift_id, mapped_name = _shift_id_for_token(token, shift_lookup, token_mapping)
                if shift_id is not None:
                    request_type = "prefer"
                    target_shift_id = shift_id
                    target_shift_name = mapped_name
                else:
                    remarks = token
            req = Request(
                employee_id=employee_id,
                request_date=request_date,
                request_type=request_type,
                target_shift_id=target_shift_id,
                target_shift_name=target_shift_name,
                leave_type=leave_type,
                raw_value=raw_value,
                remarks=remarks,
                source="existing_request_template",
            )
            requests.append(req)
            rows.append(
                {
                    "request_date": request_date.isoformat(),
                    "employee_id": employee_id,
                    "employee_name": employee_name,
                    "request_type": request_type,
                    "target_shift_name": target_shift_name,
                    "leave_type": leave_type,
                    "raw_value": raw_value,
                    "remarks": remarks,
                    "source": "existing_request_template",
                }
            )
        return rows, requests

    def _adjustment_row(
        self,
        schedule_date: date,
        employee_id: int,
        employee_name: str,
        shift_id: int | None,
        shift_name: str,
        is_locked: bool,
        raw_value: str,
    ) -> dict:
        return {
            "schedule_date": schedule_date.isoformat(),
            "employee_id": employee_id,
            "employee_name": employee_name,
            "shift_id": shift_id,
            "shift_name": shift_name,
            "is_locked": is_locked,
            "reason": f"现有Excel导入：{raw_value}" if raw_value else "现有Excel导入：清空",
            "raw_value": raw_value,
        }

    def _sheet(self, path: Path | str, profile: ExcelTemplateProfile):
        workbook = load_workbook(path, data_only=True)
        if profile.sheet_name and profile.sheet_name in workbook.sheetnames:
            return workbook[profile.sheet_name]
        return workbook[workbook.sheetnames[0]]

    def _date_columns(self, ws, profile: ExcelTemplateProfile, cycle_start: date, cycle_end: date) -> list[tuple[int, date]]:
        start_col = _col_index(profile.schedule_start_column, 1) or 1
        end_col = _col_index(profile.schedule_end_column, ws.max_column) or ws.max_column
        dates: list[tuple[int, date]] = []
        for col in range(start_col, end_col + 1):
            value = _cell_value(ws, profile.date_row, col)
            parsed = _infer_date(value, cycle_start, cycle_end)
            if parsed is None:
                header = _clean(_cell_value(ws, profile.weekday_row, col))
                if header in {"休息天数", "备注"}:
                    break
                continue
            if cycle_start <= parsed <= cycle_end:
                dates.append((col, parsed))
        return dates
