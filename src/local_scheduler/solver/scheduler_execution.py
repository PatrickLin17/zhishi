from __future__ import annotations

from datetime import date
import math
import os
import time

from local_scheduler.models import Assignment, SolveResult
from local_scheduler.solver.ortools_runtime import load_cp_model
from local_scheduler.solver.scheduler_contracts import CandidatePlan, ComponentPlan, ObjectiveCollector, ScheduleInput
from local_scheduler.solver.scheduler_values import DEFAULT_MAX_TIME_SECONDS, _positions_match

DEFAULT_SOLVER_WORKERS = 8
SUFFICIENT_MIN_SECONDS = 15.0
SUFFICIENT_PREFERENCE_SECONDS = 90.0
SUFFICIENT_STOP_RULES = frozenset({"H01", "H02", "H03", "H06"})
SUFFICIENT_PREFERENCE_RULES = frozenset({"S01"})


def _solver_worker_count() -> int:
    """Return the CP-SAT worker count: bounded by CPU count and overridable for tests."""
    configured = os.environ.get("LOCAL_SCHEDULER_SOLVER_WORKERS", "").strip()
    if configured.isdigit() and int(configured) > 0:
        return int(configured)
    cpu_count = os.cpu_count() or 1
    return max(1, min(DEFAULT_SOLVER_WORKERS, int(cpu_count)))


def _sufficient_min_seconds() -> float:
    """Seconds the auto-schedule solver must run before it may stop early."""
    configured = os.environ.get("LOCAL_SCHEDULER_SUFFICIENT_MIN_SECONDS", "").strip()
    try:
        value = float(configured)
    except ValueError:
        return SUFFICIENT_MIN_SECONDS
    return max(0.0, value)


def _sufficient_preference_seconds() -> float:
    """Seconds after which unmet personal preferences no longer block the early stop."""
    configured = os.environ.get("LOCAL_SCHEDULER_SUFFICIENT_PREFERENCE_SECONDS", "").strip()
    try:
        value = float(configured)
    except ValueError:
        return SUFFICIENT_PREFERENCE_SECONDS
    return max(0.0, value)


def _greedy_hint_enabled() -> bool:
    """Allow disabling the greedy starting point for debugging or A/B comparison."""
    return os.environ.get("LOCAL_SCHEDULER_GREEDY_HINT", "1").strip().lower() not in {"0", "false", "off", "no"}


_SUFFICIENT_SOLUTION_CALLBACK_CLASS = None


def _sufficient_solution_callback_class():
    """Build the optional callback class only when an auto-schedule solve runs."""
    global _SUFFICIENT_SOLUTION_CALLBACK_CLASS
    if _SUFFICIENT_SOLUTION_CALLBACK_CLASS is not None:
        return _SUFFICIENT_SOLUTION_CALLBACK_CLASS
    cp_model = load_cp_model()
    if cp_model is None:
        return None

    class _SufficientSolutionCallback(cp_model.CpSolverSolutionCallback):
        """Stop once every strong rule and staffing target is satisfied.

        Personal requests (S01) postpone the stop until the preference deadline.
        Only used for auto-schedule runs that accept a feasible result; candidate
        batches keep searching for a proven optimum and never opt in.
        """

        def __init__(
            self,
            expressions: list[object],
            preference_expressions: list[object],
            min_seconds: float,
            preference_seconds: float,
        ) -> None:
            super().__init__()
            self._expressions = list(expressions)
            self._preference_expressions = list(preference_expressions)
            self._min_seconds = max(0.0, float(min_seconds))
            self._preference_seconds = max(self._min_seconds, float(preference_seconds))
            self.stopped = False

        def on_solution_callback(self) -> None:
            if self.stopped or not self._expressions:
                return
            elapsed = self.WallTime()
            if elapsed < self._min_seconds:
                return
            try:
                if any(self.Value(expression) > 0 for expression in self._expressions):
                    return
                if elapsed < self._preference_seconds and any(
                    self.Value(expression) > 0 for expression in self._preference_expressions
                ):
                    return
            except Exception:
                return
            self.stopped = True
            self.StopSearch()

    _SUFFICIENT_SOLUTION_CALLBACK_CLASS = _SufficientSolutionCallback
    return _SUFFICIENT_SOLUTION_CALLBACK_CLASS


