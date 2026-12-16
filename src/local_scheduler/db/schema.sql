PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS position (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    position_name TEXT NOT NULL UNIQUE,
    default_cpd REAL,
    default_minimum_staff INTEGER NOT NULL DEFAULT 0,
    use_forecast_capacity INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS employee (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    alias TEXT NOT NULL DEFAULT '',
    primary_position TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    hire_date TEXT,
    leave_date TEXT,
    default_cpd REAL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS backup_capability (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
    position_name TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 10,
    is_active INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE(employee_id, position_name)
);

CREATE TABLE IF NOT EXISTS shift (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    is_night INTEGER NOT NULL DEFAULT 0,
    position_name TEXT NOT NULL DEFAULT '',
    min_rest_hours REAL NOT NULL DEFAULT 10,
    paid_hours REAL NOT NULL DEFAULT 8,
    is_work_shift INTEGER NOT NULL DEFAULT 1,
    color_hex TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS position_shift_staffing (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    position_name TEXT NOT NULL,
    shift_id INTEGER NOT NULL REFERENCES shift(id) ON DELETE CASCADE,
    minimum_staff INTEGER NOT NULL DEFAULT 0,
    maximum_staff INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(position_name, shift_id),
    CHECK(maximum_staff IS NULL OR maximum_staff >= minimum_staff)
);

CREATE TABLE IF NOT EXISTS schedule_cycle (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(name, start_date, end_date)
);

CREATE TABLE IF NOT EXISTS schedule_request (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    employee_id INTEGER REFERENCES employee(id) ON DELETE CASCADE,
    request_date TEXT NOT NULL,
    request_type TEXT NOT NULL,
    target_shift_id INTEGER REFERENCES shift(id) ON DELETE SET NULL,
    target_shift_name TEXT NOT NULL DEFAULT '',
    target_employee_id INTEGER REFERENCES employee(id) ON DELETE SET NULL,
    leave_type TEXT NOT NULL DEFAULT '',
    raw_value TEXT NOT NULL DEFAULT '',
    remarks TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    decision_status TEXT NOT NULL DEFAULT 'applied'
        CHECK(decision_status IN ('applied', 'pending', 'adopted', 'rejected', 'cancelled')),
    bound_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_schedule_request_cycle_date
ON schedule_request(cycle_id, request_date);

CREATE TABLE IF NOT EXISTS schedule_request_event (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    bound_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    before_json TEXT NOT NULL DEFAULT '{}',
    after_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_schedule_request_event_request
ON schedule_request_event(cycle_id, request_id, event_id DESC);

CREATE TABLE IF NOT EXISTS demand_forecast (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    demand_date TEXT NOT NULL,
    shift_id INTEGER NOT NULL REFERENCES shift(id) ON DELETE CASCADE,
    position_name TEXT NOT NULL DEFAULT '',
    minimum_staff INTEGER NOT NULL DEFAULT 0,
    buffer_staff INTEGER NOT NULL DEFAULT 0 CHECK(buffer_staff >= 0),
    maximum_staff INTEGER,
    forecast_volume REAL,
    forecast_hour TEXT,
    source TEXT NOT NULL DEFAULT 'manual',
    notes TEXT NOT NULL DEFAULT '',
    is_retired INTEGER NOT NULL DEFAULT 0,
    retired_at TEXT,
    retirement_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(cycle_id, demand_date, shift_id, position_name)
);

CREATE TABLE IF NOT EXISTS forecast_interval (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    forecast_date TEXT NOT NULL,
    start_minute INTEGER NOT NULL,
    end_minute INTEGER NOT NULL,
    position_name TEXT NOT NULL DEFAULT '',
    forecast_volume REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'forecast_interval',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK(start_minute >= 0 AND start_minute < 1440),
    CHECK(end_minute > start_minute AND end_minute <= 1440)
);

CREATE INDEX IF NOT EXISTS idx_forecast_interval_cycle_date
ON forecast_interval(cycle_id, forecast_date, position_name, start_minute);

CREATE TABLE IF NOT EXISTS productivity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER REFERENCES employee(id) ON DELETE CASCADE,
    position_name TEXT NOT NULL DEFAULT '',
    cpd REAL NOT NULL,
    cpd_mode TEXT NOT NULL DEFAULT 'fixed',
    cpd_percent REAL,
    source TEXT NOT NULL DEFAULT 'manual',
    effective_from TEXT,
    effective_to TEXT,
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE(employee_id, position_name, effective_from),
    CHECK(cpd_mode IN ('fixed', 'percent')),
    CHECK(cpd_percent IS NULL OR cpd_percent BETWEEN 10 AND 200)
);

CREATE TABLE IF NOT EXISTS schedule_detail (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    schedule_date TEXT NOT NULL,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
    shift_id INTEGER REFERENCES shift(id) ON DELETE SET NULL,
    position_name TEXT NOT NULL DEFAULT '',
    is_backup INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'auto',
    is_locked INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft',
    explanation TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(cycle_id, schedule_date, employee_id)
);

CREATE INDEX IF NOT EXISTS idx_schedule_detail_cycle_date
ON schedule_detail(cycle_id, schedule_date);

CREATE TABLE IF NOT EXISTS schedule_version (
    version_id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    version_name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by_action TEXT NOT NULL,
    base_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
    rule_template_json TEXT NOT NULL DEFAULT '{}',
    rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
    score_snapshot_json TEXT NOT NULL DEFAULT '{}',
    conflict_snapshot_json TEXT NOT NULL DEFAULT '[]',
    fairness_snapshot_json TEXT NOT NULL DEFAULT '[]',
    policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
    position_scope_json TEXT NOT NULL DEFAULT '[]',
    backup_mode TEXT NOT NULL DEFAULT 'disabled',
    upstream_cycle_id INTEGER,
    upstream_publication_id INTEGER,
    upstream_version_id INTEGER,
    upstream_status TEXT NOT NULL DEFAULT '',
    upstream_basis_fingerprint TEXT NOT NULL DEFAULT '',
    upstream_fingerprint TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    is_current INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_schedule_version_cycle
ON schedule_version(cycle_id, created_at, version_id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_schedule_version_current
ON schedule_version(cycle_id)
WHERE is_current = 1;

CREATE TABLE IF NOT EXISTS schedule_version_assignment (
    version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE CASCADE,
    schedule_date TEXT NOT NULL,
    employee_id INTEGER NOT NULL,
    employee_code TEXT NOT NULL DEFAULT '',
    employee_name TEXT NOT NULL DEFAULT '',
    shift_id INTEGER,
    shift_code TEXT NOT NULL DEFAULT '',
    shift_name TEXT NOT NULL DEFAULT '',
    position_name TEXT NOT NULL DEFAULT '',
    is_backup INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'auto',
    is_locked INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft',
    explanation TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(version_id, schedule_date, employee_id)
);

CREATE INDEX IF NOT EXISTS idx_schedule_version_assignment_date
ON schedule_version_assignment(version_id, schedule_date);

-- Main-schedule publication events are append-only.  The latest event is the
-- execution authority unless it is a withdrawal; legacy confirmed cycles are
-- deliberately not migrated into this table.
CREATE TABLE IF NOT EXISTS schedule_publication (
    publication_id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE RESTRICT,
    version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
    action TEXT NOT NULL CHECK(action IN ('publish', 'republish', 'withdraw')),
    previous_publication_id INTEGER REFERENCES schedule_publication(publication_id) ON DELETE RESTRICT,
    facts_json TEXT NOT NULL DEFAULT '[]',
    facts_fingerprint TEXT NOT NULL DEFAULT '',
    summary_json TEXT NOT NULL DEFAULT '{}',
    brief_json TEXT NOT NULL DEFAULT '{}',
    operator_name TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_schedule_publication_cycle
ON schedule_publication(cycle_id, publication_id DESC);

CREATE TABLE IF NOT EXISTS schedule_publication_delivery (
    delivery_id INTEGER PRIMARY KEY AUTOINCREMENT,
    publication_id INTEGER NOT NULL REFERENCES schedule_publication(publication_id) ON DELETE RESTRICT,
    previous_delivery_id INTEGER REFERENCES schedule_publication_delivery(delivery_id) ON DELETE RESTRICT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE RESTRICT,
    version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE RESTRICT,
    employee_code TEXT NOT NULL DEFAULT '',
    employee_name TEXT NOT NULL DEFAULT '',
    employee_alias TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL,
    content_json TEXT NOT NULL DEFAULT '{}',
    content_fingerprint TEXT NOT NULL DEFAULT '',
    assignment_fingerprint TEXT NOT NULL DEFAULT '',
    requires_reconfirmation INTEGER NOT NULL DEFAULT 0 CHECK(requires_reconfirmation IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(publication_id, employee_id)
);

CREATE INDEX IF NOT EXISTS idx_schedule_publication_delivery_publication
ON schedule_publication_delivery(publication_id, employee_code, delivery_id);

CREATE TABLE IF NOT EXISTS schedule_publication_delivery_event (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id INTEGER NOT NULL REFERENCES schedule_publication_delivery(delivery_id) ON DELETE RESTRICT,
    action TEXT NOT NULL CHECK(action IN ('pending', 'delivered', 'confirmed')),
    operator_name TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_schedule_publication_delivery_event
ON schedule_publication_delivery_event(delivery_id, event_id DESC);

-- Confirmed attendance exceptions are facts only.  They stay bound to the
-- publication that was current when confirmed and never rewrite schedules,
-- fairness ledgers, rest debt, or future demand.
CREATE TABLE IF NOT EXISTS attendance_exception (
    exception_id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE RESTRICT,
    publication_id INTEGER NOT NULL REFERENCES schedule_publication(publication_id) ON DELETE RESTRICT,
    version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
    publication_fingerprint TEXT NOT NULL,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE RESTRICT,
    attendance_date TEXT NOT NULL,
    exception_type TEXT NOT NULL CHECK(exception_type IN ('late', 'early_leave', 'absence', 'substitution', 'unplanned_arrival')),
    actual_at TEXT NOT NULL DEFAULT '',
    actual_employee_id INTEGER REFERENCES employee(id) ON DELETE RESTRICT,
    actual_position_name TEXT NOT NULL DEFAULT '',
    actual_shift_id INTEGER REFERENCES shift(id) ON DELETE RESTRICT,
    reason TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL CHECK(source IN ('manual', 'excel')),
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'revoked')),
    planned_assignment_json TEXT NOT NULL DEFAULT '{}',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    revoked_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_attendance_exception_cycle_date
ON attendance_exception(cycle_id, attendance_date, exception_id DESC);

CREATE INDEX IF NOT EXISTS idx_attendance_exception_publication
ON attendance_exception(publication_id, exception_id DESC);

CREATE UNIQUE INDEX IF NOT EXISTS idx_attendance_exception_active_key
ON attendance_exception(publication_id, employee_id, attendance_date, exception_type)
WHERE status = 'active';

CREATE TABLE IF NOT EXISTS attendance_exception_event (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    exception_id INTEGER NOT NULL REFERENCES attendance_exception(exception_id) ON DELETE RESTRICT,
    action TEXT NOT NULL CHECK(action IN ('recorded', 'corrected', 'revoked')),
    before_json TEXT NOT NULL DEFAULT '{}',
    after_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_attendance_exception_event
ON attendance_exception_event(exception_id, event_id DESC);

-- Offline fill-in and shift-swap requests are records only.  They bind the
-- current execution publication and working version, but never change the
-- schedule until an explicit preview is applied.
CREATE TABLE IF NOT EXISTS schedule_adjustment_request (
    request_id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE RESTRICT,
    request_kind TEXT NOT NULL CHECK(request_kind IN ('fill', 'swap')),
    publication_id INTEGER NOT NULL REFERENCES schedule_publication(publication_id) ON DELETE RESTRICT,
    execution_version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
    base_version_id INTEGER NOT NULL REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
    employee_a_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE RESTRICT,
    employee_b_id INTEGER REFERENCES employee(id) ON DELETE RESTRICT,
    origin_date TEXT,
    origin_shift_id INTEGER REFERENCES shift(id) ON DELETE RESTRICT,
    origin_position_name TEXT NOT NULL DEFAULT '',
    target_date TEXT NOT NULL,
    target_shift_id INTEGER NOT NULL REFERENCES shift(id) ON DELETE RESTRICT,
    target_position_name TEXT NOT NULL DEFAULT '',
    communication_confirmed INTEGER NOT NULL DEFAULT 0 CHECK(communication_confirmed IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    facts_fingerprint TEXT NOT NULL DEFAULT '',
    registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_schedule_adjustment_request_cycle_target
ON schedule_adjustment_request(cycle_id, target_date, target_shift_id, request_id DESC);

CREATE TABLE IF NOT EXISTS schedule_adjustment_request_event (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES schedule_adjustment_request(request_id) ON DELETE RESTRICT,
    action TEXT NOT NULL CHECK(action IN ('recorded', 'not_adopted', 'cancelled', 'applied')),
    result_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_schedule_adjustment_request_event
ON schedule_adjustment_request_event(request_id, event_id DESC);

CREATE TABLE IF NOT EXISTS schedule_conflict (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    conflict_date TEXT,
    shift_id INTEGER REFERENCES shift(id) ON DELETE SET NULL,
    employee_id INTEGER REFERENCES employee(id) ON DELETE SET NULL,
    conflict_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'warning',
    message TEXT NOT NULL,
    suggestion TEXT NOT NULL DEFAULT '',
    resolution_status TEXT NOT NULL DEFAULT 'open',
    resolution_note TEXT NOT NULL DEFAULT '',
    resolved_by TEXT NOT NULL DEFAULT '',
    resolved_at TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_schedule_conflict_cycle
ON schedule_conflict(cycle_id);

CREATE TABLE IF NOT EXISTS leave_quota (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
    leave_type TEXT NOT NULL,
    quota_year INTEGER NOT NULL,
    entitlement_days REAL NOT NULL DEFAULT 0,
    used_days REAL NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(employee_id, leave_type, quota_year)
);

CREATE TABLE IF NOT EXISTS position_assignment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
    position_name TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    effective_to TEXT,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS schedule_archive (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    archived_by TEXT NOT NULL DEFAULT '',
    snapshot_json TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE(cycle_id)
);

CREATE TABLE IF NOT EXISTS schedule_change_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
    schedule_date TEXT NOT NULL,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
    old_shift_id INTEGER REFERENCES shift(id) ON DELETE SET NULL,
    new_shift_id INTEGER REFERENCES shift(id) ON DELETE SET NULL,
    old_content TEXT NOT NULL DEFAULT '',
    new_content TEXT NOT NULL DEFAULT '',
    operator_name TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS rule_config (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_key TEXT NOT NULL UNIQUE,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    params_json TEXT NOT NULL DEFAULT '{}',
    weight INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS rest_debt (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
    segment_start TEXT NOT NULL,
    segment_end TEXT NOT NULL,
    segment_type TEXT NOT NULL DEFAULT 'tail',
    expected_rest_days INTEGER NOT NULL DEFAULT 0,
    actual_rest_days INTEGER NOT NULL DEFAULT 0,
    owed_rest_days INTEGER NOT NULL DEFAULT 0,
    used_comp_rest_days INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'open',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(cycle_id, employee_id, segment_start, segment_end)
);

-- `rest_debt` stays the H04 segment summary used by the ledger.  Each owed
-- rest day is persisted below so the UI can show an auditable, dated record.
-- status is open, settled, legacy_open, legacy_unverified, or superseded.
CREATE TABLE IF NOT EXISTS rest_debt_detail (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rest_debt_id INTEGER NOT NULL REFERENCES rest_debt(id) ON DELETE CASCADE,
    debt_date TEXT,
    legacy_sequence INTEGER NOT NULL DEFAULT 0,
    repayment_request_id INTEGER REFERENCES schedule_request(id) ON DELETE SET NULL,
    repayment_cycle_id INTEGER REFERENCES schedule_cycle(id) ON DELETE SET NULL,
    repayment_date TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(rest_debt_id, debt_date, legacy_sequence)
);

CREATE INDEX IF NOT EXISTS idx_rest_debt_detail_debt
ON rest_debt_detail(rest_debt_id, debt_date);

CREATE INDEX IF NOT EXISTS idx_rest_debt_detail_repayment
ON rest_debt_detail(repayment_request_id);

CREATE TABLE IF NOT EXISTS fairness_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE RESTRICT,
    employee_code TEXT NOT NULL DEFAULT '',
    employee_name TEXT NOT NULL DEFAULT '',
    employee_status TEXT NOT NULL DEFAULT '',
    total_work_days INTEGER NOT NULL DEFAULT 0,
    weekend_work_days INTEGER NOT NULL DEFAULT 0,
    night_shift_count INTEGER NOT NULL DEFAULT 0,
    backup_assignment_count INTEGER NOT NULL DEFAULT 0,
    single_rest_count INTEGER NOT NULL DEFAULT 0,
    consecutive_work_max INTEGER NOT NULL DEFAULT 0,
    request_total INTEGER NOT NULL DEFAULT 0,
    request_satisfied INTEGER NOT NULL DEFAULT 0,
    request_satisfaction_rate REAL NOT NULL DEFAULT 100,
    rest_debt_delta INTEGER NOT NULL DEFAULT 0,
    rest_debt_cumulative INTEGER NOT NULL DEFAULT 0,
    burden_score REAL NOT NULL DEFAULT 0,
    fairness_score INTEGER NOT NULL DEFAULT 100,
    fairness_notes TEXT NOT NULL DEFAULT '[]',
    generated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(cycle_id, employee_id)
);

CREATE INDEX IF NOT EXISTS idx_fairness_ledger_cycle
ON fairness_ledger(cycle_id);

CREATE INDEX IF NOT EXISTS idx_fairness_ledger_employee
ON fairness_ledger(employee_id, cycle_id);

CREATE TABLE IF NOT EXISTS schedule_scorecard (
    cycle_id INTEGER PRIMARY KEY REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    scorecard_json TEXT NOT NULL,
    generated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS schedule_run_config (
    cycle_id INTEGER PRIMARY KEY REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    template_id TEXT NOT NULL DEFAULT 'balanced',
    template_name TEXT NOT NULL DEFAULT '平衡模式',
    template_snapshot_json TEXT NOT NULL DEFAULT '{}',
    rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
    policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
    position_scope_json TEXT NOT NULL DEFAULT '[]',
    backup_mode TEXT NOT NULL DEFAULT 'disabled',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS schedule_run_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    template_id TEXT NOT NULL DEFAULT 'balanced',
    template_name TEXT NOT NULL DEFAULT '平衡模式',
    template_snapshot_json TEXT NOT NULL DEFAULT '{}',
    rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
    policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
    position_scope_json TEXT NOT NULL DEFAULT '[]',
    backup_mode TEXT NOT NULL DEFAULT 'disabled',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS schedule_job (
    job_id TEXT PRIMARY KEY,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    job_kind TEXT NOT NULL DEFAULT 'auto_schedule',
    status TEXT NOT NULL,
    active_slot INTEGER UNIQUE,
    base_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
    performance_profile TEXT NOT NULL DEFAULT 'balanced',
    position_scope_json TEXT NOT NULL DEFAULT '[]',
    backup_mode TEXT NOT NULL DEFAULT 'disabled',
    write_guard_json TEXT NOT NULL DEFAULT '{}',
    max_time_seconds INTEGER NOT NULL DEFAULT 0,
    progress_percent INTEGER NOT NULL DEFAULT 0,
    phase TEXT NOT NULL DEFAULT '排队中',
    message TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT NOT NULL DEFAULT '',
    process_id INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_schedule_job_cycle_created
ON schedule_job(cycle_id, created_at DESC);

-- Candidate batches are deliberately separate from schedule_version.  They
-- retain comparable, read-only solver results until an operator explicitly
-- applies exactly one candidate to the live schedule.
CREATE TABLE IF NOT EXISTS schedule_candidate_batch (
    batch_id TEXT PRIMARY KEY,
    worker_job_id TEXT NOT NULL UNIQUE REFERENCES schedule_job(job_id) ON DELETE CASCADE,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    base_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
    performance_profile TEXT NOT NULL DEFAULT 'balanced',
    policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
    position_scope_json TEXT NOT NULL DEFAULT '[]',
    backup_mode TEXT NOT NULL DEFAULT 'disabled',
    rule_template_json TEXT NOT NULL DEFAULT '{}',
    rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
    base_schedule_json TEXT NOT NULL DEFAULT '[]',
    base_metrics_json TEXT NOT NULL DEFAULT '{}',
    base_employee_load_json TEXT NOT NULL DEFAULT '[]',
    write_guard_json TEXT NOT NULL DEFAULT '{}',
    progress_percent INTEGER NOT NULL DEFAULT 0,
    phase TEXT NOT NULL DEFAULT '排队中',
    message TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_schedule_candidate_batch_cycle_created
ON schedule_candidate_batch(cycle_id, created_at DESC);

CREATE TABLE IF NOT EXISTS schedule_candidate_plan (
    plan_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES schedule_candidate_batch(batch_id) ON DELETE CASCADE,
    profile TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    solver_status TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    employee_deltas_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(batch_id, profile),
    UNIQUE(batch_id, sequence)
);

CREATE INDEX IF NOT EXISTS idx_schedule_candidate_plan_batch_sequence
ON schedule_candidate_plan(batch_id, sequence);

CREATE TABLE IF NOT EXISTS schedule_candidate_plan_assignment (
    plan_id TEXT NOT NULL REFERENCES schedule_candidate_plan(plan_id) ON DELETE CASCADE,
    schedule_date TEXT NOT NULL,
    employee_id INTEGER NOT NULL,
    employee_code TEXT NOT NULL DEFAULT '',
    employee_name TEXT NOT NULL DEFAULT '',
    shift_id INTEGER,
    shift_code TEXT NOT NULL DEFAULT '',
    shift_name TEXT NOT NULL DEFAULT '',
    position_name TEXT NOT NULL DEFAULT '',
    is_backup INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'auto',
    is_locked INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft',
    explanation TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(plan_id, schedule_date, employee_id)
);

CREATE INDEX IF NOT EXISTS idx_schedule_candidate_plan_assignment_date
ON schedule_candidate_plan_assignment(plan_id, schedule_date);

-- Duty rosters are a separate contact plan layered on top of a formal schedule.
-- They never participate in solver coverage, costs, rest debt, or fairness ledger.
CREATE TABLE IF NOT EXISTS duty_roster_plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES schedule_cycle(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    task_groups_json TEXT NOT NULL DEFAULT '[]',
    window_start TEXT NOT NULL DEFAULT '09:00',
    window_end TEXT NOT NULL DEFAULT '18:00',
    max_people_per_cell INTEGER NOT NULL DEFAULT 1 CHECK(max_people_per_cell > 0),
    name_separator TEXT NOT NULL DEFAULT ' / ',
    role_name TEXT NOT NULL DEFAULT '值班',
    display_options_json TEXT NOT NULL DEFAULT '{}',
    prefer_even INTEGER NOT NULL DEFAULT 1,
    max_consecutive_days INTEGER NOT NULL DEFAULT 3 CHECK(max_consecutive_days >= 0),
    base_version_id INTEGER REFERENCES schedule_version(version_id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_duty_roster_plan_cycle
ON duty_roster_plan(cycle_id, updated_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS duty_roster_slot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL REFERENCES duty_roster_plan(id) ON DELETE CASCADE,
    task_group_name TEXT NOT NULL,
    eligible_positions_json TEXT NOT NULL DEFAULT '[]',
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    role_name TEXT NOT NULL,
    max_people_per_cell INTEGER NOT NULL DEFAULT 1 CHECK(max_people_per_cell > 0),
    name_separator TEXT NOT NULL DEFAULT ' / ',
    max_consecutive_days INTEGER NOT NULL DEFAULT 3 CHECK(max_consecutive_days >= 0),
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_duty_roster_slot_plan_order
ON duty_roster_slot(plan_id, sort_order, id);

CREATE TABLE IF NOT EXISTS duty_roster_exclusion (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL REFERENCES duty_roster_plan(id) ON DELETE CASCADE,
    employee_id INTEGER REFERENCES employee(id) ON DELETE CASCADE,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    CHECK(end_date >= start_date)
);

CREATE INDEX IF NOT EXISTS idx_duty_roster_exclusion_plan_date
ON duty_roster_exclusion(plan_id, start_date, end_date);

CREATE TABLE IF NOT EXISTS duty_roster_assignment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL REFERENCES duty_roster_plan(id) ON DELETE CASCADE,
    slot_id INTEGER NOT NULL REFERENCES duty_roster_slot(id) ON DELETE CASCADE,
    duty_date TEXT NOT NULL,
    employee_id INTEGER NOT NULL REFERENCES employee(id) ON DELETE CASCADE,
    role_name TEXT NOT NULL DEFAULT '',
    duty_hours REAL NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'preview',
    is_locked INTEGER NOT NULL DEFAULT 0,
    explanation TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(plan_id, slot_id, duty_date, employee_id)
);

CREATE INDEX IF NOT EXISTS idx_duty_roster_assignment_plan_date
ON duty_roster_assignment(plan_id, duty_date);

CREATE TABLE IF NOT EXISTS duty_roster_change_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL REFERENCES duty_roster_plan(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS import_mapping (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    import_type TEXT NOT NULL,
    sheet_name TEXT NOT NULL DEFAULT '',
    source_field TEXT NOT NULL,
    target_field TEXT NOT NULL,
    last_used_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(import_type, sheet_name, source_field)
);

CREATE TABLE IF NOT EXISTS app_config (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS local_holiday (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holiday_date TEXT NOT NULL UNIQUE,
    holiday_name TEXT NOT NULL DEFAULT '',
    multiplier REAL NOT NULL DEFAULT 1 CHECK(multiplier > 0),
    day_type TEXT NOT NULL DEFAULT 'holiday' CHECK(day_type IN ('holiday', 'makeup_workday')),
    staffing_mode TEXT NOT NULL DEFAULT 'normal' CHECK(staffing_mode IN ('minimum', 'normal', 'buffer')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_local_holiday_date
ON local_holiday(holiday_date);

CREATE TABLE IF NOT EXISTS excel_template_profile (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    sheet_name TEXT NOT NULL DEFAULT '',
    title_row INTEGER NOT NULL DEFAULT 1,
    date_row INTEGER NOT NULL DEFAULT 1,
    weekday_row INTEGER NOT NULL DEFAULT 2,
    employee_start_row INTEGER NOT NULL DEFAULT 3,
    employee_key_column TEXT NOT NULL DEFAULT 'A',
    employee_name_column TEXT NOT NULL DEFAULT 'A',
    employee_alias_column TEXT NOT NULL DEFAULT '',
    skill_column TEXT NOT NULL DEFAULT '',
    group_column TEXT NOT NULL DEFAULT '',
    schedule_start_column TEXT NOT NULL DEFAULT '',
    schedule_end_column TEXT NOT NULL DEFAULT '',
    stat_column TEXT NOT NULL DEFAULT '',
    remark_column TEXT NOT NULL DEFAULT '',
    token_mapping_json TEXT NOT NULL DEFAULT '{}',
    style_json TEXT NOT NULL DEFAULT '{}',
    is_builtin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(name, kind)
);

INSERT OR IGNORE INTO rule_config(rule_key, is_enabled, params_json, weight)
VALUES
('H01', 1, '{}', 0),
('H02', 1, '{"max_days":6}', 0),
('H03', 1, '{"min_hours":11}', 0),
('H04', 1, '{"rest_days":2}', 0),
('H05', 1, '{}', 0),
('H06', 1, '{}', 0),
('H07', 1, '{}', 0),
('H08', 1, '{}', 0),
('H09', 0, '{"tl_keywords":["TL"],"early_shift_codes":[],"late_shift_codes":[]}', 0),
('H10', 0, '{"shengtou_keywords":["升投"],"mid13_shift_codes":["中13"]}', 0),
('S01', 1, '{}', 2000),
('S02', 1, '{}', 900),
('S03', 1, '{}', 750),
('S04', 1, '{}', 700),
('S05', 0, '{}', 0),
('S06', 0, '{}', 0),
('S07', 0, '{}', 500),
('S08', 1, '{}', 450),
('S09', 1, '{}', 360),
('S10', 1, '{}', 330),
('S11', 1, '{}', 900),
('balance_work_days', 1, '{}', 5),
('balance_night_shifts', 1, '{}', 4),
('balance_weekends', 1, '{}', 3),
('prefer_shift', 1, '{}', 8),
('avoid_shift', 1, '{}', 10),
('china_labor_law', 1, '{"max_daily_hours":8,"max_weekly_hours":44,"min_weekly_rest_days":1,"max_daily_overtime_hours":3,"max_monthly_overtime_hours":36}', 100);
