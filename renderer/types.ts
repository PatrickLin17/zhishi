export type AnyRow = Record<string, unknown>;

export interface Overview {
  db_path: string;
  last_cycle_id: number | null;
  current_cycle?: Cycle | null;
  counts: {
    employees: number;
    active_employees: number;
    shifts: number;
    positions: number;
    productivity: number;
    cycles: number;
    open_conflicts: number;
    recent_changes: number;
  };
  recent_conflicts: AnyRow[];
  recent_changes: AnyRow[];
}

export interface Cycle {
  id: number;
  name: string;
  start_date: string;
  end_date: string;
  status: string;
}

export interface MatrixResponse {
  row_axis: string;
  column_axis: string;
  columns: [string, string][];
  rows: AnyRow[];
}

export interface ProductivityResponse {
  position_rows: AnyRow[];
  personal_rows: AnyRow[];
}

export interface ColumnDef {
  key: string;
  label: string;
  type?: "text" | "number" | "date" | "color" | "select" | "multi-select" | "boolean";
  readOnly?: boolean;
  readOnlyHint?: string;
  sortable?: boolean;
  sortValue?: (row: AnyRow) => unknown;
  options?: Array<{ label: string; value: string }>;
  placeholder?: string;
  min?: number;
  max?: number;
  step?: number;
}

export type ToastTone = "success" | "error" | "info";
export type Notify = (message: string, tone?: ToastTone) => void;

export type DateFormat = "yyyy-mm-dd" | "yyyy/m/d" | "m月d日";

export type IdentityField = "name" | "alias" | "employee_code";

export type UiSettings = { date_format: DateFormat; employee_label_fields: IdentityField[] };

export type LocalPreferences = {
  theme: "light" | "dark";
  window_size: "1440x900" | "1920x1080";
};

export type SettingsBackupChange = {
  section: "display" | "staffing" | "rules" | "local";
  title: string;
  summary: string;
  changed_count: number;
};

export type SettingsBackupPreview = {
  preview_id: string;
  content_digest: string;
  baseline_version: string;
  format_version: number;
  migrated_from_version: number | null;
  ready: boolean;
  has_changes: boolean;
  changes: SettingsBackupChange[];
  warnings: string[];
};

export type SettingsBackupApplyResult = {
  applied: boolean;
  content_digest: string;
  server: {
    display: UiSettings;
    staffing_policy: StaffingPolicy;
    scheduling_rules: { template_hint: string; rules: AnyRow[] };
  };
  local_preferences: LocalPreferences;
  rule_settings: RuleSettingsPayload;
  schedule_input_changed: boolean;
  warnings: string[];
};

export type RuleTemplate = {
  template_id: string;
  template_name: string;
  description: string;
  rule_overrides: AnyRow;
  weight_overrides: Record<string, number>;
  risk_note: string;
  suitable_for: string[];
};

export type RuleTemplatePayload = { active_template_id: string; active_template: RuleTemplate | null; templates: RuleTemplate[] };

export type RulePriorityLayer = {
  layer_id: string;
  order: number;
  title: string;
  protects: string;
  tries: string;
  conflict: string;
  rule_keys: string[];
};

export type RuleWeightOption = {
  level: string;
  label: string;
  weight: number;
  description: string;
};

export type RuleSettingsPayload = RuleTemplatePayload & {
  rows: AnyRow[];
  priority_layers: RulePriorityLayer[];
  weight_options: RuleWeightOption[];
};

export type RuleTemplatePreview = { template: RuleTemplate; rows: AnyRow[] };

export type StaffingStrategy = "cost_control" | "balanced" | "service_guarantee";

export type LocalHoliday = {
  holiday_date: string;
  holiday_name: string;
  day_type: "holiday" | "makeup_workday";
  staffing_mode: "minimum" | "normal" | "buffer";
};

export type StaffingPolicy = {
  holidays: LocalHoliday[];
};