def __getattr__(name: str):
    """Keep optional OR-Tools names available without importing them at module load."""
    if name == "cp_model":
        return load_cp_model()
    if name == "_SufficientSolutionCallback":
        return _sufficient_solution_callback_class()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class SchedulerExecutionMixin:
    @staticmethod
    def _effective_time_limit(
        max_time_seconds: float | int | None,
        require_optimal: bool,
    ) -> float | None:
        if require_optimal and max_time_seconds is None:
            return None
        time_limit = DEFAULT_MAX_TIME_SECONDS if max_time_seconds is None else float(max_time_seconds)
        return max(0.1, time_limit)
    @staticmethod
    def _solver_float(solver, method_name: str) -> float | None:
        try:
            value = float(getattr(solver, method_name)())
        except (AttributeError, TypeError, ValueError, RuntimeError, OverflowError):
            return None
        return value if math.isfinite(value) else None
    @staticmethod
    def _solver_int(solver, method_name: str) -> int | None:
        try:
            return int(getattr(solver, method_name)())
        except (AttributeError, TypeError, ValueError, RuntimeError, OverflowError):
            return None
    @staticmethod
    def _solver_text(solver, method_name: str, *args) -> str:
        try:
            return str(getattr(solver, method_name)(*args))
        except (AttributeError, TypeError, ValueError, RuntimeError, OverflowError):
            return ""
    def _solve_measurements(
        self,
        model,
        solver,
        status: int,
        time_limit_seconds: float | None,
        has_solution: bool,
    ) -> tuple[float | None, float | None, float | None, float | None, dict]:
        elapsed_seconds = self._solver_float(solver, "WallTime")
        objective_value = self._solver_float(solver, "ObjectiveValue") if has_solution else None
        best_objective_bound = self._solver_float(solver, "BestObjectiveBound") if has_solution else None
        objective_gap = (
            max(0.0, abs(objective_value - best_objective_bound))
            if objective_value is not None and best_objective_bound is not None
            else None
        )
        if objective_gap is not None and objective_gap < 1e-9:
            objective_gap = 0.0

        variable_count = None
        constraint_count = None
        try:
            proto = model.Proto()
            variable_count = len(proto.variables)
            constraint_count = len(proto.constraints)
        except (AttributeError, TypeError, RuntimeError):
            pass

        model_statistics = {
            "cp_sat_status": self._solver_text(solver, "StatusName", status),
            "variable_count": variable_count,
            "constraint_count": constraint_count,
            "num_booleans": self._solver_int(solver, "NumBooleans"),
            "num_conflicts": self._solver_int(solver, "NumConflicts"),
            "num_branches": self._solver_int(solver, "NumBranches"),
            "configured_time_limit_seconds": time_limit_seconds,
            "response_stats": self._solver_text(solver, "ResponseStats"),
        }
        return elapsed_seconds, objective_value, best_objective_bound, objective_gap, model_statistics
    @staticmethod
    def _preprocessing_statistics(candidate_plan: CandidatePlan, component_plan: ComponentPlan | None) -> dict:
        candidate_statistics = candidate_plan.statistics()
        component_statistics = component_plan.statistics() if component_plan else {
            "solve_mode": "whole_model",
            "component_count": 0,
            "component_fallback_reasons": [],
            "component_sizes": [],
        }
        nested = {
            "input_candidate_count": candidate_statistics["candidate_input_count"],
            "baseline_candidate_count": candidate_statistics["candidate_baseline_count"],
            "eligible_candidate_count": candidate_statistics["candidate_variable_count"],
            "filtered_candidate_count": candidate_statistics["candidate_filtered_count"],
            "candidate_reduction_ratio": candidate_statistics["candidate_variable_reduction_ratio"],
            "exclusion_counts": candidate_statistics["candidate_exclusion_counts"],
            "input_exclusion_counts": candidate_statistics["candidate_input_exclusion_counts"],
            "grouping_mode": component_statistics["solve_mode"],
            "component_count": component_statistics["component_count"],
            "fallback_reasons": component_statistics["component_fallback_reasons"],
            "history_fairness_baseline": "global_history_stats",
        }
        return {
            **candidate_statistics,
            **component_statistics,
            "candidate_preprocessing": nested,
        }
    @staticmethod
    def _time_limit_reached(elapsed_seconds: float | None, time_limit_seconds: float | None) -> bool:
        if elapsed_seconds is None or time_limit_seconds is None:
            return False
        tolerance = max(0.001, time_limit_seconds * 0.05)
        return elapsed_seconds >= max(0.0, time_limit_seconds - tolerance)
    def _solve_objective_model(
        self,
        model,
        objective: ObjectiveCollector,
        max_time_seconds: float | int | None,
        require_optimal: bool,
        report,
        backup_fallback: bool,
        tier_scales: dict[int, int] | None = None,
        stop_when_sufficient: bool = False,
    ):
        cp_model = load_cp_model()
        if cp_model is None:
            raise RuntimeError("OR-Tools is required for CP-SAT solving.")
        objective_terms = objective.objective_terms(tier_scales) if tier_scales is not None else objective.objective_terms()
        model.Minimize(sum(objective_terms) if objective_terms else 0)
        solver = cp_model.CpSolver()
        time_limit = self._effective_time_limit(max_time_seconds, require_optimal)
        if time_limit is not None:
            solver.parameters.max_time_in_seconds = time_limit
        solver.parameters.num_search_workers = _solver_worker_count()
        solver.parameters.random_seed = 1
        callback = None
        callback_class = _sufficient_solution_callback_class()
        if stop_when_sufficient and callback_class is not None:
            strong_expressions = [
                bucket.expression for bucket in objective.buckets if bucket.rule in SUFFICIENT_STOP_RULES
            ]
            preference_expressions = [
                bucket.expression for bucket in objective.buckets if bucket.rule in SUFFICIENT_PREFERENCE_RULES
            ]
            if strong_expressions:
                min_seconds = _sufficient_min_seconds()
                preference_seconds = _sufficient_preference_seconds()
                if time_limit is not None:
                    min_seconds = min(min_seconds, max(0.0, time_limit - 0.5))
                    preference_seconds = min(preference_seconds, max(min_seconds, time_limit - 0.5))
                callback = callback_class(
                    strong_expressions,
                    preference_expressions,
                    min_seconds,
                    preference_seconds,
                )
        report(65 if backup_fallback else 45, "CP-SAT unified objective solving")
        status = solver.Solve(model, callback) if callback is not None else solver.Solve(model)
        report(88 if backup_fallback else 72, "Reading solve result")
        stopped_sufficient = bool(callback is not None and callback.stopped)
        return status, solver, stopped_sufficient
    def _build_cp_sat_model(
        self,
        data: ScheduleInput,
        allow_backup: bool,
        candidate_plan: CandidatePlan,
    ):
        """Build a model without choosing its tier scales or starting CP-SAT."""

        cp_model = load_cp_model()
        if cp_model is None:
            raise RuntimeError("OR-Tools is required to build the CP-SAT model.")
        employees = candidate_plan.employees
        shifts = candidate_plan.shifts
        days = candidate_plan.days
        shift_by_id = {shift.id: shift for shift in shifts}
        requests = candidate_plan.requests
        locked = candidate_plan.locked
        slot_positions = candidate_plan.slot_positions

        model = cp_model.CpModel()
        y: dict[tuple[int, date, int, str], object] = {}
        for employee in employees:
            for day in days:
                for shift in shifts:
                    for position_index, position_name in enumerate(slot_positions[(day, shift.id)]):
                        key = (employee.id, day, shift.id, position_name)
                        if key in candidate_plan.eligible_keys:
                            y[key] = model.NewBoolVar(f"y_e{employee.id}_{day.isoformat()}_s{shift.id}_p{position_index}")

        work: dict[tuple[int, date], object] = {}
        shift_work: dict[tuple[int, date, int], object] = {}
        for employee in employees:
            for day in days:
                work[(employee.id, day)] = sum(
                    y.get((employee.id, day, shift.id, position_name), 0)
                    for shift in shifts
                    for position_name in slot_positions[(day, shift.id)]
                )
                model.Add(work[(employee.id, day)] <= 1)
                for shift in shifts:
                    shift_work[(employee.id, day, shift.id)] = sum(
                        y.get((employee.id, day, shift.id, position_name), 0)
                        for position_name in slot_positions[(day, shift.id)]
                    )

        self._add_assignment_exclusions(model, employees, shifts, days, slot_positions, y, locked)
        objective = ObjectiveCollector()
        self._add_demand_constraints(model, data, employees, shift_by_id, slot_positions, y, objective)
        self._add_forecast_capacity_constraints(model, data, employees, shifts, slot_positions, y, objective)
        self._add_hard_rule_constraints(model, data, employees, shifts, days, requests, work, shift_work, objective)
        self._add_soft_objective_terms(
            model,
            data,
            employees,
            shifts,
            days,
            slot_positions,
            y,
            work,
            shift_work,
            requests,
            allow_backup,
            objective,
        )
        self._add_candidate_cost_objective(data, shifts, days, slot_positions, y, objective)
        return model, objective, employees, shifts, days, slot_positions, y
    def _solve_cp_sat(
        self,
        data: ScheduleInput,
        allow_backup: bool,
        backup_fallback: bool,
        progress_callback=None,
        max_time_seconds: float | int | None = None,
        require_optimal: bool = False,
        candidate_plan: CandidatePlan | None = None,
        component_plan: ComponentPlan | None = None,
        tier_scales: dict[int, int] | None = None,
        stop_when_sufficient: bool = False,
    ) -> SolveResult:
        def report(percent: int, message: str) -> None:
            if progress_callback:
                progress_callback(percent, message)

        cp_model = load_cp_model()
        if cp_model is None:
            return self._infeasible("missing_ortools", "当前环境缺少 OR-Tools，无法运行 CP-SAT 排班。", "请安装 requirements.txt 中的 ortools 后重试。")
        candidate_plan = candidate_plan or self._prepare_candidate_plan(data, allow_backup=allow_backup)
        requests = candidate_plan.requests
        locked = candidate_plan.locked
        model, objective, employees, shifts, days, slot_positions, y = self._build_cp_sat_model(
            data,
            allow_backup,
            candidate_plan,
        )
        if stop_when_sufficient and _greedy_hint_enabled():
            hinted = self._apply_greedy_hint(model, data, candidate_plan, y)
            if hinted:
                report(30, f"已生成 {hinted} 条参考班次作为求解起点")

        time_limit_seconds = self._effective_time_limit(max_time_seconds, require_optimal)
        status, solver, stopped_sufficient = self._solve_objective_model(
            model,
            objective,
            max_time_seconds,
            require_optimal,
            report,
            backup_fallback,
            tier_scales,
            stop_when_sufficient=stop_when_sufficient,
        )
        has_solution = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        (
            elapsed_seconds,
            objective_value,
            best_objective_bound,
            objective_gap,
            model_statistics,
        ) = self._solve_measurements(
            model,
            solver,
            status,
            time_limit_seconds,
            has_solution,
        )
        model_statistics.update(self._preprocessing_statistics(candidate_plan, component_plan))
        if status == cp_model.UNKNOWN:
            timed_out = self._time_limit_reached(elapsed_seconds, time_limit_seconds)
            return SolveResult(
                status="incomplete",
                engine="cp-sat",
                summary=(
                    "计算时间不足，未得到可用方案；不能判断无解。"
                    if timed_out
                    else "计算未完成，未得到可用方案；不能判断无解。"
                ),
                termination_reason="time_limit_without_solution" if timed_out else "incomplete_unknown",
                elapsed_seconds=elapsed_seconds,
                model_statistics=model_statistics,
            )
        if status == cp_model.INFEASIBLE:
            conflicts = self._diagnose(data, requests, locked)
            return SolveResult(
                status="infeasible",
                engine="cp-sat",
                conflicts=conflicts,
                summary="已证明无解：没有找到满足绝对保护的排班方案，请查看冲突报告。",
                termination_reason="proven_infeasible",
                elapsed_seconds=elapsed_seconds,
                model_statistics=model_statistics,
            )
        if status == getattr(cp_model, "MODEL_INVALID", None):
            return SolveResult(
                status="failed",
                engine="cp-sat",
                summary="排班模型无效，计算失败；不能判断是否无解。",
                termination_reason="model_invalid",
                elapsed_seconds=elapsed_seconds,
                model_statistics=model_statistics,
            )
        if not has_solution:
            return SolveResult(
                status="failed",
                engine="cp-sat",
                summary="排班计算异常结束；不能判断是否无解。",
                termination_reason="solver_failed",
                elapsed_seconds=elapsed_seconds,
                model_statistics=model_statistics,
            )

        assignments: list[Assignment] = []
        for employee in employees:
            for day in days:
                for shift in shifts:
                    for position_name in slot_positions[(day, shift.id)]:
                        candidate = y.get((employee.id, day, shift.id, position_name))
                        if candidate is None or solver.Value(candidate) != 1:
                            continue
                        primary_position = data.primary_position_at(employee, day)
                        assignment_position = position_name or shift.position_name or primary_position
                        is_backup = bool(assignment_position and not _positions_match(primary_position, assignment_position))
                        assignments.append(
                            Assignment(
                                date=day,
                                employee_id=employee.id,
                                shift_id=shift.id,
                                position_name=assignment_position,
                                is_backup=is_backup,
                                source="auto",
                                explanation=(
                                    "统一目标函数调用 Backup 岗位补缺。"
                                    if is_backup
                                    else "CP-SAT 统一目标函数自动生成。"
                                ),
                            )
                        )

        timed_out = self._time_limit_reached(elapsed_seconds, time_limit_seconds)
        if (
            status == cp_model.FEASIBLE
            and not assignments
            and any(demand.target_staff > 0 for demand in data.demands)
        ):
            return SolveResult(
                status="incomplete",
                engine="cp-sat",
                summary="计算未得到可用方案；已保留当前班表。不能判断无解。",
                termination_reason=(
                    "time_limit_without_solution" if timed_out else "incomplete_unknown"
                ),
                elapsed_seconds=elapsed_seconds,
                model_statistics=model_statistics,
            )

        backup_count = sum(1 for item in assignments if item.is_backup)
        assignment_summary = (
            f"已在统一目标函数中调用 Backup 岗位补缺 {backup_count} 次；生成 {len(assignments)} 条班表记录。"
            if backup_count
            else f"已通过统一目标函数生成 {len(assignments)} 条班表记录，未调用 Backup 岗位。"
        )
        if status == cp_model.OPTIMAL:
            termination_reason = "optimal"
            summary = f"已找到并证明最优方案。{assignment_summary}"
        elif stopped_sufficient:
            termination_reason = "sufficient_solution"
            summary = f"已满足全部强规则与人数要求，提前结束计算以节省时间（未继续证明最优）。{assignment_summary}"
        elif timed_out:
            termination_reason = "time_limit_with_solution"
            summary = f"已生成可用方案，但计算时间已到，尚未证明最优。{assignment_summary}"
        else:
            termination_reason = "feasible_not_proven_optimal"
            summary = f"已生成可用方案，但尚未证明最优。{assignment_summary}"
        return SolveResult(
            status="optimal" if status == cp_model.OPTIMAL else "feasible",
            assignments=assignments,
            engine="cp-sat",
            summary=summary,
            score_breakdown=objective.score_breakdown(solver, tier_scales),
            termination_reason=termination_reason,
            elapsed_seconds=elapsed_seconds,
            objective_value=objective_value,
            best_objective_bound=best_objective_bound,
            objective_gap=objective_gap,
            model_statistics=model_statistics,
        )
