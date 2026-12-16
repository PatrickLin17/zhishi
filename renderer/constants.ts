import type { ColumnDef, Overview, UiSettings, DateFormat, IdentityField, SchedulePreflight, ScheduleScorecard } from "./types";

export const employeeColumns: ColumnDef[] = [
  { key: "employee_code", label: "工号" },
  { key: "name", label: "姓名" },
  { key: "alias", label: "花名" },
  { key: "primary_position", label: "主岗位" },
  { key: "backup_position_1", label: "跨岗支援 1" },
  { key: "backup_position_2", label: "跨岗支援 2" },
  { key: "backup_position_3", label: "跨岗支援 3" },
  { key: "departure", label: "离职", type: "boolean", readOnly: true, sortValue: (row) => row.leave_date || (row.status && row.status !== "active") ? 1 : 0 },
  { key: "hire_date", label: "入职日期", type: "date" },
  { key: "leave_date", label: "离职日期", type: "date" },
  { key: "notes", label: "备注" },
];


export const positionColumns: ColumnDef[] = [
  { key: "position_name", label: "岗位" },
  { key: "default_cpd", label: "默认 CPD", type: "number", min: 0.01, step: 0.01 },
  { key: "use_forecast_capacity", label: "流入量校验", type: "boolean" },
  { key: "is_active", label: "启用", type: "boolean" },
];


export const shiftColumns: ColumnDef[] = [
  { key: "shift_code", label: "编号", readOnly: true, readOnlyHint: "系统生成，保存后确定" },
  { key: "name", label: "班次" },
  { key: "start_time", label: "开始" },
  { key: "end_time", label: "结束" },
  { key: "position_name", label: "岗位" },
  { key: "paid_hours", label: "工时", type: "number", min: 0.01, step: 0.25 },
  { key: "color_hex", label: "颜色", type: "color" },
  { key: "is_work_shift", label: "启用", type: "boolean" },
  { key: "notes", label: "备注" },
];


export const staffingColumns: ColumnDef[] = [
  {
    key: "position_shift",
    label: "岗位 · 班次",
    readOnly: true,
    sortValue: (row) => `${row.position_name ?? ""} ${row.shift_name ?? row.shift_id ?? ""}`,
  },
  { key: "minimum_staff", label: "最低人数", type: "number", min: 0, step: 1 },
  { key: "maximum_staff", label: "最高人数", type: "number", min: 0, step: 1 },
  { key: "is_active", label: "启用", type: "boolean" },
];


export const restDebtDetailColumns: ColumnDef[] = [
  { key: "employee_name", label: "姓名", readOnly: true },
  { key: "alias", label: "花名", readOnly: true },
  { key: "cycle_name", label: "周期", readOnly: true },
  { key: "debt_date_display", label: "欠休日期", readOnly: true },
  { key: "repayment_display", label: "还休日期", readOnly: true },
  { key: "notes", label: "备注", readOnly: true },
];


export const fairnessLedgerColumns: ColumnDef[] = [
  { key: "cycle_name", label: "周期", readOnly: true },
  { key: "employee_name", label: "员工", readOnly: true },
  { key: "employee_status", label: "状态", readOnly: true },
  { key: "total_work_days", label: "工作", readOnly: true },
  { key: "weekend_work_days", label: "周末", readOnly: true },
  { key: "night_shift_count", label: "晚班", readOnly: true },
  { key: "backup_assignment_count", label: "跨岗支援", readOnly: true },
  { key: "single_rest_count", label: "单休", readOnly: true },
  { key: "consecutive_work_max", label: "最长连续", readOnly: true },
  { key: "request_satisfaction_rate", label: "需求满足率", readOnly: true },
  { key: "rest_debt_delta", label: "欠休变化", readOnly: true },
  { key: "rest_debt_cumulative", label: "累计欠休", readOnly: true },
  { key: "burden_score", label: "负担分", readOnly: true },
  { key: "fairness_score", label: "公平分", readOnly: true },
];