export type StaffingPolicySnapshot = StaffingPolicy & {
  strategy?: StaffingStrategy;
  strategy_label?: string;
};

export type SortState = { key: string; direction: "asc" | "desc" };

export type MatrixAxis = "date" | "employee";

export type DeferredDeletion = { id: string; label: string; undo: () => void };

export type HealthStatus = "ok" | "warning" | "blocked";

export type HealthItem = { code?: string; title?: string; message?: string; action?: string; metadata?: AnyRow };

export type ScoreRanking = { key?: string; label: string; score: number; reasons?: string[]; metrics?: AnyRow };

export type ScoreBreakdown = { component: string; weight: number; value: number | string; deduction: number; formula: string; description: string };

export type ScheduleScorecard = {
  cycle_id?: number;
  cycle_name?: string;
  generated_at?: string | null;
  rule_template?: RuleTemplate;
  staffing_policy?: StaffingPolicySnapshot;
  overall_score: number;
  coverage_score: number;
  hard_conflict_count: number;
  soft_conflict_count: number;
  staffing_gap_count: number;
  request_satisfaction_rate: number;
  rest_target_completion_rate: number;
  weekend_fairness_gap: number;
  night_shift_fairness_gap: number;
  backup_usage_count: number;
  backup_usage_by_employee: AnyRow[];
  rest_debt_employee_count: number;
  buffer_staff_requested?: number;
  buffer_staff_planned?: number;
  buffer_staff_actual?: number;
  buffer_staff_unmet?: number;
  scheduled_paid_hours?: number;
  scheduled_assignment_count?: number;
  worst_employees_top10: ScoreRanking[];
  worst_dates_top10: ScoreRanking[];
  worst_position_shift_top10: ScoreRanking[];
  score_breakdown: ScoreBreakdown[];
  solve_score_breakdown?: AnyRow[];
  human_readable_summary: string;
  recommended_next_actions: string[];
  calculation_notes?: Record<string, string>;
  metrics?: AnyRow;
};

export type SchedulePreflight = {
  position_scope: string[];
  backup_mode: "disabled" | "within_scope";
  scheduling_mode: "legacy_unscoped" | "single_position" | "multi_position";
  scheduling_mode_label: string;
  scheduling_mode_description: string;
  employee_count: number;
  request_status_summary: RequestStatusSummary;
  request_status_rows: RequestStatusRow[];
  status: HealthStatus;
  readiness_score: number;
  blocking_issues: HealthItem[];
  warnings: HealthItem[];
  info_items: HealthItem[];
  missing_master_data: AnyRow[];
  staffing_gaps_by_date_shift_position: AnyRow[];
  employee_availability_summary: AnyRow;
  backup_availability_summary: AnyRow;
  request_summary: AnyRow;
  forecast_capacity_summary: AnyRow;
  recommended_actions: string[];
  previous_cycles: AnyRow[];
  rest_debts: AnyRow[];
  open_prior_debts: AnyRow[];
  history_rows: AnyRow[];
  preference_exemptions: AnyRow[];
  conflict_preview: { strong: number; weak: number; top_rules: AnyRow[] };
};

export type RestDebtDetail = AnyRow & {
  detail_id: number;
  employee_id: number;
  employee_name: string;
  alias: string;
  cycle_id: number;
  cycle_name: string;
  debt_date: string;
  debt_date_display: string;
  repayment_date: string;
  repayment_display: string;
  is_repaid: boolean;
  is_legacy_unverified: boolean;
  notes: string;
};

export type CandidateStatus = "recommended" | "possible" | "risky" | "unavailable";

export type AssignmentCandidate = {
  employee_id: number;
  employee_name: string;
  candidate_status: CandidateStatus;
  score: number;
  reasons: string[];
  risks: string[];
  would_create_conflicts: string[];
  would_resolve_conflicts: string[];
  fairness_impact: {
    night_delta: number;
    weekend_delta: number;
    backup_delta: number;
    night_count_after: number;
    weekend_count_after: number;
    backup_count_after: number;
    team_avg_night: number;
    team_avg_weekend: number;
    team_avg_backup: number;
    notes: string[];
  };
  backup_required: boolean;
  backup_penalty: number;
};

