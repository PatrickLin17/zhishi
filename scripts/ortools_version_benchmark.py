from __future__ import annotations

"""Repeatable, synthetic OR-Tools version benchmark for the scheduler.

Run this script once in each temporary virtual environment, then compare the
two JSON reports.  It intentionally builds only synthetic in-memory inputs and
reuses Scheduler.solve() plus ScheduleService's existing post-solve validator.
"""

import argparse
import json
import math
import random
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import ortools
from ortools.sat.python import cp_model

from local_scheduler.models import Cycle, Demand, Employee, HistoryStats, LockedAssignment, Request, Shift
from local_scheduler.rules import default_rule_rows, rule_configs_from_rows
from local_scheduler.services.schedule_service import ScheduleService
from local_scheduler.solver import ScheduleInput, Scheduler
from local_scheduler.solver.scheduler import DEFAULT_MAX_TIME_SECONDS


DAYS = 14
DEFAULT_SEED = 20260718
DEFAULT_BENCHMARK_TIME_SECONDS = 60.0
DENSE_CAPABILITY_SCENARIO = "dense_capability"
DENSE_CAPABILITY_EMPLOYEE_COUNTS = (50, 300, 1000)
SPARSE_CAPABILITY_EMPLOYEE_COUNT = 1000
SPARSE_CAPABILITY_SCENARIO = "sparse_capability"
SPARSE_POSITIONS = tuple(f"客服-{suffix}" for suffix in ("A", "B", "C", "D", "E"))
MIN_SPARSE_CANDIDATE_REDUCTION_RATIO = 0.60
DENSE_CAPABILITY_SCENARIOS = tuple(
    (DENSE_CAPABILITY_SCENARIO, employee_count)
    for employee_count in DENSE_CAPABILITY_EMPLOYEE_COUNTS
)
SCENARIOS = DENSE_CAPABILITY_SCENARIOS + (
    (SPARSE_CAPABILITY_SCENARIO, SPARSE_CAPABILITY_EMPLOYEE_COUNT),
)


@dataclass
class RunMetrics:
    employees: int
    scenario: str
    run: int
    ortools_version: str
    status: str
    model_seconds: float
    solve_seconds: float
    total_seconds: float
    objective: float | None
    best_bound: float | None
    relative_gap: float | None
    weighted_score: int
    coverage_gap_score: int
    strong_conflicts: int
    assignment_count: int
    candidate_baseline_count: int | None
    candidate_eligible_count: int | None
    candidate_filtered_count: int | None
    candidate_reduction_ratio: float | None
    candidate_exclusion_counts: dict[str, int]
    grouping_mode: str | None
    component_count: int | None
    fallback_reasons: list[str]
    variable_count: int | None


class _TimingScheduler(Scheduler):
    """Keeps the production solve path while adding a fixed CP-SAT seed."""

    def __init__(self, seed: int) -> None:
        super().__init__()
        self.seed = seed
        self.solver_metrics: dict[str, float | None] = {}

    def _solve_objective_model(
        self,
        model,
        objective,
        max_time_seconds: float | int | None,
        require_optimal: bool,
        report,
        backup_fallback: bool,
        tier_scales: dict[int, int] | None = None,
    ):
        objective_terms = objective.objective_terms(tier_scales) if tier_scales is not None else objective.objective_terms()
        model.Minimize(sum(objective_terms) if objective_terms else 0)
        solver = cp_model.CpSolver()
        if not require_optimal:
            time_limit = DEFAULT_MAX_TIME_SECONDS if max_time_seconds is None else float(max_time_seconds)
            solver.parameters.max_time_in_seconds = max(0.1, time_limit)
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = self.seed
        report(65 if backup_fallback else 45, "CP-SAT unified objective solving")
        status = solver.Solve(model)
        report(88 if backup_fallback else 72, "Reading solve result")

        objective_value: float | None = None
        best_bound: float | None = None
        relative_gap: float | None = None
        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            objective_value = float(solver.ObjectiveValue())
            best_bound = float(solver.BestObjectiveBound())
            relative_gap = abs(objective_value - best_bound) / max(1.0, abs(objective_value))
        self.solver_metrics = {
            "solve_seconds": float(solver.WallTime()),
            "objective": objective_value,
            "best_bound": best_bound,
            "relative_gap": relative_gap,
        }
        return status, solver


