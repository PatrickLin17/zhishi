import type { MatrixRowDensity } from "../components/tables/MatrixTable";
import type {
  AdjustPreviewDiff,
  AnyRow,
  AssignmentCandidate,
  AssignmentCandidateResponse,
  CandidateBatch,
  CandidatePlan,
  CandidateTarget,
  LocalObjectiveMode,
  LocalReschedulePreview,
  MatrixAxis,
  MatrixResponse,
  ScheduleHandoff,
  ScheduleJob,
  ScheduleViewSummary,
  StaffingPolicySnapshot,
  StaffingStrategy,
} from "../types";
import { rowValue } from "./rows";
import { cleanShiftCellValue, ruleDisplayLabel, ruleLabel } from "./schedule";

export type SelectedScheduleCell = {
  date: string;
  employeeId: number | null;
  employeeLabel: string;
  rawValue: string;
  shiftLabel: string;
  locked: boolean;
  relatedConflicts: AnyRow[];
  requestBlockers: AnyRow[];
  requestHints: ScheduleRequestHint[];
};

export type ScheduleRequestHintTone = "adopted" | "pending" | "rejected" | "blocked" | "neutral";

export type ScheduleRequestHint = {
  /** Compact matrix label, e.g. "避免夜班 · 待定" or "请假". */
  label: string;
  /** Full wording for the selected-cell panel and hover/accessibility text. */
  fullLabel: string;
  tone: ScheduleRequestHintTone;
  blocking: boolean;
  content: string;
  title: string;
};

export type ScheduleCheckGroup = {
  key: string;
  label: string;
  severity: "error" | "warning";
  items: AnyRow[];
};

export type ScheduleDecisionStage = "cell" | "request" | "candidate" | "local";
export type ScheduleLocateHandoff = Extract<ScheduleHandoff, { kind: "locate" }>;
export type ScheduleVersionIssue = ScheduleViewSummary["issues"][number];

export type MatrixViewAnchor = {
  scrollLeft: number;
  scrollTop: number;
  focusedCell: string;
};

export type MatrixLocalRange = {
  employeeId: number;
  employeeLabel: string;
  startDate: string;
  endDate: string;
};

export type MatrixFocusOrigin = {
  rowIndex: number;
  columnIndex: number;
};

export type SchedulePageSession = {
  cycleId: number | null;
  baseVersionId: number | null;
  positionScope: string;
  selectedVersionId: number | null;
  compareVersionId: number | null;
  versionActionsOpen: boolean;
  candidateDetailsOpen: boolean;
  supportDetailsOpen: boolean;
  axis: MatrixAxis;
  requestAxis: MatrixAxis;
  matrixRowDensity: MatrixRowDensity;
  weekStart: string;
  employeeFilterId: number | null;
  employeeDetailOpen: boolean;
  selectedCandidateBatchId: string | null;
  selectedCandidatePlanId: string | null;
  candidatePlanMatrix: MatrixResponse | null;
  candidateTarget: CandidateTarget | null;
  candidateResponse: AssignmentCandidateResponse | null;
  candidatePreview: AssignmentCandidate | null;
  candidateForce: boolean;
  candidateForceAllowed: boolean;
  adjustPreview: AdjustPreviewDiff | null;
  localPreview: LocalReschedulePreview | null;
  localStartDate: string;
  localEndDate: string;
  localPositions: string;
  localEmployeeIds: number[];
  localIncludeLocked: boolean;
  localPreserveManual: boolean;
  localObjectiveMode: LocalObjectiveMode;
  localSelecting: boolean;
  localRangeAnchor: string;
  matrixLocalRange: MatrixLocalRange | null;
  selectedCell: SelectedScheduleCell | null;
  decisionDrawerOpen: boolean;
  decisionStage: ScheduleDecisionStage;
  publicationDrawerOpen: boolean;
  versionDifferenceTarget: ScheduleLocateHandoff | null;
  scrollTop: number;
};

export const activeScheduleJobStatuses = new Set<ScheduleJob["status"]>(["queued", "running", "cancelling"]);
export const activeCandidateBatchStatuses = new Set<CandidateBatch["status"]>(["queued", "running", "cancelling"]);
export const SCHEDULE_MATRIX_AXIS_STORAGE_KEY = "scheduler:matrix-axis:schedule";
export const SCHEDULE_REQUEST_MATRIX_AXIS_STORAGE_KEY = "scheduler:matrix-axis:schedule-requests";
export const SCHEDULE_MATRIX_DISPLAY_STORAGE_KEY = "scheduler:matrix-display:schedule";
export const SCHEDULE_REQUEST_HINTS_STORAGE_KEY = "scheduler:schedule-request-hints";
export const SCHEDULE_VIEW_NAVIGATION_STORAGE_KEY = "scheduler:view-navigation:schedule";