export type AssignmentCandidateResponse = {
  cycle_id: number;
  date: string;
  position_name: string;
  shift_id: number;
  shift_code: string;
  shift_name: string;
  current_employee_id?: number | null;
  respect_locked: boolean;
  candidates: AssignmentCandidate[];
};

export type CandidateTarget = {
  date: string;
  position_name?: string;
  shift_id?: number;
  shift_code?: string;
  current_employee_id?: number;
  respect_locked: boolean;
};

export type ScheduleHandoff =
  | { kind: "candidate"; cycle_id: number; target: CandidateTarget }
  | { kind: "local"; cycle_id: number; start_date: string; end_date: string; position_name: string; employee_id: number }
  | { kind: "publication"; cycle_id: number; publication_id: number }
  | {
      kind: "locate";
      cycle_id: number;
      purpose: ScheduleViewPurpose;
      week_start: string;
      week_end: string;
      version_id: number;
      version_is_current: boolean;
      read_only?: boolean;
      publication_id: number | null;
      position_scope: string[];
      fingerprint: string;
      date: string;
      employee_id: number | null;
      employee_name: string;
      position_name: string;
      shift_id: number | null;
      shift_code: string;
      shift_name: string;
    };

export type LeaveImpactItem = {
  employee_id: number;
  employee_name: string;
  leave_type: string;
  date: string;
  shift_id: number;
  shift_name: string;
  position_name: string;
  gap_after_leave: number;
  required_staff: number;
  assigned_after_leave: number;
  locked_conflict: boolean;
  action_kind: "direct" | "chain" | "locked_conflict" | "no_candidate";
  action_label: string;
  action_detail: string;
  direct_candidates: AssignmentCandidate[];
  chain_candidates: AssignmentCandidate[];
};

export type LeaveImpact = {
  cycle_id: number;
  as_of_date: string;
  cycle_end_date: string;
  items: LeaveImpactItem[];
  support_suggestions: Array<{
    employee_id: number;
    employee_name: string;
    date: string;
    shift_name: string;
    from_position: string;
    to_position: string;
    reason: string;
    disclaimer: string;
  }>;
};

export type ScheduleWriteGuard = {
  base_version_id: number | null;
  fingerprint: string;
  upstream_schedule: AnyRow;
};

export type AdjustPreviewDiff = {
  changed_cells: AnyRow[];
  new_conflicts: AnyRow[];
  resolved_conflicts: AnyRow[];
  unchanged_conflicts: AnyRow[];
  score_before: number;
  score_after: number;
  score_delta: number;
  conflict_delta: AnyRow;
  fairness_delta: AnyRow;
  request_satisfaction_delta: number;
  rest_debt_delta: AnyRow;
  warning_text: string;
  write_guard: ScheduleWriteGuard;
};

export type ScheduleAdjustmentRequestStatus = "recorded" | "not_adopted" | "cancelled" | "applied" | "expired";

export type ScheduleAdjustmentRequest = {
  request_id: number;
  cycle_id: number;
  request_kind: "fill" | "swap";
  publication_id: number;
  execution_version_id: number;
  base_version_id: number;
  employee_a_id: number;
  employee_b_id?: number | null;
  origin_date?: string | null;
  origin_shift_id?: number | null;
  origin_position_name?: string;
  target_date: string;
  target_shift_id: number;
  target_position_name?: string;
  communication_confirmed: boolean;
  note?: string;
  facts_fingerprint: string;
  registered_at: string;
  employee_a_code?: string;
  employee_a_name: string;
  employee_b_code?: string;
  employee_b_name?: string;
  origin_shift_code?: string;
  origin_shift_name?: string;
  target_shift_code?: string;
  target_shift_name?: string;
  events: AnyRow[];
  status: ScheduleAdjustmentRequestStatus;
  status_label: string;
  is_expired: boolean;
  can_preview: boolean;
  can_decide: boolean;
};

