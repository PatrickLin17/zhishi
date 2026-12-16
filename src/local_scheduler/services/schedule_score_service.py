from __future__ import annotations

import json
from datetime import date
from typing import Any

from local_scheduler.models import Demand, Employee, Shift
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.repositories.schedule_repository import cycle_dates
from local_scheduler.rules import rule_enabled
from local_scheduler.solver import ScheduleInput
from local_scheduler.solver.scheduler import _positions_match, _shift_overlaps_forecast


def _to_date(value: object) -> date | None:
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _percent(numerator: float, denominator: float) -> float:
    if denominator <= 0:
        return 100.0
    return round(max(0.0, min(100.0, numerator / denominator * 100)), 1)


def _clamp_score(value: float) -> int:
    return max(0, min(100, int(round(value))))


def _truthy(value: object) -> bool:
    return value in (1, True, "1", "是", "Y", "y", "true", "True", "yes", "Yes")


def _parse_metadata(row: dict) -> dict:
    raw = row.get("metadata") if "metadata" in row else row.get("metadata_json")
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(str(raw or "{}"))
    except json.JSONDecodeError:
        parsed = {}
    return parsed if isinstance(parsed, dict) else {}


class ScheduleScoreService:
    def build(self, repo: ScheduleRepository, data: ScheduleInput, cycle_id: int) -> dict:
        schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        conflict_rows = [dict(row) for row in repo.list_conflict_rows(cycle_id)]
        rest_debt_rows = [dict(row) for row in repo.list_rest_debt_rows(cycle_id)]
        open_rest_debt_by_employee = repo.open_rest_debt_detail_counts(cycle_id)
        ledger_rows = [dict(row) for row in repo.list_fairness_ledger_rows(cycle_id)]
        days = cycle_dates(data.cycle)
        active_employees = [employee for employee in data.employees if employee.status == "active"]
        active_ids = {employee.id for employee in active_employees}
        active_ledger_rows = [row for row in ledger_rows if int(row["employee_id"]) in active_ids]
        employees = {employee.id: employee for employee in data.employees}
        shifts = {shift.id: shift for shift in data.shifts}
        assigned = self._assigned_index(schedule_rows)
        continuity = self._shift_continuity(data, schedule_rows, shifts)

        coverage = self._coverage(data, schedule_rows, shifts)
        staffing_metrics = self._staffing_metrics(data, schedule_rows, shifts)
        request_stats = self._request_satisfaction(data, assigned, schedule_rows) if rule_enabled(data.rules, "S01") else {
            "request_total_count": 0,
            "request_satisfied_count": 0,
            "request_satisfaction_rate": 100.0,
            "unmet_requests": [],
        }
        if active_ledger_rows and rule_enabled(data.rules, "S01"):
            request_total = sum(int(row.get("request_total") or 0) for row in active_ledger_rows)
            request_satisfied = sum(int(row.get("request_satisfied") or 0) for row in active_ledger_rows)
            request_stats = {
                **request_stats,
                "request_total_count": request_total,
                "request_satisfied_count": request_satisfied,
                "request_satisfaction_rate": _percent(request_satisfied, request_total),
            }
        rest_stats = self._rest_target_completion(rest_debt_rows) if rule_enabled(data.rules, "H04") else {
            "expected_rest_days": 0,
            "actual_rest_days": 0,
            "rest_target_completion_rate": 100.0,
        }
        fairness = self._fairness_from_ledger(active_employees, active_ledger_rows) if active_ledger_rows else self._fairness(active_employees, shifts, schedule_rows)
        backup = self._backup_usage_from_ledger(active_employees, active_ledger_rows) if active_ledger_rows else self._backup_usage(active_employees, schedule_rows)
        if open_rest_debt_by_employee:
            rest_debt_employee_count = len({employee_id for employee_id, count in open_rest_debt_by_employee.items() if employee_id in active_ids and count > 0})
        elif active_ledger_rows:
            rest_debt_employee_count = len({int(row["employee_id"]) for row in active_ledger_rows if int(row.get("rest_debt_delta") or 0) > 0})
        else:
            rest_debt_employee_count = len(
                {
                    int(row["employee_id"])
                    for row in rest_debt_rows
                    if float(row.get("owed_rest_days") or 0) > 0
                }
            )
        hard_conflict_count = sum(1 for row in conflict_rows if row.get("severity") == "error")
        soft_conflict_count = len(conflict_rows) - hard_conflict_count
        cross_cycle_fairness = self._cross_cycle_fairness(repo, cycle_id, active_ids)

        breakdown = self._score_breakdown(
            rules=data.rules,
            coverage_score=coverage["coverage_score"],
            hard_conflict_count=hard_conflict_count,
            soft_conflict_count=soft_conflict_count,
            staffing_gap_count=coverage["staffing_gap_count"],
            request_satisfaction_rate=request_stats["request_satisfaction_rate"],
            rest_target_completion_rate=rest_stats["rest_target_completion_rate"],
            weekend_fairness_gap=fairness["weekend_fairness_gap"],
            night_shift_fairness_gap=fairness["night_shift_fairness_gap"],
            backup_usage_count=backup["backup_usage_count"],
            active_employee_count=len(active_employees),
            backup_fairness_gap=backup["backup_fairness_gap"],
            rest_debt_employee_count=rest_debt_employee_count,
            shift_continuity_switch_count=continuity["switch_count"],
        )
        overall_score = _clamp_score(100 - sum(float(item["deduction"]) for item in breakdown))

        worst = self._worst_rankings(
            employees=employees,
            shifts=shifts,
            schedule_rows=schedule_rows,
            conflict_rows=conflict_rows,
            staffing_gaps=coverage["staffing_gaps"],
            request_failures=request_stats["unmet_requests"],
            open_rest_debt_by_employee=open_rest_debt_by_employee,
            rest_debt_rows=rest_debt_rows,
            weekend_counts=fairness["weekend_counts"],
            night_counts=fairness["night_shift_counts"],
            ledger_rows=active_ledger_rows,
        )
        summary = self._summary(
            overall_score,
            coverage["coverage_score"],
            hard_conflict_count,
            soft_conflict_count,
            coverage["staffing_gap_count"],
            request_stats["request_satisfaction_rate"],
            rest_stats["rest_target_completion_rate"],
            fairness["weekend_fairness_gap"],
            fairness["night_shift_fairness_gap"],
            backup["backup_usage_count"],
            rest_debt_employee_count,
            staffing_metrics,
            continuity["switch_count"],
            rules=data.rules,
        )
        actions = self._actions(
            hard_conflict_count,
            coverage["staffing_gap_count"],
            request_stats["request_satisfaction_rate"],
            rest_stats["rest_target_completion_rate"],
            fairness["weekend_fairness_gap"],
            fairness["night_shift_fairness_gap"],
            backup["backup_usage_count"],
            backup["backup_fairness_gap"],
            rest_debt_employee_count,
            staffing_metrics,
            continuity["switch_count"],
            rules=data.rules,
        )

        return {
            "cycle_id": cycle_id,
            "cycle_name": data.cycle.name,
            "generated_at": None,
            "rule_template": dict(data.rule_template or {}),
            "staffing_policy": dict(data.staffing_policy or {}),
            "overall_score": overall_score,
            "coverage_score": coverage["coverage_score"],
            "hard_conflict_count": hard_conflict_count,
            "soft_conflict_count": soft_conflict_count,
            "staffing_gap_count": coverage["staffing_gap_count"],
            "request_satisfaction_rate": request_stats["request_satisfaction_rate"],
            "rest_target_completion_rate": rest_stats["rest_target_completion_rate"],
            "weekend_fairness_gap": fairness["weekend_fairness_gap"],
            "night_shift_fairness_gap": fairness["night_shift_fairness_gap"],
            "backup_usage_count": backup["backup_usage_count"],
            "backup_usage_by_employee": backup["backup_usage_by_employee"],
            "rest_debt_employee_count": rest_debt_employee_count,
            "shift_continuity_switch_count": continuity["switch_count"],
            "shift_continuity_opportunity_count": continuity["opportunity_count"],
            "buffer_staff_requested": staffing_metrics["buffer_staff_requested"],
            "buffer_staff_planned": staffing_metrics["buffer_staff_planned"],
            "buffer_staff_actual": staffing_metrics["buffer_staff_actual"],
            "buffer_staff_unmet": staffing_metrics["buffer_staff_unmet"],
            "scheduled_paid_hours": staffing_metrics["scheduled_paid_hours"],
            "scheduled_assignment_count": staffing_metrics["scheduled_assignment_count"],
            "worst_employees_top10": worst["employees"],
            "worst_dates_top10": worst["dates"],
            "worst_position_shift_top10": worst["position_shifts"],
            "score_breakdown": breakdown,
            "human_readable_summary": summary,
            "recommended_next_actions": actions,
            "calculation_notes": self._calculation_notes(),
            "metrics": {
                "active_employee_count": len(active_employees),
                "scheduled_assignment_count": sum(1 for row in schedule_rows if row.get("shift_id") is not None),
                "demand_gap_count": coverage["demand_gap_count"],
                "forecast_gap_count": coverage["forecast_gap_count"],
                "request_total_count": request_stats["request_total_count"],
                "request_satisfied_count": request_stats["request_satisfied_count"],
                "expected_rest_days": rest_stats["expected_rest_days"],
                "actual_rest_days": rest_stats["actual_rest_days"],
                "weekend_counts": fairness["weekend_counts"],
                "night_shift_counts": fairness["night_shift_counts"],
                "backup_counts": backup["backup_counts"],
                "fairness_ledger_rows": [
                    {
                        "employee_id": int(row["employee_id"]),
                        "employee_name": row.get("employee_name") or "",
                        "burden_score": float(row.get("burden_score") or 0),
                        "fairness_score": int(row.get("fairness_score") or 0),
                        "rest_debt_cumulative": int(row.get("rest_debt_cumulative") or 0),
                    }
                    for row in active_ledger_rows
                ],
                "cross_cycle_fairness": cross_cycle_fairness,
                "staffing_gaps": coverage["staffing_gaps"],
                "unmet_requests": request_stats["unmet_requests"],
                "shift_continuity_switches": continuity["switches"],
                **staffing_metrics,
            },
        }

    def _shift_continuity(self, data: ScheduleInput, schedule_rows: list[dict], shifts: dict[int, Shift]) -> dict:
        explicit_dates = {
            (int(request.employee_id), request.request_date)
            for request in data.requests
            if request.employee_id is not None
            and request.request_type in {"prefer", "avoid", "only"}
            and request.target_shift_id is not None
        }
        by_employee: dict[int, list[tuple[date, str, str, str]]] = {}
        for row in schedule_rows:
            shift_id = row.get("shift_id")
            day = _to_date(row.get("schedule_date") or row.get("date"))
            if shift_id in (None, "") or day is None:
                continue
            shift = shifts.get(int(shift_id))
            if shift is None:
                continue
            by_employee.setdefault(int(row["employee_id"]), []).append(
                (day, str(shift.start_time or "")[:5], str(shift.end_time or "")[:5], shift.name)
            )
        latest_previous = {}
        for fact in data.previous_schedule_facts:
            current = latest_previous.get(fact.employee_id)
            if current is None or fact.schedule_date > current.schedule_date:
                latest_previous[fact.employee_id] = fact
        for fact in latest_previous.values():
            by_employee.setdefault(int(fact.employee_id), []).append(
                (
                    fact.schedule_date,
                    str(fact.start_time or "")[:5],
                    str(fact.end_time or "")[:5],
                    fact.shift_name or fact.shift_code,
                )
            )

        switches: list[dict] = []
        opportunity_count = 0
        for employee_id, assignments in by_employee.items():
            unique = {item[0]: item for item in assignments}
            ordered = [unique[day] for day in sorted(unique)]
            for previous, current in zip(ordered, ordered[1:]):
                gap = (current[0] - previous[0]).days
                if gap not in (1, 2):
                    continue
                if (employee_id, previous[0]) in explicit_dates or (employee_id, current[0]) in explicit_dates:
                    continue
                opportunity_count += 1
                if previous[1:3] == current[1:3]:
                    continue
                switches.append(
                    {
                        "employee_id": employee_id,
                        "from_date": previous[0].isoformat(),
                        "to_date": current[0].isoformat(),
                        "from_shift": previous[3],
                        "to_shift": current[3],
                        "complete_rest_days": gap - 1,
                    }
                )
        return {"switch_count": len(switches), "opportunity_count": opportunity_count, "switches": switches}

    def _staffing_metrics(
        self,
        data: ScheduleInput,
        schedule_rows: list[dict],
        shifts: dict[int, Shift],
    ) -> dict:
        """Return staffing targets plus transparent work-volume metrics."""
        policy = dict(data.staffing_policy or {})
        holiday_names: dict[str, str] = {}
        for raw in policy.get("holidays") or []:
            if not isinstance(raw, dict):
                continue
            day = str(raw.get("holiday_date") or raw.get("date") or "").strip()[:10]
            if not day or str(raw.get("day_type") or "holiday") != "holiday":
                continue
            holiday_names[day] = str(raw.get("name") or raw.get("holiday_name") or "")

        base_staff_target = 0
        buffer_staff_requested = 0
        buffer_staff_planned = 0
        buffer_staff_actual = 0
        buffer_staff_unmet = 0
        for demand in data.demands:
            base = max(0, int(demand.minimum_staff or 0))
            requested = max(0, int(demand.buffer_staff or 0))
            planned = max(0, int(demand.planned_buffer_staff or 0))
            actual = self._actual_for_demand(demand, schedule_rows, shifts)
            actual_extra = min(planned, max(0, actual - base))
            base_staff_target += base
            buffer_staff_requested += requested
            buffer_staff_planned += planned
            buffer_staff_actual += actual_extra
            buffer_staff_unmet += max(0, planned - actual_extra)
        scheduled_paid_hours = 0.0
        scheduled_assignment_count = 0
        holiday_assignment_count = 0
        for row in schedule_rows:
            shift_id = row.get("shift_id")
            try:
                shift = shifts.get(int(shift_id)) if shift_id is not None else None
            except (TypeError, ValueError):
                shift = None
            if not shift:
                continue
            day = str(row.get("schedule_date") or "")[:10]
            scheduled_paid_hours += float(shift.paid_hours or 0)
            scheduled_assignment_count += 1
            if day in holiday_names:
                holiday_assignment_count += 1

        strategy = str(policy.get("strategy") or "balanced")
        strategy_labels = {
            "cost_control": "成本控制",
            "balanced": "平衡",
            "service_guarantee": "服务保障",
        }
        return {
            "staffing_strategy": strategy,
            "staffing_strategy_label": str(policy.get("strategy_label") or strategy_labels.get(strategy, "平衡")),
            "base_staff_target": base_staff_target,
            "buffer_staff_requested": buffer_staff_requested,
            "buffer_staff_planned": buffer_staff_planned,
            "buffer_staff_actual": buffer_staff_actual,
            "buffer_staff_unmet": buffer_staff_unmet,
            "scheduled_paid_hours": round(scheduled_paid_hours, 2),
            "scheduled_assignment_count": scheduled_assignment_count,
            "holiday_assignment_count": holiday_assignment_count,
            "holiday_count": len(holiday_names),
            "holiday_names": holiday_names,
        }

    def _assigned_index(self, schedule_rows: list[dict]) -> dict[tuple[int, date], dict]:
        result: dict[tuple[int, date], dict] = {}
        for row in schedule_rows:
            day = _to_date(row.get("schedule_date"))
            if day is None or row.get("shift_id") is None:
                continue
            result[(int(row["employee_id"]), day)] = row
        return result

    def _coverage(self, data: ScheduleInput, schedule_rows: list[dict], shifts: dict[int, Shift]) -> dict:
        demand_expected = 0
        demand_filled = 0
        staffing_gaps: list[dict] = []
        for demand in data.demands:
            expected = max(0, int(demand.minimum_staff or 0))
            if expected <= 0 and demand.maximum_staff is None:
                continue
            actual = self._actual_for_demand(demand, schedule_rows, shifts)
            demand_expected += expected
            demand_filled += min(actual, expected)
            shortage = max(0, expected - actual)
            if shortage:
                shift = shifts.get(demand.shift_id)
                staffing_gaps.append(
                    {
                        "kind": "minimum_staff",
                        "date": demand.date.isoformat(),
                        "shift_id": demand.shift_id,
                        "shift_name": shift.name if shift else "",
                        "position_name": demand.position_name or (shift.position_name if shift else ""),
                        "expected": expected,
                        "actual": actual,
                        "shortage": shortage,
                        "description": "岗位班次最低人数未满足。",
                    }
                )

        forecast_expected = 0.0
        forecast_filled = 0.0
        forecast_gap_count = 0
        if rule_enabled(data.rules, "H01"):
            for interval in data.forecast_intervals:
                actual_capacity = self._actual_capacity(data, interval, schedule_rows, shifts)
                expected_volume = max(0.0, float(interval.forecast_volume or 0))
                forecast_expected += expected_volume
                forecast_filled += min(actual_capacity, expected_volume)
                shortage = max(0.0, expected_volume - actual_capacity)
                if shortage > 0.0001:
                    forecast_gap_count += 1
                    staffing_gaps.append(
                        {
                            "kind": "forecast_capacity",
                            "date": interval.date.isoformat(),
                            "shift_id": None,
                            "shift_name": f"{interval.start_minute // 60:02d}:{interval.start_minute % 60:02d}-{interval.end_minute // 60:02d}:{interval.end_minute % 60:02d}",
                            "position_name": interval.position_name,
                            "expected": round(expected_volume, 2),
                            "actual": round(actual_capacity, 2),
                            "shortage": round(shortage, 2),
                            "description": "预测流入量对应产能未满足。",
                        }
                    )

        demand_score = _percent(demand_filled, demand_expected)
        forecast_score = _percent(forecast_filled, forecast_expected)
        if forecast_expected > 0 and demand_expected > 0:
            coverage_score = _clamp_score(demand_score * 0.7 + forecast_score * 0.3)
        elif forecast_expected > 0:
            coverage_score = _clamp_score(forecast_score)
        else:
            coverage_score = _clamp_score(demand_score)
        demand_gap_count = sum(1 for row in staffing_gaps if row["kind"] == "minimum_staff")
        return {
            "coverage_score": coverage_score,
            "staffing_gap_count": len(staffing_gaps),
            "demand_gap_count": demand_gap_count,
            "forecast_gap_count": forecast_gap_count,
            "staffing_gaps": staffing_gaps,
        }

    def _actual_for_demand(self, demand: Demand, schedule_rows: list[dict], shifts: dict[int, Shift]) -> int:
        shift = shifts.get(demand.shift_id)
        target_position = demand.position_name or (shift.position_name if shift else "")
        actual = 0
        for row in schedule_rows:
            if str(row.get("schedule_date")) != demand.date.isoformat():
                continue
            if row.get("shift_id") != demand.shift_id:
                continue
            if target_position and not _positions_match(str(row.get("position_name") or ""), target_position):
                continue
            actual += 1
        return actual

    def _actual_capacity(self, data: ScheduleInput, interval: Any, schedule_rows: list[dict], shifts: dict[int, Shift]) -> float:
        capacity = 0.0
        for row in schedule_rows:
            if str(row.get("schedule_date")) != interval.date.isoformat() or row.get("shift_id") is None:
                continue
            shift = shifts.get(int(row["shift_id"]))
            if not shift or not _shift_overlaps_forecast(shift, interval.start_minute, interval.end_minute):
                continue
            position_name = str(row.get("position_name") or "")
            if interval.position_name and not _positions_match(position_name, interval.position_name):
                continue
            capacity += data.cpd_by_assignment.get((int(row["employee_id"]), position_name, interval.date), 0)
        return capacity

    def _request_satisfaction(self, data: ScheduleInput, assigned: dict[tuple[int, date], dict], schedule_rows: list[dict]) -> dict:
        total = 0
        satisfied = 0
        unmet: list[dict] = []
        rows_by_employee: dict[int, list[dict]] = {}
        for row in schedule_rows:
            if row.get("shift_id") is not None:
                rows_by_employee.setdefault(int(row["employee_id"]), []).append(row)

        for request in data.requests:
            if request.employee_id is None:
                continue
            employee = next((item for item in data.employees if item.id == request.employee_id), None)
            if employee is None:
                continue
            total += 1
            key = (request.employee_id, request.request_date)
            row = assigned.get(key)
            ok = True
            reason = ""
            if request.request_type in {"leave", "training", "unavailable", "rest_prefer"}:
                ok = row is None
                reason = "希望休息/不可排当天仍被排班。"
            elif request.request_type == "must_work":
                ok = row is not None
                reason = "希望上班当天未排班。"
            elif request.request_type == "prefer" and request.target_shift_id:
                ok = bool(row and int(row["shift_id"]) == int(request.target_shift_id))
                reason = "偏好班次未满足。"
            elif request.request_type == "avoid" and request.target_shift_id:
                ok = not (row and int(row["shift_id"]) == int(request.target_shift_id))
                reason = "被排到希望避免的班次。"
            elif request.request_type == "only" and request.target_shift_id:
                ok = not row or int(row["shift_id"]) == int(request.target_shift_id)
                reason = "被改排到指定班次之外的班次。"
            elif request.request_type == "lastday":
                ok = not any(
                    (_to_date(item.get("schedule_date")) or request.request_date) > request.request_date
                    for item in rows_by_employee.get(request.employee_id, [])
                )
                reason = "lastday 之后仍有排班。"
            else:
                total -= 1
                continue
            if ok:
                satisfied += 1
            else:
                unmet.append(
                    {
                        "employee_id": request.employee_id,
                        "employee_name": employee.name,
                        "date": request.request_date.isoformat(),
                        "request_type": request.request_type,
                        "reason": reason,
                    }
                )
        return {
            "request_total_count": total,
            "request_satisfied_count": satisfied,
            "request_satisfaction_rate": _percent(satisfied, total),
            "unmet_requests": unmet,
        }

    def _rest_target_completion(self, rest_debt_rows: list[dict]) -> dict:
        expected = sum(float(row.get("expected_rest_days") or 0) for row in rest_debt_rows)
        actual = sum(float(row.get("actual_rest_days") or 0) for row in rest_debt_rows)
        return {
            "expected_rest_days": expected,
            "actual_rest_days": actual,
            "rest_target_completion_rate": _percent(actual, expected),
        }

    def _fairness(self, active_employees: list[Employee], shifts: dict[int, Shift], schedule_rows: list[dict]) -> dict:
        weekend_counts = {employee.id: 0 for employee in active_employees}
        night_counts = {employee.id: 0 for employee in active_employees}
        active_ids = set(weekend_counts)
        for row in schedule_rows:
            employee_id = int(row["employee_id"])
            if employee_id not in active_ids or row.get("shift_id") is None:
                continue
            day = _to_date(row.get("schedule_date"))
            if day and day.weekday() >= 5:
                weekend_counts[employee_id] += 1
            shift = shifts.get(int(row["shift_id"]))
            if shift and shift.is_night:
                night_counts[employee_id] += 1
        return {
            "weekend_fairness_gap": self._gap(weekend_counts),
            "night_shift_fairness_gap": self._gap(night_counts),
            "weekend_counts": weekend_counts,
            "night_shift_counts": night_counts,
        }

    def _fairness_from_ledger(self, active_employees: list[Employee], ledger_rows: list[dict]) -> dict:
        weekend_counts = {employee.id: 0 for employee in active_employees}
        night_counts = {employee.id: 0 for employee in active_employees}
        for row in ledger_rows:
            employee_id = int(row["employee_id"])
            if employee_id not in weekend_counts:
                continue
            weekend_counts[employee_id] = int(row.get("weekend_work_days") or 0)
            night_counts[employee_id] = int(row.get("night_shift_count") or 0)
        return {
            "weekend_fairness_gap": self._gap(weekend_counts),
            "night_shift_fairness_gap": self._gap(night_counts),
            "weekend_counts": weekend_counts,
            "night_shift_counts": night_counts,
        }

    def _backup_usage(self, active_employees: list[Employee], schedule_rows: list[dict]) -> dict:
        counts = {employee.id: 0 for employee in active_employees}
        names = {employee.id: employee.name for employee in active_employees}
        for row in schedule_rows:
            employee_id = int(row["employee_id"])
            if employee_id in counts and _truthy(row.get("is_backup")):
                counts[employee_id] += 1
        by_employee = [
            {"employee_id": employee_id, "employee_name": names.get(employee_id, ""), "backup_count": count}
            for employee_id, count in sorted(counts.items(), key=lambda item: (-item[1], names.get(item[0], "")))
            if count > 0
        ]
        return {
            "backup_usage_count": sum(counts.values()),
            "backup_usage_by_employee": by_employee,
            "backup_fairness_gap": self._gap(counts),
            "backup_counts": counts,
        }

    def _backup_usage_from_ledger(self, active_employees: list[Employee], ledger_rows: list[dict]) -> dict:
        counts = {employee.id: 0 for employee in active_employees}
        names = {employee.id: employee.name for employee in active_employees}
        for row in ledger_rows:
            employee_id = int(row["employee_id"])
            if employee_id in counts:
                counts[employee_id] = int(row.get("backup_assignment_count") or 0)
        by_employee = [
            {"employee_id": employee_id, "employee_name": names.get(employee_id, ""), "backup_count": count}
            for employee_id, count in sorted(counts.items(), key=lambda item: (-item[1], names.get(item[0], "")))
            if count > 0
        ]
        return {
            "backup_usage_count": sum(counts.values()),
            "backup_usage_by_employee": by_employee,
            "backup_fairness_gap": self._gap(counts),
            "backup_counts": counts,
        }

    def _cross_cycle_fairness(self, repo: ScheduleRepository, cycle_id: int, active_ids: set[int]) -> dict:
        rows = [
            dict(row)
            for row in repo.list_fairness_ledger_rows(through_cycle_id=cycle_id, include_inactive=False)
            if int(row["employee_id"]) in active_ids
        ]
        if not rows:
            return {"employee_count": 0, "top_burden": []}
        grouped: dict[int, dict] = {}
        for row in rows:
            employee_id = int(row["employee_id"])
            item = grouped.setdefault(
                employee_id,
                {
                    "employee_id": employee_id,
                    "employee_name": row.get("employee_name") or "",
                    "cycle_count": 0,
                    "weekend_work_days": 0,
                    "night_shift_count": 0,
                    "backup_assignment_count": 0,
                    "rest_debt_cumulative": 0,
                    "burden_score": 0.0,
                    "fairness_score": 100,
                },
            )
            item["cycle_count"] += 1
            item["weekend_work_days"] += int(row.get("weekend_work_days") or 0)
            item["night_shift_count"] += int(row.get("night_shift_count") or 0)
            item["backup_assignment_count"] += int(row.get("backup_assignment_count") or 0)
            item["rest_debt_cumulative"] = int(row.get("rest_debt_cumulative") or item["rest_debt_cumulative"])
            item["burden_score"] = round(float(item["burden_score"]) + float(row.get("burden_score") or 0), 2)
        for item in grouped.values():
            average_burden = float(item["burden_score"]) / max(1, int(item["cycle_count"]))
            item["fairness_score"] = max(0, min(100, int(round(100 - average_burden))))
        top = sorted(grouped.values(), key=lambda item: (-float(item["burden_score"]), str(item["employee_name"])))[:10]
        return {
            "employee_count": len(grouped),
            "top_burden": top,
        }

    def _gap(self, counts: dict[int, int]) -> int:
        if not counts:
            return 0
        values = list(counts.values())
        return int(max(values) - min(values))

    def _score_breakdown(
        self,
        *,
        rules: dict,
        coverage_score: int,
        hard_conflict_count: int,
        soft_conflict_count: int,
        staffing_gap_count: int,
        request_satisfaction_rate: float,
        rest_target_completion_rate: float,
        weekend_fairness_gap: int,
        night_shift_fairness_gap: int,
        backup_usage_count: int,
        active_employee_count: int,
        backup_fairness_gap: int,
        rest_debt_employee_count: int,
        shift_continuity_switch_count: int,
    ) -> list[dict]:
        backup_excess = max(0, backup_usage_count - active_employee_count)
        items = [
            ("coverage", 35, round((100 - coverage_score) * 0.35, 2), coverage_score, "覆盖分每少 1 分扣 0.35，总扣分最多 35。", "岗位最低人数与预测产能覆盖情况。"),
            ("hard_conflicts", 35, min(35, hard_conflict_count * 12), hard_conflict_count, "每条强冲突扣 12 分，最多扣 35。", "强冲突通常代表必须处理的硬风险。"),
            ("soft_conflicts", 15, min(15, soft_conflict_count * 3), soft_conflict_count, "每条弱冲突扣 3 分，最多扣 15。", "弱冲突代表体验、公平或偏好未完全满足。"),
            ("staffing_gaps", 20, min(20, staffing_gap_count * 5), staffing_gap_count, "每个 staffing gap 扣 5 分，最多扣 20。", "最低人数缺口与预测产能缺口。"),
            ("requests", 10, round((100 - request_satisfaction_rate) * 0.1, 2), request_satisfaction_rate, "需求满足率每少 1 个百分点扣 0.1 分。", "个人请假、休息、上班、偏好和避免班次满足情况。"),
            ("rest_target", 10, round((100 - rest_target_completion_rate) * 0.1, 2), rest_target_completion_rate, "休息目标完成率每少 1 个百分点扣 0.1 分。", "应休天数与实际休息天数的完成情况。"),
            ("weekend_fairness", 8, min(8, max(0, weekend_fairness_gap - 1) * 4), weekend_fairness_gap, "周末班差异超过 1 天后，每多 1 天扣 4 分。", "员工之间周末工作天数 max-min。"),
            ("night_shift_fairness", 8, min(8, max(0, night_shift_fairness_gap - 1) * 4), night_shift_fairness_gap, "晚班差异超过 1 次后，每多 1 次扣 4 分。", "员工之间夜班次数 max-min。"),
            ("backup_usage", 8, min(8, backup_excess * 2 + max(0, backup_fairness_gap - 1) * 3), backup_usage_count, "Backup 总次数超过在职人数后扣分；Backup 分布差异超过 1 次也扣分。", "支援岗位使用频率和分布。"),
            ("rest_debt", 6, min(6, rest_debt_employee_count * 2), rest_debt_employee_count, "每名存在欠休的员工扣 2 分，最多扣 6。", "本周期仍有欠休记录的员工数。"),
            ("shift_continuity", 8, min(8, shift_continuity_switch_count * 2), shift_continuity_switch_count, "少于 2 个完整休息日时每次班次时段切换扣 2 分，最多扣 8。", "同一员工短期内在不同班次时段之间切换的次数；明确班次需求不计。"),
        ]
        enabled_components = {
            "requests": rule_enabled(rules, "S01"),
            "rest_target": rule_enabled(rules, "H04"),
            "weekend_fairness": rule_enabled(rules, "S08"),
            "night_shift_fairness": rule_enabled(rules, "S09"),
            "backup_usage": rule_enabled(rules, "S10"),
            "rest_debt": rule_enabled(rules, "H04"),
            "shift_continuity": rule_enabled(rules, "S11"),
        }
        return [
            {
                "component": component,
                "weight": weight,
                "value": value,
                "deduction": round(float(deduction), 2),
                "formula": formula,
                "description": description,
            }
            for component, weight, deduction, value, formula, description in items
            if enabled_components.get(component, True)
            and (deduction > 0 or component in {"coverage", "hard_conflicts", "soft_conflicts", "staffing_gaps"})
        ]

    def _worst_rankings(
        self,
        *,
        employees: dict[int, Employee],
        shifts: dict[int, Shift],
        schedule_rows: list[dict],
        conflict_rows: list[dict],
        staffing_gaps: list[dict],
        request_failures: list[dict],
        open_rest_debt_by_employee: dict[int, int],
        rest_debt_rows: list[dict],
        weekend_counts: dict[int, int],
        night_counts: dict[int, int],
        ledger_rows: list[dict] | None = None,
    ) -> dict:
        employee_scores: dict[str, dict] = {}
        date_scores: dict[str, dict] = {}
        position_shift_scores: dict[str, dict] = {}

        def add(bucket: dict[str, dict], key: str, label: str, score: float, reason: str, metrics: dict | None = None) -> None:
            if not key:
                return
            item = bucket.setdefault(key, {"label": label, "score": 0.0, "reasons": [], "metrics": {}})
            item["score"] += score
            if reason and reason not in item["reasons"]:
                item["reasons"].append(reason)
            if metrics:
                item["metrics"].update(metrics)

        for row in conflict_rows:
            metadata = _parse_metadata(row)
            severity = row.get("severity")
            impact = 10 if severity == "error" else 3
            reason = str(row.get("message") or row.get("conflict_type") or "")
            employee_id = row.get("employee_id")
            if employee_id not in (None, ""):
                employee = employees.get(int(employee_id))
                add(employee_scores, str(employee_id), employee.name if employee else str(employee_id), impact, reason)
            day = str(row.get("conflict_date") or "")
            add(date_scores, day, day, impact, reason)
            shift_id = row.get("shift_id")
            if shift_id not in (None, ""):
                shift = shifts.get(int(shift_id))
                label = f"{metadata.get('position_name') or ''} / {shift.name if shift else shift_id}".strip(" /")
                add(position_shift_scores, f"{metadata.get('position_name') or ''}:{shift_id}", label, impact, reason)

        for gap in staffing_gaps:
            score = float(gap.get("shortage") or 0) * 8
            reason = gap.get("description") or "staffing gap"
            day = str(gap.get("date") or "")
            add(date_scores, day, day, score, reason, {"shortage": gap.get("shortage")})
            key = f"{gap.get('position_name') or ''}:{gap.get('shift_id') or gap.get('shift_name') or ''}"
            label = f"{gap.get('position_name') or '未指定岗位'} / {gap.get('shift_name') or '预测时段'}"
            add(position_shift_scores, key, label, score, reason, {"shortage": gap.get("shortage")})

        for failure in request_failures:
            employee_id = int(failure["employee_id"])
            employee = employees.get(employee_id)
            add(employee_scores, str(employee_id), employee.name if employee else str(employee_id), 5, failure["reason"])
            add(date_scores, str(failure.get("date") or ""), str(failure.get("date") or ""), 5, failure["reason"])

        debt_counts = dict(open_rest_debt_by_employee)
        if not debt_counts:
            for row in rest_debt_rows:
                owed = int(float(row.get("owed_rest_days") or 0))
                if owed <= 0:
                    continue
                employee_id = int(row["employee_id"])
                debt_counts[employee_id] = debt_counts.get(employee_id, 0) + owed
        for employee_id, owed in debt_counts.items():
            if owed <= 0:
                continue
            employee = employees.get(employee_id)
            add(employee_scores, str(employee_id), employee.name if employee else str(employee_id), owed * 4, "存在欠休。", {"owed_rest_days": owed})

        if weekend_counts:
            min_weekend = min(weekend_counts.values())
            for employee_id, count in weekend_counts.items():
                if count > min_weekend + 1:
                    employee = employees.get(employee_id)
                    add(employee_scores, str(employee_id), employee.name if employee else str(employee_id), (count - min_weekend) * 2, "周末班偏多。", {"weekend_shifts": count})
        if night_counts:
            min_night = min(night_counts.values())
            for employee_id, count in night_counts.items():
                if count > min_night + 1:
                    employee = employees.get(employee_id)
                    add(employee_scores, str(employee_id), employee.name if employee else str(employee_id), (count - min_night) * 2, "晚班偏多。", {"night_shifts": count})

        for row in schedule_rows:
            if not _truthy(row.get("is_backup")):
                continue
            employee_id = int(row["employee_id"])
            employee = employees.get(employee_id)
            add(employee_scores, str(employee_id), employee.name if employee else str(employee_id), 1, "使用 Backup 支援。")

        for row in ledger_rows or []:
            burden = float(row.get("burden_score") or 0)
            if burden <= 0:
                continue
            employee_id = int(row["employee_id"])
            employee = employees.get(employee_id)
            add(
                employee_scores,
                str(employee_id),
                employee.name if employee else str(row.get("employee_name") or employee_id),
                min(12, burden),
                "跨周期公平账本负担偏高。",
                {
                    "burden_score": round(burden, 2),
                    "fairness_score": int(row.get("fairness_score") or 0),
                    "rest_debt_cumulative": int(row.get("rest_debt_cumulative") or 0),
                },
            )

        return {
            "employees": self._top10(employee_scores),
            "dates": self._top10(date_scores),
            "position_shifts": self._top10(position_shift_scores),
        }

    def _top10(self, bucket: dict[str, dict]) -> list[dict]:
        rows = []
        for key, item in bucket.items():
            rows.append(
                {
                    "key": key,
                    "label": item["label"],
                    "score": round(float(item["score"]), 2),
                    "reasons": item["reasons"][:5],
                    "metrics": item["metrics"],
                }
            )
        return sorted(rows, key=lambda item: (-item["score"], item["label"]))[:10]

    def _summary(
        self,
        overall_score: int,
        coverage_score: int,
        hard_conflict_count: int,
        soft_conflict_count: int,
        staffing_gap_count: int,
        request_satisfaction_rate: float,
        rest_target_completion_rate: float,
        weekend_fairness_gap: int,
        night_shift_fairness_gap: int,
        backup_usage_count: int,
        rest_debt_employee_count: int,
        staffing_metrics: dict,
        shift_continuity_switch_count: int,
        rules: dict,
    ) -> str:
        level = "优秀" if overall_score >= 90 else "可用" if overall_score >= 75 else "需复核" if overall_score >= 60 else "风险较高"
        parts = [
            f"本次班表评分 {overall_score} 分，整体状态：{level}。",
            f"覆盖分 {coverage_score}，强冲突 {hard_conflict_count} 条，弱冲突 {soft_conflict_count} 条，staffing gap {staffing_gap_count} 个。",
        ]
        if rule_enabled(rules, "S01"):
            parts.append(f"个人需求满足率 {request_satisfaction_rate:g}%。")
        if rule_enabled(rules, "H04"):
            parts.append(f"休息目标完成率 {rest_target_completion_rate:g}%，欠休员工 {rest_debt_employee_count} 人。")
        fairness_parts = []
        if rule_enabled(rules, "S08"):
            fairness_parts.append(f"周末公平差 {weekend_fairness_gap} 天")
        if rule_enabled(rules, "S09"):
            fairness_parts.append(f"晚班公平差 {night_shift_fairness_gap} 次")
        if rule_enabled(rules, "S10"):
            fairness_parts.append(f"Backup 使用 {backup_usage_count} 次")
        if fairness_parts:
            parts.append("，".join(fairness_parts) + "。")
        if rule_enabled(rules, "S11"):
            parts.append(f"短期班次时段切换 {shift_continuity_switch_count} 次。")
        parts.append(
            f"本次采用{staffing_metrics.get('staffing_strategy_label') or '平衡'}策略，"
            f"计划额外人力 {int(staffing_metrics.get('buffer_staff_planned') or 0)} 人次，"
            f"实际补足 {int(staffing_metrics.get('buffer_staff_actual') or 0)} 人次。"
        )
        if int(staffing_metrics.get("buffer_staff_unmet") or 0):
            parts.append(f"仍有 {int(staffing_metrics.get('buffer_staff_unmet') or 0)} 人次缓冲目标未补足。")
        parts.append(
            f"共安排 {int(staffing_metrics.get('scheduled_assignment_count') or 0)} 人次，"
            f"合计 {float(staffing_metrics.get('scheduled_paid_hours') or 0):g} 小时。"
        )
        return "".join(parts)

    def _actions(
        self,
        hard_conflict_count: int,
        staffing_gap_count: int,
        request_satisfaction_rate: float,
        rest_target_completion_rate: float,
        weekend_fairness_gap: int,
        night_shift_fairness_gap: int,
        backup_usage_count: int,
        backup_fairness_gap: int,
        rest_debt_employee_count: int,
        staffing_metrics: dict,
        shift_continuity_switch_count: int,
        rules: dict,
    ) -> list[str]:
        actions: list[str] = []
        if hard_conflict_count:
            actions.append("先处理强冲突：优先查看人数缺口、请假不可排、岗位技能和班次间隔。")
        if staffing_gap_count:
            actions.append("补齐 staffing gap：降低最低人数、补充可排人员、配置 Backup 或调整流入量预测。")
        if rule_enabled(rules, "S01") and request_satisfaction_rate < 90:
            actions.append("复核未满足的个人需求，优先处理请假/不可排和明确上班需求。")
        if rule_enabled(rules, "H04") and (rest_target_completion_rate < 90 or rest_debt_employee_count):
            actions.append("查看欠休员工，必要时把欠休转为后续周期还休或本周期手工调休。")
        if rule_enabled(rules, "S08") and weekend_fairness_gap > 1:
            actions.append("平衡周末班：把周末班偏多员工与偏少员工做对调。")
        if rule_enabled(rules, "S09") and night_shift_fairness_gap > 1:
            actions.append("平衡晚班：优先调整晚班偏多员工，避免连续晚班和晚到早。")
        if rule_enabled(rules, "S10") and backup_usage_count and backup_fairness_gap > 1:
            actions.append("检查 Backup 使用是否集中在少数员工，必要时扩大 Backup 池或降低对应岗位目标。")
        if rule_enabled(rules, "S11") and shift_continuity_switch_count:
            actions.append("查看短期班次时段切换明细；只调整未休满 2 个完整休息日且没有明确班次需求的相邻出勤。")
        if int(staffing_metrics.get("buffer_staff_unmet") or 0):
            actions.append("检查额外服务人力未补足的日期；系统仍保留最低人数、请假、锁定和技能保护。")
        if not actions:
            actions.append("当前评分卡没有明显风险，可进入人工确认和导出前复核。")
        return actions

    def _calculation_notes(self) -> dict[str, str]:
        notes = {
            "overall_score": "0-100；从 100 起按 score_breakdown 中各项扣分，最终夹在 0 到 100。",
            "coverage_score": "岗位最低人数覆盖率与预测产能覆盖率的加权分；两者都有时最低人数占 70%，预测产能占 30%。",
            "hard_conflict_count": "schedule_conflict 中 severity = error 的条数。",
            "soft_conflict_count": "schedule_conflict 中 severity 不是 error 的条数。",
            "staffing_gap_count": "岗位班次最低人数缺口数量 + 预测产能短缺时段数量。",
            "request_satisfaction_rate": "可评分个人需求中满足数量 / 可评分需求总数。",
            "rest_target_completion_rate": "rest_debt 中 actual_rest_days / expected_rest_days。",
            "weekend_fairness_gap": "在职员工周末工作天数的最大值减最小值。",
            "night_shift_fairness_gap": "在职员工夜班次数的最大值减最小值，夜班来自 shift.is_night。",
            "backup_usage_count": "schedule_detail 中 is_backup 为真的排班条数。",
            "backup_usage_by_employee": "按员工聚合的 Backup 使用次数，只返回使用次数大于 0 的员工。",
            "rest_debt_employee_count": "优先来自 fairness_ledger.rest_debt_delta，大于 0 的去重员工数；无账本时回退到本周期 owed_rest_days。",
            "shift_continuity_switch_count": "同一员工相邻两次出勤间少于 2 个完整休息日、班次起止时段不同且没有明确班次需求的次数。",
            "fairness_ledger_rows": "本周期跨周期公平账本行，包含公平分、负担分和累计欠休。",
            "cross_cycle_fairness": "截至当前周期的账本聚合排行，默认只包含当前在职员工。",
            "worst_employees_top10": "按冲突、缺口、未满足需求、欠休、公平性和 Backup 使用的扣分贡献聚合到员工后取前 10。",
            "worst_dates_top10": "按冲突、缺口和未满足需求的扣分贡献聚合到日期后取前 10。",
            "worst_position_shift_top10": "按 staffing gap 和带班次冲突聚合到岗位/班次后取前 10。",
            "score_breakdown": "每个评分组件的权重、原始值、扣分、公式和业务说明。",
            "human_readable_summary": "把核心指标合成一句可直接展示给排班负责人看的摘要。",
            "recommended_next_actions": "按风险优先级生成的下一步动作建议。",
        }
        notes.update(
            {
                "staffing_strategy": "成本控制只使用最低人数；平衡增加缓冲的一半并向上取整；服务保障增加全部缓冲。",
                "buffer_staff_requested": "需求表维护的原始缓冲人数，不改变 minimum_staff 的基础底线。",
                "buffer_staff_planned": "本次策略实际纳入排班目标的缓冲人次。",
                "buffer_staff_actual": "已排班且落在本次策略缓冲目标内的额外人次，不把历史人工超员误算为策略增量。",
                "buffer_staff_unmet": "本次策略目标中尚未排到的额外人次；不会为补足它而绕过锁定、请假或技能保护。",
                "scheduled_paid_hours": "所有已排工作班次 paid_hours 的合计，不推断工资或货币成本。",
                "scheduled_assignment_count": "已有班次的排班条数，用于比较候选方案的用工量。",
                "holiday_assignment_count": "登记为法定节假日的日期中，实际安排工作的排班条数。",
            }
        )
        return notes
