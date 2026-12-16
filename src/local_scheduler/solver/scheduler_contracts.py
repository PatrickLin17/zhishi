from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from local_scheduler.models import Cycle, Demand, Employee, ForecastInterval, HistoryStats, LockedAssignment, PositionAssignment, PublishedScheduleFact, Request, Shift
from local_scheduler.rules import RuleConfig
from local_scheduler.solver.scheduler_values import (
    MAX_OBJECTIVE_COEFFICIENT,
    TIER_COVERAGE,
    TIER_FAIRNESS,
    TIER_OBJECTIVE_COEFFICIENT_CAPS,
    TIER_PREFERENCE,
    TIER_REST,
    TIER_ROTATION,
)


@dataclass
class ScheduleInput:
    cycle: Cycle
    employees: list[Employee]
    shifts: list[Shift]
    demands: list[Demand]
    requests: list[Request]
    backup_positions: dict[int, set[str]]
    locked_assignments: list[LockedAssignment]
    position_assignments: dict[int, list[PositionAssignment]] = field(default_factory=dict)
    forecast_intervals: list[ForecastInterval] = field(default_factory=list)
    cpd_by_assignment: dict[tuple[int, str, date], float] = field(default_factory=dict)
    rules: dict[str, RuleConfig] = field(default_factory=dict)
    rule_template: dict = field(default_factory=dict)
    staffing_policy: dict = field(default_factory=dict)
    candidate_coverage_weight: int = 1
    candidate_cost_weight: int = 0
    history_shift_counts: dict[tuple, int] = field(default_factory=dict)
    history_stats: dict[int, HistoryStats] = field(default_factory=dict)
    previous_schedule_facts: list[PublishedScheduleFact] = field(default_factory=list)
    upstream_schedule: dict = field(default_factory=dict)

    def primary_position_at(self, employee: Employee, day: date) -> str:
        result = employee.primary_position
        for assignment in sorted(self.position_assignments.get(employee.id, []), key=lambda item: item.effective_from):
            if assignment.effective_from <= day and (assignment.effective_to is None or day <= assignment.effective_to):
                result = assignment.position_name
        return result
CandidateKey = tuple[int, date, int, str]
@dataclass
class CandidatePlan:
    """The absolute-eligibility result shared by modeling and diagnostics.

    The old model created every active employee/day/shift/position variable and
    fixed ineligible ones to zero afterwards.  Keeping this plan separate
    makes the real candidate set inspectable while leaving soft preferences and
    combination-dependent rules inside CP-SAT.  ``baseline_candidate_count``
    therefore remains the old active-employee variable baseline; the full input
    view is reported separately and never changes the reduction denominator.
    """

    employees: list[Employee]
    shifts: list[Shift]
    days: list[date]
    slot_positions: dict[tuple[date, int], list[str]]
    requests: dict
    locked: dict[tuple[int, date], LockedAssignment]
    eligible_keys: set[CandidateKey]
    input_candidate_count: int
    baseline_candidate_count: int
    exclusion_counts: dict[str, int]
    input_exclusion_counts: dict[str, int]

    def statistics(self) -> dict:
        eligible_count = len(self.eligible_keys)
        filtered_count = max(0, self.baseline_candidate_count - eligible_count)
        return {
            "candidate_input_count": self.input_candidate_count,
            "candidate_baseline_count": self.baseline_candidate_count,
            "candidate_variable_count": eligible_count,
            "candidate_filtered_count": filtered_count,
            "candidate_variable_reduction_ratio": (
                filtered_count / self.baseline_candidate_count if self.baseline_candidate_count else 0.0
            ),
            "candidate_exclusion_counts": dict(sorted(self.exclusion_counts.items())),
            "candidate_input_exclusion_counts": dict(sorted(self.input_exclusion_counts.items())),
        }
@dataclass(frozen=True)
class SolveComponent:
    employee_ids: tuple[int, ...]
    position_names: tuple[str, ...]