export type ScheduleAdjustmentRequestPreview = Omit<AdjustPreviewDiff, "write_guard"> & {
  request: ScheduleAdjustmentRequest;
  short_conclusion: string;
  can_apply: boolean;
  conclusion_tone: "blocked" | "warning" | "ready";
  summary: {
    changed_assignment_count: number;
    affected_employee_count: number;
    new_problem_count: number;
    staffing_gap_before: number;
    staffing_gap_after: number;
  };
  blockers: Array<{ code: string; message: string }>;
  risk_messages: string[];
  candidate_checks: AnyRow[];
  locked_warnings: string[];
  write_guard: AnyRow;
  preview_fingerprint: string;
};

export type ScheduleAdjustmentRequestDecisionResult = {
  updated: number;
  request: ScheduleAdjustmentRequest;
};

export type ScheduleAdjustmentRequestApplyResult = {
  applied: boolean;
  request: ScheduleAdjustmentRequest;
  preview: ScheduleAdjustmentRequestPreview;
  version: ScheduleVersion;
  conflicts: AnyRow[];
  scorecard: ScheduleScorecard;
  publication_status: SchedulePublicationStatus;
  affected_employee_ids: number[];
  requires_republication: boolean;
  next_action: string;
};

export type LocalObjectiveMode = "coverage_first" | "fairness_first" | "preference_first" | "balanced";

export type LocalReschedulePreview = {
  cycle_id: number;
  solver_status: string;
  summary: string;
  objective_mode: LocalObjectiveMode;
  new_schedule_preview: MatrixResponse;
  changed_cells: AnyRow[];
  unchanged_cells: AnyRow[];
  conflicts_before: AnyRow[];
  conflicts_after: AnyRow[];
  score_before: number;
  score_after: number;
  score_delta: number;
  conflict_delta: AnyRow;
  recommended_apply: boolean;
  warning_text: string;
  write_guard: ScheduleWriteGuard;
};

export type ScheduleVersion = {
  version_id: number;
  cycle_id: number;
  version_name: string;
  created_at: string;
  created_by_action: string;
  base_version_id?: number | null;
  rule_template?: AnyRow;
  score_snapshot?: AnyRow;
  conflict_snapshot?: AnyRow[];
  fairness_snapshot?: AnyRow[];
  policy_snapshot?: StaffingPolicySnapshot;
  position_scope?: string[];
  note?: string;
  is_current: boolean;
  assignment_count: number;
};

export type PublicationState = "draft" | "published" | "changed_after_publication" | "withdrawn";

export type PublicationDeliverySummary = {
  total: number;
  pending: number;
  delivered: number;
  confirmed: number;
  sent: number;
  unconfirmed: number;
  needs_reconfirmation: number;
};

export type SchedulePublicationSummary = {
  comparison_publication_id?: number | null;
  comparison_version_id?: number | null;
  target_version_id: number;
  affected_employee_count: number;
  target_employee_count: number;
  target_assignment_count: number;
  changed_assignment_count: number;
  changed_cells: number;
  added_assignments: number;
  removed_assignments: number;
  locked_assignment_count: number;
  locked_preserved_count: number;
  locked_changed_count: number;
  conflicts_before: { total: number; error: number; warning: number };
  conflicts_after: { total: number; error: number; warning: number };
  conflict_delta: AnyRow;
};

export type SchedulePublicationBrief = {
  title: string;
  cycle_id: number;
  cycle_name?: string;
  cycle_start_date?: string;
  cycle_end_date?: string;
  version_id: number;
  version_name?: string;
  published_at?: string | null;
  delivery_count?: number;
  summary_lines?: string[];
  withdrawn_publication_id?: number;
  withdrawn_at?: string;
  message?: string;
};