const matrixRowDensityValues: MatrixRowDensity[] = ["compact", "standard", "comfortable"];

export const schedulePerformanceProfiles = [
  { value: "balanced", label: "推荐", description: "兼顾速度和电脑响应" },
  { value: "priority", label: "优先完成", description: "更积极地使用电脑资源" },
] as const;

export const staffingStrategies: Array<{ value: StaffingStrategy; label: string; description: string }> = [
  { value: "cost_control", label: "尽量少用人", description: "只补足已知需求" },
  { value: "balanced", label: "推荐配置", description: "补足需求并预留适度替补" },
  { value: "service_guarantee", label: "更多保障", description: "预留更多替补以应对变化" },
];

export function isoDate(value: Date): string {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function dateAtNoon(value: string): Date {
  return new Date(`${value}T12:00:00`);
}

export function addDateDays(value: string, days: number): string {
  const next = dateAtNoon(value);
  next.setDate(next.getDate() + days);
  return isoDate(next);
}

export function currentCycleWeekStart(cycle: { start_date: string; end_date: string }): string {
  const today = isoDate(new Date());
  if (today < cycle.start_date || today > cycle.end_date) return cycle.start_date;
  const elapsed = Math.floor((dateAtNoon(today).getTime() - dateAtNoon(cycle.start_date).getTime()) / 86_400_000);
  return addDateDays(cycle.start_date, Math.floor(elapsed / 7) * 7);
}

export function scheduleWeekEnd(weekStart: string, cycleEnd: string): string {
  const proposed = addDateDays(weekStart, 6);
  return proposed > cycleEnd ? cycleEnd : proposed;
}

export function storedScheduleViewNavigation(cycleId: number | null, cycle: { start_date: string; end_date: string } | null | undefined): { weekStart: string; employeeId: number | null } {
  const fallback = { weekStart: cycle?.start_date || "", employeeId: null };
  if (!cycleId || !cycle) return fallback;
  try {
    const stored = JSON.parse(window.localStorage.getItem(SCHEDULE_VIEW_NAVIGATION_STORAGE_KEY) || "{}") as Record<string, { weekStart?: string; employeeId?: number | null }>;
    const entry = stored[String(cycleId)];
    return {
      weekStart: entry?.weekStart && entry.weekStart >= cycle.start_date && entry.weekStart <= cycle.end_date ? entry.weekStart : fallback.weekStart,
      employeeId: typeof entry?.employeeId === "number" ? entry.employeeId : null,
    };
  } catch {
    return fallback;
  }
}

export function saveScheduleViewNavigation(cycleId: number | null, weekStart: string, employeeId: number | null): void {
  if (!cycleId || !weekStart) return;
  try {
    const stored = JSON.parse(window.localStorage.getItem(SCHEDULE_VIEW_NAVIGATION_STORAGE_KEY) || "{}") as Record<string, unknown>;
    window.localStorage.setItem(SCHEDULE_VIEW_NAVIGATION_STORAGE_KEY, JSON.stringify({
      ...stored,
      [String(cycleId)]: { weekStart, employeeId },
    }));
  } catch {
    // View navigation is a convenience and must never block the schedule.
  }
}

export function samePositionScope(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

export function versionIssueSubject(issue: ScheduleVersionIssue): string {
  return [issue.employee_name, issue.position_name].filter(Boolean).join(" · ") || "岗位安排";
}

export function filterScheduleMatrix(matrix: MatrixResponse, weekStart: string, weekEnd: string, employeeId: number | null): MatrixResponse {
  const withinWeek = (value: string) => Boolean(value && value >= weekStart && value <= weekEnd);
  if (matrix.row_axis === "date") {
    const employeeKey = employeeId ? `employee:${employeeId}` : "";
    return {
      ...matrix,
      columns: matrix.columns.filter(([key]) => key === "row_label" || (!employeeId || key === employeeKey)),
      rows: matrix.rows.filter((row) => withinWeek(rowValue(row, "_row_date") || rowValue(row, "row_label"))),
    };
  }
  return {
    ...matrix,
    columns: matrix.columns.filter(([key]) => key === "row_label" || (!key.startsWith("date:") || withinWeek(key.slice("date:".length)))),
    rows: matrix.rows.filter((row) => !employeeId || Number(rowValue(row, "_row_employee_id") || 0) === employeeId),
  };
}

export function schedulePerformanceProfileLabel(profile: ScheduleJob["performance_profile"] | undefined): string {
  if (profile === "quiet") return "后台运行（旧记录）";
  return schedulePerformanceProfiles.find((item) => item.value === profile)?.label || "平衡运行";
}

export function staffingStrategyLabel(strategy: StaffingStrategy | undefined): string {
  return staffingStrategies.find((item) => item.value === strategy)?.label || "未记录";
}

export function storedScheduleMatrixDisplay(): { rowDensity: MatrixRowDensity } {
  try {
    const stored = JSON.parse(window.localStorage.getItem(SCHEDULE_MATRIX_DISPLAY_STORAGE_KEY) || "{}") as Record<string, unknown>;
    return {
      rowDensity: matrixRowDensityValues.includes(stored.rowDensity as MatrixRowDensity) ? stored.rowDensity as MatrixRowDensity : "standard",
    };
  } catch {
    return { rowDensity: "standard" };
  }
}

export function saveScheduleMatrixDisplay(rowDensity: MatrixRowDensity): void {
  try {
    window.localStorage.setItem(SCHEDULE_MATRIX_DISPLAY_STORAGE_KEY, JSON.stringify({ rowDensity }));
  } catch {
    // Local display preferences must never prevent the page from rendering.
  }
}

export function storedScheduleRequestHints(): boolean {
  try {
    return window.localStorage.getItem(SCHEDULE_REQUEST_HINTS_STORAGE_KEY) !== "hidden";
  } catch {
    return true;
  }
}

export function saveScheduleRequestHints(visible: boolean): void {
  try {
    window.localStorage.setItem(SCHEDULE_REQUEST_HINTS_STORAGE_KEY, visible ? "shown" : "hidden");
  } catch {
    // Local display preferences must never prevent the page from rendering.
  }
}

export function candidatePlanProfileLabel(profile: CandidatePlan["profile"]): string {
  return {
    coverage: "覆盖优先",
    cost: "精简用工",
    fairness: "公平优先",
    preference: "偏好优先",
  }[profile];
}

export function displayDateTime(value: string | null | undefined): string {
  if (!value) return "";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN", { hour12: false });
}

export function policySnapshotRecorded(policy: StaffingPolicySnapshot | undefined): boolean {
  if (!policy) return false;
  return "strategy" in policy || "holidays" in policy;
}

export function scheduleJobStatusLabel(status: ScheduleJob["status"]): string {
  return {
    queued: "排队中",
    running: "计算中",
    cancelling: "正在取消",
    succeeded: "已完成",
    failed: "未完成",
    cancelled: "已取消",
    interrupted: "已中断",
    expired: "已过期",
    stale: "版本已变化",
  }[status];
}

export function elapsedLabel(seconds: number): string {
  const safeSeconds = Math.max(0, Math.floor(seconds || 0));
  const minutes = Math.floor(safeSeconds / 60);
  return `${String(minutes).padStart(2, "0")}:${String(safeSeconds % 60).padStart(2, "0")}`;
}

export function scheduleJobOutcomeLabel(job: ScheduleJob): string {
  const solverStatus = job.result?.solver_status || "";
  const terminationReason = job.result?.termination_reason || "";
  if (solverStatus === "optimal") return "已找到并证明最优";
  if (solverStatus === "feasible") {
    return terminationReason === "sufficient_solution" ? "已满足强规则，提前完成" : "已有方案，但未证最优";
  }
  if (solverStatus === "incomplete") return terminationReason === "time_limit_without_solution" ? "计算时间不足" : "计算未完成，不能判断无解";
  if (solverStatus === "infeasible") return terminationReason === "proven_infeasible" ? "已证明无解" : "输入无法排班";
  if (solverStatus === "failed" || solverStatus === "missing_ortools") return "计算失败";
  if (job.status === "failed") return "计算失败，未写入班表";
  if (job.status === "cancelled") return "已取消，未写入班表";
  if (job.status === "interrupted") return "服务中断，未写入班表";
  if (job.status === "stale") return "结果已过期，未写入班表";
  if (job.status === "expired") return "任务记录已过期，未写入班表";
  return scheduleJobStatusLabel(job.status);
}

export function solveMetricLabel(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return Number.isInteger(value) ? String(value) : value.toFixed(2).replace(/\.00$/, "");
}

export function matrixValueState(value: string): { shiftLabel: string; locked: boolean } {
  const locked = /\[锁\]\s*$/.test(value);
  return { shiftLabel: cleanShiftCellValue(value), locked };
}

const blockingRequestTypes = new Set(["leave", "training", "unavailable", "lastday", "rest_prefer"]);

export function isBlockingRequest(row: AnyRow): boolean {
  return blockingRequestTypes.has(rowValue(row, "request_type"));
}

export function conflictEmployeeId(row: AnyRow): number {
  return Number(rowValue(row, "employee_id") || 0);
}

export function isOpenConflict(row: AnyRow): boolean {
  const status = rowValue(row, "resolution_status");
  return status !== "offline_resolved" && status !== "closed";
}

/**
 * Only conflicts that name a concrete employee may mark a matrix cell. Global
 * hints (S09 shift distribution, S10 backup fairness, S08 weekend fairness,
 * staffing gaps without an employee) belong to the review strip and check
 * panel instead of repeating on every cell of their date.
 */
export function conflictMatchesCell(row: AnyRow, date: string, employeeId: number | null): boolean {
  if (!employeeId) return false;
  const conflictDate = rowValue(row, "conflict_date") || rowValue(row, "date");
  if (conflictDate !== date) return false;
  const rowEmployeeId = conflictEmployeeId(row);
  return Boolean(rowEmployeeId) && rowEmployeeId === employeeId;
}

export function conflictRuleLabel(row: AnyRow): string {
  const rule = ruleLabel(row);
  const type = rowValue(row, "conflict_type");
  if (rule) return ruleDisplayLabel(rule, type);
  const labels: Record<string, string> = {
    demand_shortage: "最低人数缺口",
    demand_overstaffed: "超出最高人数",
    forecast_capacity_shortage: "流入量产能缺口",
    must_work_unassigned: "上班需求未排班",
    manual_assignment_invalid: "人工调整无效",
    manual_assignment_conflict: "人工调整冲突",
  };
  return labels[type] || type || "排班提示";
}

export function conflictSeverityForRows(rows: AnyRow[]): "error" | "warning" | "" {
  if (rows.some((row) => rowValue(row, "severity") === "error")) return "error";
  return rows.length ? "warning" : "";
}

export function groupCheckIssues(rows: AnyRow[]): ScheduleCheckGroup[] {
  const groups = new Map<string, ScheduleCheckGroup>();
  for (const row of rows) {
    const severity = rowValue(row, "severity") === "error" ? "error" : "warning";
    const label = conflictRuleLabel(row);
    const key = `${severity}|${label}`;
    const existing = groups.get(key);
    if (existing) existing.items.push(row);
    else groups.set(key, { key, label, severity, items: [row] });
  }
  return [...groups.values()].sort((left, right) => {
    if (left.severity !== right.severity) return left.severity === "error" ? -1 : 1;
    if (left.items.length !== right.items.length) return right.items.length - left.items.length;
    return left.label.localeCompare(right.label, "zh-CN");
  });
}

export function requestHintCellKey(date: string, employeeId: number): string {
  return `${date}|${employeeId}`;
}

export function requestHintIdentityKey(date: string, employeeId: number, content: string): string {
  return `${date}|${employeeId}|${content}`;
}

function requestHintContent(row: AnyRow): string {
  const workflowContent = rowValue(row, "request_content").trim();
  if (workflowContent) return workflowContent;
  const type = rowValue(row, "request_type");
  const target = rowValue(row, "target_shift_name").trim();
  const leaveType = rowValue(row, "leave_type").trim();
  const raw = rowValue(row, "raw_value").trim();
  if (type === "only") return target ? `当天安排${target}` : "当天只安排指定班次";
  if (type === "prefer") return target || raw || "指定班次";
  if (type === "avoid") return target ? `希望避免${target}` : raw || "希望避免指定班次";
  if (type === "leave") return leaveType || raw || "请假";
  const labels: Record<string, string> = {
    training: "培训",
    unavailable: "不可排",
    rest_prefer: "休息",
    must_work: "上班",
    lastday: "从这天后不再排班",
  };
  return labels[type] || raw || type;
}

/**
 * Turns one request row into the lightweight demand hint shown on the matrix.
 * Status wording comes from the workflow snapshot (or is derived from the same
 * canonical request fields when only `/requests/{cycleId}` is available); the
 * hint never changes the shift meaning of a cell.
 */
function compactRequestContent(content: string): string {
  if (content === "休息") return "休";
  if (content === "希望避免指定班次") return "避免指定班次";
  if (content.startsWith("希望避免")) return `避免${content.slice("希望避免".length)}`;
  if (content === "当天只安排指定班次") return "仅指定班次";
  if (content.startsWith("当天安排")) return `仅${content.slice("当天安排".length)}`;
  if (content === "从这天后不再排班") return "最后可工作日";
  return content;
}

export function requestHintForRow(row: AnyRow, blockingOverride?: boolean): ScheduleRequestHint | null {
  const type = rowValue(row, "request_type");
  if (type === "note") return null;
  const status = rowValue(row, "decision_status") || "applied";
  if (status === "cancelled") return null;
  const content = requestHintContent(row);
  if (!content) return null;
  const effective = status === "applied" || status === "adopted";
  const blocking = blockingOverride ?? (effective && isBlockingRequest(row));
  let tone: ScheduleRequestHintTone = "adopted";
  let statusLabel = "";
  let compactStatus = "";
  if (status === "pending") {
    tone = "pending";
    statusLabel = "待决定";
    compactStatus = "待定";
  } else if (status === "adopted") {
    tone = blocking ? "blocked" : "adopted";
    statusLabel = "已纳入";
    compactStatus = "已纳入";
  } else if (status === "rejected") {
    tone = "rejected";
    statusLabel = "暂不采用";
    compactStatus = "暂不采用";
  } else if (status === "applied") {
    tone = blocking ? "blocked" : "adopted";
    statusLabel = "已用于排班";
    compactStatus = blocking ? "" : "已用于排班";
  } else {
    tone = "neutral";
    statusLabel = rowValue(row, "decision_status_label") || "需要处理";
    compactStatus = statusLabel;
  }
  const compactContent = compactRequestContent(content);
  const label = compactStatus ? `${compactContent} · ${compactStatus}` : compactContent;
  const fullLabel = statusLabel && status !== "applied" ? `${content}（${statusLabel}）` : content;
  const remarks = rowValue(row, "remarks").trim();
  const title = [
    `需求：${content}`,
    statusLabel ? `状态：${statusLabel}` : "",
    remarks ? `备注：${remarks}` : "",
  ].filter(Boolean).join(" · ");
  return { label, fullLabel, tone, blocking, content, title };
}

/**
 * Builds the per-cell demand hint index. `activeRows` keeps the existing
 * `/requests/{cycleId}` rows so blocking hints stay aligned with the cell
 * blocked state even though the workflow snapshot does not expose request_type.
 */
export function buildRequestHintIndex(rows: AnyRow[], activeRows: AnyRow[] = []): Map<string, ScheduleRequestHint[]> {
  const blockingKeys = new Set<string>();
  for (const row of activeRows) {
    if (!isBlockingRequest(row)) continue;
    const employeeId = Number(rowValue(row, "employee_id") || 0);
    const date = rowValue(row, "request_date");
    const content = requestHintContent(row);
    if (employeeId && date && content) blockingKeys.add(requestHintIdentityKey(date, employeeId, content));
  }
  const priority: Record<ScheduleRequestHintTone, number> = { blocked: 0, pending: 1, adopted: 2, rejected: 3, neutral: 4 };
  const index = new Map<string, ScheduleRequestHint[]>();
  for (const row of rows) {
    const employeeId = Number(rowValue(row, "employee_id") || 0);
    const date = rowValue(row, "request_date");
    if (!employeeId || !date) continue;
    const status = rowValue(row, "decision_status") || "applied";
    const effective = status === "applied" || status === "adopted";
    const content = requestHintContent(row);
    const blocking = effective && (isBlockingRequest(row) || (Boolean(content) && blockingKeys.has(requestHintIdentityKey(date, employeeId, content))));
    const hint = requestHintForRow(row, blocking);
    if (!hint) continue;
    const key = requestHintCellKey(date, employeeId);
    const list = index.get(key) ?? [];
    if (!list.some((item) => item.label === hint.label)) list.push(hint);
    index.set(key, list);
  }
  for (const [key, list] of index) {
    index.set(key, [...list].sort((left, right) => priority[left.tone] - priority[right.tone]));
  }
  return index;
}