@dataclass
class ComponentPlan:
    mode: str
    components: list[SolveComponent] = field(default_factory=list)
    fallback_reasons: list[str] = field(default_factory=list)

    def statistics(self) -> dict:
        return {
            "solve_mode": self.mode,
            "component_count": len(self.components),
            "component_fallback_reasons": list(self.fallback_reasons),
            "component_sizes": [
                {
                    "employee_count": len(component.employee_ids),
                    "position_count": len(component.position_names),
                }
                for component in self.components
            ],
            "component_order": [
                {
                    "index": index,
                    "employee_ids": list(component.employee_ids),
                    "position_names": list(component.position_names),
                }
                for index, component in enumerate(self.components, start=1)
            ],
        }
@dataclass
class ObjectiveBucket:
    component: str
    rule: str
    tier: int
    expression: object
    raw_weight: int
    upper_bound: int
    description: str
class ObjectiveCollector:
    def __init__(self) -> None:
        self.buckets: list[ObjectiveBucket] = []

    def add(
        self,
        component: str,
        rule: str,
        tier: int,
        expression: object,
        raw_weight: int,
        upper_bound: int,
        description: str,
    ) -> None:
        weight = int(raw_weight or 0)
        bound = int(max(0, upper_bound or 0))
        if weight <= 0 or bound <= 0:
            return
        self.buckets.append(ObjectiveBucket(component, rule, tier, expression, weight, bound, description))

    def tier_scales(self) -> dict[int, int]:
        spans = {tier: 0 for tier in (TIER_COVERAGE, TIER_REST, TIER_FAIRNESS, TIER_PREFERENCE, TIER_ROTATION)}
        max_weights = {tier: 1 for tier in spans}
        for bucket in self.buckets:
            spans[bucket.tier] = spans.get(bucket.tier, 0) + bucket.upper_bound * bucket.raw_weight
            max_weights[bucket.tier] = max(max_weights.get(bucket.tier, 1), bucket.raw_weight)

        scales: dict[int, int] = {}
        lower_scaled_span = 0
        for tier in (TIER_ROTATION, TIER_PREFERENCE, TIER_FAIRNESS, TIER_REST, TIER_COVERAGE):
            scale = max(1, lower_scaled_span + 1)
            coefficient_cap = TIER_OBJECTIVE_COEFFICIENT_CAPS.get(tier, MAX_OBJECTIVE_COEFFICIENT)
            scale = min(scale, max(1, coefficient_cap // max_weights.get(tier, 1)))
            scales[tier] = scale
            lower_scaled_span += spans.get(tier, 0) * scale
            lower_scaled_span = min(lower_scaled_span, MAX_OBJECTIVE_COEFFICIENT)
        return scales

    def objective_terms(self, tier_scales: dict[int, int] | None = None) -> list[object]:
        scales = tier_scales or self.tier_scales()
        return [bucket.expression * bucket.raw_weight * scales.get(bucket.tier, 1) for bucket in self.buckets]

    def score_breakdown(self, solver, tier_scales: dict[int, int] | None = None) -> list[dict]:
        scales = tier_scales or self.tier_scales()
        grouped: dict[tuple[int, str, str, str], dict] = {}
        for bucket in self.buckets:
            key = (bucket.tier, bucket.component, bucket.rule, bucket.description)
            item = grouped.setdefault(
                key,
                {
                    'component': bucket.component,
                    'rule': bucket.rule,
                    'tier': bucket.tier,
                    'raw_value': 0,
                    'weight': bucket.raw_weight,
                    'tier_weight': scales.get(bucket.tier, 1),
                    'weighted_value': 0,
                    'upper_bound': 0,
                    'term_count': 0,
                    'description': bucket.description,
                },
            )
            try:
                value = int(round(float(solver.Value(bucket.expression))))
            except Exception:
                value = int(bucket.expression or 0)
            tier_weight = scales.get(bucket.tier, 1)
            item['raw_value'] += value
            item['weighted_value'] += value * bucket.raw_weight * tier_weight
            item['upper_bound'] += bucket.upper_bound
            item['term_count'] += 1
            if item['weight'] != bucket.raw_weight:
                item['weight'] = max(int(item['weight']), bucket.raw_weight)
        return sorted(grouped.values(), key=lambda item: (int(item['tier']), str(item['component'])))
