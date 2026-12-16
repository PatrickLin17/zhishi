from __future__ import annotations

from datetime import date, timedelta
import re
from typing import Iterable

from local_scheduler.models import Demand, Employee, PublishedScheduleFact, Shift


def _date_range(cycle: Cycle) -> list[date]:
    return [cycle.start_date + timedelta(days=i) for i in range((cycle.end_date - cycle.start_date).days + 1)]
def _optional_date(value: object) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None
def _employee_employment_reason(employee: Employee, day: date) -> str:
    """Return an absolute employment blocker for a scheduling day.

    The product-facing convention is deliberately conservative: an employee is
    schedulable from the hire date (inclusive) and is unavailable from the
    leave date (inclusive).  Missing or malformed dates preserve the legacy
    status-only behavior.
    """

    if employee.status != "active":
        return "不在职"
    hire_date = _optional_date(employee.hire_date)
    if hire_date and day < hire_date:
        return "未入职"
    leave_date = _optional_date(employee.leave_date)
    if leave_date and day >= leave_date:
        return "离职后不可排"
    return ""
def _position_tokens(value: str) -> set[str]:
    text = str(value or "").strip()
    if not text:
        return set()
    for separator in (",", "，", ";", "；", "、", "\n"):
        text = text.replace(separator, "、")
    return {part.strip() for part in text.split("、") if part.strip()}
def _position_key(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"\s+", "", text)
    text = text.replace("客服-", "").replace("客服_", "").replace("客服", "")
    if "-" in text:
        text = text.rsplit("-", 1)[-1]
    if "_" in text:
        text = text.rsplit("_", 1)[-1]
    return text
def _positions_match(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if left == right:
        return True
    left_key = _position_key(left)
    right_key = _position_key(right)
    return bool(left_key and right_key and (left_key == right_key or left_key.endswith(right_key) or right_key.endswith(left_key)))
def _shift_supports_position(shift: Shift, position_name: str) -> bool:
    shift_positions = _position_tokens(shift.position_name)
    return not position_name or not shift_positions or any(_positions_match(position, position_name) for position in shift_positions)
def _time_minutes(value: str) -> int:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", str(value or "").strip())
    if not match:
        return 0
    return int(match.group(1)) * 60 + int(match.group(2))
def _shift_end_offset(shift: Shift) -> int:
    return _end_offset(shift.start_time, shift.end_time)
def _end_offset(start_time: str, end_time: str) -> int:
    start = _time_minutes(start_time)
    end = _time_minutes(end_time)
    return end + (24 * 60 if end <= start else 0)
def _hours_between(prev_day: date, prev_shift: Shift, next_day: date, next_shift: Shift) -> float:
    day_gap = (next_day - prev_day).days
    prev_end = _shift_end_offset(prev_shift)
    next_start = day_gap * 24 * 60 + _time_minutes(next_shift.start_time)
    return (next_start - prev_end) / 60
def _hours_between_fact(prev_fact: PublishedScheduleFact, next_day: date, next_shift: Shift) -> float:
    day_gap = (next_day - prev_fact.schedule_date).days
    prev_end = _end_offset(prev_fact.start_time, prev_fact.end_time)
    next_start = day_gap * 24 * 60 + _time_minutes(next_shift.start_time)
    return (next_start - prev_end) / 60
def _shift_overlaps_forecast(shift: Shift, start_minute: int, end_minute: int) -> bool:
    shift_start = _time_minutes(shift.start_time)
    shift_end = _time_minutes(shift.end_time)
    if shift_end <= shift_start:
        return shift_start < end_minute or shift_end > start_minute
    return shift_start < end_minute and shift_end > start_minute
def _week_chunks(days: list[date]) -> Iterable[list[date]]:
    for start in range(0, len(days), 7):
        yield days[start : start + 7]
def _split_config_values(value: object) -> list[str]:
    if isinstance(value, list):
        raw = [str(item).strip() for item in value]
    else:
        text = str(value or "")
        raw = [part.strip() for part in re.split(r"[,，;；、\n]+", text)]
    return [item for item in raw if item]
def _target_position(demand: Demand, shift: Shift | None) -> str:
    return demand.position_name or (shift.position_name if shift else "")
DEMAND_SHORTAGE_WEIGHT = 1_000_000
DEMAND_OVERSTAFF_WEIGHT = 500_000
STRATEGY_TARGET_OVERSTAFF_WEIGHT = 1
FORECAST_SHORTAGE_WEIGHT = 1_000
STRONG_RULE_WEIGHT = 120_000
REST_TARGET_WEIGHT = 80_000
COVERAGE_SHORTAGE_WEIGHT = 500_000
DEFAULT_MAX_TIME_SECONDS = 20
MAX_OBJECTIVE_COEFFICIENT = 10_000_000_000_000
TIER_COVERAGE = 2
TIER_REST = 3
TIER_FAIRNESS = 4
TIER_PREFERENCE = 5
TIER_ROTATION = 6
TIER_OBJECTIVE_COEFFICIENT_CAPS = {
    TIER_ROTATION: 1_000,
    TIER_PREFERENCE: 10_000,
    TIER_FAIRNESS: 10_000_000,
    TIER_REST: 10_000_000_000,
    TIER_COVERAGE: 10_000_000_000_000,
}