class _SyntheticScheduleRepository:
    """Minimal repository surface consumed by the existing post-solve validator."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def list_schedule_rows(self, cycle_id: int) -> list[dict[str, Any]]:
        return self.rows


def _synthetic_input(employee_count: int, seed: int) -> ScheduleInput:
    rng = random.Random(seed + employee_count)
    start = date(2026, 7, 6)
    cycle = Cycle(id=1, name=f"OR-Tools synthetic {employee_count}", start_date=start, end_date=start + timedelta(days=DAYS - 1))
    tl_count = max(5, math.ceil(employee_count * 0.10))
    shengtou_count = max(5, math.ceil(employee_count * 0.10))
    employees: list[Employee] = []
    backup_positions: dict[int, set[str]] = {}
    history_stats: dict[int, HistoryStats] = {}
    for employee_id in range(1, employee_count + 1):
        if employee_id <= tl_count:
            special_backup = "TL"
        elif employee_id <= tl_count + shengtou_count:
            special_backup = "二线升投"
        else:
            special_backup = ""
        employees.append(
            Employee(
                id=employee_id,
                employee_code=f"B{employee_id:04d}",
                name=f"Synthetic {employee_id:04d}",
                alias=f"B{employee_id:04d}",
                primary_position="客服-在线",
                notes="",
            )
        )
        backup_positions[employee_id] = {special_backup} if special_backup else set()
        history_stats[employee_id] = HistoryStats(
            employee_id=employee_id,
            work_days=rng.randint(0, 4),
            night_shifts=rng.randint(0, 2),
            weekend_shifts=rng.randint(0, 2),
            backup_count=rng.randint(0, 1),
            rest_debt_cumulative=rng.randint(0, 1),
        )

    shifts = [
        Shift(1, "EARLY", "早班", "08:00", "16:00", position_name="客服-在线", paid_hours=8),
        Shift(2, "中13", "中13", "13:00", "21:00", position_name="客服-在线", paid_hours=8),
        Shift(3, "LATE", "晚班", "15:00", "23:00", is_night=True, position_name="客服-在线", paid_hours=8),
    ]
    frontline_target = max(4, round(employee_count * 0.16))
    demand_per_shift = (
        max(2, round(frontline_target * 0.45)),
        max(2, round(frontline_target * 0.30)),
        max(2, frontline_target - round(frontline_target * 0.45) - round(frontline_target * 0.30)),
    )
    demands: list[Demand] = []
    locked_assignments: list[LockedAssignment] = []
    frontline_ids = [employee.id for employee in employees if employee.id > tl_count + shengtou_count]
    frontline_pools = [frontline_ids[index::3] for index in range(3)]
    tl_ids = list(range(1, tl_count + 1))
    shengtou_ids = list(range(tl_count + 1, tl_count + shengtou_count + 1))

    def lock_rotating(
        employee_ids: list[int],
        shift_id: int,
        position_name: str,
        day_offset: int,
        count: int,
    ) -> None:
        for slot in range(count):
            employee_id = employee_ids[(day_offset * count + slot) % len(employee_ids)]
            locked_assignments.append(
                LockedAssignment(start + timedelta(days=day_offset), employee_id, shift_id, position_name)
            )

    for offset in range(DAYS):
        day = start + timedelta(days=offset)
        demands.extend(
            [
                Demand(day, 1, "客服-在线", demand_per_shift[0]),
                Demand(day, 2, "客服-在线", demand_per_shift[1]),
                Demand(day, 3, "客服-在线", demand_per_shift[2]),
            ]
        )
        for shift_id, requirement in zip((1, 2, 3), demand_per_shift):
            # Keep a free slice for CP-SAT while a rotating, valid locked base
            # guarantees every run can compare an incumbent under the time limit.
            open_fraction = 0.10 if employee_count >= 1000 else 0.20
            lock_rotating(
                frontline_pools[shift_id - 1],
                shift_id,
                "客服-在线",
                offset,
                max(0, requirement - max(1, math.ceil(requirement * open_fraction)) - 1),
            )
        lock_rotating(tl_ids[0::2], 1, "客服-在线", offset, 1)
        lock_rotating(shengtou_ids, 2, "客服-在线", offset, 1)
        lock_rotating(tl_ids[1::2], 3, "客服-在线", offset, 1)

    requests: list[Request] = []
    for employee in employees:
        # Modest, deterministic mix of real input types without making the scenario infeasible.
        if rng.random() < 0.08:
            requests.append(Request(employee.id, start + timedelta(days=rng.randrange(DAYS)), "rest_prefer"))
        if rng.random() < 0.08:
            target_shift = shifts[rng.randrange(len(shifts))]
            requests.append(Request(employee.id, start + timedelta(days=rng.randrange(DAYS)), "prefer", target_shift_id=target_shift.id))
    return ScheduleInput(
        cycle=cycle,
        employees=employees,
        shifts=shifts,
        demands=demands,
        requests=requests,
        backup_positions=backup_positions,
        locked_assignments=locked_assignments,
        rules=rule_configs_from_rows(default_rule_rows()),
        history_stats=history_stats,
    )


def _sparse_capability_input(employee_count: int, seed: int) -> ScheduleInput:
    """Build the 1,000-person scenario used to measure safe prefiltering.

    Five primary-position pools have no Backup edges.  Each work shift supports
    all five positions, so the unfiltered model would create every employee ×
    date × shift × position combination.  Every employee can only cover one
    of those positions, which makes the role/skill exclusion a stable 80%
    baseline reduction before date-specific hard blocks are considered.
    """

    rng = random.Random(seed + employee_count)
    start = date(2026, 7, 6)
    cycle = Cycle(
        id=1,
        name=f"OR-Tools sparse capability {employee_count}",
        start_date=start,
        end_date=start + timedelta(days=DAYS - 1),
    )
    employee_ids = list(range(1, employee_count + 1))
    leave_ids = {employee_id for employee_id in employee_ids if employee_id % 97 == 0}
    hire_ids = {
        employee_id
        for employee_id in employee_ids
        if employee_id not in leave_ids and employee_id % 89 == 0
    }
    unavailable_ids = {
        employee_id
        for employee_id in employee_ids
        if employee_id not in (leave_ids | hire_ids) and employee_id % 83 == 0
    }
    lastday_ids = {
        employee_id
        for employee_id in employee_ids
        if employee_id not in (leave_ids | hire_ids | unavailable_ids) and employee_id % 79 == 0
    }

    employees: list[Employee] = []
    backup_positions: dict[int, set[str]] = {}
    history_stats: dict[int, HistoryStats] = {}
    employee_ids_by_position = {position_name: [] for position_name in SPARSE_POSITIONS}
    for employee_id in employee_ids:
        position_name = SPARSE_POSITIONS[(employee_id - 1) % len(SPARSE_POSITIONS)]
        employee_ids_by_position[position_name].append(employee_id)
        employees.append(
            Employee(
                id=employee_id,
                employee_code=f"S{employee_id:04d}",
                name=f"Sparse {employee_id:04d}",
                alias=f"S{employee_id:04d}",
                primary_position=position_name,
                hire_date=(start + timedelta(days=7)).isoformat() if employee_id in hire_ids else None,
                leave_date=(start - timedelta(days=1)).isoformat() if employee_id in leave_ids else None,
                notes="",
            )
        )
        backup_positions[employee_id] = set()
        history_stats[employee_id] = HistoryStats(
            employee_id=employee_id,
            work_days=rng.randint(0, 4),
            night_shifts=rng.randint(0, 2),
            weekend_shifts=rng.randint(0, 2),
            backup_count=0,
            rest_debt_cumulative=rng.randint(0, 1),
        )

    all_positions = "、".join(SPARSE_POSITIONS)
    shifts = [
        Shift(1, "EARLY", "早班", "08:00", "16:00", position_name=all_positions, paid_hours=8),
        Shift(2, "中13", "中13", "13:00", "21:00", position_name=all_positions, paid_hours=8),
        Shift(3, "LATE", "晚班", "15:00", "23:00", is_night=True, position_name=all_positions, paid_hours=8),
    ]
    demand_per_shift = (14, 10, 8)
    requests: list[Request] = []
    for employee_id in sorted(unavailable_ids):
        requests.append(Request(employee_id, start + timedelta(days=employee_id % DAYS), "unavailable"))
    for employee_id in sorted(lastday_ids):
        requests.append(Request(employee_id, start + timedelta(days=7), "lastday"))
    for employee in employees:
        # Soft requests intentionally remain in the model; they are not part
        # of the absolute-candidate exclusion benchmark.
        if rng.random() < 0.04:
            requests.append(Request(employee.id, start + timedelta(days=rng.randrange(DAYS)), "rest_prefer"))
        if rng.random() < 0.04:
            target_shift = shifts[rng.randrange(len(shifts))]
            requests.append(Request(employee.id, start + timedelta(days=rng.randrange(DAYS)), "prefer", target_shift_id=target_shift.id))

    locked_assignments: list[LockedAssignment] = []
    lock_excluded_ids = leave_ids | hire_ids | unavailable_ids | lastday_ids
    lockable_by_position = {
        position_name: [employee_id for employee_id in employee_ids_by_position[position_name] if employee_id not in lock_excluded_ids]
        for position_name in SPARSE_POSITIONS
    }
    for offset in range(DAYS):
        current_day = start + timedelta(days=offset)
        for position_name in SPARSE_POSITIONS:
            lockable_ids = lockable_by_position[position_name]
            for shift_index, (shift, minimum_staff) in enumerate(zip(shifts, demand_per_shift)):
                # Disjoint per-shift pools keep every fixed assignment valid;
                # a small free slice remains for comparable CP-SAT quality runs.
                pool = lockable_ids[shift_index::len(shifts)]
                free_slots = max(1, math.ceil(minimum_staff * 0.20))
                locked_count = max(0, minimum_staff - free_slots)
                for slot in range(locked_count):
                    employee_id = pool[(offset * locked_count + slot) % len(pool)]
                    locked_assignments.append(LockedAssignment(current_day, employee_id, shift.id, position_name))

    demands = [
        Demand(start + timedelta(days=offset), shift.id, position_name, minimum_staff)
        for offset in range(DAYS)
        for shift, minimum_staff in zip(shifts, demand_per_shift)
        for position_name in SPARSE_POSITIONS
    ]
    return ScheduleInput(
        cycle=cycle,
        employees=employees,
        shifts=shifts,
        demands=demands,
        requests=requests,
        backup_positions=backup_positions,
        locked_assignments=locked_assignments,
        rules=rule_configs_from_rows(default_rule_rows()),
        history_stats=history_stats,
    )


def _scenario_input(scenario: str, employee_count: int, seed: int) -> ScheduleInput:
    if scenario == DENSE_CAPABILITY_SCENARIO:
        return _synthetic_input(employee_count, seed)
    if scenario == SPARSE_CAPABILITY_SCENARIO:
        return _sparse_capability_input(employee_count, seed)
    raise ValueError(f"Unsupported benchmark scenario: {scenario}")


def _strong_conflict_count(data: ScheduleInput, assignments: list[Any]) -> int:
    rows = [
        {
            "schedule_date": assignment.date.isoformat(),
            "employee_id": assignment.employee_id,
            "shift_id": assignment.shift_id,
            "position_name": assignment.position_name,
            "is_locked": 0,
        }
        for assignment in assignments
    ]
    service = ScheduleService.__new__(ScheduleService)
    service.scheduler = Scheduler()
    service._load_input = lambda repo, cycle_id: data
    conflicts = service._validate_current_schedule(_SyntheticScheduleRepository(rows), data.cycle.id)
    return sum(1 for conflict in conflicts if conflict.severity == "error")


def _weighted_score(score_breakdown: list[dict[str, Any]]) -> int:
    return sum(int(item.get("weighted_value") or 0) for item in score_breakdown)


def _as_int_or_none(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float_or_none(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _candidate_preprocessing_metrics(model_statistics: object) -> dict[str, Any]:
    statistics_map = model_statistics if isinstance(model_statistics, dict) else {}
    raw = statistics_map.get("candidate_preprocessing")
    preprocessing = raw if isinstance(raw, dict) else {}
    baseline_count = _as_int_or_none(preprocessing.get("baseline_candidate_count"))
    eligible_count = _as_int_or_none(preprocessing.get("eligible_candidate_count"))
    filtered_count = _as_int_or_none(preprocessing.get("filtered_candidate_count"))
    reduction_ratio = _as_float_or_none(preprocessing.get("candidate_reduction_ratio"))
    if filtered_count is None and baseline_count is not None and eligible_count is not None:
        filtered_count = max(0, baseline_count - eligible_count)
    if reduction_ratio is None and baseline_count:
        reduction_ratio = max(0.0, min(1.0, (baseline_count - (eligible_count or 0)) / baseline_count))

    raw_exclusion_counts = preprocessing.get("exclusion_counts")
    exclusion_counts = {
        str(reason): max(0, int(count))
        for reason, count in raw_exclusion_counts.items()
        if _as_int_or_none(count) is not None
    } if isinstance(raw_exclusion_counts, dict) else {}
    raw_fallback_reasons = preprocessing.get("fallback_reasons")
    if isinstance(raw_fallback_reasons, (list, tuple, set)):
        fallback_reasons = [str(reason) for reason in raw_fallback_reasons if str(reason).strip()]
    elif raw_fallback_reasons:
        fallback_reasons = [str(raw_fallback_reasons)]
    else:
        fallback_reasons = []
    grouping_mode = preprocessing.get("grouping_mode")
    return {
        "candidate_baseline_count": baseline_count,
        "candidate_eligible_count": eligible_count,
        "candidate_filtered_count": filtered_count,
        "candidate_reduction_ratio": reduction_ratio,
        "candidate_exclusion_counts": exclusion_counts,
        "grouping_mode": str(grouping_mode) if grouping_mode is not None else None,
        "component_count": _as_int_or_none(preprocessing.get("component_count")),
        "fallback_reasons": fallback_reasons,
        "variable_count": _as_int_or_none(statistics_map.get("variable_count")),
    }


def _run_once(
    employee_count: int,
    run: int,
    seed: int,
    max_time_seconds: float,
    scenario: str = DENSE_CAPABILITY_SCENARIO,
) -> RunMetrics:
    data = _scenario_input(scenario, employee_count, seed)
    scheduler = _TimingScheduler(seed)
    started = time.perf_counter()
    result = scheduler.solve(data, max_time_seconds=max_time_seconds)
    total_seconds = time.perf_counter() - started
    solve_seconds = float(scheduler.solver_metrics.get("solve_seconds") or 0.0)
    preprocessing = _candidate_preprocessing_metrics(result.model_statistics)
    return RunMetrics(
        employees=employee_count,
        scenario=scenario,
        run=run,
        ortools_version=ortools.__version__,
        status=result.status,
        model_seconds=max(0.0, total_seconds - solve_seconds),
        solve_seconds=solve_seconds,
        total_seconds=total_seconds,
        objective=scheduler.solver_metrics.get("objective"),
        best_bound=scheduler.solver_metrics.get("best_bound"),
        relative_gap=scheduler.solver_metrics.get("relative_gap"),
        weighted_score=_weighted_score(result.score_breakdown),
        coverage_gap_score=scheduler._coverage_gap_score(data, result.assignments),
        strong_conflicts=_strong_conflict_count(data, result.assignments),
        assignment_count=len(result.assignments),
        **preprocessing,
    )


def _median(values: list[float | int | None]) -> float | None:
    numeric = [float(value) for value in values if value is not None]
    return statistics.median(numeric) if numeric else None


def _median_counts_by_reason(rows: list[dict[str, Any]]) -> dict[str, int]:
    reasons = sorted(
        {
            str(reason)
            for row in rows
            for reason in (row.get("candidate_exclusion_counts") or {})
        }
    )
    result: dict[str, int] = {}
    for reason in reasons:
        value = _median(
            [int((row.get("candidate_exclusion_counts") or {}).get(reason, 0)) for row in rows]
        )
        if value is not None:
            result[reason] = int(round(value))
    return result


def _value_counts(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    values = [str(row[key]) for row in rows if row.get(key) is not None]
    return {value: values.count(value) for value in sorted(set(values))}


def _unique_strings(rows: list[dict[str, Any]], key: str) -> list[str]:
    return sorted(
        {
            str(value)
            for row in rows
            for value in (row.get(key) or [])
            if str(value).strip()
        }
    )


def _scenario_name(row: dict[str, Any]) -> str:
    """Treat reports written before scenario keys as the original dense case."""

    scenario = row.get("scenario")
    return str(scenario) if scenario is not None and str(scenario).strip() else DENSE_CAPABILITY_SCENARIO


def _summary(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for scenario, employees in SCENARIOS:
        rows = [
            row
            for row in records
            if _scenario_name(row) == scenario and _as_int_or_none(row.get("employees")) == employees
        ]
        result.append(
            {
                "employees": employees,
                "scenario": scenario,
                "runs": len(rows),
                "status_counts": {status: sum(1 for row in rows if row["status"] == status) for status in sorted({row["status"] for row in rows})},
                "model_seconds_median": _median([row["model_seconds"] for row in rows]),
                "solve_seconds_median": _median([row["solve_seconds"] for row in rows]),
                "total_seconds_median": _median([row["total_seconds"] for row in rows]),
                "objective_median": _median([row["objective"] for row in rows]),
                "best_bound_median": _median([row["best_bound"] for row in rows]),
                "relative_gap_median": _median([row["relative_gap"] for row in rows]),
                "weighted_score_median": _median([row["weighted_score"] for row in rows]),
                "coverage_gap_score_median": _median([row["coverage_gap_score"] for row in rows]),
                "strong_conflicts_median": _median([row["strong_conflicts"] for row in rows]),
                "candidate_baseline_count_median": _median([row["candidate_baseline_count"] for row in rows]),
                "candidate_eligible_count_median": _median([row["candidate_eligible_count"] for row in rows]),
                "candidate_filtered_count_median": _median([row["candidate_filtered_count"] for row in rows]),
                "candidate_reduction_ratio_median": _median([row["candidate_reduction_ratio"] for row in rows]),
                "candidate_exclusion_counts_median": _median_counts_by_reason(rows),
                "grouping_mode_counts": _value_counts(rows, "grouping_mode"),
                "component_count_median": _median([row["component_count"] for row in rows]),
                "fallback_reasons": _unique_strings(rows, "fallback_reasons"),
                "variable_count_median": _median([row["variable_count"] for row in rows]),
            }
        )
    return result


def _status_rank(counts: dict[str, int]) -> int:
    if counts.get("optimal"):
        return 2
    if counts.get("feasible"):
        return 1
    return 0


def _sparse_preprocessing_acceptance(records: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [row for row in records if row.get("scenario") == SPARSE_CAPABILITY_SCENARIO]
    issues: list[str] = []
    if len(rows) != 3:
        issues.append(f"{SPARSE_CAPABILITY_SCENARIO} 应有 3 次运行，实际为 {len(rows)} 次")
    for row in rows:
        baseline = row.get("candidate_baseline_count")
        eligible = row.get("candidate_eligible_count")
        filtered = row.get("candidate_filtered_count")
        reduction = row.get("candidate_reduction_ratio")
        if baseline is None or eligible is None or filtered is None or reduction is None:
            issues.append(f"第 {row.get('run')} 次未收到 candidate_preprocessing 统计")
            continue
        if baseline <= 0:
            issues.append(f"第 {row.get('run')} 次基线候选数必须大于 0")
        if eligible > baseline or filtered != baseline - eligible:
            issues.append(f"第 {row.get('run')} 次候选统计不自洽")
        if reduction < MIN_SPARSE_CANDIDATE_REDUCTION_RATIO:
            issues.append(
                f"第 {row.get('run')} 次候选减少率 {reduction:.1%} 低于 "
                f"{MIN_SPARSE_CANDIDATE_REDUCTION_RATIO:.0%}"
            )
    return {
        "scenario": SPARSE_CAPABILITY_SCENARIO,
        "required_candidate_reduction_ratio": MIN_SPARSE_CANDIDATE_REDUCTION_RATIO,
        "runs": len(rows),
        "candidate_baseline_count_median": _median([row.get("candidate_baseline_count") for row in rows]),
        "candidate_eligible_count_median": _median([row.get("candidate_eligible_count") for row in rows]),
        "candidate_filtered_count_median": _median([row.get("candidate_filtered_count") for row in rows]),
        "candidate_reduction_ratio_median": _median([row.get("candidate_reduction_ratio") for row in rows]),
        "accepted": not issues,
        "issues": issues,
    }


def _ratio(candidate: float | None, baseline: float | None) -> float | None:
    if candidate is None or baseline is None or baseline == 0:
        return None
    return candidate / baseline


def _summary_index(report: dict[str, Any]) -> dict[tuple[str, int], dict[str, Any]]:
    rows = report.get("summary")
    if not isinstance(rows, list):
        return {}
    result: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        employees = _as_int_or_none(row.get("employees"))
        if employees is not None:
            result[(_scenario_name(row), employees)] = row
    return result


def _compare(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    base_by_scenario_and_size = _summary_index(baseline)
    candidate_by_scenario_and_size = _summary_index(candidate)
    scenario_results: list[dict[str, Any]] = []
    semantic_regressions: list[str] = []
    performance_regressions: list[str] = []
    large_improvements: list[str] = []
    preprocessing_acceptance = candidate.get("candidate_preprocessing_acceptance")
    preprocessing_required = isinstance(preprocessing_acceptance, dict)
    preprocessing_accepted = bool(preprocessing_acceptance.get("accepted")) if preprocessing_required else None
    lower_is_better = (
        "objective_median",
        "relative_gap_median",
        "weighted_score_median",
        "coverage_gap_score_median",
        "strong_conflicts_median",
    )
    for employees in DENSE_CAPABILITY_EMPLOYEE_COUNTS:
        key = (DENSE_CAPABILITY_SCENARIO, employees)
        before = base_by_scenario_and_size.get(key)
        after = candidate_by_scenario_and_size.get(key)
        if before is None or after is None:
            missing_reports = []
            if before is None:
                missing_reports.append("baseline")
            if after is None:
                missing_reports.append("candidate")
            semantic_regressions.append(
                f"{DENSE_CAPABILITY_SCENARIO} {employees}人 {'/'.join(missing_reports)} 报告缺失"
            )
            scenario_results.append(
                {
                    "scenario": DENSE_CAPABILITY_SCENARIO,
                    "employees": employees,
                    "timing_ratio": {},
                    "quality_ratio": {},
                }
            )
            continue
        timings = {
            key: _ratio(after[key], before[key])
            for key in ("model_seconds_median", "solve_seconds_median", "total_seconds_median")
        }
        quality = {key: _ratio(after[key], before[key]) for key in (*lower_is_better, "best_bound_median")}
        if _status_rank(after["status_counts"]) < _status_rank(before["status_counts"]):
            semantic_regressions.append(f"{employees}人 status")
        for key in ("coverage_gap_score_median", "strong_conflicts_median"):
            before_value = before[key]
            after_value = after[key]
            if before_value is not None and after_value is not None and after_value > before_value:
                semantic_regressions.append(f"{employees}人 {key}")
        for key in ("objective_median", "weighted_score_median"):
            ratio = quality[key]
            if ratio is not None and ratio > 1.10:
                semantic_regressions.append(f"{employees}人 {key}")
        before_gap = before["relative_gap_median"]
        after_gap = after["relative_gap_median"]
        gap_ratio = quality["relative_gap_median"]
        if (
            before_gap is not None
            and after_gap is not None
            and gap_ratio is not None
            and gap_ratio > 1.10
            and after_gap - before_gap > 0.001
        ):
            semantic_regressions.append(f"{employees}人 relative_gap_median")
        best_bound_ratio = quality["best_bound_median"]
        if best_bound_ratio is not None and best_bound_ratio < 0.90:
            semantic_regressions.append(f"{employees}人 best_bound_median")
        for key, ratio in timings.items():
            if ratio is not None and ratio > 1.10:
                performance_regressions.append(f"{employees}人 {key}")
        if employees == 1000:
            for key, ratio in {**timings, **{key: quality[key] for key in lower_is_better}}.items():
                if ratio is not None and ratio <= 0.90:
                    large_improvements.append(key)
            if best_bound_ratio is not None and best_bound_ratio >= 1.10:
                large_improvements.append("best_bound_median")
            if before["strong_conflicts_median"] and after["strong_conflicts_median"] == 0:
                large_improvements.append("strong_conflicts_median")
        scenario_results.append(
            {
                "scenario": DENSE_CAPABILITY_SCENARIO,
                "employees": employees,
                "timing_ratio": timings,
                "quality_ratio": quality,
            }
        )

    accepted = (
        not semantic_regressions
        and not performance_regressions
        and bool(large_improvements)
        and preprocessing_accepted is not False
    )
    return {
        "baseline_version": baseline["ortools_version"],
        "candidate_version": candidate["ortools_version"],
        "accepted": accepted,
        "decision_rule": "只比较 dense_capability 的 50/300/1000 人场景；1000 人场景至少一项时间或质量中位数改善 10%，所有 dense 场景 status、覆盖缺口和强冲突不得退化，objective、加权评分与 best bound 的回退不得超过 10%，relative gap 还须超过 0.1 个百分点才算退化，时间回退不得超过 10%。sparse_capability 不参与版本性能/质量比较，只验收候选减少率至少 60%。",
        "semantic_regressions": semantic_regressions,
        "performance_regressions": performance_regressions,
        "large_scenario_improvements": sorted(set(large_improvements)),
        "candidate_preprocessing_acceptance": preprocessing_acceptance if preprocessing_required else "not_reported_by_legacy_report",
        "scenarios": scenario_results,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Synthetic, deterministic OR-Tools version benchmark.")
    parser.add_argument("--runs", type=int, default=3, help="Runs for each size; the report uses medians.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--max-time-seconds", type=float, default=DEFAULT_BENCHMARK_TIME_SECONDS)
    parser.add_argument("--report", type=Path, help="Write this environment's benchmark JSON report.")
    parser.add_argument("--baseline-report", type=Path, help="Existing 9.9 JSON report to compare.")
    parser.add_argument("--candidate-report", type=Path, help="Existing candidate JSON report to compare.")
    parser.add_argument("--comparison-report", type=Path, help="Path for the comparison JSON.")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    if args.baseline_report or args.candidate_report or args.comparison_report:
        if not (args.baseline_report and args.candidate_report and args.comparison_report):
            raise SystemExit("Comparison needs --baseline-report, --candidate-report, and --comparison-report together.")
        baseline = json.loads(args.baseline_report.read_text(encoding="utf-8"))
        candidate = json.loads(args.candidate_report.read_text(encoding="utf-8"))
        comparison = _compare(baseline, candidate)
        _write_json(args.comparison_report, comparison)
        print(json.dumps(comparison, ensure_ascii=False, indent=2))
        return 0 if comparison["accepted"] else 2

    if args.runs != 3:
        raise SystemExit("This acceptance benchmark requires exactly --runs 3.")
    if not args.report:
        raise SystemExit("Benchmark mode needs --report.")
    if args.max_time_seconds <= 0:
        raise SystemExit("--max-time-seconds must be positive.")

    records: list[dict[str, Any]] = []
    for scenario, employee_count in SCENARIOS:
        for run in range(1, args.runs + 1):
            metrics = _run_once(
                employee_count,
                run,
                args.seed,
                args.max_time_seconds,
                scenario=scenario,
            )
            records.append(asdict(metrics))
            if metrics.candidate_baseline_count is None:
                candidate_text = "candidates=not-reported"
            else:
                candidate_text = (
                    f"candidates={metrics.candidate_eligible_count}/{metrics.candidate_baseline_count} "
                    f"filtered={metrics.candidate_filtered_count} reduction={metrics.candidate_reduction_ratio}"
                )
            grouping_text = (
                f"grouping={metrics.grouping_mode or 'not-reported'} "
                f"components={metrics.component_count if metrics.component_count is not None else 'not-reported'} "
                f"fallback={','.join(metrics.fallback_reasons) or '-'}"
            )
            print(
                f"{metrics.scenario} {employee_count} employees run {run}/{args.runs}: "
                f"status={metrics.status} model={metrics.model_seconds:.3f}s solve={metrics.solve_seconds:.3f}s "
                f"gap={metrics.relative_gap} strong_conflicts={metrics.strong_conflicts} "
                f"variables={metrics.variable_count} {candidate_text} {grouping_text}"
            )
    candidate_preprocessing_acceptance = _sparse_preprocessing_acceptance(records)
    payload = {
        "benchmark": "ortools_version_benchmark",
        "ortools_version": ortools.__version__,
        "seed": args.seed,
        "runs": args.runs,
        "days": DAYS,
        "num_search_workers": 1,
        "max_time_seconds": args.max_time_seconds,
        "input": "synthetic in-memory data only",
        "dense_capability_scenario": {
            "employees": list(DENSE_CAPABILITY_EMPLOYEE_COUNTS),
            "description": "Original dense synthetic benchmark, retained for OR-Tools version comparisons.",
        },
        "sparse_capability_scenario": {
            "employees": SPARSE_CAPABILITY_EMPLOYEE_COUNT,
            "primary_positions": list(SPARSE_POSITIONS),
            "backup_edges": 0,
            "candidate_reduction_requirement": MIN_SPARSE_CANDIDATE_REDUCTION_RATIO,
            "description": "五个无 Backup 连通的主岗位能力池；每个班次均覆盖五个岗位，验证主岗位/技能预过滤和组件分组/整体回退统计。",
        },
        "metrics": {
            "model_seconds": "total elapsed minus CP-SAT WallTime; includes result extraction",
            "solve_seconds": "CP-SAT WallTime",
            "weighted_score": "sum of Scheduler score_breakdown weighted_value; lower is better",
            "strong_conflicts": "existing ScheduleService post-solve validator severity=error count",
            "candidate_preprocessing": "Scheduler model_statistics.candidate_preprocessing: baseline/eligible/filtered candidate counts, exclusion reasons, grouping mode, component count, and fallback reasons",
            "variable_count": "CP-SAT model variable count after candidate preprocessing",
        },
        "records": records,
        "summary": _summary(records),
        "candidate_preprocessing_acceptance": candidate_preprocessing_acceptance,
    }
    _write_json(args.report, payload)
    print(f"Report written to {args.report}")
    if candidate_preprocessing_acceptance["accepted"]:
        return 0
    print("Sparse candidate-preprocessing acceptance failed: " + "; ".join(candidate_preprocessing_acceptance["issues"]))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
