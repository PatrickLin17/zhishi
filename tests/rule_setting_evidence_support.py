from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
import json
from typing import Any

from local_scheduler.models import (
    Cycle,
    Demand,
    Employee,
    ForecastInterval,
    HistoryStats,
    LockedAssignment,
    PublishedScheduleFact,
    Request,
    Shift,
)
from local_scheduler.rules import default_rule_rows, rule_configs_from_rows
from local_scheduler.solver import ScheduleInput, Scheduler


POSITION = "客服"
OTHER_POSITION = "邮件"


@dataclass(frozen=True)
class EvidenceRecord:
    scenario_id: str
    matrix_item: str
    baseline: dict[str, Any]
    unique_change: str
    expected_difference: str
    actual_difference: dict[str, Any]
    conclusion: str
    evidence_type: str = "behavior"


def rules(**overrides: dict[str, Any]):
    values = rule_configs_from_rows(default_rule_rows())
    for key, override in overrides.items():
        current = values[key]
        params = dict(current.params)
        params.update(override.get("params", {}))
        values[key] = replace(
            current,
            is_enabled=override.get("is_enabled", current.is_enabled),
            weight=override.get("weight", current.weight),
            params=params,
        )
    return values


def cycle(start: date, days: int) -> Cycle:
    return Cycle(1, "差异见证", start, start + timedelta(days=days - 1))


def employee(employee_id: int, position: str = POSITION, **values: Any) -> Employee:
    return Employee(
        employee_id,
        f"E{employee_id:03d}",
        values.pop("name", f"员工{employee_id}"),
        primary_position=position,
        **values,
    )


def shift(
    shift_id: int = 1,
    *,
    code: str | None = None,
    name: str | None = None,
    start: str = "09:00",
    end: str = "17:00",
    position: str = POSITION,
    is_night: bool = False,
) -> Shift:
    return Shift(
        shift_id,
        code or f"S{shift_id}",
        name or f"班次{shift_id}",
        start,
        end,
        is_night=is_night,
        position_name=position,
    )


def schedule_input(
    *,
    cycle: Cycle,
    employees: list[Employee],
    shifts: list[Shift],
    demands: list[Demand],
    rules: dict[str, Any] | None = None,
    requests: list[Request] | None = None,
    backup_positions: dict[int, set[str]] | None = None,
    locked_assignments: list[LockedAssignment] | None = None,
    forecast_intervals: list[ForecastInterval] | None = None,
    cpd_by_assignment: dict[tuple[int, str, date], float] | None = None,
    history_stats: dict[int, HistoryStats] | None = None,
    history_shift_counts: dict[tuple[Any, ...], int] | None = None,
    staffing_policy: dict[str, Any] | None = None,
    previous_schedule_facts: list[PublishedScheduleFact] | None = None,
) -> ScheduleInput:
    return ScheduleInput(
        cycle=cycle,
        employees=employees,
        shifts=shifts,
        demands=demands,
        requests=requests or [],
        backup_positions=backup_positions or {},
        locked_assignments=locked_assignments or [],
        forecast_intervals=forecast_intervals or [],
        cpd_by_assignment=cpd_by_assignment or {},
        rules=rules or globals()["rules"](),
        history_stats=history_stats or {},
        history_shift_counts=history_shift_counts or {},
        staffing_policy=staffing_policy or {},
        previous_schedule_facts=previous_schedule_facts or [],
    )


def components(result) -> dict[str, int]:
    values: dict[str, int] = {}
    for item in result.score_breakdown:
        name = str(item.get("component") or "")
        values[name] = values.get(name, 0) + int(item.get("raw_value") or 0)
    return values


def weights(result) -> dict[str, int]:
    values: dict[str, int] = {}
    for item in result.score_breakdown:
        name = str(item.get("component") or "")
        values[name] = max(values.get(name, 0), int(item.get("weight") or 0))
    return values


def observe(result) -> dict[str, Any]:
    return {
        "status": result.status,
        "assignments": sorted(
            f"{item.date.isoformat()}|{item.employee_id}|{item.shift_id}|{item.position_name}|backup={int(item.is_backup)}"
            for item in result.assignments
        ),
        "conflicts": sorted(f"{item.conflict_type}|{item.severity}" for item in result.conflicts),
        "components": components(result),
        "component_weights": weights(result),
    }


def solve(data: ScheduleInput):
    result = Scheduler().solve(data, max_time_seconds=5)
    if result.status not in {"optimal", "feasible"}:
        raise AssertionError(f"见证求解失败：{result.status} / {result.termination_reason}")
    return result


def record(
    scenario_id: str,
    matrix_item: str,
    baseline: dict[str, Any],
    unique_change: str,
    expected: str,
    actual: dict[str, Any],
    predicate: bool,
    *,
    evidence_type: str = "behavior",
) -> EvidenceRecord:
    if not predicate:
        raise AssertionError(
            f"{scenario_id} 未产生预期差异：{json.dumps(actual, ensure_ascii=False, default=str)}"
        )
    return EvidenceRecord(
        scenario_id=scenario_id,
        matrix_item=matrix_item,
        baseline=baseline,
        unique_change=unique_change,
        expected_difference=expected,
        actual_difference=actual,
        conclusion="pass",
        evidence_type=evidence_type,
    )