export type SchedulePublicationRecord = {
  publication_id: number;
  cycle_id: number;
  version_id: number;
  action: "publish" | "republish" | "withdraw";
  previous_publication_id?: number | null;
  operator_name?: string;
  note?: string;
  created_at: string;
  has_frozen_summary: boolean;
  summary?: SchedulePublicationSummary;
  brief?: SchedulePublicationBrief;
  delivery_summary?: PublicationDeliverySummary;
};

export type SchedulePublicationStatus = {
  cycle_id: number;
  state: PublicationState;
  state_label: string;
  current_version: ScheduleVersion | null;
  execution_publication: SchedulePublicationRecord | null;
  execution_version: ScheduleVersion | null;
  latest_event: SchedulePublicationRecord | null;
  has_unpublished_changes: boolean;
  can_publish: boolean;
  can_withdraw: boolean;
  delivery_summary: PublicationDeliverySummary;
};

export type ScheduleViewPurpose = "execution" | "version_check";

export type ScheduleViewSummary = {
  cycle_id: number;
  purpose: ScheduleViewPurpose;
  status: "ready" | "no_execution_publication" | "no_working_version";
  status_label: string;
  cycle: { name: string; start_date: string; end_date: string };
  week: { start_date: string; end_date: string };
  request_identity: {
    purpose: ScheduleViewPurpose;
    cycle_id: number;
    week_start: string;
    week_end: string;
    version_id: number | null;
    publication_id: number | null;
    position_scope: string[];
    fingerprint: string;
  };
  source: null | {
    kind: "execution_version" | "working_version" | "historical_version";
    version_id: number;
    version_name: string;
    version_created_at: string;
    is_current: boolean;
    publication_id: number | null;
    publication_action: string;
    published_at: string;
    current_publication_state: PublicationState;
    hours_basis: "publication_frozen_times" | "current_shift_definitions";
    hours_publication_id: number | null;
    frozen_position_scope: string[];
  };
  position_scope: string[];
  backup_mode: "disabled" | "within_scope";
  scheduling_mode: "legacy_unscoped" | "single_position" | "multi_position";
  scheduling_mode_label: string;
  scheduling_mode_description: string;
  totals: {
    assignments: number;
    employees: number;
    planned_hours: number;
    gaps: number;
    conflicts: number;
    errors: number;
    warnings: number;
  };
  days: Array<{
    date: string;
    shift_count: number;
    assigned_count: number;
    planned_hours: number;
    gap_count: number;
    conflict_count: number;
    error_count: number;
    warning_count: number;
  }>;
  shifts: Array<{
    date: string;
    shift_id: number | null;
    shift_code: string;
    shift_name: string;
    start_time: string;
    end_time: string;
    position_name: string;
    assigned_count: number;
    planned_hours: number;
    gap_count: number;
    conflict_count: number;
    error_count: number;
    warning_count: number;
    employee_ids: number[];
  }>;
  employees: Array<{
    employee_id: number;
    employee_code: string;
    employee_name: string;
    positions: string[];
    assignment_count: number;
    planned_hours: number;
    hours_complete: boolean;
    conflict_count: number;
    error_count: number;
    warning_count: number;
  }>;
  issues: Array<{
    conflict_date: string;
    shift_id: number | null;
    employee_id: number | null;
    employee_name: string;
    position_name: string;
    conflict_type: string;
    severity: string;
    message: string;
    next_action: string;
    required_count: number | null;
    assigned_count: number | null;
    gap_count: number;
  }>;
  delivery_attention?: null | {
    publication_id: number;
    total: number;
    pending: number;
    delivered: number;
    confirmed: number;
    unconfirmed: number;
    needs_reconfirmation: number;
  };
};

export type SchedulePublicationPreview = {
  cycle_id: number;
  target_version: ScheduleVersion;
  current_publication: SchedulePublicationRecord | null;
  summary: SchedulePublicationSummary;
  brief: SchedulePublicationBrief;
  delivery_count: number;
  write_guard: {
    cycle_id: number;
    version_id: number;
    latest_publication_id: number | null;
    latest_action: string;
    fingerprint: string;
  };
};

