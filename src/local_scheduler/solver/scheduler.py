from __future__ import annotations

from local_scheduler.models import SolveResult
from local_scheduler.solver.scheduler_constraints import SchedulerConstraintsMixin
from local_scheduler.solver.scheduler_contracts import CandidatePlan, ComponentPlan, ObjectiveCollector, ScheduleInput, SolveComponent
from local_scheduler.solver.scheduler_diagnostics import SchedulerDiagnosticsMixin
from local_scheduler.solver.scheduler_execution import SchedulerExecutionMixin
from local_scheduler.solver.scheduler_hint import SchedulerHintMixin
from local_scheduler.solver.scheduler_objectives import SchedulerObjectivesMixin
from local_scheduler.solver.ortools_runtime import load_cp_model
from local_scheduler.solver.scheduler_preprocessing import SchedulerPreprocessingMixin
from local_scheduler.solver.scheduler_requests import SchedulerRequestIndexMixin
from local_scheduler.solver.scheduler_values import (
    COVERAGE_SHORTAGE_WEIGHT,
    DEFAULT_MAX_TIME_SECONDS,
    DEMAND_OVERSTAFF_WEIGHT,
    DEMAND_SHORTAGE_WEIGHT,
    FORECAST_SHORTAGE_WEIGHT,
    MAX_OBJECTIVE_COEFFICIENT,
    REST_TARGET_WEIGHT,
    STRATEGY_TARGET_OVERSTAFF_WEIGHT,
    STRONG_RULE_WEIGHT,
    TIER_COVERAGE,
    TIER_FAIRNESS,
    TIER_OBJECTIVE_COEFFICIENT_CAPS,
    TIER_PREFERENCE,
    TIER_REST,
    TIER_ROTATION,
    _date_range,
    _employee_employment_reason,
    _end_offset,
    _hours_between,
    _hours_between_fact,
    _optional_date,
    _position_key,
    _position_tokens,
    _positions_match,
    _shift_end_offset,
    _shift_overlaps_forecast,
    _shift_supports_position,
    _split_config_values,
    _target_position,
    _time_minutes,
    _week_chunks,
)

def __getattr__(name: str):
    """Keep the optional ``cp_model`` attribute available for existing callers."""
    if name == "cp_model":
        return load_cp_model()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class Scheduler(
    SchedulerPreprocessingMixin,
    SchedulerExecutionMixin,
    SchedulerHintMixin,
    SchedulerConstraintsMixin,
    SchedulerObjectivesMixin,
    SchedulerRequestIndexMixin,
    SchedulerDiagnosticsMixin,
):
    def solve(
        self,
        data: ScheduleInput,
        progress_callback=None,
        max_time_seconds: float | int | None = None,
        require_optimal: bool = False,
        stop_when_sufficient: bool = False,
    ) -> SolveResult:
        def report(percent: int, message: str) -> None:
            if progress_callback:
                progress_callback(percent, message)

        cp_model = load_cp_model()
        report(20, "检查排班输入")
        if not data.employees:
            return self._infeasible("missing_employee", "没有可用员工，无法排班。", "请先导入人员名单，并确认员工状态为在职。")
        if not data.shifts:
            return self._infeasible("missing_shift", "没有可用工作班次，无法排班。", "请先在岗位页配置并启用班次。")
        if not data.demands and not data.forecast_intervals:
            return self._infeasible(
                "missing_demand",
                "当前周期没有岗位最低人数或流入量需求。",
                "请先在岗位页设置默认最低人数，或导入岗位人力/流入量预测。",
            )
        if cp_model is None:
            return self._infeasible("missing_ortools", "当前环境缺少 OR-Tools，无法运行 CP-SAT 排班。", "请安装 requirements.txt 中的 ortools 后重试。")

        candidate_plan = self._prepare_candidate_plan(data, allow_backup=True)
        component_plan = self._plan_components(data, candidate_plan)
        if component_plan.mode == "component_sequence":
            result = self._solve_component_sequence(
                data,
                candidate_plan,
                component_plan,
                progress_callback=progress_callback,
                max_time_seconds=max_time_seconds,
                require_optimal=require_optimal,
                stop_when_sufficient=stop_when_sufficient,
            )
        else:
            report(25, "统一目标函数建模")
            result = self._solve_cp_sat(
                data,
                allow_backup=True,
                backup_fallback=False,
                progress_callback=progress_callback,
                max_time_seconds=max_time_seconds,
                require_optimal=require_optimal,
                candidate_plan=candidate_plan,
                component_plan=component_plan,
                stop_when_sufficient=stop_when_sufficient,
            )
        if result.status in {"optimal", "feasible"}:
            return result

        relaxed_data, lock_conflicts = self._fallback_input_for_invalid_locks(data)
        if relaxed_data is None:
            return result

        report(78, "锁定项存在硬冲突，生成最小冲突草案")
        fallback_plan = self._prepare_candidate_plan(relaxed_data, allow_backup=True)
        fallback_components = ComponentPlan(
            mode="whole_model",
            components=self._plan_components(relaxed_data, fallback_plan).components,
            fallback_reasons=["invalid_locked_assignment_recovery"],
        )
        fallback = self._solve_cp_sat(
            relaxed_data,
            allow_backup=True,
            backup_fallback=True,
            progress_callback=progress_callback,
            max_time_seconds=max_time_seconds,
            require_optimal=require_optimal,
            candidate_plan=fallback_plan,
            component_plan=fallback_components,
            stop_when_sufficient=stop_when_sufficient,
        )
        if fallback.status not in {"optimal", "feasible"}:
            return result
        fallback.conflicts = [*lock_conflicts, *fallback.conflicts]
        fallback.summary = f"{fallback.summary} 已绕开 {len(lock_conflicts)} 个不可满足锁定项生成最小冲突草案，锁定项仍会在排后校验中报告。"
        return fallback








    @staticmethod
    def _merge_score_breakdowns(results: list[SolveResult]) -> list[dict]:
        grouped: dict[tuple[object, ...], dict] = {}
        for result in results:
            for item in result.score_breakdown:
                key = (item.get("tier"), item.get("component"), item.get("rule"), item.get("description"))
                merged = grouped.setdefault(key, {**item, "raw_value": 0, "weighted_value": 0, "upper_bound": 0, "term_count": 0})
                for field in ("raw_value", "weighted_value", "upper_bound", "term_count"):
                    merged[field] += int(item.get(field) or 0)
        return sorted(grouped.values(), key=lambda item: (int(item.get("tier") or 0), str(item.get("component") or "")))

    @staticmethod
    def _merge_component_statistics(
        candidate_plan: CandidatePlan,
        component_plan: ComponentPlan,
        results: list[SolveResult],
    ) -> dict:
        statistics = Scheduler._preprocessing_statistics(candidate_plan, component_plan)
        statistics.update(
            {
                "variable_count": sum(int(item.model_statistics.get("variable_count") or 0) for item in results),
                "constraint_count": sum(int(item.model_statistics.get("constraint_count") or 0) for item in results),
                "num_booleans": sum(int(item.model_statistics.get("num_booleans") or 0) for item in results),
                "num_conflicts": sum(int(item.model_statistics.get("num_conflicts") or 0) for item in results),
                "num_branches": sum(int(item.model_statistics.get("num_branches") or 0) for item in results),
                "component_results": [
                    {
                        "status": item.status,
                        "termination_reason": item.termination_reason,
                        "elapsed_seconds": item.elapsed_seconds,
                        "candidate_variable_count": item.model_statistics.get("candidate_variable_count"),
                    }
                    for item in results
                ],
            }
        )
        return statistics
