from __future__ import annotations

import hashlib
import json
import math
from dataclasses import replace
from datetime import date

from local_scheduler.db import Database
from local_scheduler.importers.request_options import request_options_for_shifts
from local_scheduler.models import Assignment, Conflict, Demand, Employee, LockedAssignment, Request, Shift, SolveResult
from local_scheduler.position_scope import normalize_position_scope, position_scope_contract
from local_scheduler.repositories import AppRepository, ScheduleRepository
from local_scheduler.repositories.schedule_repository import cycle_dates
from local_scheduler.solver import ScheduleInput, Scheduler
from local_scheduler.solver.scheduler import _shift_overlaps_forecast
from local_scheduler.staffing_policy import holiday_staffing_strategy
from local_scheduler.rules import (
    RULE_TEMPLATE_MAP,
    RULE_TEMPLATE_CONFIG_KEY,
    RuleConfig,
    rule_configs_from_rows,
    rule_template_to_dict,
)
from local_scheduler.services.schedule_score_service import ScheduleScoreService
from local_scheduler.services.schedule_preview_repository import _PreviewScheduleRepository
from local_scheduler.services.schedule_adjustment_service import ScheduleAdjustmentServiceMixin
from local_scheduler.services.schedule_candidate_recommendation_service import ScheduleCandidateRecommendationServiceMixin
from local_scheduler.services.schedule_conflict_analysis_service import ScheduleConflictAnalysisServiceMixin
from local_scheduler.services.schedule_edit_service import ScheduleEditingServiceMixin
from local_scheduler.services.schedule_fairness_service import ScheduleFairnessServiceMixin
from local_scheduler.services.schedule_preflight_service import SchedulePreflightServiceMixin
from local_scheduler.services.schedule_publication_service import SchedulePublicationServiceMixin
from local_scheduler.services.schedule_request_service import ScheduleRequestServiceMixin
from local_scheduler.services.schedule_validation_service import ScheduleValidationServiceMixin
from local_scheduler.services.schedule_version_service import ScheduleVersionServiceMixin
from local_scheduler.services.schedule_service_errors import (
    AdjustmentRequestChangedError,
    BaseVersionChangedError,
    LockedAssignmentError,
    PublicationStateChangedError,
    RequestDecisionChangedError,
)
from local_scheduler.services.schedule_service_values import (
    _position_options,
    _shift_supports_position,
    any_position_matches as _any_position_matches,
    payload_bool as _payload_bool,
    positions_match as _positions_match,
)


DEFAULT_STAFFING_STRATEGY = "balanced"
STAFFING_STRATEGIES = {
    "cost_control": "成本控制",
    "balanced": "平衡",
    "service_guarantee": "服务保障",
}
CANDIDATE_PROFILES = ("coverage", "cost", "fairness", "preference")


def normalize_staffing_strategy(value: object | None) -> str:
    strategy = str(value or DEFAULT_STAFFING_STRATEGY).strip().lower()
    if strategy not in STAFFING_STRATEGIES:
        raise ValueError("人力策略仅支持成本控制、平衡或服务保障。")
    return strategy


def _date_text(value: object) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _employee_matches_keywords(employee: Employee, backups: set[str], keywords: list[str]) -> bool:
    cleaned = [keyword.lower() for keyword in keywords if keyword]
    if not cleaned:
        return False
    text = " ".join([employee.primary_position, *sorted(backups)]).lower()
    return any(keyword in text for keyword in cleaned)


