from __future__ import annotations

import json
import math
from datetime import date


PERSONAL_CPD_PERCENT_MIN = 10.0
PERSONAL_CPD_PERCENT_MAX = 200.0


def valid_personal_cpd_percent(value: float | None) -> bool:
    return value is not None and PERSONAL_CPD_PERCENT_MIN <= value <= PERSONAL_CPD_PERCENT_MAX


def float_or_none(value: object) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def non_negative_int(value: object, field_name: str, default: int = 0) -> int:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        raise ValueError(f"{field_name}必须是非负整数。")
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name}必须是非负整数。") from exc
    if not math.isfinite(numeric) or numeric < 0 or not numeric.is_integer():
        raise ValueError(f"{field_name}必须是非负整数。")
    return int(numeric)


def normalize_status(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return "active"
    if text in {"在职", "正常", "启用", "active", "Active", "1", "是", "yes", "Yes"}:
        return "active"
    return "inactive"


def split_positions(value: object) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    for separator in (",", "，", ";", "；", "\n"):
        text = text.replace(separator, "、")
    return [part.strip() for part in text.split("、") if part.strip()]


def position_in_scope(value: object, position_scope: set[str]) -> bool:
    return any(position in position_scope for position in split_positions(value))


def clean_color(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if not text.startswith("#"):
        text = f"#{text}"
    if len(text) == 7:
        return text.upper()
    return ""


def date_text(value: date | str) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)


def none_if_blank(value: object) -> str | None:
    text = str(value or "").strip()
    return text or None


def int_or_none(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def json_object(value: object) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(str(value or "{}"))
    except json.JSONDecodeError:
        parsed = {}
    return parsed if isinstance(parsed, dict) else {}


def json_array(value: object) -> list:
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(str(value or "[]"))
    except json.JSONDecodeError:
        parsed = []
    return parsed if isinstance(parsed, list) else []


def truthy(value: object) -> bool:
    return value in (1, True, "1", "是", "启用", "Y", "y", "true", "True", "yes", "Yes")


def falsey(value: object) -> bool:
    return value in (0, False, "0", "否", "停用", "禁用", "N", "n", "false", "False", "no", "No")
