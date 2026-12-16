from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Employee:
    id: int
    employee_code: str
    name: str
    alias: str = ""
    primary_position: str = ""
    status: str = "active"
    hire_date: str | None = None
    leave_date: str | None = None
    default_cpd: float | None = None
    notes: str = ""


@dataclass(frozen=True)
class Shift:
    id: int
    shift_code: str
    name: str
    start_time: str
    end_time: str
    is_night: bool = False
    position_name: str = ""
    min_rest_hours: float = 10
    paid_hours: float = 8
    is_work_shift: bool = True
    color_hex: str = ""
    notes: str = ""


@dataclass(frozen=True)
class PublishedScheduleFact:
    cycle_id: int
    publication_id: int
    version_id: int
    employee_id: int
    schedule_date: date
    shift_id: int | None
    shift_code: str
    shift_name: str
    start_time: str
    end_time: str


@dataclass(frozen=True)
class Cycle:
    id: int
    name: str
    start_date: date
    end_date: date
    status: str = "draft"


@dataclass(frozen=True)
class Demand:
    date: date
    shift_id: int
    position_name: str
    minimum_staff: int
    maximum_staff: int | None = None
    forecast_volume: float | None = None
    buffer_staff: int = 0
    planned_buffer_staff: int = 0

    @property
    def target_staff(self) -> int:
        """The selected staffing policy's target without mutating the base floor."""
        return max(0, int(self.minimum_staff or 0)) + max(0, int(self.planned_buffer_staff or 0))


@dataclass(frozen=True)
class ForecastInterval:
    date: date
    start_minute: int
    end_minute: int
    position_name: str
    forecast_volume: float
    source: str = "forecast_interval"
    raw_forecast_volume: float | None = None
    correction_percent: float = 0


@dataclass(frozen=True)
class Request:
    employee_id: int | None
    request_date: date
    request_type: str
    target_shift_id: int | None = None
    target_shift_name: str = ""
    target_employee_id: int | None = None
    leave_type: str = ""
    raw_value: str = ""
    remarks: str = ""
    source: str = "manual"


@dataclass(frozen=True)
class HistoryStats:
    employee_id: int
    work_days: int = 0
    night_shifts: int = 0
    weekend_shifts: int = 0
    backup_count: int = 0
    single_rest_count: int = 0
    rest_debt_cumulative: int = 0
    broken_preferences: int = 0


@dataclass(frozen=True)
class LockedAssignment:
    date: date
    employee_id: int
    shift_id: int | None
    position_name: str = ""


@dataclass(frozen=True)
class PositionAssignment:
    employee_id: int
    position_name: str
    effective_from: date
    effective_to: date | None = None
    reason: str = ""


@dataclass
class Assignment:
    date: date
    employee_id: int
    shift_id: int
    position_name: str = ""
    is_backup: bool = False
    source: str = "auto"
    explanation: str = ""


@dataclass
class Conflict:
    conflict_type: str
    message: str
    suggestion: str = ""
    severity: str = "warning"
    date: date | None = None
    shift_id: int | None = None
    employee_id: int | None = None
    root_cause_category: str = "unknown"
    required_count: float | int | None = None
    assigned_count: float | int | None = None
    gap_count: float | int | None = None
    excluded_candidates: list[dict] = field(default_factory=list)
    repair_options: list[dict] = field(default_factory=list)
    explain_text: str = ""
    next_best_action: str = ""
    metadata: dict = field(default_factory=dict)


@dataclass
class SolveResult:
    status: str
    assignments: list[Assignment] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    engine: str = "unknown"
    summary: str = ""
    scorecard: dict = field(default_factory=dict)
    score_breakdown: list[dict] = field(default_factory=list)
    termination_reason: str = ""
    elapsed_seconds: float | None = None
    objective_value: float | None = None
    best_objective_bound: float | None = None
    objective_gap: float | None = None
    model_statistics: dict = field(default_factory=dict)
    upstream_schedule: dict = field(default_factory=dict)
    position_scope: list[str] = field(default_factory=list)
    backup_mode: str = "disabled"
    scheduling_mode: str = "legacy_unscoped"
    scheduling_mode_label: str = "历史全范围排班"
    scheduling_mode_description: str = "该结果创建于岗位范围契约启用前。"
