from __future__ import annotations

import math
from datetime import date
from typing import Any, Iterable


DAY_TYPES = frozenset({"holiday", "makeup_workday"})
HOLIDAY_STAFFING_MODES = frozenset({"minimum", "normal", "buffer"})


def calendar_policy_by_date(policy: object | None) -> dict[date, dict[str, str]]:
    source = policy if isinstance(policy, dict) else {}
    result: dict[date, dict[str, str]] = {}
    for raw in source.get("holidays") or []:
        if not isinstance(raw, dict):
            continue
        try:
            day = date.fromisoformat(str(raw.get("holiday_date") or "")[:10])
        except ValueError:
            continue
        day_type = str(raw.get("day_type") or "holiday")
        if day_type not in DAY_TYPES:
            day_type = "holiday"
        staffing_mode = str(raw.get("staffing_mode") or "normal")
        if staffing_mode not in HOLIDAY_STAFFING_MODES or day_type == "makeup_workday":
            staffing_mode = "normal"
        result[day] = {
            "holiday_name": str(raw.get("holiday_name") or ""),
            "day_type": day_type,
            "staffing_mode": staffing_mode,
        }
    return result


def weekly_rest_eligible_days(days: Iterable[date], policy: object | None) -> list[date]:
    calendar = calendar_policy_by_date(policy)
    return [day for day in days if calendar.get(day, {}).get("day_type") != "holiday"]


def expected_weekly_rest_days(rest_days: int, eligible_day_count: int, window_day_count: int) -> int:
    target = max(0, int(rest_days))
    eligible = max(0, int(eligible_day_count))
    if window_day_count >= 7:
        return min(target, eligible)
    # Tail-window proration follows the calendar-window length, not the count
    # after statutory holidays are removed.  A holiday therefore cannot lower
    # the ordinary-rest target and silently replace one of those rest days.
    return min(eligible, int(math.floor((target * max(0, window_day_count) / 7) + 0.5)))


def holiday_staffing_strategy(day: date, default_strategy: str, policy: object | None) -> str:
    item = calendar_policy_by_date(policy).get(day)
    if not item or item["day_type"] != "holiday":
        return default_strategy
    return {
        "minimum": "cost_control",
        "normal": default_strategy,
        "buffer": "service_guarantee",
    }[item["staffing_mode"]]