export type SchedulePublicationDelivery = {
  delivery_id: number;
  publication_id: number;
  cycle_id: number;
  version_id: number;
  employee_id: number;
  employee_code: string;
  employee_name: string;
  employee_alias: string;
  published_at: string;
  previous_delivery_id?: number | null;
  assignment_fingerprint?: string;
  requires_reconfirmation?: boolean;
  needs_reconfirmation?: boolean;
  status: "pending" | "delivered" | "confirmed";
  status_at?: string;
  delivered_at?: string | null;
  confirmed_at?: string | null;
  status_inherited?: boolean;
  content?: AnyRow;
  events?: AnyRow[];
};

export type SchedulePublicationDeliveries = {
  publication: SchedulePublicationRecord;
  summary: PublicationDeliverySummary;
  rows: SchedulePublicationDelivery[];
};

export type ScheduleJob = {
  job_id: string;
  cycle_id: number;
  status: "queued" | "running" | "cancelling" | "succeeded" | "failed" | "cancelled" | "interrupted" | "expired" | "stale";
  base_version_id?: number | null;
  performance_profile: "quiet" | "balanced" | "priority";
  staffing_strategy?: StaffingStrategy;
  position_scope?: string[];
  backup_mode?: "disabled" | "within_scope";
  scheduling_mode_label?: string;
  scheduling_mode_description?: string;
  progress_percent: number;
  phase: string;
  message: string;
  error_message?: string;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  elapsed_seconds: number;
  result?: ScheduleJobResult;
};

export type ScheduleJobResult = {
  solver_status?: string;
  termination_reason?: string;
  summary?: string;
  engine?: string;
  elapsed_seconds?: number | null;
  objective_value?: number | null;
  best_objective_bound?: number | null;
  objective_gap?: number | null;
  model_statistics?: AnyRow;
  conflicts?: AnyRow[];
  scorecard?: AnyRow;
};

export type CandidateBatchStatus = "queued" | "running" | "cancelling" | "partial" | "succeeded" | "applied" | "failed" | "cancelled" | "interrupted" | "stale";

export type CandidatePlanProfile = "coverage" | "cost" | "fairness" | "preference";

export type CandidatePlanStatus = "pending" | "running" | "succeeded" | "applied" | "failed";

export type CandidatePlanMetrics = {
  staffing_gap_count: number;
  scheduled_paid_hours: number;
  scheduled_assignment_count: number;
  request_satisfaction_rate: number;
  weekend_fairness_gap: number;
  night_shift_fairness_gap: number;
};

export type CandidatePlanEmployeeDelta = {
  employee_id: number;
  employee_label: string;
  weekend_delta: number;
  night_delta: number;
};

export type CandidatePlan = {
  plan_id: string;
  profile: CandidatePlanProfile;
  sequence: number;
  status: CandidatePlanStatus;
  summary: string;
  metrics: CandidatePlanMetrics | null;
  employee_deltas: CandidatePlanEmployeeDelta[];
  error_message?: string | null;
  result?: AnyRow;
};

export type CandidateBatch = {
  batch_id: string;
  cycle_id: number;
  status: CandidateBatchStatus;
  base_version_id: number | null;
  write_guard?: ScheduleWriteGuard;
  progress_percent: number;
  phase: string;
  message: string;
  elapsed_seconds?: number;
  position_scope?: string[];
  backup_mode?: "disabled" | "within_scope";
  scheduling_mode_label?: string;
  scheduling_mode_description?: string;
  plans: CandidatePlan[];
  created_at?: string;
  updated_at?: string;
};

export type CandidatePlanApplyResult = {
  applied?: boolean;
  version_id?: number | null;
  version?: ScheduleVersion;
  batch?: CandidateBatch;
  plan?: CandidatePlan;
  applied_count?: number;
  message?: string;
  conflicts?: AnyRow[];
  scorecard?: ScheduleScorecard;
};