class ScheduleService(
    SchedulePublicationServiceMixin,
    ScheduleAdjustmentServiceMixin,
    ScheduleCandidateRecommendationServiceMixin,
    ScheduleConflictAnalysisServiceMixin,
    ScheduleEditingServiceMixin,
    ScheduleFairnessServiceMixin,
    SchedulePreflightServiceMixin,
    ScheduleRequestServiceMixin,
    ScheduleValidationServiceMixin,
    ScheduleVersionServiceMixin,
):
    def __init__(self, db: Database) -> None:
        self.db = db
        self.scheduler = Scheduler()
        self.score_service = ScheduleScoreService()

    def position_scope_snapshot(
        self,
        repo: ScheduleRepository,
        position_scope: object | None,
    ) -> dict:
        active_positions = [
            str(row["position_name"])
            for row in repo.list_position_rows()
            if row["is_active"] not in (0, False, "0", "否")
        ]
        if not active_positions and position_scope is None:
            inferred_positions: list[str] = []
            for employee in repo.list_employees(active_only=False):
                inferred_positions.extend(sorted(_position_options(employee.primary_position)))
            for assignments in repo.position_assignments_by_employee().values():
                for assignment in assignments:
                    inferred_positions.extend(sorted(_position_options(assignment.position_name)))
            for shift in repo.list_shifts(work_only=True):
                inferred_positions.extend(sorted(_position_options(shift.position_name)))
            active_positions = list(dict.fromkeys(item for item in inferred_positions if item))
        return normalize_position_scope(
            position_scope,
            active_positions,
            default_to_all=position_scope is None,
        )

    def request_collection_context(self, cycle_id: int, position_scope: object | None) -> dict:
        """Return the backend-owned people, dates and shift options for one template."""
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            scope_snapshot = self.position_scope_snapshot(repo, position_scope)
            base_data = self._load_input(repo, cycle_id)
            base_data = replace(base_data, requests=repo.list_requests(cycle_id, include_inactive=True))
            data = self._scope_input(base_data, scope_snapshot)
            days = cycle_dates(data.cycle)
            employees = []
            options_cache: dict[str, tuple[list[str], dict[str, int]]] = {}
            for employee in data.employees:
                if employee.status != "active":
                    continue
                options_by_date: dict[str, list[str]] = {}
                shift_ids_by_date: dict[str, dict[str, int]] = {}
                positions_by_date: dict[str, str] = {}
                for day in days:
                    day_text = day.isoformat()
                    position_name = data.primary_position_at(employee, day)
                    positions_by_date[day_text] = position_name
                    cached = options_cache.get(position_name)
                    if cached is None:
                        day_shifts = [
                            shift
                            for shift in data.shifts
                            if shift.is_work_shift and _shift_supports_position(shift, position_name)
                        ]
                        cached = (
                            request_options_for_shifts([shift.name for shift in day_shifts]),
                            {shift.name: shift.id for shift in day_shifts},
                        )
                        options_cache[position_name] = cached
                    options_by_date[day_text] = cached[0]
                    shift_ids_by_date[day_text] = cached[1]
                employees.append(
                    {
                        "employee_id": employee.id,
                        "employee_code": employee.employee_code,
                        "name": employee.name,
                        "alias": employee.alias,
                        "primary_position": employee.primary_position,
                        "positions_by_date": positions_by_date,
                        "options_by_date": options_by_date,
                        "shift_ids_by_date": shift_ids_by_date,
                    }
                )
            return {
                "cycle_id": data.cycle.id,
                "cycle_name": data.cycle.name,
                "cycle_start": data.cycle.start_date.isoformat(),
                "cycle_end": data.cycle.end_date.isoformat(),
                "dates": [day.isoformat() for day in days],
                **scope_snapshot,
                "employees": employees,
            }

    @staticmethod
    def _decorate_scope_result(result: SolveResult, scope_snapshot: dict) -> SolveResult:
        contract = position_scope_contract(
            scope_snapshot.get("position_scope") or [],
            scope_snapshot.get("backup_mode"),
        )
        result.position_scope = list(contract["position_scope"])
        result.backup_mode = str(contract["backup_mode"])
        result.scheduling_mode = str(contract["scheduling_mode"])
        result.scheduling_mode_label = str(contract["scheduling_mode_label"])
        result.scheduling_mode_description = str(contract["scheduling_mode_description"])
        return result

    def staffing_policy_snapshot(
        self,
        repo: ScheduleRepository,
        staffing_strategy: object | None = None,
    ) -> dict:
        """Freeze the local-only policy that will explain one schedule run."""
        strategy = normalize_staffing_strategy(staffing_strategy)
        stored = AppRepository(repo.conn).staffing_policy()
        holidays = [
            {
                "holiday_date": str(item.get("holiday_date") or "")[:10],
                "holiday_name": str(item.get("holiday_name") or ""),
                "day_type": str(item.get("day_type") or "holiday"),
                "staffing_mode": str(item.get("staffing_mode") or "normal"),
            }
            for item in stored.get("holidays") or []
            if isinstance(item, dict) and str(item.get("holiday_date") or "").strip()
        ]
        return {
            "strategy": strategy,
            "strategy_label": STAFFING_STRATEGIES[strategy],
            "holidays": holidays,
        }

    @staticmethod
    def _policy_snapshot(value: object | None) -> dict:
        raw = dict(value) if isinstance(value, dict) else {}
        strategy = normalize_staffing_strategy(raw.get("strategy"))
        raw["strategy"] = strategy
        raw["strategy_label"] = str(raw.get("strategy_label") or STAFFING_STRATEGIES[strategy])
        raw["holidays"] = [
            {
                **dict(item),
                "day_type": str(item.get("day_type") or "holiday"),
                "staffing_mode": str(item.get("staffing_mode") or "normal"),
            }
            for item in raw.get("holidays") or []
            if isinstance(item, dict)
        ]
        raw.pop("uniform_hourly_cost", None)
        return raw

    def _apply_staffing_policy(self, demands: list[Demand], policy_snapshot: dict) -> list[Demand]:
        strategy = normalize_staffing_strategy(policy_snapshot.get("strategy"))
        result: list[Demand] = []
        for demand in demands:
            base = max(0, int(demand.minimum_staff or 0))
            buffer = max(0, int(demand.buffer_staff or 0))
            effective_strategy = holiday_staffing_strategy(demand.date, strategy, policy_snapshot)
            planned = {
                "cost_control": 0,
                "balanced": math.ceil(buffer / 2),
                "service_guarantee": buffer,
            }[effective_strategy]
            if demand.maximum_staff is not None:
                planned = min(planned, max(0, int(demand.maximum_staff) - base))
            result.append(replace(demand, planned_buffer_staff=planned))
        return result

    def auto_schedule(
        self,
        cycle_id: int,
        progress_callback=None,
        use_position_defaults: bool = True,
        use_forecast_capacity: bool = True,
        max_time_seconds: float | int | None = None,
        staffing_strategy: object | None = None,
        position_scope: object | None = None,
    ) -> SolveResult:
        def report(percent: int, message: str) -> None:
            if progress_callback:
                progress_callback(percent, message)

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            report(5, "读取排班周期与基础数据")
            scope_snapshot = self.position_scope_snapshot(repo, position_scope)
            policy_snapshot = self.staffing_policy_snapshot(repo, staffing_strategy)
            data = self._load_input(
                repo,
                cycle_id,
                use_position_defaults=use_position_defaults,
                use_forecast_capacity=use_forecast_capacity,
                policy_snapshot=policy_snapshot,
            )
            data = self._scope_input(data, scope_snapshot, repo.list_schedule_rows(cycle_id))
            initial_write_guard = self._current_write_guard(repo, cycle_id, data.upstream_schedule)
            report(15, "构建排班约束")
            result = self.scheduler.solve(
                data,
                progress_callback=progress_callback,
                max_time_seconds=max_time_seconds,
                stop_when_sufficient=True,
            )
            result.upstream_schedule = dict(data.upstream_schedule)
            self._decorate_scope_result(result, scope_snapshot)
            base_version_id = None
            if result.status in {"optimal", "feasible"}:
                conn.execute("BEGIN IMMEDIATE")
                self._assert_write_guard_current(repo, cycle_id, initial_write_guard, "自动排班结果")
                base_version = self._ensure_baseline_version(repo, cycle_id)
                base_version_id = int(base_version["version_id"]) if base_version else None
            self._persist_auto_schedule_result(
                repo,
                cycle_id,
                result,
                data.rule_template,
                self._rule_snapshot(data.rules),
                policy_snapshot,
                base_version_id,
                report,
                allow_unsuccessful_result=True,
                scope_snapshot=scope_snapshot,
            )
            return result

    def solve_auto_schedule_snapshot(
        self,
        cycle_id: int,
        progress_callback=None,
        use_position_defaults: bool = True,
        use_forecast_capacity: bool = True,
        max_time_seconds: float | int | None = None,
        require_optimal: bool = False,
        policy_snapshot: dict | None = None,
        position_scope_snapshot: dict | None = None,
    ) -> dict:
        """Load an in-memory input snapshot, close SQLite, then solve it.

        The background runner calls this method.  It deliberately has no write
        side effects, so a killed or expired worker cannot change the live
        schedule.
        """
        def report(percent: int, message: str) -> None:
            if progress_callback:
                progress_callback(percent, message)

        report(5, "读取排班周期与基础数据")
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            policy_snapshot = self._policy_snapshot(policy_snapshot) if policy_snapshot is not None else self.staffing_policy_snapshot(repo)
            scope_snapshot = self.position_scope_snapshot(
                repo,
                position_scope_snapshot.get("position_scope") if isinstance(position_scope_snapshot, dict) else None,
            )
            data = self._load_input(
                repo,
                cycle_id,
                use_position_defaults=use_position_defaults,
                use_forecast_capacity=use_forecast_capacity,
                policy_snapshot=policy_snapshot,
            )
            data = self._scope_input(data, scope_snapshot, repo.list_schedule_rows(cycle_id))
            rule_template = dict(data.rule_template)
            rule_snapshot = self._rule_snapshot(data.rules)
        report(15, "构建排班约束")
        result = self.scheduler.solve(
            data,
            progress_callback=progress_callback,
            max_time_seconds=max_time_seconds,
            require_optimal=require_optimal,
            stop_when_sufficient=True,
        )
        result.upstream_schedule = dict(data.upstream_schedule)
        self._decorate_scope_result(result, scope_snapshot)
        return {
            "result": self.solve_result_to_payload(result),
            "rule_template": rule_template,
            "rule_snapshot": rule_snapshot,
            "policy_snapshot": policy_snapshot,
            **scope_snapshot,
        }

    def solve_candidate_batch_snapshot(
        self,
        cycle_id: int,
        progress_callback=None,
        plan_callback=None,
        policy_snapshot: dict | None = None,
        rule_template_snapshot: dict | None = None,
        rule_snapshot: dict | None = None,
        position_scope_snapshot: dict | None = None,
    ) -> dict:
        """Solve the four candidate profiles from one in-memory input snapshot.

        This is intentionally read-only.  The runner opens SQLite once to load
        the common input and then closes it before it starts the sequential
        solves, so no candidate can accidentally mutate the live schedule.
        """
        def report(percent: int, message: str) -> None:
            if progress_callback:
                progress_callback(percent, message)

        report(3, "读取候选批次的共同排班输入")
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            resolved_policy = self._policy_snapshot(policy_snapshot) if policy_snapshot is not None else self.staffing_policy_snapshot(repo)
            scope_snapshot = self.position_scope_snapshot(
                repo,
                position_scope_snapshot.get("position_scope") if isinstance(position_scope_snapshot, dict) else None,
            )
            data = self._load_input(repo, cycle_id, policy_snapshot=resolved_policy)
            data = self._scope_input(data, scope_snapshot, repo.list_schedule_rows(cycle_id))
            if rule_snapshot is not None:
                if not isinstance(rule_snapshot, dict):
                    raise ValueError("候选批次缺少有效的规则快照。")
                data = replace(data, rules=self._rules_from_snapshot(data.rules, rule_snapshot))
            if rule_template_snapshot is not None:
                if not isinstance(rule_template_snapshot, dict):
                    raise ValueError("候选批次缺少有效的规则模板快照。")
                data = replace(data, rule_template=dict(rule_template_snapshot))
            rule_template = dict(data.rule_template)
            persisted_rule_snapshot = self._rule_snapshot(data.rules)

        plans: list[dict] = []
        total = len(CANDIDATE_PROFILES)
        for index, profile in enumerate(CANDIDATE_PROFILES):
            start_percent = 5 + int((index / total) * 90)
            end_percent = 5 + int(((index + 1) / total) * 90)
            report(start_percent, f"正在生成第 {index + 1}/{total} 份候选方案")

            def profile_progress(percent: int, message: str) -> None:
                scaled = start_percent + int(max(0, min(100, percent)) * (end_percent - start_percent) / 100)
                report(scaled, f"{profile}：{message}")

            try:
                result = self.scheduler.solve(
                    self._candidate_profile_input(data, profile),
                    progress_callback=profile_progress,
                    require_optimal=True,
                )
                result.upstream_schedule = dict(data.upstream_schedule)
                self._decorate_scope_result(result, scope_snapshot)
                item = {
                    "profile": profile,
                    "result": self.solve_result_to_payload(result),
                }
            except Exception as exc:
                item = {"profile": profile, "error": str(exc)}
            plans.append(item)
            if plan_callback:
                plan_callback(dict(item), list(plans))
            report(end_percent, f"{profile} 候选已完成")

        report(100, "四份候选已依次完成")
        return {
            "plans": plans,
            "rule_template": rule_template,
            "rule_snapshot": persisted_rule_snapshot,
            "policy_snapshot": resolved_policy,
            **scope_snapshot,
        }

    def _candidate_profile_input(self, data: ScheduleInput, profile: str) -> ScheduleInput:
        if profile not in CANDIDATE_PROFILES:
            raise ValueError("候选方案仅支持 coverage / cost / fairness / preference。")
        return replace(
            data,
            rules=self._candidate_profile_rules(data.rules, profile),
            candidate_coverage_weight=3 if profile == "coverage" else 1,
            candidate_cost_weight=1 if profile == "cost" else 0,
        )

    def _candidate_profile_rules(self, rules: dict[str, RuleConfig], profile: str) -> dict[str, RuleConfig]:
        multipliers = {
            "coverage": {"S01": 0.4, "S08": 0.4, "S09": 0.4, "S10": 0.4, "S11": 0.4},
            "cost": {"S01": 0.3, "S08": 0.3, "S09": 0.3, "S10": 0.3, "S11": 0.3},
            "fairness": {"S01": 0.7, "S08": 3.0, "S09": 3.0, "S10": 3.0, "S11": 0.5},
            "preference": {"S01": 3.0, "S08": 0.5, "S09": 0.5, "S10": 0.5, "S11": 3.0},
        }[profile]
        result = dict(rules)
        for key, multiplier in multipliers.items():
            config = result.get(key)
            if config:
                result[key] = replace(config, weight=max(1, int(round(config.weight * multiplier))))
        if profile == "coverage":
            # Coverage keeps the two competing soft dimensions deliberately
            # neutral; the coverage term itself is the profile's only boost.
            for key in ("S08", "S11"):
                config = result.get(key)
                if config:
                    result[key] = replace(config, weight=1)
        return result

    def apply_background_auto_schedule_result(
        self,
        cycle_id: int,
        payload: dict,
        expected_base_version_id: int | None,
        expected_write_guard: dict | None = None,
        progress_callback=None,
    ) -> SolveResult:
        """Apply a finished worker result only when the live base is unchanged."""
        result = self.solve_result_from_payload(payload.get("result") or {})
        if result.status not in {"optimal", "feasible"}:
            raise ValueError("未完成或未找到可行方案的后台任务不能写入班表。")
        rule_template = payload.get("rule_template") or {}
        rule_snapshot = payload.get("rule_snapshot") or {}
        policy_snapshot = payload.get("policy_snapshot") or {}
        scope_snapshot = position_scope_contract(payload.get("position_scope") or [], payload.get("backup_mode"))
        self._decorate_scope_result(result, scope_snapshot)
        if not isinstance(rule_template, dict) or not isinstance(rule_snapshot, dict) or not isinstance(policy_snapshot, dict):
            raise ValueError("后台任务结果缺少规则快照。")
        if not result.upstream_schedule and isinstance((expected_write_guard or {}).get("upstream_schedule"), dict):
            result.upstream_schedule = dict(expected_write_guard["upstream_schedule"])
        result_guard = self._write_guard_from_parts(
            expected_base_version_id,
            result.upstream_schedule,
            str((expected_write_guard or {}).get("input_fingerprint") or ""),
        )
        expected_fingerprint = str((expected_write_guard or {}).get("fingerprint") or "")
        if expected_fingerprint and result.upstream_schedule and expected_fingerprint != result_guard["fingerprint"]:
            raise BaseVersionChangedError(
                "后台排班结果已过期：求解时使用的上一期正式发布与任务启动时不同，当前班表未改动；请重新运行自动排班。"
            )
        with self.db.session() as conn:
            # Make the version check and subsequent live-schedule write one
            # SQLite write transaction. A concurrent adjustment therefore
            # either commits first (and makes this result stale), or waits
            # until this successful result has produced its new version.
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            current = repo.current_schedule_version(cycle_id)
            current_version_id = int(current["version_id"]) if current else None
            if current_version_id != expected_base_version_id:
                raise BaseVersionChangedError("班表基础版本已变化；后台结果未写入。")
            self._assert_write_guard_current(repo, cycle_id, expected_write_guard, "后台排班结果")
            self._persist_auto_schedule_result(
                repo,
                cycle_id,
                result,
                rule_template,
                rule_snapshot,
                self._policy_snapshot(policy_snapshot),
                expected_base_version_id,
                progress_callback,
                allow_unsuccessful_result=False,
                scope_snapshot=scope_snapshot,
            )
        return result

    def apply_candidate_plan_result(
        self,
        cycle_id: int,
        result_payload: dict,
        rule_template: dict,
        rule_snapshot: dict,
        policy_snapshot: dict,
        expected_base_version_id: int | None,
        profile: str,
        note: str = "",
        position_scope_snapshot: dict | None = None,
        expected_write_guard: dict | None = None,
    ) -> tuple[SolveResult, dict | None]:
        """Apply one stored candidate through the normal auto-run write chain.

        Candidate generation never calls this method.  The base-version check
        and all live writes stay in one SQLite transaction so an intervening
        edit makes the selected plan stale instead of overwriting it.
        """
        result = self.solve_result_from_payload(result_payload)
        if result.status != "optimal":
            raise ValueError("只有已完成并证明最优的候选方案可以应用。")
        if not isinstance(rule_template, dict) or not isinstance(rule_snapshot, dict) or not isinstance(policy_snapshot, dict):
            raise ValueError("候选方案缺少原始规则或策略快照。")
        if not result.upstream_schedule and isinstance((expected_write_guard or {}).get("upstream_schedule"), dict):
            result.upstream_schedule = dict(expected_write_guard["upstream_schedule"])
        result_guard = self._write_guard_from_parts(
            expected_base_version_id,
            result.upstream_schedule,
            str((expected_write_guard or {}).get("input_fingerprint") or ""),
        )
        expected_fingerprint = str((expected_write_guard or {}).get("fingerprint") or "")
        if expected_fingerprint and result.upstream_schedule and expected_fingerprint != result_guard["fingerprint"]:
            raise BaseVersionChangedError(
                "候选方案已过期：生成时使用的上一期正式发布与候选批次启动时不同，当前班表未改动；请重新生成候选。"
            )
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            current = repo.current_schedule_version(cycle_id)
            current_version_id = int(current["version_id"]) if current else None
            if current_version_id != expected_base_version_id:
                raise BaseVersionChangedError("班表基础版本已变化；候选方案未写入。")
            self._assert_write_guard_current(repo, cycle_id, expected_write_guard, "候选方案")
            profile_label = {
                "coverage": "覆盖优先",
                "cost": "精简用工",
                "fairness": "公平优先",
                "preference": "偏好优先",
            }.get(profile, profile)
            version_note = f"候选方案应用：{profile_label}。"
            if note.strip():
                version_note = f"{version_note} {note.strip()}"
            version = self._persist_auto_schedule_result(
                repo,
                cycle_id,
                result,
                rule_template,
                rule_snapshot,
                self._policy_snapshot(policy_snapshot),
                expected_base_version_id,
                allow_unsuccessful_result=False,
                version_action="candidate_plan_apply",
                version_note=version_note,
                scope_snapshot=position_scope_snapshot,
            )
        return result, version

    def _persist_auto_schedule_result(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        result: SolveResult,
        rule_template: dict,
        rule_snapshot: dict,
        policy_snapshot: dict,
        base_version_id: int | None,
        progress_callback=None,
        allow_unsuccessful_result: bool = False,
        version_action: str = "auto_run",
        version_note: str | None = None,
        scope_snapshot: dict | None = None,
    ) -> dict | None:
        def report(percent: int, message: str) -> None:
            if progress_callback:
                progress_callback(percent, message)

        if result.status not in {"optimal", "feasible"}:
            if allow_unsuccessful_result:
                report(100, "排班未完成，当前班表保持不变")
                return None
            raise ValueError("未完成或未找到可行方案的后台任务不能写入班表。")

        scope_contract = position_scope_contract(
            (scope_snapshot or {}).get("position_scope") or [],
            (scope_snapshot or {}).get("backup_mode"),
        )
        repo.replace_schedule_run_config(
            cycle_id,
            rule_template,
            rule_snapshot,
            policy_snapshot=policy_snapshot,
            position_scope=scope_contract["position_scope"],
            backup_mode=scope_contract["backup_mode"],
        )
        report(82, "写入自动班表")
        repo.replace_auto_schedule(
            cycle_id,
            result.assignments,
            [],
            position_scope=scope_contract["position_scope"] or None,
        )
        report(90, "校验当前班表")
        validation_conflicts = self._validate_current_schedule(repo, cycle_id)
        repo.replace_conflicts(cycle_id, validation_conflicts)
        self._refresh_rest_debt(repo, cycle_id)
        scorecard = self._refresh_scorecard(repo, cycle_id)
        scorecard = self._with_solve_score_breakdown(scorecard, result.score_breakdown)
        repo.replace_scorecard(cycle_id, scorecard)
        result.conflicts = validation_conflicts
        result.scorecard = scorecard
        result.summary = f"{result.summary} 本次评分 {scorecard['overall_score']} 分。"
        version = self._create_version_from_current(
            repo,
            cycle_id,
            version_action,
            base_version_id=base_version_id,
            note=version_note or result.summary,
            scorecard_override=scorecard,
            upstream_schedule=result.upstream_schedule,
        )
        report(100, "排班完成")
        return version

    @staticmethod
    def solve_result_to_payload(result: SolveResult) -> dict:
        return {
            "status": result.status,
            "engine": result.engine,
            "summary": result.summary,
            "score_breakdown": [dict(item) for item in result.score_breakdown],
            "termination_reason": result.termination_reason,
            "elapsed_seconds": result.elapsed_seconds,
            "objective_value": result.objective_value,
            "best_objective_bound": result.best_objective_bound,
            "objective_gap": result.objective_gap,
            "model_statistics": dict(result.model_statistics),
            "upstream_schedule": dict(result.upstream_schedule),
            "position_scope": list(result.position_scope),
            "backup_mode": result.backup_mode,
            "scheduling_mode": result.scheduling_mode,
            "scheduling_mode_label": result.scheduling_mode_label,
            "scheduling_mode_description": result.scheduling_mode_description,
            "assignments": [
                {
                    "date": item.date.isoformat(),
                    "employee_id": item.employee_id,
                    "shift_id": item.shift_id,
                    "position_name": item.position_name,
                    "is_backup": item.is_backup,
                    "source": item.source,
                    "explanation": item.explanation,
                }
                for item in result.assignments
            ],
            "conflicts": [
                {
                    "conflict_type": item.conflict_type,
                    "message": item.message,
                    "suggestion": item.suggestion,
                    "severity": item.severity,
                    "date": item.date.isoformat() if item.date else None,
                    "shift_id": item.shift_id,
                    "employee_id": item.employee_id,
                    "root_cause_category": item.root_cause_category,
                    "required_count": item.required_count,
                    "assigned_count": item.assigned_count,
                    "gap_count": item.gap_count,
                    "excluded_candidates": item.excluded_candidates,
                    "repair_options": item.repair_options,
                    "explain_text": item.explain_text,
                    "next_best_action": item.next_best_action,
                    "metadata": item.metadata,
                }
                for item in result.conflicts
            ],
        }

    @staticmethod
    def solve_result_from_payload(payload: dict) -> SolveResult:
        def optional_float(value: object) -> float | None:
            if value is None:
                return None
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        assignments = [
            Assignment(
                date=date.fromisoformat(str(item["date"])),
                employee_id=int(item["employee_id"]),
                shift_id=int(item["shift_id"]),
                position_name=str(item.get("position_name") or ""),
                is_backup=bool(item.get("is_backup")),
                source=str(item.get("source") or "auto"),
                explanation=str(item.get("explanation") or ""),
            )
            for item in payload.get("assignments") or []
        ]
        conflicts = [
            Conflict(
                conflict_type=str(item.get("conflict_type") or "unknown"),
                message=str(item.get("message") or ""),
                suggestion=str(item.get("suggestion") or ""),
                severity=str(item.get("severity") or "warning"),
                date=date.fromisoformat(str(item["date"])) if item.get("date") else None,
                shift_id=int(item["shift_id"]) if item.get("shift_id") is not None else None,
                employee_id=int(item["employee_id"]) if item.get("employee_id") is not None else None,
                root_cause_category=str(item.get("root_cause_category") or "unknown"),
                required_count=item.get("required_count"),
                assigned_count=item.get("assigned_count"),
                gap_count=item.get("gap_count"),
                excluded_candidates=list(item.get("excluded_candidates") or []),
                repair_options=list(item.get("repair_options") or []),
                explain_text=str(item.get("explain_text") or ""),
                next_best_action=str(item.get("next_best_action") or ""),
                metadata=dict(item.get("metadata") or {}),
            )
            for item in payload.get("conflicts") or []
        ]
        raw_model_statistics = payload.get("model_statistics") or {}
        return SolveResult(
            status=str(payload.get("status") or "unknown"),
            assignments=assignments,
            conflicts=conflicts,
            engine=str(payload.get("engine") or "unknown"),
            summary=str(payload.get("summary") or ""),
            score_breakdown=[dict(item) for item in payload.get("score_breakdown") or []],
            termination_reason=str(payload.get("termination_reason") or ""),
            elapsed_seconds=optional_float(payload.get("elapsed_seconds")),
            objective_value=optional_float(payload.get("objective_value")),
            best_objective_bound=optional_float(payload.get("best_objective_bound")),
            objective_gap=optional_float(payload.get("objective_gap")),
            model_statistics=dict(raw_model_statistics) if isinstance(raw_model_statistics, dict) else {},
            upstream_schedule=dict(payload.get("upstream_schedule") or {}),
            position_scope=[str(item) for item in payload.get("position_scope") or []],
            backup_mode=str(payload.get("backup_mode") or "disabled"),
            scheduling_mode=str(payload.get("scheduling_mode") or "legacy_unscoped"),
            scheduling_mode_label=str(payload.get("scheduling_mode_label") or "历史全范围排班"),
            scheduling_mode_description=str(payload.get("scheduling_mode_description") or "该结果创建于岗位范围契约启用前。"),
        )

    def schedule_rows(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            return [dict(row) for row in ScheduleRepository(conn).list_schedule_rows(cycle_id)]

    def conflict_rows(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            return [self._conflict_row_to_dict(dict(row)) for row in ScheduleRepository(conn).list_conflict_rows(cycle_id)]

    def demand_rows(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            period_rows = [dict(row) for row in repo.list_demand_rows(cycle_id)]
            result: list[dict] = []

            for row in period_rows:
                row["staffing_source"] = "period_adjustment"
                row["staffing_source_label"] = "本期调整"
                result.append(row)

            def has_period_adjustment(day: date, shift_id: int, position_name: str) -> bool:
                return any(
                    str(row.get("demand_date") or "") == day.isoformat()
                    and int(row.get("shift_id") or -1) == shift_id
                    and (
                        not str(row.get("position_name") or "").strip()
                        or not position_name
                        or _positions_match(str(row.get("position_name") or ""), position_name)
                    )
                    for row in period_rows
                )

            for day in cycle_dates(cycle):
                for default in repo.staffing_defaults():
                    if default.get("is_active") in (0, False, "0", "否"):
                        continue
                    minimum_staff = max(0, int(default.get("minimum_staff") or 0))
                    maximum_staff = default.get("maximum_staff")
                    if minimum_staff <= 0 and maximum_staff in (None, ""):
                        continue
                    shift_id = int(default["shift_id"])
                    position_name = str(default.get("position_name") or "").strip()
                    if has_period_adjustment(day, shift_id, position_name):
                        continue
                    result.append(
                        {
                            "demand_date": day.isoformat(),
                            "shift_id": shift_id,
                            "shift_code": default.get("shift_code", ""),
                            "shift_name": default.get("shift_name", ""),
                            "position_name": position_name,
                            "minimum_staff": minimum_staff,
                            "maximum_staff": maximum_staff,
                            "buffer_staff": 0,
                            "forecast_volume": None,
                            "forecast_hour": None,
                            "source": "position_default",
                            "staffing_source": "position_default",
                            "staffing_source_label": "岗位默认",
                        }
                    )
            return sorted(
                result,
                key=lambda row: (
                    str(row.get("demand_date") or ""),
                    str(row.get("shift_code") or ""),
                    str(row.get("position_name") or ""),
                ),
            )

    def forecast_rows(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            return self._forecast_rows_from_repo(repo, cycle_id)

    def _forecast_rows_from_repo(self, repo: ScheduleRepository, cycle_id: int) -> list[dict]:
        shifts = {shift.id: shift for shift in repo.list_shifts(work_only=True)}
        staffing_rows = [
            row
            for row in repo.staffing_defaults()
            if row.get("is_active") not in (0, False, "0", "否")
        ]
        result: list[dict] = []
        for saved in repo.list_forecast_interval_rows(cycle_id):
            row = dict(saved)
            raw_volume = float(row.get("forecast_volume") or 0)
            correction_percent = float(row.get("correction_percent") or 0)
            effective_volume = round(max(0.0, raw_volume * (1 + correction_percent / 100)), 4)
            start = int(row["start_minute"])
            end = int(row["end_minute"])
            position_name = str(row.get("position_name") or "")
            covered_shifts = [shift for shift in shifts.values() if _shift_overlaps_forecast(shift, start, end)]
            covered_shift_ids = {shift.id for shift in covered_shifts}
            matched_staffing = [
                item
                for item in staffing_rows
                if (not position_name or _positions_match(str(item.get("position_name") or ""), position_name))
                and int(item.get("shift_id") or -1) in covered_shift_ids
            ]
            staffing_minimum = sum(int(item.get("minimum_staff") or 0) for item in matched_staffing)
            staffing_maximum = (
                sum(int(item["maximum_staff"]) for item in matched_staffing)
                if matched_staffing and all(item.get("maximum_staff") not in (None, "") for item in matched_staffing)
                else None
            )
            cpd = repo.cpd_for_position(position_name)
            forecast_staff = math.ceil(effective_volume / cpd) if cpd > 0 else 0
            required_staff = max(staffing_minimum, forecast_staff)
            row.update(
                time_range=f"{start // 60:02d}:{start % 60:02d}-{end // 60:02d}:{end % 60:02d}",
                raw_forecast_volume=raw_volume,
                correction_percent=correction_percent,
                effective_forecast_volume=effective_volume,
                manual_minimum_staff=staffing_minimum,
                staffing_minimum_staff=staffing_minimum,
                staffing_maximum_staff=staffing_maximum,
                forecast_cpd=cpd,
                required_staff=required_staff,
                over_maximum_risk=staffing_maximum is not None and required_staff > staffing_maximum,
                maximum_risk_label="超过岗位上限" if staffing_maximum is not None and required_staff > staffing_maximum else "未超过",
            )
            result.append(row)
        return result

    @staticmethod
    def _legacy_demand_fingerprint(rows: list[dict]) -> str:
        payload = [
            {
                key: row.get(key)
                for key in (
                    "id",
                    "cycle_id",
                    "demand_date",
                    "shift_id",
                    "position_name",
                    "minimum_staff",
                    "buffer_staff",
                    "maximum_staff",
                    "forecast_volume",
                    "forecast_hour",
                    "source",
                    "notes",
                    "created_at",
                )
            }
            for row in rows
        ]
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def legacy_demand_retirement_preview(self, cycle_id: int) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            rows = [dict(row) for row in repo.list_demand_rows(cycle_id)]
            current_version = repo.current_schedule_version(cycle_id)
            staffing_defaults = repo.staffing_defaults()
            preview_rows: list[dict] = []
            for row in rows:
                fallback = next(
                    (
                        item
                        for item in staffing_defaults
                        if int(item.get("shift_id") or -1) == int(row.get("shift_id") or -2)
                        and _positions_match(str(item.get("position_name") or ""), str(row.get("position_name") or ""))
                    ),
                    None,
                )
                preview_rows.append(
                    {
                        "id": int(row["id"]),
                        "demand_date": str(row.get("demand_date") or ""),
                        "shift_name": str(row.get("shift_name") or ""),
                        "position_name": str(row.get("position_name") or ""),
                        "minimum_staff": int(row.get("minimum_staff") or 0),
                        "maximum_staff": row.get("maximum_staff"),
                        "source": str(row.get("source") or ""),
                        "fallback_minimum_staff": int((fallback or {}).get("minimum_staff") or 0),
                        "fallback_maximum_staff": (fallback or {}).get("maximum_staff"),
                    }
                )
            return {
                "cycle_id": cycle_id,
                "cycle_status": cycle.status,
                "row_count": len(rows),
                "rows": preview_rows,
                "can_apply": cycle.status == "draft" and bool(rows),
                "write_guard": {
                    "base_version_id": int(current_version["version_id"]) if current_version else None,
                    "rows_fingerprint": self._legacy_demand_fingerprint(rows),
                },
            }

    def retire_legacy_demands(self, cycle_id: int, write_guard: object) -> dict:
        if not isinstance(write_guard, dict):
            raise ValueError("旧周期人数停用缺少有效的预览凭据。")
        expected_version = write_guard.get("base_version_id")
        expected_version = None if expected_version in (None, "") else int(expected_version)
        expected_fingerprint = str(write_guard.get("rows_fingerprint") or "")
        if not expected_fingerprint:
            raise ValueError("旧周期人数停用缺少行指纹，请重新预览。")
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            if cycle.status != "draft":
                raise ValueError("只有草稿周期可以停用旧周期人数；历史或已发布周期保持不变。")
            current_version = repo.current_schedule_version(cycle_id)
            current_version_id = int(current_version["version_id"]) if current_version else None
            rows = [dict(row) for row in repo.list_demand_rows(cycle_id)]
            if current_version_id != expected_version or self._legacy_demand_fingerprint(rows) != expected_fingerprint:
                raise ValueError("周期人数或班表版本已变化，请重新预览后再应用。")
            if not rows:
                raise ValueError("当前没有需要停用的旧周期人数。")
            retired = repo.retire_demand_rows(cycle_id, "cycle_staffing_replaced_by_position_bounds_and_forecast")
            return {
                "cycle_id": cycle_id,
                "retired": retired,
                "base_version_id": current_version_id,
                "rows_fingerprint": expected_fingerprint,
            }

    def save_demands(self, cycle_id: int, rows: list[dict]) -> int:
        with self.db.session() as conn:
            period_rows = [row for row in rows if row.get("staffing_source") != "position_default"]
            return ScheduleRepository(conn).save_demand_rows(cycle_id, period_rows)

    def save_leave_quotas(self, rows: list[dict]) -> int:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            employee_lookup = repo.employee_name_to_id()
            count = 0
            for row in rows:
                employee_key = str(row.get("employee_code") or row.get("employee_name") or row.get("name") or "").strip()
                employee_id = employee_lookup.get(employee_key)
                leave_type = str(row.get("leave_type") or "").strip()
                quota_year = row.get("quota_year")
                if employee_id is None or not leave_type or quota_year in (None, ""):
                    continue
                conn.execute(
                    """
                    INSERT INTO leave_quota(
                        employee_id, leave_type, quota_year, entitlement_days, used_days, notes, updated_at
                    )
                    VALUES(?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(employee_id, leave_type, quota_year) DO UPDATE SET
                        entitlement_days = excluded.entitlement_days,
                        used_days = excluded.used_days,
                        notes = excluded.notes,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        employee_id,
                        leave_type,
                        int(quota_year),
                        float(row.get("entitlement_days") or 0),
                        float(row.get("used_days") or 0),
                        str(row.get("notes") or ""),
                    ),
                )
                count += 1
            return count

    def save_position_assignments(self, rows: list[dict]) -> int:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            employee_lookup = repo.employee_name_to_id()
            count = 0
            for row in rows:
                employee_key = str(row.get("employee_code") or row.get("employee_name") or row.get("name") or "").strip()
                employee_id = employee_lookup.get(employee_key)
                position_name = str(row.get("position_name") or "").strip()
                effective_from = _date_text(row.get("effective_from"))
                if employee_id is None or not position_name or not effective_from:
                    continue
                conn.execute(
                    """
                    INSERT INTO position_assignment(
                        employee_id, position_name, effective_from, effective_to, reason
                    )
                    VALUES(?, ?, ?, ?, ?)
                    """,
                    (
                        employee_id,
                        position_name,
                        effective_from,
                        _date_text(row.get("effective_to")),
                        str(row.get("reason") or ""),
                    ),
                )
                count += 1
            return count

    def resolve_conflict_offline(self, conflict_id: int, note: str, operator_name: str = "本机用户") -> None:
        with self.db.session() as conn:
            conn.execute(
                """
                UPDATE schedule_conflict
                SET resolution_status = 'offline_resolved',
                    resolution_note = ?,
                    resolved_by = ?,
                    resolved_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (note, operator_name, conflict_id),
            )

    def confirm_cycle(self, cycle_id: int, operator_name: str = "本机用户") -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            conflicts = [dict(row) for row in repo.list_conflict_rows(cycle_id)]
            blocking = [
                row
                for row in conflicts
                if row.get("severity") == "error" and row.get("resolution_status") != "offline_resolved"
            ]
            if blocking:
                return blocking
            schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
            snapshot = {"schedule": schedule_rows, "conflicts": conflicts}
            conn.execute(
                """
                INSERT INTO schedule_archive(cycle_id, archived_by, snapshot_json, notes)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(cycle_id) DO UPDATE SET
                    archived_at = CURRENT_TIMESTAMP,
                    archived_by = excluded.archived_by,
                    snapshot_json = excluded.snapshot_json,
                    notes = excluded.notes
                """,
                (cycle_id, operator_name, json.dumps(snapshot, ensure_ascii=False, default=str), "确认班表归档"),
            )
            conn.execute(
                "UPDATE schedule_cycle SET status = 'confirmed', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (cycle_id,),
            )
            conn.execute(
                "UPDATE schedule_detail SET status = 'confirmed', updated_at = CURRENT_TIMESTAMP WHERE cycle_id = ?",
                (cycle_id,),
            )
            return []



    def validate_cycle(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            conflicts = self._validate_current_schedule(repo, cycle_id)
            repo.replace_conflicts(cycle_id, conflicts)
            self._refresh_rest_debt(repo, cycle_id)
            self._refresh_scorecard(repo, cycle_id)
            return [self._conflict_to_dict(item) for item in conflicts]

    def schedule_matrix(
        self,
        cycle_id: int,
        row_axis: str = "date",
        column_axis: str = "employee",
        employee_label_fields: list[str] | None = None,
    ) -> dict:
        if {row_axis, column_axis} != {"date", "employee"}:
            raise ValueError("班表矩阵只支持日期和员工两个轴互换。")
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            data = self._load_input(repo, cycle_id)
            rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        return self._schedule_matrix_from_rows(data, rows, row_axis, column_axis, employee_label_fields)

    def _schedule_matrix_from_rows(
        self,
        data: ScheduleInput,
        rows: list[dict],
        row_axis: str = "date",
        column_axis: str = "employee",
        employee_label_fields: list[str] | None = None,
    ) -> dict:
        if {row_axis, column_axis} != {"date", "employee"}:
            raise ValueError("班表矩阵只支持日期和员工两个轴互换。")
        cycle = data.cycle
        employees = data.employees
        dates = [item.isoformat() for item in cycle_dates(cycle)]
        fields = employee_label_fields or ["name", "employee_code"]
        employee_labels = {employee.id: self._employee_label(employee, fields) for employee in employees}
        shift_names = {shift.id: shift.name for shift in data.shifts}
        cell_values: dict[tuple[str, int], str] = {}
        for row in rows:
            value = row.get("shift_name") or shift_names.get(self._payload_int(row.get("shift_id")) or 0, "")
            if value and int(row.get("is_locked") or 0):
                value = f"{value}[锁]"
            cell_values[(str(row["schedule_date"]), int(row["employee_id"]))] = value
        if row_axis == "date":
            columns = [("row_label", "日期")] + [(f"employee:{employee.id}", employee_labels[employee.id]) for employee in employees]
            matrix_rows = []
            for day in dates:
                item = {"row_label": day, "_row_date": day}
                for employee in employees:
                    item[f"employee:{employee.id}"] = cell_values.get((day, employee.id), "")
                matrix_rows.append(item)
        else:
            columns = [("row_label", "员工")] + [(f"date:{day}", day) for day in dates]
            matrix_rows = []
            for employee in employees:
                item = {"row_label": employee_labels[employee.id], "_row_employee_id": employee.id}
                for day in dates:
                    item[f"date:{day}"] = cell_values.get((day, employee.id), "")
                matrix_rows.append(item)
        return {"row_axis": row_axis, "column_axis": column_axis, "columns": columns, "rows": matrix_rows}




    def _payload_int(self, value: object) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(float(str(value)))
        except (TypeError, ValueError):
            return None






    def _employee_label(self, employee: Employee, fields: list[str]) -> str:
        values = {
            "name": employee.name,
            "alias": employee.alias,
            "employee_code": employee.employee_code,
        }
        if fields == ["name", "alias"]:
            if values["name"] and values["alias"]:
                return f"{values['name']}({values['alias']})"
            return values["name"] or values["alias"] or values["employee_code"]
        parts = [values[field] for field in fields if field in values and values[field]]
        return " / ".join(parts) or employee.name or employee.employee_code

    def _load_input(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        use_position_defaults: bool = True,
        use_forecast_capacity: bool = True,
        policy_snapshot: dict | None = None,
    ) -> ScheduleInput:
        cycle = repo.get_cycle(cycle_id)
        employees = repo.list_employees(active_only=False)
        shifts = repo.list_shifts(work_only=True)
        position_defaults = repo.position_defaults()
        forecast_intervals = [
            interval
            for interval in repo.list_forecast_intervals(cycle_id)
            if use_forecast_capacity and self._position_uses_forecast(position_defaults, interval.position_name)
        ]
        cpd_by_assignment: dict[tuple[int, str, date], float] = {}
        for interval in forecast_intervals:
            matched_positions = [
                saved_name
                for saved_name in position_defaults
                if interval.position_name and _positions_match(saved_name, interval.position_name)
            ]
            for employee in employees:
                cpd = repo.cpd_for_assignment(employee.id, interval.position_name, interval.date)
                if not cpd:
                    for position_name in matched_positions:
                        cpd = repo.cpd_for_assignment(employee.id, position_name, interval.date)
                        if cpd:
                            break
                if cpd and cpd > 0:
                    cpd_positions = {interval.position_name}
                    cpd_positions.update(matched_positions)
                    for position_name in cpd_positions:
                        cpd_by_assignment[(employee.id, position_name, interval.date)] = cpd
        demands = repo.list_demands(cycle_id)
        if use_position_defaults:
            demands = self._with_staffing_default_demands(cycle, repo.staffing_defaults(), demands)
        if policy_snapshot is not None:
            resolved_policy = self._policy_snapshot(policy_snapshot)
        else:
            run_config = repo.get_schedule_run_config(cycle_id) or {}
            saved_policy = run_config.get("policy_snapshot")
            if isinstance(saved_policy, dict) and saved_policy:
                resolved_policy = self._policy_snapshot(saved_policy)
            else:
                resolved_policy = self.staffing_policy_snapshot(repo)
        demands = self._apply_staffing_policy(demands, resolved_policy)
        rules = rule_configs_from_rows(repo.list_rule_rows())
        rule_template = self._active_rule_template(repo)
        previous_schedule_facts, upstream_schedule = self._previous_published_schedule_context(repo, cycle)
        return ScheduleInput(
            cycle=cycle,
            employees=employees,
            shifts=shifts,
            demands=demands,
            requests=repo.list_requests(cycle_id),
            backup_positions=repo.backup_positions_by_employee(),
            locked_assignments=repo.locked_assignments(cycle_id),
            position_assignments=repo.position_assignments_by_employee(),
            forecast_intervals=forecast_intervals,
            cpd_by_assignment=cpd_by_assignment,
            rules=rules,
            rule_template=rule_template,
            staffing_policy=resolved_policy,
            history_shift_counts=self._history_shift_counts(repo, cycle),
            history_stats=self._history_stats(repo, cycle),
            previous_schedule_facts=previous_schedule_facts,
            upstream_schedule=upstream_schedule,
        )

    def _scope_input(
        self,
        data: ScheduleInput,
        scope_snapshot: dict,
        schedule_rows: list[object] | None = None,
    ) -> ScheduleInput:
        scope = list(scope_snapshot.get("position_scope") or [])
        selected_positions = set(scope)
        days = cycle_dates(data.cycle)
        employees = [
            employee
            for employee in data.employees
            if any(
                _any_position_matches(data.primary_position_at(employee, day), scope)
                for day in days
            )
        ]
        employee_ids = {employee.id for employee in employees}
        employee_by_id = {employee.id: employee for employee in employees}
        shift_by_id = {shift.id: shift for shift in data.shifts}
        backup_positions = {}
        if scope_snapshot.get("backup_mode") == "within_scope":
            backup_positions = {
                employee_id: {
                    position_name
                    for position_name in positions
                    if _any_position_matches(position_name, scope)
                }
                for employee_id, positions in data.backup_positions.items()
                if employee_id in employee_ids
            }
        locked_by_key = {
            (item.employee_id, item.date): item
            for item in data.locked_assignments
            if item.employee_id in employee_ids
        }
        rows_by_key: dict[tuple[int, date], dict] = {}
        for raw_row in schedule_rows or []:
            row = dict(raw_row)
            employee_id = int(row.get("employee_id") or 0)
            if employee_id not in employee_ids:
                continue
            schedule_date = date.fromisoformat(str(row.get("schedule_date") or "")[:10])
            rows_by_key[(employee_id, schedule_date)] = row
            employee = employee_by_id[employee_id]
            row_position = str(row.get("position_name") or "")
            if not row_position:
                shift = shift_by_id.get(self._payload_int(row.get("shift_id")) or 0)
                row_position = str(shift.position_name if shift else "")
            primary_in_scope = _any_position_matches(data.primary_position_at(employee, schedule_date), selected_positions)
            row_is_mutable = (
                primary_in_scope
                and not int(row.get("is_locked") or 0)
                and str(row.get("source") or "") == "auto"
                and _any_position_matches(row_position, selected_positions)
            )
            if not row_is_mutable:
                locked_by_key[(employee_id, schedule_date)] = LockedAssignment(
                    date=schedule_date,
                    employee_id=employee_id,
                    shift_id=self._payload_int(row.get("shift_id")),
                    position_name=row_position,
                )

        requests = [item for item in data.requests if item.employee_id in employee_ids or item.employee_id is None]
        for employee in employees:
            for day in days:
                if _any_position_matches(data.primary_position_at(employee, day), selected_positions):
                    continue
                key = (employee.id, day)
                if key in rows_by_key:
                    continue
                locked_by_key[key] = LockedAssignment(day, employee.id, None, "")
                requests.append(
                    Request(
                        employee_id=employee.id,
                        request_date=day,
                        request_type="unavailable",
                        raw_value="本次排班岗位范围外",
                        source="position_scope_freeze",
                    )
                )
        return replace(
            data,
            employees=employees,
            demands=[item for item in data.demands if _any_position_matches(item.position_name, scope)],
            requests=requests,
            backup_positions=backup_positions,
            locked_assignments=list(locked_by_key.values()),
            position_assignments={key: value for key, value in data.position_assignments.items() if key in employee_ids},
            forecast_intervals=[item for item in data.forecast_intervals if _any_position_matches(item.position_name, scope)],
            cpd_by_assignment={
                key: value
                for key, value in data.cpd_by_assignment.items()
                if key[0] in employee_ids and _any_position_matches(key[1], scope)
            },
            history_shift_counts={key: value for key, value in data.history_shift_counts.items() if key[0] in employee_ids},
            history_stats={key: value for key, value in data.history_stats.items() if key in employee_ids},
        )

    def _merge_scoped_schedule_rows(
        self,
        data: ScheduleInput,
        base_rows: list[dict],
        assignments: list[Assignment],
        scope_snapshot: dict,
    ) -> list[dict]:
        selected_positions = set(scope_snapshot.get("position_scope") or [])
        if not selected_positions:
            selected_positions = {
                str(item.position_name or "").strip()
                for item in assignments
                if str(item.position_name or "").strip()
            }
        rows_by_key: dict[tuple[int, str], dict] = {}
        protected_keys: set[tuple[int, str]] = set()
        for raw_row in base_rows:
            row = dict(raw_row)
            key = (int(row.get("employee_id") or 0), str(row.get("schedule_date") or "")[:10])
            if not key[1]:
                continue
            mutable = (
                not int(row.get("is_locked") or 0)
                and str(row.get("source") or "") == "auto"
                and _any_position_matches(str(row.get("position_name") or ""), selected_positions)
            )
            if mutable:
                continue
            rows_by_key[key] = row
            protected_keys.add(key)
        for assignment in assignments:
            if not _any_position_matches(assignment.position_name, selected_positions):
                continue
            key = (int(assignment.employee_id), assignment.date.isoformat())
            if key in protected_keys:
                continue
            rows_by_key[key] = self._row_from_assignment(data, assignment)
        return sorted(
            rows_by_key.values(),
            key=lambda item: (
                str(item.get("schedule_date") or ""),
                str(item.get("shift_code") or ""),
                str(item.get("employee_code") or ""),
                int(item.get("employee_id") or 0),
            ),
        )


    def _active_rule_template(self, repo: ScheduleRepository) -> dict:
        selected = AppRepository(repo.conn).get_json(RULE_TEMPLATE_CONFIG_KEY, {}) or {}
        template_id = str(selected.get("template_id") or "")
        if not template_id or template_id not in RULE_TEMPLATE_MAP:
            return {
                "template_id": "custom",
                "template_name": "自定义规则",
                "description": "排班规则已单独调整，当前不再等同于任一预设模板。",
                "rule_overrides": {},
                "weight_overrides": {},
                "risk_note": "本次评分按生成班表时保存的自定义规则计算。",
                "suitable_for": [],
            }
        return rule_template_to_dict(RULE_TEMPLATE_MAP[template_id])

    def _rule_snapshot(self, rules: dict[str, RuleConfig]) -> dict:
        return {
            key: {
                "is_enabled": config.is_enabled,
                "weight": config.weight,
                "params": dict(config.params),
            }
            for key, config in sorted(rules.items())
        }

    def _rules_from_snapshot(self, current_rules: dict[str, RuleConfig], snapshot: dict) -> dict[str, RuleConfig]:
        if not snapshot:
            return current_rules
        result = dict(current_rules)
        for key, raw in snapshot.items():
            if not isinstance(raw, dict):
                continue
            rule_key = str(key)
            params = raw.get("params") if isinstance(raw.get("params"), dict) else {}
            try:
                weight = int(raw.get("weight") or 0)
            except (TypeError, ValueError):
                weight = 0
            result[rule_key] = RuleConfig(
                rule_key=rule_key,
                is_enabled=_payload_bool(raw.get("is_enabled"), True),
                weight=weight,
                params=dict(params),
            )
        return result
