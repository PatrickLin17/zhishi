from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, is_dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any

from local_scheduler.db import Database
from local_scheduler.models import Request
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import (
    ScheduleService,
    _PreviewScheduleRepository,
    _any_position_matches,
    _positions_match,
)


USEFUL_SOLVER_STATUSES = {"optimal", "feasible"}
COMPARISON_CHANGE_TYPES = {"forecast_volume_percent", "employee_unavailable", "cross_position_support"}


class StaffingComparisonStaleError(ValueError):
    pass


def _canonical(value: Any) -> Any:
    if is_dataclass(value):
        return _canonical(asdict(value))
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, set):
        return sorted((_canonical(item) for item in value), key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
    return value


def source_fingerprint(data, schedule_rows: list[dict], scope_snapshot: dict, source_rows: dict | None = None) -> str:
    payload = {
        "input": _canonical(data),
        "schedule_rows": _canonical(schedule_rows),
        "source_rows": _canonical(source_rows or {}),
        "position_scope": list(scope_snapshot.get("position_scope") or []),
        "backup_mode": str(scope_snapshot.get("backup_mode") or "disabled"),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def load_source_snapshot(
    service: ScheduleService,
    repo: ScheduleRepository,
    cycle_id: int,
    position_scope: object | None,
) -> tuple[Any, list[dict], dict, str]:
    scope_snapshot = service.position_scope_snapshot(repo, position_scope)
    data = service._load_input(repo, cycle_id)
    schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
    source_rows = {
        "forecast_intervals": [dict(row) for row in repo.list_forecast_interval_rows(cycle_id)],
        "current_version": dict(repo.current_schedule_version(cycle_id) or {}),
    }
    fingerprint = source_fingerprint(data, schedule_rows, scope_snapshot, source_rows)
    return data, schedule_rows, scope_snapshot, fingerprint


def normalize_scenarios(data, raw_scenarios: object, allowed_positions: list[str] | None = None) -> list[dict]:
    if not isinstance(raw_scenarios, list) or not 1 <= len(raw_scenarios) <= 2:
        raise ValueError("请提供一个或两个临时方案进行比较。")
    employee_ids = {int(employee.id) for employee in data.employees if employee.status == "active"}
    allowed_positions = list(allowed_positions or [])
    start = data.cycle.start_date
    end = data.cycle.end_date
    normalized: list[dict] = []
    for scenario_index, raw_scenario in enumerate(raw_scenarios, start=1):
        if not isinstance(raw_scenario, dict):
            raise ValueError(f"第 {scenario_index} 个临时方案格式无效。")
        raw_changes = raw_scenario.get("changes")
        if not isinstance(raw_changes, list) or not raw_changes:
            raise ValueError(f"第 {scenario_index} 个临时方案至少需要一项人力变化。")
        changes: list[dict] = []
        support_change_seen = False
        for raw_change in raw_changes:
            if not isinstance(raw_change, dict):
                raise ValueError(f"第 {scenario_index} 个临时方案包含无效变化。")
            change_type = str(raw_change.get("type") or "").strip()
            if change_type not in COMPARISON_CHANGE_TYPES:
                raise ValueError("人力变化仅支持预测流入量增减、人员暂时不能上班或本次是否跨岗支援。")
            if change_type == "cross_position_support":
                if support_change_seen:
                    raise ValueError("同一个临时方案只能设置一次是否跨岗支援。")
                enabled = raw_change.get("enabled")
                if not isinstance(enabled, bool):
                    raise ValueError("请明确本次是否允许跨岗支援。")
                support_change_seen = True
                changes.append({"type": change_type, "enabled": enabled})
                continue

            start_date = _comparison_date(raw_change.get("start_date"), "开始日期")
            end_date = _comparison_date(raw_change.get("end_date") or start_date.isoformat(), "结束日期")
            if start_date > end_date:
                raise ValueError("人力变化的结束日期不能早于开始日期。")
            if start_date < start or end_date > end:
                raise ValueError("人力变化日期必须在当前周期内。")
            if change_type == "employee_unavailable":
                employee_id = _positive_int(raw_change.get("employee_id"), "员工")
                if employee_id not in employee_ids:
                    raise ValueError("所选员工不存在、已停用或不在当前可用人员中。")
                changes.append(
                    {
                        "type": change_type,
                        "employee_id": employee_id,
                        "start_date": start_date.isoformat(),
                        "end_date": end_date.isoformat(),
                    }
                )
                continue

            try:
                percent = float(raw_change.get("percent"))
            except (TypeError, ValueError) as exc:
                raise ValueError("预测流入量增减比例必须是数字。") from exc
            if not math.isfinite(percent) or percent < -100 or percent > 1000 or abs(percent) < 1e-9:
                raise ValueError("预测流入量增减比例必须大于等于 -100%、小于等于 1000%，且不能为 0。")
            position_name = str(raw_change.get("position_name") or "").strip()
            if position_name and allowed_positions and not _any_position_matches(position_name, allowed_positions):
                raise ValueError("预测流入量变化的岗位必须在本次比较的岗位范围内。")
            changes.append(
                {
                    "type": change_type,
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                    "percent": round(percent, 4),
                    "position_name": position_name,
                }
            )
        normalized.append({"scenario_key": f"scenario_{scenario_index}", "changes": changes})
    return normalized


def _comparison_date(value: object, label: str) -> date:
    try:
        return date.fromisoformat(str(value or ""))
    except ValueError as exc:
        raise ValueError(f"{label}格式无效。") from exc


def _positive_int(value: object, label: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}选择无效。") from exc
    if parsed <= 0:
        raise ValueError(f"{label}选择无效。")
    return parsed


def apply_scenario(data, scenario: dict, base_scope_snapshot: dict) -> tuple[Any, dict, dict]:
    forecast_intervals = list(data.forecast_intervals)
    requests = list(data.requests)
    scope_snapshot = dict(base_scope_snapshot)
    applied = {"forecast_intervals": 0, "unavailable_days": 0, "cross_position_support": None}
    for change in scenario.get("changes") or []:
        change_type = str(change.get("type") or "")
        if change_type == "cross_position_support":
            enabled = bool(change.get("enabled"))
            scope_snapshot["backup_mode"] = "within_scope" if enabled and len(scope_snapshot.get("position_scope") or []) > 1 else "disabled"
            applied["cross_position_support"] = enabled
            continue
        start = date.fromisoformat(str(change["start_date"]))
        end = date.fromisoformat(str(change["end_date"]))
        if change_type == "employee_unavailable":
            day = start
            while day <= end:
                requests.append(
                    Request(
                        employee_id=int(change["employee_id"]),
                        request_date=day,
                        request_type="unavailable",
                        raw_value="仅用于本次人力方案试算",
                        source="staffing_comparison_overlay",
                    )
                )
                applied["unavailable_days"] += 1
                day += timedelta(days=1)
            continue
        percent = float(change["percent"])
        factor = 1 + percent / 100
        position_name = str(change.get("position_name") or "")
        changed_intervals = []
        for interval in forecast_intervals:
            matches = (
                start <= interval.date <= end
                and _any_position_matches(interval.position_name, scope_snapshot.get("position_scope") or [])
                and (not position_name or _positions_match(interval.position_name, position_name))
            )
            if not matches:
                changed_intervals.append(interval)
                continue
            changed_intervals.append(
                replace(interval, forecast_volume=round(max(0.0, float(interval.forecast_volume) * factor), 4))
            )
            applied["forecast_intervals"] += 1
        forecast_intervals = changed_intervals
    return replace(data, forecast_intervals=forecast_intervals, requests=requests), scope_snapshot, applied


def run_staffing_comparison(
    db: Database,
    cycle_id: int,
    scenarios: list[dict],
    expected_fingerprint: str,
    position_scope: list[str],
    progress_callback=None,
) -> dict:
    service = ScheduleService(db)

    def report(percent: int, message: str) -> None:
        if progress_callback:
            progress_callback(percent, message)

    report(3, "正在读取当前情况")
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        data, base_rows, scope_snapshot, current_fingerprint = load_source_snapshot(service, repo, cycle_id, position_scope)
        validation_data = service._scope_input(data, scope_snapshot, base_rows)
        normalized = normalize_scenarios(validation_data, scenarios, list(scope_snapshot.get("position_scope") or []))
        if current_fingerprint != expected_fingerprint:
            raise StaffingComparisonStaleError("数据已变化，请重新比较。")
        current = comparison_facts(service, repo, cycle_id, data, base_rows, base_rows, None)

    comparisons = [
        {
            "comparison_key": "current",
            "status": "succeeded",
            "summary": current_summary(current),
            **current,
        }
    ]
    baseline_issue_keys = set(current.pop("_required_issue_keys", []))
    total = len(normalized)
    for index, scenario in enumerate(normalized, start=1):
        start_percent = 8 + int(((index - 1) / total) * 86)
        end_percent = 8 + int((index / total) * 86)
        report(start_percent, f"正在计算第 {index}/{total} 个临时方案")
        scenario_data, scenario_scope, applied = apply_scenario(data, scenario, scope_snapshot)
        scoped_data = service._scope_input(scenario_data, scenario_scope, base_rows)

        def scenario_progress(percent: int, message: str) -> None:
            scaled = start_percent + int(max(0, min(100, percent)) * (end_percent - start_percent) / 100)
            report(scaled, f"第 {index}/{total} 个临时方案：{message}")

        try:
            result = service.scheduler.solve(scoped_data, progress_callback=scenario_progress)
        except Exception as exc:
            comparisons.append(
                {
                    "comparison_key": str(scenario["scenario_key"]),
                    "status": "failed",
                    "summary": "本次计算失败，没有改动任何正式数据。",
                    "remaining_gap": None,
                    "shortage_locations": [],
                    "changed_employee_count": None,
                    "new_required_issue_count": None,
                    "details": {"reason": str(exc), "applied_change_counts": applied},
                }
            )
            continue
        if result.status not in USEFUL_SOLVER_STATUSES:
            status = "incomplete" if result.status == "incomplete" else "no_feasible_result"
            summary = (
                "本次计算未完成，没有返回可比较结果。"
                if status == "incomplete"
                else "没有找到可比较的安排，当前数据不会改动。"
            )
            comparisons.append(
                {
                    "comparison_key": str(scenario["scenario_key"]),
                    "status": status,
                    "summary": summary,
                    "remaining_gap": None,
                    "shortage_locations": [],
                    "changed_employee_count": None,
                    "new_required_issue_count": None,
                    "details": {
                        "solver_status": result.status,
                        "termination_reason": result.termination_reason,
                        "reason": result.summary,
                        "applied_change_counts": applied,
                    },
                }
            )
            continue
        merged_rows = service._merge_scoped_schedule_rows(scenario_data, base_rows, list(result.assignments), scenario_scope)
        with db.session() as conn:
            facts = comparison_facts(
                service,
                ScheduleRepository(conn),
                cycle_id,
                scenario_data,
                merged_rows,
                base_rows,
                baseline_issue_keys,
            )
        facts["details"].update(
            {
                "solver_status": result.status,
                "termination_reason": result.termination_reason,
                "applied_change_counts": applied,
            }
        )
        facts.pop("_required_issue_keys", None)
        comparisons.append(
            {
                "comparison_key": str(scenario["scenario_key"]),
                "status": "succeeded",
                "summary": scenario_summary(current, facts),
                **facts,
            }
        )
        report(end_percent, f"第 {index}/{total} 个临时方案已完成")
    comparisons[0].pop("_required_issue_keys", None)
    report(100, "临时方案比较已完成")
    return {
        "overall_summary": overall_comparison_summary(comparisons),
        "comparisons": comparisons,
        "position_scope": list(scope_snapshot.get("position_scope") or []),
    }


def overall_comparison_summary(comparisons: list[dict]) -> str:
    """Build the server-owned, ordinary-language answer shown above the comparison facts."""
    available = [
        item
        for item in comparisons
        if item.get("status") == "succeeded" and isinstance(item.get("remaining_gap"), int)
    ]
    if not available:
        return "本次没有可比较的完整结果，请调整变化后重新比较。"

    smallest_gap = min(int(item["remaining_gap"]) for item in available)
    winners = [item for item in available if int(item["remaining_gap"]) == smallest_gap]

    def label(item: dict) -> str:
        key = str(item.get("comparison_key") or "")
        if key == "current":
            return "当前情况"
        if key.startswith("scenario_") and key.removeprefix("scenario_").isdigit():
            return f"临时方案{('一', '二')[min(1, max(0, int(key.removeprefix('scenario_')) - 1))]}"
        return "临时方案"

    labels = "和".join(label(item) for item in winners)
    successful_scenarios = [item for item in available if item.get("comparison_key") != "current"]
    if len(winners) == 1 and winners[0].get("comparison_key") == "current" and successful_scenarios:
        return f"当前情况的剩余缺口最少，为 {smallest_gap} 人次；临时变化没有减少缺口，请先检查缺人位置。"
    if len(winners) == 1:
        return f"{labels}的剩余缺口最少，为 {smallest_gap} 人次；下一步查看缺人位置和新增问题。"
    return f"{labels}的剩余缺口同为最少，都是 {smallest_gap} 人次；下一步比较安排变化和新增问题。"


def comparison_facts(
    service: ScheduleService,
    repo: ScheduleRepository,
    cycle_id: int,
    data,
    rows: list[dict],
    base_rows: list[dict],
    baseline_issue_keys: set[tuple] | None,
) -> dict:
    preview = _PreviewScheduleRepository(repo, rows)
    conflict_models = service._validate_current_schedule(preview, cycle_id, data)
    conflicts = [service._conflict_to_dict(item) for item in conflict_models]
    shift_by_id = {int(shift.id): shift for shift in data.shifts}
    shortages: list[dict] = []
    for item in conflicts:
        conflict_type = str(item.get("conflict_type") or "")
        if conflict_type not in {"demand_shortage", "forecast_capacity_shortage"}:
            continue
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        if conflict_type == "forecast_capacity_shortage":
            position_name = str(metadata.get("position_name") or "")
            cpd = repo.cpd_for_position(position_name)
            missing_volume = float(metadata.get("shortage") or 0)
            shortages.append(
                {
                    "date": item.get("date"),
                    "shift_id": None,
                    "shift_name": str(metadata.get("time_range") or "流入量时段"),
                    "position_name": position_name,
                    "missing": max(1, int(math.ceil(missing_volume / cpd))) if cpd > 0 else 1,
                }
            )
            continue
        shift = shift_by_id.get(int(item.get("shift_id") or 0))
        shortages.append(
            {
                "date": item.get("date"),
                "shift_id": item.get("shift_id"),
                "shift_name": str(shift.name if shift else ""),
                "position_name": str(metadata.get("position_name") or ""),
                "missing": int(metadata.get("shortage") or item.get("gap_count") or 0),
            }
        )
    issue_rows = [
        item
        for item in conflicts
        if item.get("severity") == "error"
        and item.get("conflict_type") not in {"demand_shortage", "forecast_capacity_shortage"}
    ]
    issue_keys = {_required_issue_key(item) for item in issue_rows}
    new_keys = set() if baseline_issue_keys is None else issue_keys - baseline_issue_keys
    new_issues = [
        {
            "conflict_type": item.get("conflict_type"),
            "date": item.get("date"),
            "shift_id": item.get("shift_id"),
            "employee_id": item.get("employee_id"),
            "message": item.get("message"),
            "suggestion": item.get("suggestion"),
        }
        for item in issue_rows
        if _required_issue_key(item) in new_keys
    ]
    changed_employees = sorted(_changed_employee_ids(base_rows, rows))
    return {
        "remaining_gap": sum(int(item["missing"]) for item in shortages),
        "shortage_locations": shortages,
        "changed_employee_count": len(changed_employees),
        "new_required_issue_count": len(new_issues),
        "details": {
            "changed_employee_ids": changed_employees,
            "new_required_issues": new_issues,
            "required_issue_count": len(issue_rows),
        },
        "_required_issue_keys": sorted(issue_keys, key=str),
    }


def _required_issue_key(item: dict) -> tuple:
    metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    return (
        str(item.get("conflict_type") or ""),
        str(item.get("date") or ""),
        int(item.get("shift_id") or 0),
        int(item.get("employee_id") or 0),
        str(metadata.get("rule") or ""),
    )


def _changed_employee_ids(before_rows: list[dict], after_rows: list[dict]) -> set[int]:
    def cells(rows: list[dict]) -> dict[tuple[int, str], tuple]:
        result = {}
        for row in rows:
            key = (int(row.get("employee_id") or 0), str(row.get("schedule_date") or "")[:10])
            result[key] = (
                int(row.get("shift_id") or 0),
                str(row.get("position_name") or ""),
                bool(int(row.get("is_backup") or 0)),
            )
        return result

    before = cells(before_rows)
    after = cells(after_rows)
    return {key[0] for key in set(before) | set(after) if before.get(key) != after.get(key) and key[0] > 0}


def current_summary(facts: dict) -> str:
    gap = int(facts.get("remaining_gap") or 0)
    issues = len(facts.get("_required_issue_keys") or [])
    if gap == 0 and issues == 0:
        return "当前安排没有剩余缺口，也没有其他必须处理的问题。"
    if gap:
        return f"当前安排还有 {gap} 人次缺口，可与临时变化后的结果直接比较。"
    return f"当前安排没有缺口，但还有 {issues} 个必须处理的问题。"


def scenario_summary(current: dict, scenario: dict) -> str:
    current_gap = int(current.get("remaining_gap") or 0)
    scenario_gap = int(scenario.get("remaining_gap") or 0)
    changed = int(scenario.get("changed_employee_count") or 0)
    issues = int(scenario.get("new_required_issue_count") or 0)
    delta = scenario_gap - current_gap
    if delta < 0:
        comparison = f"剩余缺口比当前少 {abs(delta)} 人次"
    elif delta > 0:
        comparison = f"剩余缺口比当前多 {delta} 人次"
    else:
        comparison = "剩余缺口与当前相同"
    return f"{comparison}，会调整 {changed} 人，并新增 {issues} 个必须处理的问题。"
