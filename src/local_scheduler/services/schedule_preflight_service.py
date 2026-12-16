from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

from local_scheduler.models import Demand, Employee, HistoryStats, PublishedScheduleFact, Shift
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.repositories.schedule_repository import cycle_dates
from local_scheduler.services.schedule_service_values import (
    _shift_supports_position,
    any_position_matches as _any_position_matches,
    positions_match as _positions_match,
)
from local_scheduler.solver import ScheduleInput
from local_scheduler.solver.scheduler import _shift_overlaps_forecast


def _health_item(code: str, title: str, message: str, action: str, **metadata) -> dict:
    item = {
        "code": code,
        "title": title,
        "message": message,
        "action": action,
    }
    if metadata:
        item["metadata"] = metadata
    return item


def _dedupe_actions(items: list[dict]) -> list[str]:
    actions: list[str] = []
    for item in items:
        action = str(item.get("action") or "").strip()
        if action and action not in actions:
            actions.append(action)
    return actions


class SchedulePreflightServiceMixin:
    def schedule_preflight(self, cycle_id: int, position_scope: object | None = None) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            scope_snapshot = self.position_scope_snapshot(repo, position_scope)
            data = self._scope_input(self._load_input(repo, cycle_id), scope_snapshot)
            selected_positions = set(scope_snapshot["position_scope"])
            selected_employee_ids = {employee.id for employee in data.employees}
            previous_cycles = self._previous_cycles(repo, cycle)
            history_rows = self._history_summary_rows(repo, previous_cycles, data.employees, data.shifts)
            current_debts = [
                dict(row)
                for row in repo.list_rest_debt_rows(cycle_id)
                if int(row["employee_id"]) in selected_employee_ids
            ]
            all_demands = repo.list_demands(cycle_id)
            raw_demands = list(all_demands) if position_scope is None else [
                row for row in all_demands
                if _any_position_matches(row.position_name, selected_positions)
            ]
            staffing_rows = [
                row for row in repo.staffing_defaults()
                if _any_position_matches(str(row.get("position_name") or ""), selected_positions)
            ]
            position_defaults = {
                name: value for name, value in repo.position_defaults().items()
                if _any_position_matches(name, selected_positions)
            }
            all_forecast_intervals = [
                row for row in repo.list_forecast_intervals(cycle_id)
                if _any_position_matches(row.position_name, selected_positions)
            ]
            open_prior_debts = []
            for row in repo.list_rest_debt_rows(None):
                item = dict(row)
                if (
                    int(item["cycle_id"]) != cycle_id
                    and int(item["employee_id"]) in selected_employee_ids
                    and str(item.get("status") or "") == "open"
                ):
                    open_prior_debts.append(item)
            conflicts = [
                dict(row)
                for row in repo.list_conflict_rows(cycle_id)
                if row["employee_id"] is None or int(row["employee_id"]) in selected_employee_ids
            ]
            health = self._schedule_health(
                repo,
                data,
                conflicts,
                raw_demands,
                staffing_rows,
                position_defaults,
                all_forecast_intervals,
            )
            request_status_summary, request_status_rows = self._request_status_contract(data)
        strong_conflicts = [row for row in conflicts if row.get("severity") == "error"]
        weak_conflicts = [row for row in conflicts if row.get("severity") != "error"]
        return {
            "cycle_id": cycle_id,
            **scope_snapshot,
            "employee_count": len([employee for employee in data.employees if employee.status == "active"]),
            "request_status_summary": request_status_summary,
            "request_status_rows": request_status_rows,
            "previous_cycles": [
                {"id": item.id, "name": item.name, "start_date": item.start_date.isoformat(), "end_date": item.end_date.isoformat()}
                for item in previous_cycles
            ],
            "upstream_schedule": dict(data.upstream_schedule),
            "rest_debts": current_debts,
            "open_prior_debts": open_prior_debts,
            "history_rows": history_rows,
            "preference_exemptions": self._preference_exemption_rows(data.employees, data.shifts, history_rows),
            "conflict_preview": {
                "strong": len(strong_conflicts),
                "weak": len(weak_conflicts),
                "top_rules": self._top_conflict_rules(conflicts),
            },
            "status": health["status"],
            "readiness_score": health["readiness_score"],
            "blocking_issues": health["blocking_issues"],
            "warnings": health["warnings"],
            "info_items": health["info_items"],
            "missing_master_data": health["missing_master_data"],
            "staffing_gaps_by_date_shift_position": health["staffing_gaps_by_date_shift_position"],
            "employee_availability_summary": health["employee_availability_summary"],
            "backup_availability_summary": health["backup_availability_summary"],
            "request_summary": health["request_summary"],
            "forecast_capacity_summary": health["forecast_capacity_summary"],
            "recommended_actions": health["recommended_actions"],
            "health": health,
        }

    def _schedule_health(
        self,
        repo: ScheduleRepository,
        data: ScheduleInput,
        conflicts: list[dict],
        raw_demands: list[Demand],
        staffing_rows: list[dict],
        position_defaults: dict[str, dict],
        all_forecast_intervals: list,
    ) -> dict:
        days = cycle_dates(data.cycle)
        active_employees = [employee for employee in data.employees if employee.status == "active"]
        shifts = {shift.id: shift for shift in data.shifts}
        request_index = self._index_requests(data.requests)
        active_position_names = [
            position_name
            for position_name, config in position_defaults.items()
            if bool(config.get("is_active"))
        ]
        active_staffing_rows = [
            row
            for row in staffing_rows
            if row.get("is_active") not in (0, False, "0", "否")
            and (int(row.get("minimum_staff") or 0) > 0 or row.get("maximum_staff") not in (None, ""))
        ]

        blocking_issues: list[dict] = []
        warnings: list[dict] = []
        info_items: list[dict] = []
        missing_master_data: list[dict] = []
        staffing_gaps: list[dict] = []

        def add_missing(entity: str, title: str, message: str, action: str) -> None:
            if any(item.get("entity") == entity and item.get("title") == title for item in missing_master_data):
                return
            missing_master_data.append({"entity": entity, "title": title, "message": message, "action": action})

        def position_known(position_name: str) -> bool:
            return not position_name or any(_positions_match(saved_name, position_name) for saved_name in active_position_names)

        if not active_employees:
            issue = _health_item(
                "missing_active_employees",
                "没有在职员工",
                "当前没有状态为在职的员工，自动排班没有可分配对象。",
                "先在人员页导入或启用本周期参与排班的员工。",
            )
            blocking_issues.append(issue)
            add_missing("employees", "在职员工", issue["message"], issue["action"])

        if not data.shifts:
            issue = _health_item(
                "missing_work_shifts",
                "没有可用工作班次",
                "当前没有启用的工作班次，系统不知道可以排哪些时间段。",
                "先在岗位页维护并启用本周期使用的工作班次。",
            )
            blocking_issues.append(issue)
            add_missing("shifts", "工作班次", issue["message"], issue["action"])

        if not raw_demands and not active_staffing_rows and not all_forecast_intervals:
            issue = _health_item(
                "missing_staffing_demand",
                "没有岗位人力需求",
                "当前周期没有导入岗位人力，也没有岗位班次默认人力或流入量预测，自动排班没有明确目标。",
                "先导入本周期岗位人力，或在岗位页配置“岗位班次人力”的最低人数。",
            )
            blocking_issues.append(issue)
            add_missing("position_shift_staffing", "岗位班次人力", issue["message"], issue["action"])
        elif not raw_demands and not active_staffing_rows:
            warnings.append(
                _health_item(
                    "forecast_without_staffing_demand",
                    "缺少岗位最低人数",
                    "当前主要依赖流入量预测驱动排班，没有岗位班次最低人数兜底，结果可能偏向产能而不是班次覆盖。",
                    "建议补充岗位班次人力最低人数，至少给关键岗位和关键班次设置底线。",
                )
            )

        hard_conflicts = [row for row in conflicts if row.get("severity") == "error"]
        soft_conflicts = [row for row in conflicts if row.get("severity") != "error"]
        if hard_conflicts:
            warnings.append(
                _health_item(
                    "existing_strong_conflicts",
                    "已有强冲突未处理",
                    f"当前冲突报告中还有 {len(hard_conflicts)} 条强冲突，继续自动排班可能覆盖或叠加问题。",
                    "先查看排班提示中的强冲突，处理锁定班、请假、岗位或人数缺口后再重新运行。",
                    count=len(hard_conflicts),
                )
            )
        if soft_conflicts:
            info_items.append(
                _health_item(
                    "existing_weak_conflicts",
                    "已有弱冲突",
                    f"当前冲突报告中有 {len(soft_conflicts)} 条弱冲突，通常表示体验或公平性风险。",
                    "可以先运行排班，再按冲突报告微调弱规则相关问题。",
                    count=len(soft_conflicts),
                )
            )

        backup_reliant_slots = 0
        shortage_slots = 0
        unknown_positions: set[str] = set()
        invalid_shift_count = 0
        unsupported_shift_position_count = 0
        health_demands = list(data.demands)
        health_demand_keys = {
            (demand.date, demand.shift_id, demand.position_name)
            for demand in health_demands
        }
        for demand in raw_demands:
            key = (demand.date, demand.shift_id, demand.position_name)
            if key not in health_demand_keys:
                health_demands.append(demand)
                health_demand_keys.add(key)
        for demand in health_demands:
            shift = shifts.get(demand.shift_id)
            if not shift:
                invalid_shift_count += 1
                staffing_gaps.append(
                    {
                        "date": demand.date.isoformat(),
                        "shift_id": demand.shift_id,
                        "shift_name": "不存在的班次",
                        "position_name": demand.position_name,
                        "minimum_staff": int(demand.minimum_staff),
                        "primary_available": 0,
                        "backup_available": 0,
                        "total_available": 0,
                        "shortage": int(demand.minimum_staff),
                        "risk_level": "blocked",
                        "notes": "需求引用的班次不存在。",
                    }
                )
                continue
            position_name = demand.position_name or shift.position_name or ""
            if position_name and not position_known(position_name):
                unknown_positions.add(position_name)
            if position_name and not _shift_supports_position(shift, position_name):
                unsupported_shift_position_count += 1

            primary_available = 0
            backup_available = 0
            for employee in active_employees:
                if self._is_hard_blocked(employee, demand.date, request_index):
                    continue
                if not position_name or _positions_match(data.primary_position_at(employee, demand.date), position_name):
                    primary_available += 1
                    continue
                if any(_positions_match(backup, position_name) for backup in data.backup_positions.get(employee.id, set())):
                    backup_available += 1
            total_available = primary_available + backup_available
            minimum_staff = max(0, int(demand.minimum_staff))
            shortage = max(0, minimum_staff - total_available)
            if shortage:
                shortage_slots += 1
            elif minimum_staff and primary_available < minimum_staff <= total_available:
                backup_reliant_slots += 1
            if shortage or minimum_staff:
                staffing_gaps.append(
                    {
                        "date": demand.date.isoformat(),
                        "shift_id": demand.shift_id,
                        "shift_name": shift.name,
                        "position_name": position_name,
                        "minimum_staff": minimum_staff,
                        "primary_available": primary_available,
                        "backup_available": backup_available,
                        "total_available": total_available,
                        "shortage": shortage,
                        "risk_level": "blocked" if shortage else "warning" if primary_available < minimum_staff <= total_available else "ok",
                        "notes": "可用员工少于最低人数。" if shortage else "需要调用 Backup 才能覆盖。" if primary_available < minimum_staff <= total_available else "供给可覆盖最低人数。",
                    }
                )

        if invalid_shift_count:
            issue = _health_item(
                "demand_missing_shift",
                "需求引用了不存在的班次",
                f"有 {invalid_shift_count} 条岗位人力需求指向已不存在的班次，求解器无法为这些需求建立有效班次。",
                "回到需求表重新选择班次，或恢复对应班次后再排班。",
                count=invalid_shift_count,
            )
            blocking_issues.append(issue)
            add_missing("shifts", "需求班次", issue["message"], issue["action"])
        if unknown_positions:
            names = "、".join(sorted(unknown_positions))
            issue = _health_item(
                "demand_missing_position",
                "需求岗位未在岗位主数据中启用",
                f"岗位人力需求中包含未启用或不存在的岗位：{names}。",
                "在岗位页补齐并启用这些岗位，或把需求中的岗位名称改成已启用岗位。",
                positions=sorted(unknown_positions),
            )
            blocking_issues.append(issue)
            add_missing("positions", "需求岗位", issue["message"], issue["action"])
        if unsupported_shift_position_count:
            blocking_issues.append(
                _health_item(
                    "shift_position_mismatch",
                    "班次不支持需求岗位",
                    f"有 {unsupported_shift_position_count} 条岗位人力需求的岗位不在对应班次适用岗位内。",
                    "在班次配置中勾选/填写对应岗位，或调整需求使用的班次。",
                    count=unsupported_shift_position_count,
                )
            )
        if shortage_slots:
            blocking_issues.append(
                _health_item(
                    "insufficient_available_employees",
                    "员工供给不足",
                    f"有 {shortage_slots} 个日期-班次-岗位的可用员工少于最低人数。",
                    "补充可排员工、减少最低人数、调整请假/不可排，或配置具备该岗位能力的 Backup。",
                    count=shortage_slots,
                )
            )
        if backup_reliant_slots:
            warnings.append(
                _health_item(
                    "backup_required_for_coverage",
                    "部分班次依赖 Backup 覆盖",
                    f"有 {backup_reliant_slots} 个日期-班次-岗位主岗人数不足，需要调用 Backup 才能覆盖最低人数。",
                    "确认 Backup 人员具备上岗能力，并评估是否需要补充主岗人力。",
                    count=backup_reliant_slots,
                )
            )

        request_summary = self._request_summary(data.requests, active_employees, days, request_index)
        if request_summary["hard_blocked_employee_days"] and active_employees and days:
            blocked_ratio = request_summary["hard_blocked_employee_days"] / max(1, len(active_employees) * len(days))
            if blocked_ratio >= 0.25:
                warnings.append(
                    _health_item(
                        "high_unavailability",
                        "请假/不可排占比较高",
                        f"本周期约 {blocked_ratio:.0%} 的员工日期被请假、不可排或 lastday 阻断。",
                        "先确认个人需求是否准确，必要时错峰批准请假或降低对应日期的人力目标。",
                        ratio=round(blocked_ratio, 4),
                    )
                )

        employee_availability_summary = self._employee_availability_summary(active_employees, days, request_index)
        backup_availability_summary = self._backup_availability_summary(active_employees, data.backup_positions)
        if active_employees and backup_availability_summary["employees_with_backup"] == 0 and any(row["shortage"] for row in staffing_gaps):
            warnings.append(
                _health_item(
                    "no_backup_pool",
                    "没有可用 Backup 池",
                    "当前没有在职员工配置 Backup 岗位，主岗不足时系统缺少可调剂人选。",
                    "为可跨岗支援的员工维护 Backup 岗位，尤其是缺口岗位。",
                )
            )

        forecast_capacity_summary = self._forecast_capacity_summary(repo, data, all_forecast_intervals, position_defaults, request_index)
        if forecast_capacity_summary["missing_cpd_positions"]:
            names = "、".join(forecast_capacity_summary["missing_cpd_positions"])
            issue = _health_item(
                "forecast_missing_cpd",
                "流入量预测缺少 CPD",
                f"已导入流入量预测，但这些岗位没有可用于产能计算的个人或岗位默认 CPD：{names}。",
                "在 CPD 管理中维护岗位默认 CPD，或为可承接该岗位的员工维护个人 CPD。",
                positions=forecast_capacity_summary["missing_cpd_positions"],
            )
            blocking_issues.append(issue)
            add_missing("cpd", "预测产能 CPD", issue["message"], issue["action"])
        if forecast_capacity_summary["capacity_shortage_intervals"]:
            blocking_issues.append(
                _health_item(
                    "forecast_capacity_risk",
                    "预测流入量超过可用产能",
                    f"有 {len(forecast_capacity_summary['capacity_shortage_intervals'])} 个预测时段的最大可用产能低于预测流入量。",
                    "补充该时段可排人员、维护更准确的 CPD，或调整预测流入量和班次覆盖。",
                    count=len(forecast_capacity_summary["capacity_shortage_intervals"]),
                )
            )
        if forecast_capacity_summary["disabled_interval_count"]:
            warnings.append(
                _health_item(
                    "forecast_position_disabled",
                    "部分预测岗位未启用产能校验",
                    f"有 {forecast_capacity_summary['disabled_interval_count']} 条预测时段所在岗位未启用流入量校验。",
                    "确认这些岗位是否需要参与 H01 产能校验；如需要，请在岗位页打开流入量校验。",
                    count=forecast_capacity_summary["disabled_interval_count"],
                )
            )

        info_items.append(
            _health_item(
                "input_summary",
                "排班输入概览",
                f"本周期 {len(days)} 天，{len(active_employees)} 位在职员工，{len(data.shifts)} 个工作班次，{len(health_demands)} 条岗位人力目标。",
                "输入数据会在自动排班时转成约束和目标函数。",
                days=len(days),
                active_employees=len(active_employees),
                work_shifts=len(data.shifts),
                demands=len(health_demands),
            )
        )

        readiness_score = self._readiness_score(blocking_issues, warnings, staffing_gaps, forecast_capacity_summary)
        status = "blocked" if blocking_issues else "warning" if warnings else "ok"
        recommended_actions = _dedupe_actions(blocking_issues + warnings)
        if not recommended_actions and status == "ok":
            recommended_actions = ["当前排班输入完整，可以运行自动排班；排后再查看冲突报告做微调。"]

        return {
            "status": status,
            "readiness_score": readiness_score,
            "blocking_issues": blocking_issues,
            "warnings": warnings,
            "info_items": info_items,
            "missing_master_data": missing_master_data,
            "staffing_gaps_by_date_shift_position": staffing_gaps,
            "employee_availability_summary": employee_availability_summary,
            "backup_availability_summary": backup_availability_summary,
            "request_summary": request_summary,
            "forecast_capacity_summary": forecast_capacity_summary,
            "recommended_actions": recommended_actions,
        }

    def _employee_availability_summary(self, active_employees: list[Employee], days: list[date], request_index: dict) -> dict:
        by_date = []
        available_employee_days = 0
        blocked_employee_days = 0
        for day in days:
            blocked = sum(1 for employee in active_employees if self._is_hard_blocked(employee, day, request_index))
            available = max(0, len(active_employees) - blocked)
            available_employee_days += available
            blocked_employee_days += blocked
            by_date.append(
                {
                    "date": day.isoformat(),
                    "active_employees": len(active_employees),
                    "available_employees": available,
                    "blocked_employees": blocked,
                }
            )
        return {
            "active_employees": len(active_employees),
            "days": len(days),
            "available_employee_days": available_employee_days,
            "blocked_employee_days": blocked_employee_days,
            "average_available_per_day": round(available_employee_days / len(days), 2) if days else 0,
            "by_date": by_date,
        }

    def _backup_availability_summary(self, active_employees: list[Employee], backup_positions: dict[int, set[str]]) -> dict:
        active_ids = {employee.id for employee in active_employees}
        by_position: dict[str, int] = {}
        employees_with_backup = 0
        backup_links = 0
        for employee_id, positions in backup_positions.items():
            if employee_id not in active_ids:
                continue
            active_positions = [position for position in positions if str(position or "").strip()]
            if active_positions:
                employees_with_backup += 1
            for position in active_positions:
                by_position[position] = by_position.get(position, 0) + 1
                backup_links += 1
        return {
            "employees_with_backup": employees_with_backup,
            "backup_links": backup_links,
            "positions_with_backup": sorted(by_position),
            "by_position": [
                {"position_name": position_name, "backup_employees": count}
                for position_name, count in sorted(by_position.items())
            ],
        }

    def _forecast_capacity_summary(
        self,
        repo: ScheduleRepository,
        data: ScheduleInput,
        all_forecast_intervals: list,
        position_defaults: dict[str, dict],
        request_index: dict,
    ) -> dict:
        active_employees = [employee for employee in data.employees if employee.status == "active"]
        missing_cpd_positions: set[str] = set()
        capacity_shortage_intervals: list[dict] = []
        disabled_interval_count = 0
        total_volume = 0.0
        positions: set[str] = set()
        for interval in all_forecast_intervals:
            total_volume += float(interval.forecast_volume)
            if interval.position_name:
                positions.add(interval.position_name)
            if not self._position_uses_forecast(position_defaults, interval.position_name):
                disabled_interval_count += 1
                continue
            matched_positions = [
                saved_name
                for saved_name in position_defaults
                if interval.position_name and _positions_match(saved_name, interval.position_name)
            ]
            candidate_capacity = 0.0
            candidate_count = 0
            cpd_count = 0
            for employee in active_employees:
                if self._is_hard_blocked(employee, interval.date, request_index):
                    continue
                if interval.position_name and not (
                    _positions_match(data.primary_position_at(employee, interval.date), interval.position_name)
                    or any(_positions_match(backup, interval.position_name) for backup in data.backup_positions.get(employee.id, set()))
                ):
                    continue
                if not any(
                    _shift_overlaps_forecast(shift, interval.start_minute, interval.end_minute)
                    and _shift_supports_position(shift, interval.position_name)
                    for shift in data.shifts
                ):
                    continue
                candidate_count += 1
                cpd = repo.cpd_for_assignment(employee.id, interval.position_name, interval.date)
                if not cpd:
                    for position_name in matched_positions:
                        cpd = repo.cpd_for_assignment(employee.id, position_name, interval.date)
                        if cpd:
                            break
                if cpd and cpd > 0:
                    cpd_count += 1
                    candidate_capacity += float(cpd)
            if candidate_count and not cpd_count:
                missing_cpd_positions.add(interval.position_name or "未指定岗位")
            shortage = max(0.0, float(interval.forecast_volume) - candidate_capacity)
            if shortage > 0.0001 and cpd_count:
                capacity_shortage_intervals.append(
                    {
                        "date": interval.date.isoformat(),
                        "time_range": f"{interval.start_minute // 60:02d}:{interval.start_minute % 60:02d}-{interval.end_minute // 60:02d}:{interval.end_minute % 60:02d}",
                        "position_name": interval.position_name,
                        "forecast_volume": float(interval.forecast_volume),
                        "max_available_capacity": round(candidate_capacity, 2),
                        "shortage": round(shortage, 2),
                        "candidate_employees": candidate_count,
                        "employees_with_cpd": cpd_count,
                    }
                )
        return {
            "interval_count": len(all_forecast_intervals),
            "enabled_interval_count": len(all_forecast_intervals) - disabled_interval_count,
            "disabled_interval_count": disabled_interval_count,
            "total_forecast_volume": round(total_volume, 2),
            "positions": sorted(positions),
            "missing_cpd_positions": sorted(missing_cpd_positions),
            "capacity_shortage_intervals": capacity_shortage_intervals,
        }

    def _readiness_score(
        self,
        blocking_issues: list[dict],
        warnings: list[dict],
        staffing_gaps: list[dict],
        forecast_capacity_summary: dict,
    ) -> int:
        score = 100
        score -= min(70, len(blocking_issues) * 18)
        score -= min(35, len(warnings) * 7)
        score -= min(20, sum(1 for row in staffing_gaps if int(row.get("shortage") or 0) > 0) * 3)
        score -= min(15, len(forecast_capacity_summary.get("capacity_shortage_intervals") or []) * 3)
        if blocking_issues:
            score = min(score, 45)
        elif warnings:
            score = min(score, 89)
        return max(0, min(100, int(score)))

    def _previous_cycles(self, repo: ScheduleRepository, cycle) -> list:
        candidates = [
            item
            for item in repo.list_cycles()
            if item.id != cycle.id and item.end_date < cycle.start_date
        ]
        return sorted(candidates, key=lambda item: (item.end_date, item.id), reverse=True)[:2]

    def _previous_published_schedule_context(
        self,
        repo: ScheduleRepository,
        cycle,
    ) -> tuple[list[PublishedScheduleFact], dict]:
        candidates = [
            item
            for item in repo.list_cycles()
            if item.id != cycle.id and item.end_date < cycle.start_date
        ]
        if not candidates:
            return [], self._upstream_schedule_with_basis({"status": "no_previous_cycle"})
        nearest_end = max(item.end_date for item in candidates)
        nearest = [item for item in candidates if item.end_date == nearest_end]
        if len(nearest) != 1:
            return [], self._upstream_schedule_with_basis({
                "status": "ambiguous_previous_cycle",
                "candidate_cycle_ids": sorted(item.id for item in nearest),
            })
        previous_cycle = nearest[0]
        publication = repo.current_schedule_publication(previous_cycle.id)
        if publication is None:
            return [], self._upstream_schedule_with_basis({
                "status": "missing_publication",
                "cycle_id": previous_cycle.id,
            })
        upstream = {
            "status": "published",
            "cycle_id": previous_cycle.id,
            "publication_id": int(publication["publication_id"]),
            "version_id": int(publication["version_id"]),
            "fingerprint": str(publication.get("facts_fingerprint") or ""),
        }
        facts: list[PublishedScheduleFact] = []
        try:
            raw_facts = publication.get("facts") or []
            expected_fingerprint = self._schedule_facts_fingerprint(
                previous_cycle.id,
                int(publication["version_id"]),
                raw_facts,
            )
            if not publication.get("facts_fingerprint") or expected_fingerprint != publication["facts_fingerprint"]:
                raise ValueError("上期发布事实指纹不一致。")
            for row in raw_facts:
                schedule_date = date.fromisoformat(str(row["schedule_date"]))
                if schedule_date < previous_cycle.start_date or schedule_date > previous_cycle.end_date:
                    raise ValueError("上期发布事实包含周期范围外日期。")
                facts.append(PublishedScheduleFact(
                    cycle_id=previous_cycle.id,
                    publication_id=int(publication["publication_id"]),
                    version_id=int(publication["version_id"]),
                    employee_id=int(row["employee_id"]),
                    schedule_date=schedule_date,
                    shift_id=int(row["shift_id"]) if row.get("shift_id") is not None else None,
                    shift_code=str(row.get("shift_code") or ""),
                    shift_name=str(row.get("shift_name") or ""),
                    start_time=str(row["start_time"]),
                    end_time=str(row["end_time"]),
                ))
        except (KeyError, TypeError, ValueError):
            return [], self._upstream_schedule_with_basis({**upstream, "status": "invalid_publication_facts"})
        upstream["fact_count"] = len(facts)
        return facts, self._upstream_schedule_with_basis(upstream)

    def _history_shift_counts(self, repo: ScheduleRepository, cycle) -> dict[tuple[int, int, str], int]:
        counts: dict[tuple[int, int, str], int] = {}
        previous_cycles = [
            item
            for item in repo.list_cycles()
            if item.id != cycle.id and item.end_date < cycle.start_date
        ]
        for previous in previous_cycles:
            for row in repo.list_schedule_rows(previous.id):
                if row["shift_id"] is None:
                    continue
                key = (
                    int(row["employee_id"]),
                    int(row["shift_id"]),
                    str(row["position_name"] or ""),
                )
                counts[key] = counts.get(key, 0) + 1
        return counts

    def _history_stats(self, repo: ScheduleRepository, cycle) -> dict[int, HistoryStats]:
        previous_cycles = sorted(
            [
                item
                for item in repo.list_cycles()
                if item.id != cycle.id and item.end_date < cycle.start_date
            ],
            key=lambda item: (item.end_date, item.id),
        )
        ledger_rows = [
            dict(row)
            for row in repo.list_fairness_ledger_rows(include_inactive=True)
            if date.fromisoformat(str(row["cycle_end_date"])[:10]) < cycle.start_date
        ]
        shift_by_id = {shift.id: shift for shift in repo.list_shifts(work_only=True)}
        result: dict[int, HistoryStats] = {}

        latest_debt: dict[int, tuple[date, int]] = {}
        if ledger_rows:
            grouped: dict[int, dict] = {}
            for row in ledger_rows:
                employee_id = int(row["employee_id"])
                item = grouped.setdefault(
                    employee_id,
                    {
                        "work_days": 0,
                        "night_shifts": 0,
                        "weekend_shifts": 0,
                        "backup_count": 0,
                        "single_rest_count": 0,
                    },
                )
                item["work_days"] += int(row.get("total_work_days") or 0)
                item["night_shifts"] += int(row.get("night_shift_count") or 0)
                item["weekend_shifts"] += int(row.get("weekend_work_days") or 0)
                item["backup_count"] += int(row.get("backup_assignment_count") or 0)
                item["single_rest_count"] += int(row.get("single_rest_count") or 0)
                cycle_end = date.fromisoformat(str(row["cycle_end_date"])[:10])
                if employee_id not in latest_debt or cycle_end >= latest_debt[employee_id][0]:
                    latest_debt[employee_id] = (cycle_end, int(row.get("rest_debt_cumulative") or 0))
            for employee_id, values in grouped.items():
                result[employee_id] = HistoryStats(
                    employee_id=employee_id,
                    work_days=int(values["work_days"]),
                    night_shifts=int(values["night_shifts"]),
                    weekend_shifts=int(values["weekend_shifts"]),
                    backup_count=int(values["backup_count"]),
                    single_rest_count=int(values["single_rest_count"]),
                    rest_debt_cumulative=latest_debt.get(employee_id, (cycle.start_date, 0))[1],
                )
        ledger_cycle_ids = {int(row["cycle_id"]) for row in ledger_rows}
        for previous in previous_cycles:
            if previous.id in ledger_cycle_ids:
                continue
            for row in repo.list_schedule_rows(previous.id):
                row_data = dict(row)
                if row_data["shift_id"] is None:
                    continue
                employee_id = int(row_data["employee_id"])
                current = result.get(employee_id, HistoryStats(employee_id=employee_id))
                shift = shift_by_id.get(int(row_data["shift_id"]))
                schedule_date = date.fromisoformat(str(row_data["schedule_date"])[:10])
                result[employee_id] = replace(
                    current,
                    work_days=current.work_days + 1,
                    night_shifts=current.night_shifts + (1 if shift and shift.is_night else 0),
                    weekend_shifts=current.weekend_shifts + (1 if schedule_date.weekday() >= 5 else 0),
                    backup_count=current.backup_count + int(row_data.get("is_backup") or 0),
                )
            for employee_id, delta in repo.rest_debt_detail_deltas(previous.id).items():
                if employee_id in latest_debt and previous.end_date <= latest_debt[employee_id][0]:
                    continue
                current = result.get(employee_id, HistoryStats(employee_id=employee_id))
                result[employee_id] = replace(
                    current,
                    rest_debt_cumulative=max(0, current.rest_debt_cumulative + int(delta)),
                )
        return result

    def _history_summary_rows(self, repo: ScheduleRepository, cycles: list, employees: list[Employee], shifts: list[Shift]) -> list[dict]:
        employee_by_id = {employee.id: employee for employee in employees}
        shift_by_id = {shift.id: shift for shift in shifts}
        stats: dict[int, dict] = {}
        for cycle in cycles:
            for row in repo.list_schedule_rows(cycle.id):
                row_data = dict(row)
                if row["shift_id"] is None:
                    continue
                employee_id = int(row["employee_id"])
                shift_id = int(row["shift_id"])
                shift = shift_by_id.get(shift_id)
                schedule_date = date.fromisoformat(str(row["schedule_date"]))
                item = stats.setdefault(
                    employee_id,
                    {
                        "employee_id": employee_id,
                        "employee_name": employee_by_id.get(employee_id).name if employee_id in employee_by_id else str(row_data.get("employee_name") or ""),
                        "work_days": 0,
                        "night_shifts": 0,
                        "weekend_shifts": 0,
                        "backup_count": 0,
                        "shift_counts": {},
                        "owed_rest_days": 0,
                    },
                )
                item["work_days"] += 1
                item["night_shifts"] += 1 if shift and shift.is_night else 0
                item["weekend_shifts"] += 1 if schedule_date.weekday() >= 5 else 0
                item["backup_count"] += int(row_data.get("is_backup") or 0)
                shift_name = shift.name if shift else str(row_data.get("shift_name") or shift_id)
                item["shift_counts"][shift_name] = item["shift_counts"].get(shift_name, 0) + 1
            for debt in repo.list_rest_debt_rows(cycle.id):
                debt_data = dict(debt)
                employee_id = int(debt["employee_id"])
                item = stats.setdefault(
                    employee_id,
                    {
                        "employee_id": employee_id,
                        "employee_name": str(debt_data.get("employee_name") or ""),
                        "work_days": 0,
                        "night_shifts": 0,
                        "weekend_shifts": 0,
                        "backup_count": 0,
                        "shift_counts": {},
                        "owed_rest_days": 0,
                    },
                )
                item["owed_rest_days"] += int(debt["owed_rest_days"] or 0)
        rows = []
        for item in stats.values():
            shift_counts = item["shift_counts"]
            dominant_shift = ""
            dominant_count = 0
            if shift_counts:
                dominant_shift, dominant_count = max(shift_counts.items(), key=lambda pair: pair[1])
            work_days = int(item["work_days"] or 0)
            rows.append(
                {
                    **item,
                    "shift_counts": dict(sorted(shift_counts.items())),
                    "dominant_shift": dominant_shift,
                    "dominant_shift_ratio": round(dominant_count / work_days, 3) if work_days else 0,
                }
            )
        return sorted(rows, key=lambda item: (-int(item["owed_rest_days"]), str(item["employee_name"])))

    def _preference_exemption_rows(self, employees: list[Employee], shifts: list[Shift], history_rows: list[dict]) -> list[dict]:
        row_by_employee = {int(row["employee_id"]): row for row in history_rows}
        result = []
        for employee in employees:
            preferred = self._note_preference_shift_ids(employee, shifts)
            if not preferred:
                continue
            shift_names = [shift.name for shift in shifts if shift.id in preferred]
            history = row_by_employee.get(employee.id, {})
            result.append(
                {
                    "employee_id": employee.id,
                    "employee_name": employee.name,
                    "preferred_shifts": "、".join(shift_names),
                    "dominant_shift": history.get("dominant_shift", ""),
                    "dominant_shift_ratio": history.get("dominant_shift_ratio", 0),
                    "exempted": bool(history and history.get("dominant_shift") in shift_names and float(history.get("dominant_shift_ratio") or 0) >= 0.9),
                }
            )
        return result

    def _top_conflict_rules(self, conflicts: list[dict]) -> list[dict]:
        counts: dict[str, int] = {}
        for row in conflicts:
            metadata = row.get("metadata") or row.get("metadata_json")
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except json.JSONDecodeError:
                    metadata = {}
            rule = str((metadata or {}).get("rule") or row.get("conflict_type") or "unknown")
            counts[rule] = counts.get(rule, 0) + 1
        return [{"rule": rule, "count": count} for rule, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:5]]

    def _position_uses_forecast(self, position_defaults: dict[str, dict], position_name: str) -> bool:
        if not position_name:
            return True
        for saved_name, config in position_defaults.items():
            if _positions_match(saved_name, position_name):
                return bool(config.get("is_active")) and bool(config.get("use_forecast_capacity"))
        return True

    def _with_staffing_default_demands(
        self,
        cycle,
        staffing_rows: list[dict],
        demands: list[Demand],
    ) -> list[Demand]:
        result = list(demands)

        def has_existing(day: date, shift_id: int, position_name: str) -> bool:
            return any(
                demand.date == day
                and demand.shift_id == shift_id
                and (
                    not demand.position_name
                    or not position_name
                    or _positions_match(demand.position_name, position_name)
                )
                for demand in result
            )

        active_rows = [
            row
            for row in staffing_rows
            if row.get("is_active") not in (0, False, "0", "否")
            and (int(row.get("minimum_staff") or 0) > 0 or row.get("maximum_staff") not in (None, ""))
        ]
        for day in cycle_dates(cycle):
            for row in active_rows:
                shift_id = int(row["shift_id"])
                position_name = str(row.get("position_name") or "").strip()
                if not position_name or has_existing(day, shift_id, position_name):
                    continue
                minimum_staff = max(0, int(row.get("minimum_staff") or 0))
                maximum_staff = row.get("maximum_staff")
                maximum_staff = None if maximum_staff in (None, "") else int(maximum_staff)
                if maximum_staff is not None and maximum_staff < minimum_staff:
                    maximum_staff = minimum_staff
                result.append(
                    Demand(
                        date=day,
                        shift_id=shift_id,
                        position_name=position_name,
                        minimum_staff=minimum_staff,
                        maximum_staff=maximum_staff,
                    )
                )
        return result