export type VersionCompareResult = {
  left_version: ScheduleVersion;
  right_version: ScheduleVersion;
  changed_cells: AnyRow[];
  added_assignments: AnyRow[];
  removed_assignments: AnyRow[];
  employee_level_diff: AnyRow[];
  date_level_diff: AnyRow[];
  score_delta: AnyRow;
  conflict_delta: AnyRow;
};

export type MatrixCellClick = { row: AnyRow; column: ColumnDef; value: string; rowIndex: number };


export type RemovedRow = { row: AnyRow; index: number };


export type SelectOption = { label: string; value: string };


export type RequestStatusSummary = {
  has_request: number;
  no_request: number;
  unrecognized: number;
  total: number;
};


export type RequestStatusRow = AnyRow & {
  employee_id: number;
  employee_code: string;
  employee_name: string;
  alias: string;
  primary_positions: string[];
  status: "has_request" | "no_request" | "unrecognized";
  status_label: string;
  request_count: number;
};


export type RequestWorkflowDecision = {
  value: "adopted" | "rejected";
  label: "纳入排班" | "暂不采用";
  selected: boolean;
};


export type RequestWorkflowItem = {
  request_id: number;
  employee_id: number | null;
  employee_code: string;
  employee_name: string;
  alias: string;
  request_date: string;
  requirement_level: "must_follow" | "try_to_satisfy" | "note";
  requirement_level_label: "必须遵守" | "希望尽量满足" | "备注";
  request_content: string;
  remarks: string;
  decision_status: "applied" | "pending" | "adopted" | "rejected" | "cancelled";
  decision_status_label: "已用于排班" | "待决定" | "已纳入排班" | "暂不采用" | "已取消" | "需要处理";
  applies_to_scheduling: boolean;
  allowed_decisions: RequestWorkflowDecision[];
  audit_summary: {
    bound_version_id: number | null;
    created_at: string;
    updated_at: string;
  };
  write_guard: string;
};


export type RequestWorkflowSnapshot = {
  summary: {
    must_follow: number;
    pending_decision: number;
    total: number;
  };
  items: RequestWorkflowItem[];
};


export type RequestWorkflowHistoryEntry = {
  event_id: number;
  action_label: string;
  changed_at: string;
  before: AnyRow;
  after: AnyRow;
};


export type ImportImpactSummary = {
  affected_assignments?: number;
  locked_conflicts?: number;
  staffing_gaps?: number;
  items?: AnyRow[];
  added?: number;
  modified?: number;
  withdrawn?: number;
  unchanged?: number;
  submitted_cells?: number;
  employee_rows?: number;
  position_scope?: string[];
  request_status_summary?: RequestStatusSummary;
  request_status_rows?: RequestStatusRow[];
};


export type ImportPreflightReport = {
  import_type: string;
  total_rows: number;
  valid_rows: number;
  error_rows: number;
  warning_rows: number;
  field_mapping_used: Record<string, string>;
  unmapped_columns: string[];
  unknown_employees: AnyRow[];
  unknown_positions: AnyRow[];
  unknown_shifts: AnyRow[];
  invalid_dates: AnyRow[];
  invalid_cells: AnyRow[];
  duplicate_records: AnyRow[];
  recommended_fixes: string[];
  rows: AnyRow[];
  warnings: string[];
  ready: boolean;
  impact_summary?: ImportImpactSummary;
};


export type ImportCommitResult = {
  imported: number;
  warnings: string[];
  impact_summary?: ImportImpactSummary;
};

export type AttendanceEmployee = {
  employee_id: number | null;
  employee_code: string;
  employee_name: string;
  employee_alias: string;
};

export type AttendanceOriginalPlan = {
  shift_code: string;
  shift_name: string;
  start_time: string;
  end_time: string;
  position_name: string;
};

export type AttendanceActual = {
  summary: string;
  actual_at: string;
  employee: AttendanceEmployee;
  position_name: string;
  shift_id: number | null;
  shift_code: string;
  shift_name: string;
  reason: string;
  note: string;
};