export const emptyOverview: Overview = {
  db_path: "",
  last_cycle_id: null,
  counts: {
    employees: 0,
    active_employees: 0,
    shifts: 0,
    positions: 0,
    productivity: 0,
    cycles: 0,
    open_conflicts: 0,
    recent_changes: 0,
  },
  recent_conflicts: [],
  recent_changes: [],
};


export const DEFAULT_SETTINGS: UiSettings = { date_format: "yyyy-mm-dd", employee_label_fields: ["name", "employee_code"] };

export const DATE_FORMAT_OPTIONS: Array<{ value: DateFormat; label: string }> = [
  { value: "yyyy-mm-dd", label: "2026-06-17" },
  { value: "yyyy/m/d", label: "2026/6/17" },
  { value: "m月d日", label: "6月17日" },
];

export const IDENTITY_PAIR_OPTIONS: Array<{ value: IdentityField[]; label: string }> = [
  { value: ["name", "employee_code"], label: "姓名 + 工号" },
  { value: ["name", "alias"], label: "姓名 + 花名" },
  { value: ["alias", "employee_code"], label: "花名 + 工号" },
];

export const EMPTY_PREFLIGHT: SchedulePreflight = {
  position_scope: [],
  backup_mode: "disabled",
  scheduling_mode: "legacy_unscoped",
  scheduling_mode_label: "尚未选择岗位",
  scheduling_mode_description: "请选择本次排班岗位。",
  employee_count: 0,
  request_status_summary: { has_request: 0, no_request: 0, unrecognized: 0, total: 0 },
  request_status_rows: [],
  status: "warning",
  readiness_score: 0,
  blocking_issues: [],
  warnings: [],
  info_items: [],
  missing_master_data: [],
  staffing_gaps_by_date_shift_position: [],
  employee_availability_summary: {},
  backup_availability_summary: {},
  request_summary: {},
  forecast_capacity_summary: {},
  recommended_actions: [],
  previous_cycles: [],
  rest_debts: [],
  open_prior_debts: [],
  history_rows: [],
  preference_exemptions: [],
  conflict_preview: { strong: 0, weak: 0, top_rules: [] },
};

export const EMPTY_SCORECARD: ScheduleScorecard = {
  overall_score: 0,
  coverage_score: 0,
  hard_conflict_count: 0,
  soft_conflict_count: 0,
  staffing_gap_count: 0,
  request_satisfaction_rate: 0,
  rest_target_completion_rate: 0,
  weekend_fairness_gap: 0,
  night_shift_fairness_gap: 0,
  backup_usage_count: 0,
  backup_usage_by_employee: [],
  rest_debt_employee_count: 0,
  worst_employees_top10: [],
  worst_dates_top10: [],
  worst_position_shift_top10: [],
  score_breakdown: [],
  human_readable_summary: "",
  recommended_next_actions: [],
};


export const EMPLOYEE_DRAFT_KEYS = ["employee_code", "name", "alias", "primary_position", "backup_position_1", "backup_position_2", "backup_position_3", "notes"];

export const POSITION_DRAFT_KEYS = ["position_name"];

export const SHIFT_DRAFT_KEYS = ["shift_code", "name", "position_name", "notes"];

export const DRAFT_ENTRY_MOTION = "__draftEntryMotion";

export const POSITION_DRAFT_STATE = "__positionDraftState";

export const SHIFT_DRAFT_KEY = "__shiftDraftKey";

export const SHIFT_DRAFT_STATE = "__shiftDraftState";

export const SHIFT_DRAFT_FADE_MS = 180;

export const SHIFT_COLOR_PALETTE = ["#1677FF", "#13C2C2", "#52C41A", "#FAAD14", "#F759AB", "#722ED1", "#FA541C", "#2F54EB", "#A0D911", "#EB2F96", "#08979C", "#D48806"];
