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

from .master_data_values import next_shift_code


@dataclass
class ImportResult:
    imported: int
    warnings: list[str]
    mapping: dict[str, str]
    impact_summary: dict = field(default_factory=dict)


@dataclass
class ImportIssue:
    row_number: int | None
    column: str
    value: str
    message: str
    suggestion: str = ""


@dataclass
class ImportPreflightReport:
    import_type: str
    total_rows: int
    valid_rows: int
    error_rows: int
    warning_rows: int
    field_mapping_used: dict[str, str]
    unmapped_columns: list[str]
    unknown_employees: list[dict]
    unknown_positions: list[dict]
    unknown_shifts: list[dict]
    invalid_dates: list[dict]
    invalid_cells: list[dict]
    duplicate_records: list[dict]
    recommended_fixes: list[str]
    rows: list[dict]
    warnings: list[str]
    ready: bool
    impact_summary: dict = field(default_factory=dict)


def _clean_text(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _issue(row_number: int | None, column: str, value: object, message: str, suggestion: str = "") -> dict:
    return {
        "row_number": row_number,
        "column": column,
        "value": _clean_text(value),
        "message": message,
        "suggestion": suggestion,
    }


def _dedupe_issues(items: list[dict]) -> list[dict]:
    seen: set[tuple] = set()
    result: list[dict] = []
    for item in items:
        key = (
            item.get("row_number"),
            item.get("column"),
            item.get("value"),
            item.get("message"),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _dedupe_text(items: list[str]) -> list[str]:
    return [item for item in dict.fromkeys(item for item in items if item)]


def _normalize_import_type(import_type: str) -> str:
    aliases = {
        "employees": "employee",
        "shifts": "shift",
        "cpd": "productivity",
        "requests": "request_collection",
        "schedule_adjustments": "schedule_adjustment",
        "schedule_template_adjustments": "schedule_template_adjustment",
        "attendance": "attendance_exception",
        "attendance_exceptions": "attendance_exception",
    }
    return aliases.get(str(import_type or "").strip(), str(import_type or "").strip())


def _canonical_with_alias(value: object, lookup: dict[str, str]) -> str:
    text = _clean_text(value)
    if not text:
        return ""
    return lookup.get(text) or lookup.get(text.lower()) or text


def _clean_float(value: object) -> float | None:
    if value is None or value == "" or pd.isna(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clean_int(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _clean_date(value: object) -> str | None:
    if value is None or value == "" or pd.isna(value):
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date().isoformat()


def _clean_bool(value: object) -> bool:
    text = _clean_text(value).lower()
    return text in {"1", "true", "yes", "y", "是", "锁", "锁定", "locked"}


def _request_signature(rows: list[dict]) -> str:
    payload = [
        {
            "id": _clean_int(row.get("id")),
            "request_type": _clean_text(row.get("request_type")),
            "target_shift_id": _clean_int(row.get("target_shift_id")),
            "target_shift_name": _clean_text(row.get("target_shift_name")),
            "leave_type": _clean_text(row.get("leave_type")),
            "raw_value": _clean_text(row.get("raw_value")),
            "remarks": _clean_text(row.get("remarks")),
            "source": _clean_text(row.get("source")),
            "decision_status": _clean_text(row.get("decision_status")),
            "bound_version_id": _clean_int(row.get("bound_version_id")),
            "revision": _clean_int(row.get("revision")),
            "updated_at": _clean_text(row.get("updated_at")),
        }
        for row in rows
    ]
    payload.sort(key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _request_semantic(row: dict) -> dict:
    return {
        "request_type": _clean_text(row.get("request_type")),
        "target_shift_id": _clean_int(row.get("target_shift_id")),
        "target_shift_name": _clean_text(row.get("target_shift_name")),
        "leave_type": _clean_text(row.get("leave_type")),
        "raw_value": _clean_text(row.get("raw_value")),
        "remarks": _clean_text(row.get("remarks")),
    }


def _clean_color(value: object) -> str:
    text = _clean_text(value)
    if not text:
        return ""
    if not text.startswith("#"):
        text = f"#{text}"
    return text.upper() if re.fullmatch(r"#[0-9A-Fa-f]{6}", text) else ""


def _first_present(row: dict, keys: list[str]) -> object:
    for key in keys:
        if key in row and _clean_text(row.get(key)):
            return row.get(key)
    return ""


def _strip_lock_marker(value: object) -> tuple[str, bool]:
    text = _clean_text(value)
    locked = "[锁]" in text or "[lock]" in text.lower()
    text = text.replace("[锁]", "").replace("[LOCK]", "").replace("[lock]", "").strip()
    return text, locked


def _split_positions(value: object) -> list[str]:
    text = _clean_text(value)
    if not text:
        return []
    return [part.strip() for part in re.split(r"[,，、;；\n]+", text) if part.strip()]


def _position_key(value: object) -> str:
    text = _clean_text(value).lower()
    text = re.sub(r"\s+", "", text)
    text = text.replace("客服-", "").replace("客服_", "").replace("客服", "")
    if "-" in text:
        text = text.rsplit("-", 1)[-1]
    if "_" in text:
        text = text.rsplit("_", 1)[-1]
    return text


def _positions_match(left: object, right: object) -> bool:
    left_text = _clean_text(left)
    right_text = _clean_text(right)
    if not left_text or not right_text:
        return False
    if left_text == right_text:
        return True
    left_key = _position_key(left_text)
    right_key = _position_key(right_text)
    return bool(left_key and right_key and (left_key == right_key or left_key.endswith(right_key) or right_key.endswith(left_key)))


def _backup_columns(row: dict) -> list[str]:
    return [
        _clean_text(row.get("backup_position_1")),
        _clean_text(row.get("backup_position_2")),
        _clean_text(row.get("backup_position_3")),
    ]


def _validate_unique_aliases(rows: list[dict], existing_rows: list[dict] | None = None) -> None:
    owners: dict[str, str] = {}
    for row in existing_rows or []:
        code = _clean_text(row.get("employee_code"))
        if not code:
            continue
        for field in ("employee_code", "name", "alias"):
            value = _clean_text(row.get(field))
            if value:
                owners[value] = code
    for row in rows:
        code = _clean_text(row.get("employee_code"))
        if not code:
            continue
        for field in ("employee_code", "name"):
            value = _clean_text(row.get(field))
            if value:
                owners[value] = code

    duplicates: list[str] = []
    for row in rows:
        alias = _clean_text(row.get("alias"))
        code = _clean_text(row.get("employee_code"))
        if not alias:
            continue
        existing_owner = owners.get(alias)
        if existing_owner and existing_owner != code:
            duplicates.append(alias)
            continue
        owners[alias] = code
    if duplicates:
        readable = "、".join(sorted(set(duplicates)))
        raise ValueError(f"花名必须一一对应，发现重复花名：{readable}")


def _normalize_status(value: object) -> str:
    text = _clean_text(value)
    if not text:
        return "active"
    if text in {"在职", "正常", "启用", "active", "Active", "1", "是", "yes", "Yes"}:
        return "active"
    return "inactive"


def _normalize_time(value: object, default: str) -> str:
    if value is None or value == "" or pd.isna(value):
        return default
    if hasattr(value, "strftime"):
        try:
            return value.strftime("%H:%M")
        except Exception:
            pass
    text = str(value).strip()
    parsed = pd.to_datetime(text, errors="coerce")
    if not pd.isna(parsed):
        return parsed.strftime("%H:%M")
    if re.fullmatch(r"\d{1,2}:\d{2}", text):
        hour, minute = text.split(":")
        return f"{int(hour):02d}:{minute}"
    return default


def _auto_shift_code(name: object, existing_codes: set[str]) -> str:
    return next_shift_code(_clean_text(name), existing_codes)


def _end_time_from_hours(start_time: str, paid_hours: object, fallback: object) -> str:
    hours = _clean_float(paid_hours)
    if hours is None or hours <= 0:
        return _normalize_time(fallback, "18:00")
    start = datetime.strptime(start_time, "%H:%M")
    minutes = int(round(hours * 60))
    return (start + timedelta(minutes=minutes)).strftime("%H:%M")


def _time_to_minutes(value: object) -> int | None:
    text = _clean_text(value)
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def _forecast_start_minute(value: object) -> int | None:
    text = _clean_text(value)
    match = re.search(r"(\d{1,2}):(\d{2})", text)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def _forecast_range(value: object) -> tuple[int | None, int | None]:
    text = _clean_text(value).replace("：", ":").replace("—", "-").replace("–", "-").replace("至", "-")
    matches = re.findall(r"(\d{1,2}:\d{2})", text)
    if not matches:
        return None, None
    start = _forecast_start_minute(matches[0])
    end = _forecast_start_minute(matches[1]) if len(matches) > 1 else None
    if start is None or (end is not None and end <= start):
        return None, None
    return start, end


def _minute_label(value: int) -> str:
    return f"{value // 60:02d}:{value % 60:02d}"


def _shift_overlaps_interval(shift: Shift, start_minute: int, end_minute: int) -> bool:
    start = _time_to_minutes(shift.start_time)
    end = _time_to_minutes(shift.end_time)
    if start is None or end is None:
        return False
    if end <= start:
        return start < end_minute or end > start_minute
    return start < end_minute and end > start_minute


def _shift_covers_minute(shift: Shift, minute: int) -> bool:
    start = _time_to_minutes(shift.start_time)
    end = _time_to_minutes(shift.end_time)
    if start is None or end is None:
        return False
    if start == end:
        return True
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def _shift_supports_position(shift: Shift, position_name: str) -> bool:
    positions = _split_positions(shift.position_name)
    return not position_name or not positions or any(_positions_match(position, position_name) for position in positions)


def _canonical_position_for_shift(shift: Shift, position_name: str) -> str:
    if not position_name:
        return ""
    for position in _split_positions(shift.position_name):
        if _positions_match(position, position_name):
            return position
    return position_name


def _shift_start_for_minute(shift: Shift, minute: int) -> int:
    start = _time_to_minutes(shift.start_time)
    end = _time_to_minutes(shift.end_time)
    if start is None or end is None:
        return -1
    if start <= minute:
        return start
    if start > end and minute < end:
        return start - 24 * 60
    return start