export type AttendanceDifferenceRow = AnyRow & {
  exception_id: number;
  attendance_date: string;
  exception_type: "late" | "early_leave" | "absence" | "substitution" | "unplanned_arrival";
  exception_type_label: string;
  employee: AttendanceEmployee;
  comparison_position_name: string;
  original_plan: AttendanceOriginalPlan;
  actual: AttendanceActual;
  source_label: string;
  recorded_at: string;
  last_modified_at: string;
  can_correct: boolean;
};

export type AttendanceConclusion = {
  total_differences: number;
  text: string;
  concentrated_dates: Array<{ date: string; count: number }>;
  concentrated_positions: Array<{ position_name: string; count: number }>;
};

export type AttendanceDifferenceReport = {
  cycle_id: number;
  range: { date_from: string; date_to: string; employee_id: number | null; position_name: string };
  conclusion: AttendanceConclusion;
  rows: AttendanceDifferenceRow[];
  filter_options: {
    employees: AttendanceEmployee[];
    positions: string[];
    date_from: string;
    date_to: string;
  };
};

export type AttendanceDifferenceSnapshot = {
  attendance_date: string;
  exception_type_label: string;
  employee: AttendanceEmployee;
  original_plan: AttendanceOriginalPlan;
  actual: AttendanceActual;
};

export type AttendanceDifferenceDetail = {
  record: AttendanceDifferenceRow;
  change_history: Array<{
    action: string;
    action_label: string;
    changed_at: string;
    before: AttendanceDifferenceSnapshot | null;
    after: AttendanceDifferenceSnapshot | null;
  }>;
};

export type DutyRosterAssignment = {
  id: number;
  duty_date: string;
  slot_id: number;
  employee_id: number;
  employee_name: string;
  employee_code: string;
  role_name: string;
  duty_hours: number;
  source: "preview" | "manual" | "published" | string;
  is_locked: boolean;
  explanation: string;
};

export type DutyRosterCandidate = {
  employee_id: number;
  employee_name: string;
  employee_code: string;
  duty_count: number;
  duty_hours: number;
};

export type DutyRosterCell = {
  date: string;
  names: string;
  gap: number;
  assignments: DutyRosterAssignment[];
  candidates: DutyRosterCandidate[];
  candidate_note: string;
};

export type DutyRosterSlot = {
  id?: number;
  task_group_name: string;
  eligible_positions: string[];
  window_start: string;
  window_end: string;
  role_name: string;
  max_people_per_cell: number;
  name_separator: string;
  max_consecutive_days: number;
};

export type DutyRosterDisplayOptions = {
  date_format: "compact" | "month_day" | "weekday" | "month_day_weekday";
  date_colors: Record<string, string>;
};

export type DutyRosterPlan = {
  id: number;
  cycle_id: number;
  name: string;
  task_groups: string[];
  window_start: string;
  window_end: string;
  max_people_per_cell: number;
  name_separator: string;
  role_name: string;
  prefer_even: boolean;
  max_consecutive_days: number;
  display_options: DutyRosterDisplayOptions;
  base_version_id: number | null;
  status: "draft" | "published" | string;
  status_label: string;
  is_stale: boolean;
  assignment_count: number;
  slots: DutyRosterSlot[];
  exclusions: Array<{ id?: number; employee_id: number; employee_name: string; start_date: string; end_date: string; reason: string }>;
  assignments: DutyRosterAssignment[];
  matrix: Array<DutyRosterSlot & { cells: DutyRosterCell[] }>;
  employee_stats: Array<{ employee_id: number; employee_name: string; duty_count: number; duty_hours: number; roles: string[] }>;
  preview_gaps?: Array<{ date: string; gap: number; reason: string }>;
};


export type ForecastPreview = {
  columns: string[];
  mapping: Record<string, string>;
  sample_rows: AnyRow[];
  rows: AnyRow[];
  warnings: string[];
  ready: boolean;
};
