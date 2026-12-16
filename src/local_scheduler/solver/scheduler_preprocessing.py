from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date
import time

from local_scheduler.models import Assignment, Employee, LockedAssignment, Shift, SolveResult
from local_scheduler.rules import rule_weight
from local_scheduler.solver.scheduler_contracts import CandidatePlan, ComponentPlan, ObjectiveCollector, ScheduleInput, SolveComponent
from local_scheduler.solver.scheduler_values import _date_range, _positions_match


class SchedulerPreprocessingMixin:
    def _prepare_candidate_plan(
        self,
        data: ScheduleInput,
        allow_backup: bool,
        slot_positions: dict[tuple[date, int], list[str]] | None = None,
    ) -> CandidatePlan:
        """Build only variables that can satisfy absolute, single-cell rules."""

        employees = [employee for employee in data.employees if employee.status == "active"]
        shifts = [shift for shift in data.shifts if shift.is_work_shift]
        days = _date_range(data.cycle)
        requests = self._index_requests(data.requests)
        locked = {(item.employee_id, item.date): item for item in data.locked_assignments}
        slot_positions = slot_positions if slot_positions is not None else self._slot_positions(data, days, shifts)
        slot_count = sum(len(slot_positions[(day, shift.id)]) for day in days for shift in shifts)
        eligible_keys: set[CandidateKey] = set()
        exclusion_counts: Counter[str] = Counter()
        input_exclusion_counts: Counter[str] = Counter()

        for employee in data.employees:
            for day in days:
                for shift in shifts:
                    for position_name in slot_positions[(day, shift.id)]:
                        reason = self._candidate_exclusion_reason(
                            data,
                            employee,
                            day,
                            shift,
                            position_name,
                            requests,
                            locked,
                            allow_backup=allow_backup,
                        )
                        if reason:
                            input_exclusion_counts[reason] += 1
                            if employee.status == "active":
                                exclusion_counts[reason] += 1
                            continue
                        eligible_keys.add((employee.id, day, shift.id, position_name))

        return CandidatePlan(
            employees=employees,
            shifts=shifts,
            days=days,
            slot_positions=slot_positions,
            requests=requests,
            locked=locked,
            eligible_keys=eligible_keys,
            input_candidate_count=len(data.employees) * slot_count,
            baseline_candidate_count=len(employees) * slot_count,
            exclusion_counts=dict(exclusion_counts),
            input_exclusion_counts=dict(input_exclusion_counts),
        )
    def _candidate_exclusion_reason(
        self,
        data: ScheduleInput,
        employee: Employee,
        day: date,
        shift: Shift,
        position_name: str,
        requests: dict,
        locked: dict[tuple[int, date], LockedAssignment],
        allow_backup: bool,
    ) -> str:
        reason = self._exclusion_reason(
            data,
            employee,
            day,
            shift,
            position_name,
            requests,
            locked,
            allow_backup=allow_backup,
        )
        if reason:
            return reason
        lock = locked.get((employee.id, day))
        if lock is not None and lock.shift_id == shift.id and lock.position_name and not _positions_match(position_name, lock.position_name):
            return "锁定岗位不匹配"
        return ""
    def _plan_components(self, data: ScheduleInput, candidate_plan: CandidatePlan) -> ComponentPlan:
        """Find capability components and reject every known cross-component seam.

        A component contains an employee and every current slot position for
        which that employee has a real (post-filter) primary or Backup
        candidate.  This intentionally ignores soft preferences: they remain
        model terms rather than silently removing a candidate.
        """

        parent: dict[tuple[str, object], tuple[str, object]] = {}

        def find(node: tuple[str, object]) -> tuple[str, object]:
            parent.setdefault(node, node)
            if parent[node] != node:
                parent[node] = find(parent[node])
            return parent[node]

        def union(left: tuple[str, object], right: tuple[str, object]) -> None:
            left_root = find(left)
            right_root = find(right)
            if left_root != right_root:
                parent[right_root] = left_root

        for employee_id, _day, _shift_id, position_name in candidate_plan.eligible_keys:
            union(("employee", employee_id), ("position", position_name))

        component_employees: dict[tuple[str, object], set[int]] = {}
        component_positions: dict[tuple[str, object], set[str]] = {}
        for employee_id, _day, _shift_id, position_name in candidate_plan.eligible_keys:
            root = find(("employee", employee_id))
            component_employees.setdefault(root, set()).add(employee_id)
            component_positions.setdefault(root, set()).add(position_name)

        ordered_roots = sorted(
            component_employees,
            key=lambda root: (
                tuple(sorted(component_positions.get(root, set()))),
                tuple(sorted(component_employees.get(root, set()))),
            ),
        )
        components = [
            SolveComponent(
                employee_ids=tuple(sorted(component_employees[root])),
                position_names=tuple(sorted(component_positions.get(root, set()))),
            )
            for root in ordered_roots
        ]
        component_by_employee = {
            employee_id: index
            for index, component in enumerate(components)
            for employee_id in component.employee_ids
        }
        component_by_position = {
            position_name: index
            for index, component in enumerate(components)
            for position_name in component.position_names
        }

        # Component inputs omit employees outside this map.  Keep their rest,
        # request, and key-role rules in the whole model instead of dropping them.
        reasons: list[str] = []
        if any(employee.id not in component_by_employee for employee in candidate_plan.employees):
            reasons.append("isolated_active_employee")
        if len(components) <= 1:
            return ComponentPlan("whole_model", components, reasons or ["single_connected_component"])

        def matching_components(position_name: str) -> set[int]:
            if not position_name:
                return set()
            return {
                component_index
                for position, component_index in component_by_position.items()
                if _positions_match(position, position_name)
            }

        for demand in data.demands:
            components_for_position = matching_components(demand.position_name)
            if not components_for_position:
                reasons.append("unmapped_demand_position")
            elif len(components_for_position) > 1:
                reasons.append("cross_component_demand")
        for interval in data.forecast_intervals:
            components_for_position = matching_components(interval.position_name)
            if not components_for_position:
                reasons.append("unmapped_forecast_position")
            elif len(components_for_position) > 1:
                reasons.append("cross_component_forecast")

        for lock in data.locked_assignments:
            if lock.shift_id is None:
                continue
            lock_components = {
                component_by_employee[employee_id]
                for employee_id, day, shift_id, position_name in candidate_plan.eligible_keys
                if employee_id == lock.employee_id
                and day == lock.date
                and shift_id == lock.shift_id
                and (not lock.position_name or _positions_match(position_name, lock.position_name))
                and employee_id in component_by_employee
            }
            if not lock_components:
                reasons.append("locked_assignment_requires_global_diagnostic")
            elif len(lock_components) > 1:
                reasons.append("cross_component_locked_assignment")

        # These objectives compare all active employees with min/max.  They
        # cannot be made independent without changing the current score.
        reasons.append("global_workload_balance")
        if rule_weight(data.rules, "S08", 450):
            reasons.append("global_weekend_fairness")
        if rule_weight(data.rules, "S09", 360):
            reasons.append("global_shift_rotation_fairness")
        if rule_weight(data.rules, "S10", 330):
            reasons.append("global_backup_fairness")
        unique_reasons = list(dict.fromkeys(reasons))
        if unique_reasons:
            return ComponentPlan("whole_model", components, unique_reasons)
        return ComponentPlan("component_sequence", components, [])
    def _component_input(self, data: ScheduleInput, component: SolveComponent) -> ScheduleInput:
        employee_ids = set(component.employee_ids)
        positions = set(component.position_names)

        def belongs(position_name: str) -> bool:
            return bool(position_name) and any(_positions_match(position_name, position) for position in positions)

        return replace(
            data,
            employees=[employee for employee in data.employees if employee.id in employee_ids],
            demands=[demand for demand in data.demands if belongs(demand.position_name)],
            requests=[request for request in data.requests if request.employee_id in employee_ids],
            backup_positions={employee_id: set(data.backup_positions.get(employee_id, set())) for employee_id in employee_ids},
            locked_assignments=[lock for lock in data.locked_assignments if lock.employee_id in employee_ids],
            position_assignments={employee_id: list(data.position_assignments.get(employee_id, [])) for employee_id in employee_ids},
            forecast_intervals=[interval for interval in data.forecast_intervals if belongs(interval.position_name)],
            cpd_by_assignment={
                key: value for key, value in data.cpd_by_assignment.items() if key[0] in employee_ids
            },
            history_shift_counts={
                key: value for key, value in data.history_shift_counts.items() if key[0] in employee_ids
            },
            history_stats={employee_id: value for employee_id, value in data.history_stats.items() if employee_id in employee_ids},
            previous_schedule_facts=[
                fact for fact in data.previous_schedule_facts if fact.employee_id in employee_ids
            ],
        )
    @staticmethod
    def _component_slot_positions(candidate_plan: CandidatePlan, component: SolveComponent) -> dict[tuple[date, int], list[str]]:
        """Keep the parent model's exact day/shift slots for one component.

        Rebuilding slots from a filtered component input would make a day with
        no local demand fall back to the shift's broad position list.  That
        would introduce candidates absent from the original whole model.
        """

        component_positions = set(component.position_names)
        return {
            (day, shift.id): [
                position_name
                for position_name in candidate_plan.slot_positions[(day, shift.id)]
                if position_name in component_positions
            ]
            for day in candidate_plan.days
            for shift in candidate_plan.shifts
        }
    def _component_tier_scales(
        self,
        prepared_components: list[tuple[SolveComponent, ScheduleInput, CandidatePlan]],
    ) -> dict[int, int]:
        """Recreate the whole-model tier scales before solving components.

        Tier spans are additive only after each component has been built with
        its exact parent slots.  Sharing the resulting scale map makes the
        component objectives and returned score breakdown use the same numeric
        meaning as the equivalent whole model.
        """

        combined_objective = ObjectiveCollector()
        for _component, component_data, component_candidates in prepared_components:
            _model, objective, *_rest = self._build_cp_sat_model(
                component_data,
                allow_backup=True,
                candidate_plan=component_candidates,
            )
            combined_objective.buckets.extend(objective.buckets)
        return combined_objective.tier_scales()
    def _solve_component_sequence(
        self,
        data: ScheduleInput,
        candidate_plan: CandidatePlan,
        component_plan: ComponentPlan,
        progress_callback=None,
        max_time_seconds: float | int | None = None,
        require_optimal: bool = False,
        stop_when_sufficient: bool = False,
    ) -> SolveResult:
        def report(percent: int, message: str) -> None:
            if progress_callback:
                progress_callback(percent, message)

        started = time.perf_counter()
        global_time_limit = self._effective_time_limit(max_time_seconds, require_optimal)
        results: list[SolveResult] = []
        assignments: list[Assignment] = []
        total = len(component_plan.components)
        prepared_components: list[tuple[SolveComponent, ScheduleInput, CandidatePlan]] = []
        for component in component_plan.components:
            component_data = self._component_input(data, component)
            component_candidates = self._prepare_candidate_plan(
                component_data,
                allow_backup=True,
                slot_positions=self._component_slot_positions(candidate_plan, component),
            )
            prepared_components.append((component, component_data, component_candidates))
        global_tier_scales = self._component_tier_scales(prepared_components)

        for index, (component, component_data, component_candidates) in enumerate(prepared_components, start=1):
            report(20 + int(55 * (index - 1) / max(1, total)), f"分组求解 {index}/{total}：使用全局历史公平基线")
            remaining = None
            if global_time_limit is not None:
                remaining = max(0.01, global_time_limit - (time.perf_counter() - started))
            component_result = self._solve_cp_sat(
                component_data,
                allow_backup=True,
                backup_fallback=False,
                max_time_seconds=remaining,
                require_optimal=require_optimal,
                candidate_plan=component_candidates,
                component_plan=ComponentPlan("component_member", [component], []),
                tier_scales=global_tier_scales,
                stop_when_sufficient=stop_when_sufficient,
            )
            results.append(component_result)
            if component_result.status not in {"optimal", "feasible"}:
                return SolveResult(
                    status=component_result.status,
                    conflicts=list(component_result.conflicts),
                    engine="cp-sat",
                    summary=f"第 {index}/{total} 个独立组件未完成；为避免部分写入，本次不返回任何局部班表。{component_result.summary}",
                    termination_reason=component_result.termination_reason,
                    elapsed_seconds=time.perf_counter() - started,
                    model_statistics=self._merge_component_statistics(candidate_plan, component_plan, results),
                )
            assignments.extend(component_result.assignments)

        status = "optimal" if all(item.status == "optimal" for item in results) else "feasible"
        stopped_sufficient = any(item.termination_reason == "sufficient_solution" for item in results)
        if status == "optimal":
            termination_reason = "optimal"
        elif stopped_sufficient:
            termination_reason = "sufficient_solution"
        else:
            termination_reason = "feasible_not_proven_optimal"
        elapsed = time.perf_counter() - started
        objective_values = [item.objective_value for item in results]
        best_bounds = [item.best_objective_bound for item in results]
        objective_value = sum(objective_values) if all(value is not None for value in objective_values) else None
        best_objective_bound = sum(best_bounds) if all(value is not None for value in best_bounds) else None
        objective_gap = (
            max(0.0, abs(objective_value - best_objective_bound))
            if objective_value is not None and best_objective_bound is not None
            else None
        )
        return SolveResult(
            status=status,
            assignments=assignments,
            engine="cp-sat",
            summary=f"已按 {total} 个能力完全独立组件顺序求解，并使用加载时的全局历史公平基线；结果将统一校验后再写入。",
            score_breakdown=self._merge_score_breakdowns(results),
            termination_reason=termination_reason,
            elapsed_seconds=elapsed,
            objective_value=objective_value,
            best_objective_bound=best_objective_bound,
            objective_gap=0.0 if status == "optimal" else objective_gap,
            model_statistics=self._merge_component_statistics(candidate_plan, component_plan, results),
        )
