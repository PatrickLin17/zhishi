import { Warning as AlertTriangle, ArrowLeft, ArrowRight, ArrowsLeftRight as ArrowLeftRight, CalendarBlank as CalendarDays, CaretDown, ArrowsIn, ArrowsOut, CheckCircle as CheckCircle2, ClockCounterClockwise, Crosshair, ListChecks, Megaphone, Notepad, SpinnerGap as Loader2, LockKey as LockKeyhole, Play, ArrowCounterClockwise as RotateCcw, Sparkle as Sparkles, StopCircle, Table, UserCircle, X } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { scheduler, withPositionScope } from "../api";
import { EMPTY_PREFLIGHT } from "../constants";
import { DateFormatContext, EmployeeLabelFieldsContext, saveMatrixAxis, storedMatrixAxis, useCurrentCycle } from "../contexts";
import { useSchedulePrimaryData } from "../hooks/useSchedulePrimaryData";
import type { AdjustPreviewDiff, AnyRow, AssignmentCandidate, AssignmentCandidateResponse, CandidateBatch, CandidatePlan, CandidatePlanApplyResult, CandidateTarget, LocalObjectiveMode, LocalReschedulePreview, MatrixAxis, MatrixCellClick, MatrixResponse, RequestWorkflowSnapshot, ScheduleAdjustmentRequest, ScheduleAdjustmentRequestApplyResult, ScheduleAdjustmentRequestDecisionResult, ScheduleAdjustmentRequestPreview, ScheduleHandoff, ScheduleJob, SchedulePreflight, ScheduleScorecard, ScheduleViewSummary, SelectOption, StaffingStrategy, VersionCompareResult } from "../types";
import { GlassSelect } from "../components/controls/GlassSelect";
import { GlassMultiSelect } from "../components/controls/GlassMultiSelect";
import { IconButton } from "../components/controls/IconButton";
import { MatrixDisplayControl } from "../components/controls/MatrixDisplayControl";
import { PageHeader } from "../components/layout/PageHeader";
import { returnToPageLabel } from "../pageRegistry";
import { MatrixTable, type MatrixCellMeta, type MatrixCellRangeSelection, type MatrixRowDensity, type MatrixShiftDrop } from "../components/tables/MatrixTable";
import { CandidateRecommendationPanel } from "../components/schedule/CandidateRecommendationPanel";
import { CellShiftEditor, type ShiftChangeTarget } from "../components/schedule/CellShiftEditor";
import { AdjustmentRequestPanel, adjustmentRequestSentence } from "../components/schedule/AdjustmentRequestPanel";
import { CandidateBatchPanel, candidateBatchStatusLabels } from "../components/schedule/CandidateBatchPanel";
import { ScheduleWeekPicker } from "../components/schedule/ScheduleWeekPicker";
import { ScheduleReviewWorkspace, type ScheduleReviewSection } from "../components/schedule/ScheduleReviewWorkspace";
import { LocalReschedulePanel } from "../components/schedule/LocalReschedulePanel";
import { SchedulePublicationPanel } from "../components/schedule/SchedulePublicationPanel";
import { ScorecardPanel } from "../components/schedule/ScorecardPanel";
import { ScheduleBackupSummary } from "../components/schedule/ScheduleBackupSummary";
import { notifyFailure } from "../utils/errors";
import { employeeLabelFromRow, formatDate } from "../utils/date";
import { activePositionOptions, joinMultiValue, rowValue, splitMultiValue } from "../utils/rows";
import { adjustCellText, businessText, cleanShiftCellValue, dateFromMatrixCell, employeeIdFromMatrixCell, orderedDateRange, requestCellLabel, ruleDisplayLabel, severityLabel, versionActionLabel, versionMomentLabel } from "../utils/schedule";
import {
  SCHEDULE_MATRIX_AXIS_STORAGE_KEY,
  SCHEDULE_REQUEST_MATRIX_AXIS_STORAGE_KEY,
  activeCandidateBatchStatuses,
  activeScheduleJobStatuses,
  buildRequestHintIndex,
  candidatePlanProfileLabel,
  conflictEmployeeId,
  conflictMatchesCell,
  conflictSeverityForRows,
  elapsedLabel,
  filterScheduleMatrix,
  groupCheckIssues,
  isBlockingRequest,
  isOpenConflict,
  matrixValueState,
  policySnapshotRecorded,
  requestHintCellKey,
  samePositionScope,
  saveScheduleRequestHints,
  saveScheduleMatrixDisplay,
  saveScheduleViewNavigation,
  scheduleJobOutcomeLabel,
  scheduleJobStatusLabel,
  schedulePerformanceProfileLabel,
  scheduleWeekEnd,
  solveMetricLabel,
  staffingStrategyLabel,
  storedScheduleMatrixDisplay,
  storedScheduleRequestHints,
  storedScheduleViewNavigation,
  versionIssueSubject,
  type MatrixFocusOrigin,
  type MatrixLocalRange,
  type MatrixViewAnchor,
  type ScheduleDecisionStage,
  type ScheduleLocateHandoff,
  type SchedulePageSession,
  type ScheduleVersionIssue,
  type SelectedScheduleCell,
} from "../utils/schedulePage";
import { readGenerationPreferences } from "../utils/generationPreferences";
import { confirmationLanguage } from "../utils/terminology";

export type { SchedulePageSession } from "../utils/schedulePage";

function ScheduleDecisionDrawerHost({ portal, children }: { portal: boolean; children: ReactNode }) {
  return portal ? createPortal(children, document.body) : children;
}

const scheduleBaseDataIssueCodes = new Set([
  "missing_active_employees",
  "missing_work_shifts",
  "missing_staffing_demand",
  "forecast_without_staffing_demand",
  "demand_missing_position",
  "shift_position_mismatch",
  "forecast_missing_cpd",
]);

function blockingIssueDestination(code: string): { target: "positionCpd" | "cycleDemand" | "employees"; action: string } {
  if (code === "missing_active_employees") return { target: "employees", action: "去人员管理" };
  if (code === "missing_work_shifts") return { target: "positionCpd", action: "去配置班次" };
  if (code === "shift_position_mismatch") return { target: "positionCpd", action: "去配置班次岗位" };
  if (scheduleBaseDataIssueCodes.has(code)) return { target: "positionCpd", action: "去基础配置" };
  return { target: "cycleDemand", action: "去周期与需求" };
}

export function SchedulePage({
  onToast,
  onNavigate,
  session,
  onSessionChange,
  handoff,
  onHandoffConsumed,
  canReturnToOverview = false,
  onReturnToOverview,
}: {
  onToast: (message: string) => void;
  onNavigate?: (target: "cycleDemand" | "conflicts" | "fairness" | "positionCpd" | "employees" | "settings") => void;
  session?: SchedulePageSession | null;
  onSessionChange?: (session: SchedulePageSession) => void;
  handoff?: ScheduleHandoff | null;
  onHandoffConsumed?: () => void;
  canReturnToOverview?: boolean;
  onReturnToOverview?: () => void;
}) {
  const { currentCycleId: cycleId, currentCycle } = useCurrentCycle();
  const sessionMatchesCycle = Boolean(session && session.cycleId === cycleId);
  const initialViewNavigation = storedScheduleViewNavigation(cycleId, currentCycle);
  const [preflight, setPreflight] = useState<SchedulePreflight>(EMPTY_PREFLIGHT);
  const [selectedVersionId, setSelectedVersionId] = useState<number | null>(() => sessionMatchesCycle ? session?.selectedVersionId ?? null : null);
  const [compareVersionId, setCompareVersionId] = useState<number | null>(() => sessionMatchesCycle ? session?.compareVersionId ?? null : null);
  const [versionCompare, setVersionCompare] = useState<VersionCompareResult | null>(null);
  const [versionBusy, setVersionBusy] = useState(false);
  const [versionError, setVersionError] = useState("");
  const [reviewSection, setReviewSection] = useState<ScheduleReviewSection | null>(() => !sessionMatchesCycle ? null : session?.candidateDetailsOpen ? "candidates" : session?.versionActionsOpen ? "history" : session?.supportDetailsOpen ? "check" : null);
  const [positionScope, setPositionScope] = useState(() => sessionMatchesCycle ? session?.positionScope ?? "" : "");
  const [scheduleJobPerformanceProfile, setScheduleJobPerformanceProfile] = useState<ScheduleJob["performance_profile"]>(() => readGenerationPreferences().performance_profile);
  const [scheduleJobStaffingStrategy, setScheduleJobStaffingStrategy] = useState<StaffingStrategy>(() => readGenerationPreferences().staffing_strategy);
  const [selectedCandidateBatchId, setSelectedCandidateBatchId] = useState<string | null>(() => sessionMatchesCycle ? session?.selectedCandidateBatchId ?? null : null);
  const [selectedCandidatePlanId, setSelectedCandidatePlanId] = useState<string | null>(() => sessionMatchesCycle ? session?.selectedCandidatePlanId ?? null : null);
  const [candidatePlanMatrix, setCandidatePlanMatrix] = useState<MatrixResponse | null>(() => sessionMatchesCycle ? session?.candidatePlanMatrix ?? null : null);
  const [candidatePlanMatrixLoading, setCandidatePlanMatrixLoading] = useState(false);
  const [candidatePlanMatrixError, setCandidatePlanMatrixError] = useState("");
  const [candidatePlanApplyLoading, setCandidatePlanApplyLoading] = useState(false);
  const [candidatePlanApplyError, setCandidatePlanApplyError] = useState("");
  const [candidatePlanApplyResult, setCandidatePlanApplyResult] = useState("");
  const [preflightLoading, setPreflightLoading] = useState(false);
  const [preflightError, setPreflightError] = useState("");
  const [candidateTarget, setCandidateTarget] = useState<CandidateTarget | null>(() => sessionMatchesCycle ? session?.candidateTarget ?? null : null);
  const [candidateResponse, setCandidateResponse] = useState<AssignmentCandidateResponse | null>(() => sessionMatchesCycle ? session?.candidateResponse ?? null : null);
  const [candidatePreview, setCandidatePreview] = useState<AssignmentCandidate | null>(() => sessionMatchesCycle ? session?.candidatePreview ?? null : null);
  const [candidateLoading, setCandidateLoading] = useState(false);
  const [candidateError, setCandidateError] = useState("");
  const [candidateForce, setCandidateForce] = useState(() => sessionMatchesCycle ? Boolean(session?.candidateForce) : false);
  const [candidateForceAllowed, setCandidateForceAllowed] = useState(() => sessionMatchesCycle ? session?.candidateForceAllowed ?? true : true);
  const [adjustPreview, setAdjustPreview] = useState<AdjustPreviewDiff | null>(() => sessionMatchesCycle ? session?.adjustPreview ?? null : null);
  const [adjustLoading, setAdjustLoading] = useState(false);
  const [adjustApplyLoading, setAdjustApplyLoading] = useState(false);
  const [adjustError, setAdjustError] = useState("");
  const [localPreview, setLocalPreview] = useState<LocalReschedulePreview | null>(() => sessionMatchesCycle ? session?.localPreview ?? null : null);
  const [localLoading, setLocalLoading] = useState(false);
  const [localApplyLoading, setLocalApplyLoading] = useState(false);
  const [localError, setLocalError] = useState("");
  const [localStartDate, setLocalStartDate] = useState(() => sessionMatchesCycle ? session?.localStartDate ?? "" : "");
  const [localEndDate, setLocalEndDate] = useState(() => sessionMatchesCycle ? session?.localEndDate ?? "" : "");
  const [localPositions, setLocalPositions] = useState(() => sessionMatchesCycle ? session?.localPositions ?? "" : "");
  const [localEmployeeIds, setLocalEmployeeIds] = useState<number[]>(() => sessionMatchesCycle ? session?.localEmployeeIds ?? [] : []);
  const [localIncludeLocked, setLocalIncludeLocked] = useState(() => sessionMatchesCycle ? Boolean(session?.localIncludeLocked) : false);
  const [localPreserveManual, setLocalPreserveManual] = useState(() => sessionMatchesCycle ? session?.localPreserveManual ?? true : true);
  const [localObjectiveMode, setLocalObjectiveMode] = useState<LocalObjectiveMode>(() => sessionMatchesCycle ? session?.localObjectiveMode ?? "balanced" : "balanced");
  const [localSelecting, setLocalSelecting] = useState(() => sessionMatchesCycle ? Boolean(session?.localSelecting) : false);
  const [localRangeAnchor, setLocalRangeAnchor] = useState(() => sessionMatchesCycle ? session?.localRangeAnchor ?? "" : "");
  const [matrixLocalRange, setMatrixLocalRange] = useState<MatrixLocalRange | null>(() => sessionMatchesCycle ? session?.matrixLocalRange ?? null : null);
  const [selectedCell, setSelectedCell] = useState<SelectedScheduleCell | null>(() => sessionMatchesCycle ? session?.selectedCell ?? null : null);
  const [decisionDrawerOpen, setDecisionDrawerOpen] = useState(false);
  const [decisionStage, setDecisionStage] = useState<ScheduleDecisionStage>(() => sessionMatchesCycle && session?.decisionStage !== "request" ? session?.decisionStage ?? "cell" : "cell");
  const [adjustmentRequests, setAdjustmentRequests] = useState<ScheduleAdjustmentRequest[]>([]);
  const [selectedAdjustmentRequest, setSelectedAdjustmentRequest] = useState<ScheduleAdjustmentRequest | null>(null);
  const [adjustmentRequestsLoading, setAdjustmentRequestsLoading] = useState(false);
  const [adjustmentRequestsError, setAdjustmentRequestsError] = useState("");
  const [adjustmentRequestPreview, setAdjustmentRequestPreview] = useState<ScheduleAdjustmentRequestPreview | null>(null);
  const [adjustmentRequestPreviewLoading, setAdjustmentRequestPreviewLoading] = useState(false);
  const [adjustmentRequestApplyLoading, setAdjustmentRequestApplyLoading] = useState(false);
  const [adjustmentRequestDecisionLoading, setAdjustmentRequestDecisionLoading] = useState(false);
  const [adjustmentRequestError, setAdjustmentRequestError] = useState("");
  const [adjustmentRequestResult, setAdjustmentRequestResult] = useState("");
  const [shiftChangeTarget, setShiftChangeTarget] = useState<ShiftChangeTarget>(undefined);
  const [shiftChangePreview, setShiftChangePreview] = useState<AdjustPreviewDiff | null>(null);
  const [shiftChangeLoading, setShiftChangeLoading] = useState(false);
  const [shiftChangeApplying, setShiftChangeApplying] = useState(false);
  const [shiftChangeError, setShiftChangeError] = useState("");
  const shiftChangeRequestRef = useRef(0);
  const [publicationDrawerOpen, setPublicationDrawerOpen] = useState(false);
  const [viewSummary, setViewSummary] = useState<ScheduleViewSummary | null>(null);
  const [viewSummaryLoading, setViewSummaryLoading] = useState(false);
  const [viewSummaryError, setViewSummaryError] = useState("");
  const [versionCheckDirection, setVersionCheckDirection] = useState<-1 | 0 | 1>(0);
  const [weekStart, setWeekStart] = useState(() => sessionMatchesCycle ? session?.weekStart || currentCycle?.start_date || "" : initialViewNavigation.weekStart);
  const [employeeFilterId, setEmployeeFilterId] = useState<number | null>(() => sessionMatchesCycle ? session?.employeeFilterId ?? null : initialViewNavigation.employeeId);
  const [employeeDetailOpen, setEmployeeDetailOpen] = useState(false);
  const [versionDifferenceTarget, setVersionDifferenceTarget] = useState<ScheduleLocateHandoff | null>(() => sessionMatchesCycle ? session?.versionDifferenceTarget ?? null : null);
  const [versionResolveLoading, setVersionResolveLoading] = useState(false);
  const [versionResolveError, setVersionResolveError] = useState("");
  const [versionResolveOutcome, setVersionResolveOutcome] = useState("");
  const [handoffNotice, setHandoffNotice] = useState("");
  const [workflowResult, setWorkflowResult] = useState("");
  const [lockLoading, setLockLoading] = useState(false);
  const [lockResult, setLockResult] = useState("");
  const [axis, setAxis] = useState<MatrixAxis>(() => sessionMatchesCycle ? session?.axis ?? storedMatrixAxis(SCHEDULE_MATRIX_AXIS_STORAGE_KEY, "date") : storedMatrixAxis(SCHEDULE_MATRIX_AXIS_STORAGE_KEY, "date"));
  const [requestAxis] = useState<MatrixAxis>(() => sessionMatchesCycle ? session?.requestAxis ?? storedMatrixAxis(SCHEDULE_REQUEST_MATRIX_AXIS_STORAGE_KEY, "employee") : storedMatrixAxis(SCHEDULE_REQUEST_MATRIX_AXIS_STORAGE_KEY, "employee"));
  const [matrixRowDensity, setMatrixRowDensity] = useState<MatrixRowDensity>(() => sessionMatchesCycle ? session?.matrixRowDensity ?? "standard" : storedScheduleMatrixDisplay().rowDensity);
  const [showRequestHints, setShowRequestHints] = useState(() => storedScheduleRequestHints());
  const [requestWorkflow, setRequestWorkflow] = useState<RequestWorkflowSnapshot | null>(null);
  const [requestWorkflowError, setRequestWorkflowError] = useState("");
  const [compareBusy, setCompareBusy] = useState(false);
  const [compareError, setCompareError] = useState("");
  const [sessionPreviewExpired, setSessionPreviewExpired] = useState(false);
  const [windowActive, setWindowActive] = useState(() => document.visibilityState === "visible" && document.hasFocus());
  const [scheduleOutcomeHighlight, setScheduleOutcomeHighlight] = useState("");
  const [candidateOutcomeHighlight, setCandidateOutcomeHighlight] = useState("");
  const [locateIntent, setLocateIntent] = useState(0);
  const decisionToggleRef = useRef<HTMLButtonElement | null>(null);
  const decisionCloseRef = useRef<HTMLButtonElement | null>(null);
  const employeeDetailTriggerRef = useRef<HTMLButtonElement | null>(null);
  const employeeDetailCloseRef = useRef<HTMLButtonElement | null>(null);
  const decisionMatrixOriginRef = useRef<MatrixFocusOrigin | null>(null);
  const drawerWasOpen = useRef(false);
  const scheduleJobReloadedRef = useRef("");
  const scheduleJobStatusRef = useRef<ScheduleJob["status"] | null>(null);
  const candidateBatchStatusRef = useRef<{ batchId: string; status: CandidateBatch["status"] } | null>(null);
  const candidatePlanRequestRef = useRef("");
  const candidateRequestRef = useRef(0);
  const adjustRequestRef = useRef(0);
  const adjustmentRequestsLoadRef = useRef(0);
  const adjustmentRequestActionRef = useRef(0);
  const restoredDecisionContextClosedRef = useRef(Boolean(
    sessionMatchesCycle && (
      session?.selectedCell
      || session?.matrixLocalRange
      || session?.localSelecting
      || session?.candidateTarget
      || session?.candidatePreview
      || session?.adjustPreview
      || session?.localPreview
    ),
  ));
  const restoredSessionCheckedRef = useRef(false);
  const initialCycleIdRef = useRef(cycleId);
  const sessionSnapshotRef = useRef<SchedulePageSession | null>(null);
  const pageRef = useRef<HTMLElement | null>(null);
  const scrollTopRef = useRef(sessionMatchesCycle ? session?.scrollTop ?? 0 : 0);
  const pendingScrollRestoreRef = useRef(sessionMatchesCycle ? session?.scrollTop ?? 0 : 0);
  const positionScopeRef = useRef(positionScope);
  const preflightRequestRef = useRef(0);
  const viewSummaryRequestRef = useRef(0);
  const versionResolveRequestRef = useRef(0);
  const requestWorkflowRequestRef = useRef(0);
  const compareRequestRef = useRef(0);
  const previousViewSummaryIdentityRef = useRef<ScheduleViewSummary["request_identity"] | null>(null);
  const pendingLocateRef = useRef<ScheduleLocateHandoff | null>(null);
  const locateTaskRef = useRef(0);
  const locateAnimationRef = useRef<Animation | null>(null);
  const matrixContentRef = useRef<HTMLDivElement | null>(null);
  const matrixTransitionRef = useRef<Animation | null>(null);
  const matrixViewAnchorRef = useRef<MatrixViewAnchor | null>(null);
  const lastMatrixFocusedCellRef = useRef("");
  const pendingMatrixAnchorRestoreRef = useRef(false);
  const resetEmptyWorkflow = useCallback(() => {
    setPreflight(EMPTY_PREFLIGHT);
    setSelectedVersionId(null);
    setCompareVersionId(null);
    setVersionCompare(null);
    setVersionError("");
    const generationDefaults = readGenerationPreferences();
    setScheduleJobPerformanceProfile(generationDefaults.performance_profile);
    setScheduleJobStaffingStrategy(generationDefaults.staffing_strategy);
    setSelectedCandidateBatchId(null);
    setSelectedCandidatePlanId(null);
    setCandidatePlanMatrix(null);
    setCandidatePlanMatrixError("");
    setCandidatePlanApplyError("");
    setCandidatePlanApplyResult("");
    setCandidateTarget(null);
    setCandidateResponse(null);
    setCandidatePreview(null);
    setCandidateError("");
    setCandidateForce(false);
    setCandidateForceAllowed(true);
    setAdjustPreview(null);
    setAdjustError("");
    setLocalPreview(null);
    setLocalError("");
    setLocalStartDate("");
    setLocalEndDate("");
    setLocalPositions("");
    setLocalEmployeeIds([]);
    setLocalRangeAnchor("");
    setMatrixLocalRange(null);
    setSelectedCell(null);
    adjustmentRequestsLoadRef.current += 1;
    adjustmentRequestActionRef.current += 1;
    setAdjustmentRequests([]);
    setSelectedAdjustmentRequest(null);
    setAdjustmentRequestsLoading(false);
    setAdjustmentRequestsError("");
    setAdjustmentRequestPreview(null);
    setAdjustmentRequestPreviewLoading(false);
    setAdjustmentRequestApplyLoading(false);
    setAdjustmentRequestDecisionLoading(false);
    setAdjustmentRequestError("");
    setAdjustmentRequestResult("");
    setPublicationDrawerOpen(false);
    setDecisionStage("cell");
    setWorkflowResult("");
  }, []);
  const {
    matrix,
    requests,
    conflictRows,
    setConflictRows,
    scorecard,
    setScorecard,
    versions,
    positions,
    employees,
    shifts,
    busy,
    primaryDataReady,
    scheduleJob,
    setScheduleJob,
    candidateBatches,
    setCandidateBatches,
    publicationStatus,
    setPublicationStatus,
    publicationHistory,
    setPublicationHistory,
    loadError,
    setLoadError,
    load,
  } = useSchedulePrimaryData({
    cycleId,
    axis,
    selectedVersionId,
    setPositionScope,
    setSelectedCandidateBatchId,
    resetEmptyWorkflow,
  });
  const dateFormat = useContext(DateFormatContext);
  const employeeLabelFields = useContext(EmployeeLabelFieldsContext);
  const versionActionTransition = { duration: 0.2, ease: [0.16, 1, 0.3, 1] as [number, number, number, number] };
  const currentVersion = versions.find((version) => version.is_current) || null;
  const selectedVersion = selectedVersionId ? versions.find((version) => version.version_id === selectedVersionId) || null : currentVersion;
  const viewingHistoricalVersion = selectedVersionId !== null;
  const displayedPolicySnapshot = viewingHistoricalVersion
    ? selectedVersion?.policy_snapshot
    : selectedVersion?.policy_snapshot ?? scorecard.staffing_policy;
  const displayedPolicyRecorded = policySnapshotRecorded(displayedPolicySnapshot);
  const displayedScoreSnapshot = (selectedVersion?.score_snapshot as ScheduleScorecard | undefined) || scorecard;
  const displayedStaffingMetricsRecorded = [
    displayedScoreSnapshot.buffer_staff_planned,
    displayedScoreSnapshot.buffer_staff_actual,
    displayedScoreSnapshot.buffer_staff_unmet,
    displayedScoreSnapshot.scheduled_paid_hours,
    displayedScoreSnapshot.scheduled_assignment_count,
  ].some((value) => value !== undefined);
  const scheduleJobActive = Boolean(scheduleJob && activeScheduleJobStatuses.has(scheduleJob.status));
  const selectedCandidateBatch = useMemo(
    () => candidateBatches.find((batch) => batch.batch_id === selectedCandidateBatchId) || null,
    [candidateBatches, selectedCandidateBatchId],
  );
  const activeCandidateBatch = useMemo(
    () => candidateBatches.find((batch) => activeCandidateBatchStatuses.has(batch.status)) || null,
    [candidateBatches],
  );
  const candidateBatchActive = Boolean(activeCandidateBatch);
  const shiftDragDisabledReason = !cycleId
    ? "请先选择周期"
    : viewingHistoricalVersion
      ? "历史版本只读，请回到当前版本后再操作"
      : scheduleJobActive
        ? "自动排班正在计算；停止任务后才能修改班表"
        : candidateBatchActive
          ? "候选方案正在生成；批次结束后才能修改班表"
          : busy
            ? "正在读取或更新班表"
            : !matrix
              ? "当前班表矩阵未加载，请刷新后再操作"
              : "";
  const selectedCandidatePlan = useMemo(
    () => selectedCandidateBatch?.plans.find((plan) => plan.plan_id === selectedCandidatePlanId) || null,
    [selectedCandidateBatch, selectedCandidatePlanId],
  );
  const scheduleJobResult = scheduleJob?.result;
  const scheduleJobConflictRows = (scheduleJobResult?.conflicts || []).map((row) => ({
    ...row,
    conflict_date: rowValue(row, "conflict_date") || rowValue(row, "date"),
  }));
  const showScheduleJobOutcome = Boolean(scheduleJob && !scheduleJobActive && (scheduleJobResult?.termination_reason || scheduleJobResult?.solver_status || scheduleJob.status !== "queued"));
  const toggleMatrixAxis = useCallback(() => {
    setAxis((current) => current === "date" ? "employee" : "date");
  }, []);
  const localPositionOptions = useMemo(() => activePositionOptions(positions), [positions]);
  const positionScopeNames = useMemo(() => splitMultiValue(positionScope), [positionScope]);
  const versionCheckPositionScope = useMemo(
    () => selectedVersion?.position_scope?.length ? [...selectedVersion.position_scope] : positionScopeNames,
    [positionScopeNames, selectedVersion],
  );
  const weekEnd = currentCycle && weekStart ? scheduleWeekEnd(weekStart, currentCycle.end_date) : "";
  const [compactTools, setCompactTools] = useState(false);
  const employeeOptions = useMemo<SelectOption[]>(() => employees
    .filter((row) => !rowValue(row, "status") || rowValue(row, "status") === "active" || Number(rowValue(row, "id") || 0) === employeeFilterId)
    .map((row) => ({ value: String(rowValue(row, "id")), label: employeeLabelFromRow(row, employeeLabelFields) }))
    .filter((option) => option.value && option.value !== "0")
    .sort((left, right) => left.label.localeCompare(right.label, "zh-CN")), [employeeFilterId, employeeLabelFields, employees]);
  const selectedEmployeeOption = employeeFilterId ? employeeOptions.find((option) => option.value === String(employeeFilterId)) || null : null;
  const displayedMatrix = useMemo(
    () => matrix && weekStart && weekEnd ? filterScheduleMatrix(matrix, weekStart, weekEnd, employeeFilterId) : matrix,
    [employeeFilterId, matrix, weekEnd, weekStart],
  );
  const matrixContainsSelectedEmployee = useMemo(() => {
    if (!matrix || !employeeFilterId) return true;
    if (matrix.row_axis === "date") return matrix.columns.some(([key]) => key === `employee:${employeeFilterId}`);
    return matrix.rows.some((row) => Number(rowValue(row, "_row_employee_id") || 0) === employeeFilterId);
  }, [employeeFilterId, matrix]);
  const selectedEmployeeSummary = employeeFilterId && viewSummary
    ? viewSummary.employees.find((employee) => employee.employee_id === employeeFilterId) || null
    : null;
  const selectedEmployeeIssues = employeeFilterId && viewSummary
    ? viewSummary.issues.filter((issue) => issue.employee_id === employeeFilterId)
    : [];
  const requestHintSourceRows = useMemo(
    () => requestWorkflow
      ? requestWorkflow.items.filter((item) => item.requirement_level !== "note" && item.decision_status !== "cancelled").map((item) => ({ ...item }))
      : requests,
    [requestWorkflow, requests],
  );
  const requestHintIndex = useMemo(
    () => buildRequestHintIndex(requestHintSourceRows, requests),
    [requestHintSourceRows, requests],
  );
  const pendingRequestCount = requestWorkflow?.summary.pending_decision ?? 0;
  const loadRequestWorkflow = useCallback(async () => {
    if (!cycleId) {
      setRequestWorkflow(null);
      setRequestWorkflowError("");
      return;
    }
    const requestId = ++requestWorkflowRequestRef.current;
    setRequestWorkflowError("");
    try {
      const snapshot = await scheduler.get<RequestWorkflowSnapshot>(`/requests/${cycleId}/workflow`);
      if (requestId !== requestWorkflowRequestRef.current) return;
      setRequestWorkflow(snapshot);
    } catch (error) {
      if (requestId !== requestWorkflowRequestRef.current) return;
      setRequestWorkflow(null);
      setRequestWorkflowError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
    }
  }, [cycleId]);
  const loadViewSummary = useCallback(async () => {
    const requestId = ++viewSummaryRequestRef.current;
    if (!cycleId || !currentCycle) {
      setViewSummary(null);
      setViewSummaryError("");
      setViewSummaryLoading(false);
      return;
    }
    setViewSummaryLoading(true);
    setViewSummaryError("");
    const requestedWeekStart = weekStart || currentCycle.start_date;
    const params = new URLSearchParams({ purpose: "version_check", week_start: requestedWeekStart });
    if (selectedVersionId) params.set("version_id", String(selectedVersionId));
    const requestedScope = [...versionCheckPositionScope];
    const requestedVersionId = selectedVersionId ?? currentVersion?.version_id ?? null;
    try {
      const result = await scheduler.get<ScheduleViewSummary>(withPositionScope(`/schedule/${cycleId}/view-summary?${params.toString()}`, requestedScope));
      if (requestId !== viewSummaryRequestRef.current) return;
      const identity = result.request_identity;
      if (identity.purpose !== "version_check" || identity.cycle_id !== cycleId || identity.week_start !== requestedWeekStart || identity.version_id !== requestedVersionId || !samePositionScope(identity.position_scope, requestedScope)) {
        throw new Error("返回结果与当前版本、周或岗位范围不一致，请重试。");
      }
      const previousIdentity = previousViewSummaryIdentityRef.current;
      const direction = previousIdentity
        ? identity.week_start === previousIdentity.week_start
          ? identity.version_id === previousIdentity.version_id ? 0 : 1
          : identity.week_start > previousIdentity.week_start ? 1 : -1
        : 0;
      previousViewSummaryIdentityRef.current = identity;
      setVersionCheckDirection(direction);
      setViewSummary(result);
    } catch (error) {
      if (requestId === viewSummaryRequestRef.current) setViewSummaryError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
    } finally {
      if (requestId === viewSummaryRequestRef.current) setViewSummaryLoading(false);
    }
  }, [currentCycle, currentVersion?.version_id, cycleId, selectedVersionId, versionCheckPositionScope, weekStart]);

  useEffect(() => {
    if (!primaryDataReady) return;
    void loadViewSummary();
    return () => { viewSummaryRequestRef.current += 1; };
  }, [loadViewSummary, primaryDataReady]);
  const captureMatrixViewAnchor = useCallback(() => {
    const shell = matrixContentRef.current?.querySelector<HTMLElement>('[data-matrix-table="schedule-matrix"] .table-shell');
    const activeCell = matrixContentRef.current?.querySelector<HTMLElement>('[data-matrix-table="schedule-matrix"] [data-matrix-cell]:focus');
    matrixViewAnchorRef.current = {
      scrollLeft: shell?.scrollLeft || 0,
      scrollTop: shell?.scrollTop || 0,
      focusedCell: activeCell?.dataset.matrixCell || lastMatrixFocusedCellRef.current,
    };
  }, []);
  const animateMatrixChange = useCallback((direction: -1 | 1, apply: () => void) => {
    const node = matrixContentRef.current;
    if (!node) {
      apply();
      return;
    }
    const wasAnimating = Boolean(matrixTransitionRef.current);
    const currentStyle = window.getComputedStyle(node);
    const currentTransform = currentStyle.transform === "none" ? "translate3d(0px, 0px, 0px)" : currentStyle.transform;
    const currentOpacity = Number.parseFloat(currentStyle.opacity) || 1;
    matrixTransitionRef.current?.cancel();
    matrixTransitionRef.current = null;
    const startTransform = wasAnimating ? currentTransform : `translate3d(${direction * 8}px, 0px, 0px)`;
    const startOpacity = wasAnimating ? currentOpacity : 0.62;
    node.style.transform = startTransform;
    node.style.opacity = String(startOpacity);
    apply();
    window.requestAnimationFrame(() => {
      const animation = node.animate(
        [
          { transform: startTransform, opacity: startOpacity },
          { transform: "translate3d(0px, 0px, 0px)", opacity: 1 },
        ],
        { duration: 180, easing: "cubic-bezier(0.16, 1, 0.3, 1)", fill: "both" },
      );
      matrixTransitionRef.current = animation;
      void animation.finished.catch(() => undefined).finally(() => {
        if (matrixTransitionRef.current !== animation) return;
        matrixTransitionRef.current = null;
        node.style.removeProperty("transform");
        node.style.removeProperty("opacity");
      });
    });
  }, []);
  const changeWeek = useCallback((nextWeekStart: string) => {
    if (!currentCycle || !nextWeekStart || nextWeekStart < currentCycle.start_date || nextWeekStart > currentCycle.end_date || nextWeekStart === weekStart) return;
    const direction: -1 | 1 = nextWeekStart < weekStart ? -1 : 1;
    animateMatrixChange(direction, () => {
      setWeekStart(nextWeekStart);
      setEmployeeDetailOpen(false);
      setViewSummaryError("");
    });
  }, [animateMatrixChange, currentCycle, weekStart]);
  const selectEmployeeFilter = useCallback((value: string) => {
    const nextEmployeeId = value ? Number(value) : null;
    if (!nextEmployeeId || nextEmployeeId === employeeFilterId) return;
    if (!employeeFilterId && !matrixViewAnchorRef.current) captureMatrixViewAnchor();
    animateMatrixChange(1, () => {
      setEmployeeFilterId(nextEmployeeId);
      setEmployeeDetailOpen(false);
      setSelectedCell(null);
      setDecisionDrawerOpen(false);
    });
  }, [animateMatrixChange, captureMatrixViewAnchor, employeeFilterId]);
  const clearEmployeeFilter = useCallback(() => {
    if (!employeeFilterId) return;
    pendingMatrixAnchorRestoreRef.current = true;
    animateMatrixChange(-1, () => {
      setEmployeeFilterId(null);
      setEmployeeDetailOpen(false);
      setSelectedCell(null);
      setDecisionDrawerOpen(false);
    });
  }, [animateMatrixChange, employeeFilterId]);
  useEffect(() => {
    saveScheduleViewNavigation(cycleId, weekStart, employeeFilterId);
  }, [cycleId, employeeFilterId, weekStart]);
  useEffect(() => {
    if (!pendingMatrixAnchorRestoreRef.current || employeeFilterId || !displayedMatrix) return;
    const frame = window.requestAnimationFrame(() => {
      const anchor = matrixViewAnchorRef.current;
      const shell = matrixContentRef.current?.querySelector<HTMLElement>('[data-matrix-table="schedule-matrix"] .table-shell');
      if (!anchor || !shell) return;
      shell.scrollLeft = anchor.scrollLeft;
      shell.scrollTop = anchor.scrollTop;
      if (anchor.focusedCell) {
        matrixContentRef.current?.querySelector<HTMLElement>(`[data-matrix-table="schedule-matrix"] [data-matrix-cell="${anchor.focusedCell}"]`)?.focus({ preventScroll: true });
      } else {
        shell.focus({ preventScroll: true });
      }
      pendingMatrixAnchorRestoreRef.current = false;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [displayedMatrix, employeeFilterId]);
  useEffect(() => () => {
    matrixTransitionRef.current?.cancel();
  }, []);
  useEffect(() => {
    positionScopeRef.current = positionScope;
  }, [positionScope]);
  const loadPreflight = useCallback(async (scopeValue: string) => {
    const selectedPositions = splitMultiValue(scopeValue);
    if (!cycleId || selectedVersionId !== null || !selectedPositions.length) {
      preflightRequestRef.current += 1;
      setPreflight(EMPTY_PREFLIGHT);
      setPreflightError("");
      setPreflightLoading(false);
      return;
    }
    const requestId = ++preflightRequestRef.current;
    setPreflightLoading(true);
    setPreflightError("");
    try {
      const result = await scheduler.get<SchedulePreflight>(withPositionScope(`/schedule/${cycleId}/preflight`, selectedPositions));
      if (requestId !== preflightRequestRef.current) return;
      if (!samePositionScope(result.position_scope, selectedPositions)) throw new Error("返回的岗位范围与当前选择不一致，请重试。");
      setPreflight(result);
    } catch (error) {
      if (requestId === preflightRequestRef.current) {
        setPreflightError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
      }
    } finally {
      if (requestId === preflightRequestRef.current) setPreflightLoading(false);
    }
  }, [cycleId, selectedVersionId]);
  const refreshMatrix = useCallback((action = "刷新") => {
    void Promise.all([load(), loadPreflight(positionScopeRef.current)]).then(([loaded]) => {
      if (loaded) setLoadError("");
    }).catch((error) => {
      setLoadError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
      notifyFailure(onToast, action, error);
    });
  }, [load, loadPreflight, onToast]);
  const refreshPublicationView = useCallback(async () => {
    try {
      const [loaded] = await Promise.all([load(), loadPreflight(positionScopeRef.current)]);
      if (loaded) setLoadError("");
    } catch (error) {
      setLoadError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
      notifyFailure(onToast, "刷新确认状态", error);
    }
  }, [load, loadPreflight, onToast]);
  useEffect(() => {
    if (initialCycleIdRef.current === cycleId) return;
    initialCycleIdRef.current = cycleId;
    const restoredNavigation = storedScheduleViewNavigation(cycleId, currentCycle);
    setWeekStart(restoredNavigation.weekStart || currentCycle?.start_date || "");
    setEmployeeFilterId(restoredNavigation.employeeId);
    setEmployeeDetailOpen(false);
    setVersionDifferenceTarget(null);
    setVersionResolveError("");
    setVersionResolveOutcome("");
    matrixViewAnchorRef.current = null;
    pendingMatrixAnchorRestoreRef.current = false;
    setSelectedVersionId(null);
    setCompareVersionId(null);
    setVersionCompare(null);
    setVersionError("");
    setReviewSection(null);
    setMatrixLocalRange(null);
    setDecisionDrawerOpen(false);
    setPublicationStatus(null);
    setPublicationHistory([]);
    setPublicationDrawerOpen(false);
    setDecisionStage("cell");
    setWorkflowResult("");
    setLoadError("");
    setLockResult("");
    const generationDefaults = readGenerationPreferences();
    setScheduleJobPerformanceProfile(generationDefaults.performance_profile);
    setScheduleJobStaffingStrategy(generationDefaults.staffing_strategy);
    setCandidateBatches([]);
    setSelectedCandidateBatchId(null);
    setSelectedCandidatePlanId(null);
    setCandidatePlanMatrix(null);
    setCandidatePlanMatrixError("");
    setCandidatePlanApplyError("");
    setCandidatePlanApplyResult("");
    candidateRequestRef.current += 1;
    adjustRequestRef.current += 1;
    setCandidateTarget(null);
    setCandidateResponse(null);
    setCandidatePreview(null);
    setCandidateError("");
    setCandidateForce(false);
    setCandidateForceAllowed(true);
    setCandidateLoading(false);
    setAdjustPreview(null);
    setAdjustError("");
    setAdjustLoading(false);
    setSessionPreviewExpired(false);
    candidatePlanRequestRef.current = "";
  }, [currentCycle, cycleId]);
  useEffect(() => {
    void load().then((loaded) => {
      if (loaded) setLoadError("");
    }).catch((error) => {
      setLoadError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
      notifyFailure(onToast, "读取班表", error);
    });
  }, [load, onToast]);
  useEffect(() => {
    if (!primaryDataReady) return;
    void loadPreflight(positionScope);
  }, [loadPreflight, positionScope, primaryDataReady]);
  useEffect(() => {
    const syncWindowActivity = () => setWindowActive(document.visibilityState === "visible" && document.hasFocus());
    window.addEventListener("focus", syncWindowActivity);
    window.addEventListener("blur", syncWindowActivity);
    document.addEventListener("visibilitychange", syncWindowActivity);
    return () => {
      window.removeEventListener("focus", syncWindowActivity);
      window.removeEventListener("blur", syncWindowActivity);
      document.removeEventListener("visibilitychange", syncWindowActivity);
    };
  }, []);
  useEffect(() => {
    saveMatrixAxis(SCHEDULE_MATRIX_AXIS_STORAGE_KEY, axis);
  }, [axis]);
  useEffect(() => {
    saveMatrixAxis(SCHEDULE_REQUEST_MATRIX_AXIS_STORAGE_KEY, requestAxis);
  }, [requestAxis]);
  useEffect(() => {
    saveScheduleMatrixDisplay(matrixRowDensity);
  }, [matrixRowDensity]);
  useEffect(() => {
    saveScheduleRequestHints(showRequestHints);
  }, [showRequestHints]);
  useEffect(() => {
    if (!primaryDataReady || !cycleId) {
      requestWorkflowRequestRef.current += 1;
      setRequestWorkflow(null);
      setRequestWorkflowError("");
      return;
    }
    void loadRequestWorkflow();
    return () => { requestWorkflowRequestRef.current += 1; };
  }, [cycleId, loadRequestWorkflow, primaryDataReady]);
  useEffect(() => {
    if (!cycleId || !scheduleJob || !activeScheduleJobStatuses.has(scheduleJob.status) || !windowActive) return;
    let disposed = false;
    let requestInFlight = false;
    const poll = async () => {
      if (disposed || requestInFlight) return;
      requestInFlight = true;
      try {
        const next = await scheduler.get<ScheduleJob>(`/schedule/${cycleId}/jobs/${scheduleJob.job_id}`);
        if (!disposed) setScheduleJob(next);
      } catch {
        // Keep the last durable state visible. A later refresh will surface a
        // service error through the normal page feedback path.
      } finally {
        requestInFlight = false;
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 1000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [cycleId, scheduleJob?.job_id, scheduleJob?.status, windowActive]);
  useEffect(() => {
    const previousStatus = scheduleJobStatusRef.current;
    if (scheduleJob && previousStatus && activeScheduleJobStatuses.has(previousStatus) && !activeScheduleJobStatuses.has(scheduleJob.status)) {
      setScheduleOutcomeHighlight(scheduleJob.job_id);
    }
    scheduleJobStatusRef.current = scheduleJob?.status ?? null;
  }, [scheduleJob]);
  useEffect(() => {
    if (!cycleId || !activeCandidateBatch || !activeCandidateBatchStatuses.has(activeCandidateBatch.status) || !windowActive) return;
    let disposed = false;
    let requestInFlight = false;
    const batchId = activeCandidateBatch.batch_id;
    const poll = async () => {
      if (disposed || requestInFlight) return;
      requestInFlight = true;
      try {
        const next = await scheduler.get<CandidateBatch>(`/schedule/${cycleId}/candidate-batches/${batchId}`);
        if (!disposed) {
          setCandidateBatches((current) => current.map((batch) => batch.batch_id === next.batch_id ? next : batch));
          setSelectedCandidateBatchId((current) => current || next.batch_id);
        }
      } catch {
        // Preserve the last durable batch state. A manual refresh can surface
        // a service error without hiding the already available candidates.
      } finally {
        requestInFlight = false;
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 1000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [activeCandidateBatch?.batch_id, activeCandidateBatch?.status, cycleId, windowActive]);
  useEffect(() => {
    const previous = candidateBatchStatusRef.current;
    if (selectedCandidateBatch && previous?.batchId === selectedCandidateBatch.batch_id && activeCandidateBatchStatuses.has(previous.status) && !activeCandidateBatchStatuses.has(selectedCandidateBatch.status)) {
      setCandidateOutcomeHighlight(selectedCandidateBatch.batch_id);
    }
    candidateBatchStatusRef.current = selectedCandidateBatch
      ? { batchId: selectedCandidateBatch.batch_id, status: selectedCandidateBatch.status }
      : null;
  }, [selectedCandidateBatch]);
  useEffect(() => {
    if (!selectedCandidatePlanId || !selectedCandidateBatch) return;
    const plan = selectedCandidateBatch?.plans.find((item) => item.plan_id === selectedCandidatePlanId);
    if (plan?.status === "succeeded" || plan?.status === "applied") return;
    setSelectedCandidatePlanId(null);
    setCandidatePlanMatrix(null);
    setCandidatePlanMatrixError("");
    candidatePlanRequestRef.current = "";
  }, [selectedCandidateBatch, selectedCandidatePlanId]);
  useEffect(() => {
    if (!scheduleJob || scheduleJob.status !== "succeeded" || scheduleJobReloadedRef.current === scheduleJob.job_id) return;
    scheduleJobReloadedRef.current = scheduleJob.job_id;
    refreshMatrix("读取已完成的自动排班");
  }, [refreshMatrix, scheduleJob]);
  useEffect(() => {
    if (!currentCycle) return;
    setLocalStartDate((current) => current || currentCycle.start_date);
    setLocalEndDate((current) => current || currentCycle.end_date);
    if (!sessionMatchesCycle) {
      setLocalPreview(null);
      setLocalError("");
      setLocalRangeAnchor("");
    }
  }, [currentCycle?.id, currentCycle?.start_date, currentCycle?.end_date, sessionMatchesCycle]);
  useEffect(() => {
    if (!sessionMatchesCycle || restoredSessionCheckedRef.current || !currentVersion) return;
    restoredSessionCheckedRef.current = true;
    const hadPreviewIntent = Boolean(
      session?.candidatePreview
      || session?.adjustPreview
      || session?.localPreview,
    );
    if (!hadPreviewIntent || session?.baseVersionId === currentVersion.version_id) return;
    setSessionPreviewExpired(true);
    setWorkflowResult("班表版本已变化：已保留你刚才查看的候选、局部调整范围和选中位置，但旧预览不能直接应用。请重新预览后再确认。");
  }, [currentVersion, session, sessionMatchesCycle]);
  useEffect(() => {
    if (selectedCell || matrixLocalRange || localSelecting || candidateTarget || candidatePreview || adjustPreview || localPreview) {
      if (restoredDecisionContextClosedRef.current) {
        restoredDecisionContextClosedRef.current = false;
        return;
      }
      setDecisionDrawerOpen(true);
    }
  }, [adjustPreview, candidatePreview, candidateTarget, localPreview, localSelecting, matrixLocalRange, selectedCell]);
  useEffect(() => {
    if (decisionDrawerOpen && !drawerWasOpen.current) {
      window.requestAnimationFrame(() => decisionCloseRef.current?.focus({ preventScroll: true }));
    }
    drawerWasOpen.current = decisionDrawerOpen;
  }, [decisionDrawerOpen]);
  useEffect(() => {
    if (employeeDetailOpen) window.requestAnimationFrame(() => employeeDetailCloseRef.current?.focus({ preventScroll: true }));
  }, [employeeDetailOpen]);
  useEffect(() => {
    if (decisionDrawerOpen) setPublicationDrawerOpen(false);
  }, [decisionDrawerOpen]);
  useEffect(() => {
    const view = pageRef.current?.closest<HTMLElement>('[data-view="schedule"]');
    if (!view) return undefined;
    const retractTemporaryLayers = () => {
      if (view.getAttribute("aria-hidden") !== "true") return;
      setDecisionDrawerOpen(false);
      setPublicationDrawerOpen(false);
      setEmployeeDetailOpen(false);
    };
    const observer = new MutationObserver(retractTemporaryLayers);
    observer.observe(view, { attributes: true, attributeFilter: ["aria-hidden"] });
    return () => observer.disconnect();
  }, []);
  const restoreMatrixDecisionFocus = useCallback(() => {
    const origin = decisionMatrixOriginRef.current;
    window.requestAnimationFrame(() => {
      const cell = origin
        ? document.querySelector<HTMLButtonElement>(`[data-matrix-table="schedule-matrix"] [data-matrix-cell="${origin.rowIndex}:${origin.columnIndex}"]`)
        : null;
      if (cell) {
        cell.focus({ preventScroll: true });
        return;
      }
      decisionToggleRef.current?.focus({ preventScroll: true });
    });
  }, []);
  const rememberMatrixDecisionOrigin = useCallback((cell: MatrixCellClick) => {
    const columnIndex = matrix?.columns
      .filter(([key]) => key !== "row_label")
      .findIndex(([key]) => key === cell.column.key) ?? -1;
    if (columnIndex >= 0) decisionMatrixOriginRef.current = { rowIndex: cell.rowIndex, columnIndex };
  }, [matrix]);
  const closeDecisionDrawer = useCallback(() => {
    setDecisionDrawerOpen(false);
    restoreMatrixDecisionFocus();
  }, [restoreMatrixDecisionFocus]);
  const resetShiftChange = useCallback(() => {
    shiftChangeRequestRef.current += 1;
    setShiftChangeTarget(undefined);
    setShiftChangePreview(null);
    setShiftChangeError("");
    setShiftChangeLoading(false);
    setShiftChangeApplying(false);
  }, []);
  useEffect(() => {
    resetShiftChange();
  }, [selectedCell?.date, selectedCell?.employeeId, selectedCell?.locked, decisionStage, decisionDrawerOpen, resetShiftChange]);
  useEffect(() => {
    if (candidateTarget || candidatePreview || adjustPreview) {
      setDecisionStage("candidate");
    } else if (localSelecting || localPreview) {
      setDecisionStage("local");
    }
  }, [adjustPreview, candidatePreview, candidateTarget, localPreview, localSelecting]);
  const staffingGapRows = useMemo(
    () => preflight.staffing_gaps_by_date_shift_position.filter((row) => rowValue(row, "risk_level") !== "ok" || Number(rowValue(row, "shortage") || 0) > 0),
    [preflight.staffing_gaps_by_date_shift_position],
  );
  const publicationNextAction = publicationStatus
    ? publicationStatus.can_publish
      ? publicationStatus.state === "draft" ? "当前班表尚未确认" : "班表有新变化，需要重新确认"
      : publicationStatus.delivery_summary.pending > 0
        ? `还有 ${publicationStatus.delivery_summary.pending} 位员工的班表尚未通知`
        : publicationStatus.delivery_summary.unconfirmed > 0
          ? `还有 ${publicationStatus.delivery_summary.unconfirmed} 位员工尚未回执`
          : publicationStatus.can_withdraw ? "当前班表已确认，所有员工均已回执" : "先生成班表"
    : "正在读取确认状态";
  const publicationActionLabel = publicationStatus?.can_publish
    ? publicationStatus.state === "draft" ? "确认班表" : "重新确认班表"
    : publicationStatus?.delivery_summary.pending
      ? "记录员工通知"
      : publicationStatus?.delivery_summary.unconfirmed
        ? "记录员工回执"
        : "查看确认记录";
  const openPublicationDrawer = useCallback(() => {
    if (!currentVersion || currentVersion.assignment_count <= 0) {
      onToast("生成班表后才能确认或查看确认记录");
      return;
    }
    setDecisionDrawerOpen(false);
    setPublicationDrawerOpen(true);
  }, [currentVersion, onToast]);
  const shiftFromCellValue = useCallback((value: string): AnyRow | undefined => {
    const cleanValue = cleanShiftCellValue(value);
    if (!cleanValue) return undefined;
    return shifts.find((shift) => {
      const name = rowValue(shift, "name");
      const code = rowValue(shift, "shift_code");
      return cleanValue === name || cleanValue === code;
    });
  }, [shifts]);
  const singleGapTarget = useCallback((targetDate: string): CandidateTarget | null => {
    const gaps = staffingGapRows.filter((row) => rowValue(row, "date") === targetDate && Number(rowValue(row, "shortage") || 0) > 0);
    if (gaps.length !== 1) return null;
    const gap = gaps[0];
    const shiftId = Number(rowValue(gap, "shift_id") || 0);
    if (!shiftId) return null;
    return {
      date: targetDate,
      position_name: rowValue(gap, "position_name"),
      shift_id: shiftId,
      respect_locked: true,
    };
  }, [staffingGapRows]);
  const selectedCellFromClick = useCallback((cell: MatrixCellClick): SelectedScheduleCell | null => {
    if (cell.column.key === "row_label") return null;
    const date = dateFromMatrixCell(cell);
    const employeeId = employeeIdFromMatrixCell(cell);
    if (!date) return null;
    const state = matrixValueState(cell.value);
    const relatedConflicts = conflictRows.filter((row) => isOpenConflict(row) && conflictMatchesCell(row, date, employeeId));
    const requestBlockers = requests.filter((row) => {
      const rowEmployeeId = Number(rowValue(row, "employee_id") || 0);
      return rowValue(row, "request_date") === date && (!employeeId || rowEmployeeId === employeeId) && isBlockingRequest(row);
    });
    const requestHints = employeeId ? requestHintIndex.get(requestHintCellKey(date, employeeId)) ?? [] : [];
    const employeeLabel = cell.column.key.startsWith("employee:") ? cell.column.label : rowValue(cell.row, "row_label");
    return {
      date,
      employeeId,
      employeeLabel,
      rawValue: cell.value,
      shiftLabel: state.shiftLabel,
      locked: state.locked,
      relatedConflicts,
      requestBlockers,
      requestHints,
    };
  }, [conflictRows, requestHintIndex, requests]);

  useEffect(() => {
    const target = pendingLocateRef.current;
    if (!target || !displayedMatrix || !cycleId || target.cycle_id !== cycleId || busy) return;
    const targetIsReadOnly = Boolean(target.read_only || !target.version_is_current);
    if (targetIsReadOnly ? selectedVersionId !== target.version_id : selectedVersionId !== null) return;
    const identity = viewSummary?.request_identity;
    if (!identity || identity.purpose !== "version_check" || identity.cycle_id !== cycleId || identity.version_id !== target.version_id) return;

    const valueColumns = displayedMatrix.columns.filter(([key]) => key !== "row_label");
    let rowIndex = -1;
    let columnIndex = -1;
    if (displayedMatrix.row_axis === "employee") {
      rowIndex = target.employee_id === null ? 0 : displayedMatrix.rows.findIndex((row) => Number(rowValue(row, "_row_employee_id") || 0) === target.employee_id);
      columnIndex = valueColumns.findIndex(([key, label]) => key === `date:${target.date}` || label === target.date);
    } else {
      rowIndex = displayedMatrix.rows.findIndex((row) => (rowValue(row, "_row_date") || rowValue(row, "row_label")) === target.date);
      columnIndex = target.employee_id === null ? 0 : valueColumns.findIndex(([key]) => key === `employee:${target.employee_id}`);
    }

    if (rowIndex < 0 || columnIndex < 0) {
      pendingLocateRef.current = null;
      setHandoffNotice(`已打开 ${target.date} 所在版本，但当前岗位范围内没有可定位的班表单元格。`);
      onHandoffConsumed?.();
      return;
    }

    const [columnKey, columnLabel] = valueColumns[columnIndex];
    const row = displayedMatrix.rows[rowIndex];
    const cell: MatrixCellClick = {
      row,
      column: { key: columnKey, label: columnLabel, readOnly: true },
      value: rowValue(row, columnKey),
      rowIndex,
    };
    if (target.employee_id !== null) {
      setSelectedCell(selectedCellFromClick(cell));
      setDecisionStage("cell");
    }
        setHandoffNotice(`已定位 ${target.date}${target.employee_name ? ` · ${target.employee_name}` : ""}${target.shift_name ? ` · ${target.shift_name}` : ""}；当前显示：${targetIsReadOnly ? "历史版本（只读）" : "当前工作版本"}。`);
    pendingLocateRef.current = null;
    const locateTask = ++locateTaskRef.current;
    let attempts = 0;
    const focusAndEmphasize = () => {
      if (locateTask !== locateTaskRef.current) return;
      const matrixRoot = document.querySelector<HTMLElement>(`[data-matrix-table="schedule-matrix"]`);
      const interactiveCell = matrixRoot?.querySelector<HTMLButtonElement>(`[data-matrix-cell="${rowIndex}:${columnIndex}"]`) || null;
      const readOnlyRow = matrixRoot?.querySelectorAll<HTMLTableRowElement>("tbody tr")[rowIndex];
      const readOnlyCell = readOnlyRow?.children[columnIndex + 1] instanceof HTMLElement ? readOnlyRow.children[columnIndex + 1] as HTMLElement : null;
      const element = interactiveCell || readOnlyCell;
      if (!element && attempts < 12) {
        attempts += 1;
        window.requestAnimationFrame(focusAndEmphasize);
        return;
      }
      if (!element) {
        setHandoffNotice(`已打开 ${target.date} 所在版本，但目标单元格尚未就绪。请在当前日期行继续查看。`);
        onHandoffConsumed?.();
        return;
      }
      element.scrollIntoView({ block: "center", inline: "center", behavior: "auto" });
      if (!interactiveCell) element.tabIndex = -1;
      element.focus({ preventScroll: true });
      locateAnimationRef.current?.cancel();
      locateAnimationRef.current = element.animate(
        [
          { transform: "scale(1)", boxShadow: "0 0 0 0 rgba(105, 65, 198, 0.42)" },
          { transform: "scale(0.985)", boxShadow: "0 0 0 4px rgba(105, 65, 198, 0.22)", offset: 0.45 },
          { transform: "scale(1)", boxShadow: "0 0 0 2px rgba(105, 65, 198, 0.34)" },
        ],
        { duration: 280, easing: "cubic-bezier(0.16, 1, 0.3, 1)" },
      );
      onHandoffConsumed?.();
    };
    focusAndEmphasize();
  }, [busy, cycleId, displayedMatrix, locateIntent, onHandoffConsumed, selectedCellFromClick, selectedVersionId, viewSummary]);

  useEffect(() => () => {
    locateTaskRef.current += 1;
    locateAnimationRef.current?.cancel();
  }, []);

  const matrixCellMeta = useCallback((cell: MatrixCellClick): MatrixCellMeta | undefined => {
    if (cell.column.key === "row_label") return undefined;
    const date = dateFromMatrixCell(cell);
    const employeeId = employeeIdFromMatrixCell(cell);
    if (!date) return undefined;
    const relatedConflicts = conflictRows.filter((row) => isOpenConflict(row) && conflictMatchesCell(row, date, employeeId));
    const requestBlockers = requests.filter((row) => {
      const rowEmployeeId = Number(rowValue(row, "employee_id") || 0);
      return rowValue(row, "request_date") === date && (!employeeId || rowEmployeeId === employeeId) && isBlockingRequest(row);
    });
    const demandHints = showRequestHints && employeeId ? requestHintIndex.get(requestHintCellKey(date, employeeId)) ?? [] : [];
    const rangeSelected = Boolean(
      matrixLocalRange
      && employeeId === matrixLocalRange.employeeId
      && date >= matrixLocalRange.startDate
      && date <= matrixLocalRange.endDate,
    );
    return {
      conflictSeverity: conflictSeverityForRows(relatedConflicts),
      conflictCount: relatedConflicts.length,
      blocked: requestBlockers.length > 0,
      requestLabel: requestBlockers[0] ? requestCellLabel(requestBlockers[0]) : "",
      demandHints,
      selected: selectedCell?.date === date && selectedCell.employeeId === employeeId,
      rangeSelected,
    };
  }, [conflictRows, matrixLocalRange, requestHintIndex, requests, selectedCell, showRequestHints]);
  const requestCandidates = useCallback(async (target: CandidateTarget) => {
    if (!cycleId) {
      onToast("请先选择周期");
      return;
    }
    setDecisionStage("candidate");
    setDecisionDrawerOpen(true);
    setWorkflowResult("");
    setCandidateTarget(target);
    setCandidateResponse(null);
    setCandidatePreview(null);
    setCandidateError("");
    setCandidateForce(false);
    setCandidateForceAllowed(true);
    setAdjustPreview(null);
    setAdjustError("");
    adjustRequestRef.current += 1;
    setAdjustLoading(false);
    setCandidateLoading(true);
    const requestId = ++candidateRequestRef.current;
    try {
      const result = await scheduler.post<AssignmentCandidateResponse>(`/schedule/${cycleId}/candidates`, target);
      if (requestId !== candidateRequestRef.current) return;
      setCandidateResponse(result);
      setCandidatePreview(null);
    } catch (error) {
      if (requestId !== candidateRequestRef.current) return;
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setCandidateError(message);
      notifyFailure(onToast, "候选推荐", error);
    } finally {
      if (requestId === candidateRequestRef.current) setCandidateLoading(false);
    }
  }, [cycleId, onToast]);
  useEffect(() => {
    if (!handoff || !cycleId || handoff.cycle_id !== cycleId) return;
    if (handoff.kind === "locate") {
      pendingLocateRef.current = handoff;
      setLocateIntent((current) => current + 1);
      if (handoff.employee_id && !employeeFilterId) captureMatrixViewAnchor();
      setSelectedVersionId(handoff.read_only || !handoff.version_is_current ? handoff.version_id : null);
      setPositionScope(joinMultiValue(handoff.position_scope));
      setWeekStart(handoff.week_start);
      setEmployeeFilterId(handoff.employee_id);
      setEmployeeDetailOpen(false);
      setVersionDifferenceTarget(!handoff.version_is_current ? handoff : null);
      setVersionResolveError("");
      setVersionResolveOutcome("");
      setSelectedCell(null);
      setDecisionDrawerOpen(false);
      setHandoffNotice(`正在定位 ${handoff.date}${handoff.employee_name ? ` · ${handoff.employee_name}` : ""}${handoff.position_name ? ` · ${handoff.position_name}` : ""}`);
      return;
    }
    if (handoff.kind === "publication") {
      setDecisionDrawerOpen(false);
      setPublicationDrawerOpen(true);
      setHandoffNotice("已打开当前已确认班表的员工通知与回执记录。");
      onHandoffConsumed?.();
      return;
    }
    if (handoff.kind === "candidate") {
      void requestCandidates(handoff.target);
    } else {
      setCandidateTarget(null);
      setCandidateResponse(null);
      setCandidatePreview(null);
      setAdjustPreview(null);
      setLocalStartDate(handoff.start_date);
      setLocalEndDate(handoff.end_date);
      setLocalPositions(handoff.position_name);
      setLocalEmployeeIds([handoff.employee_id]);
      setLocalPreview(null);
      setLocalError("");
      setLocalSelecting(false);
      setDecisionStage("local");
      setDecisionDrawerOpen(true);
      setWorkflowResult("已带入请假影响范围。请先查看重排影响，再决定是否应用。");
    }
    onHandoffConsumed?.();
  }, [captureMatrixViewAnchor, cycleId, employeeFilterId, handoff, onHandoffConsumed, requestCandidates]);
  useEffect(() => {
    versionResolveRequestRef.current += 1;
    setVersionResolveLoading(false);
  }, [currentVersion?.version_id, cycleId, positionScope, selectedVersionId, versionDifferenceTarget?.fingerprint]);
  const resolveExecutionTargetInCurrentVersion = useCallback(async () => {
    const target = versionDifferenceTarget;
    if (!target || !cycleId || !currentCycle || !currentVersion) return;
    const requestId = ++versionResolveRequestRef.current;
    setVersionResolveLoading(true);
    setVersionResolveError("");
    setVersionResolveOutcome("");
    const params = new URLSearchParams({ purpose: "version_check", week_start: target.week_start });
    try {
      const result = await scheduler.get<ScheduleViewSummary>(withPositionScope(`/schedule/${cycleId}/view-summary?${params.toString()}`, target.position_scope));
      if (requestId !== versionResolveRequestRef.current) return;
      const identity = result.request_identity;
      if (
        identity.purpose !== "version_check"
        || identity.cycle_id !== cycleId
        || identity.version_id !== currentVersion.version_id
        || identity.week_start !== target.week_start
        || !samePositionScope(identity.position_scope, target.position_scope)
        || !result.source?.is_current
      ) {
        throw new Error("当前工作版本在重新解析期间发生变化，请重试。 ");
      }
      const exactShift = result.shifts.find((shift) => (
        shift.date === target.date
        && shift.employee_ids.includes(target.employee_id || -1)
        && ((target.shift_id !== null && shift.shift_id === target.shift_id) || (target.shift_code && shift.shift_code === target.shift_code))
      ));
      const sameDayShift = exactShift || result.shifts.find((shift) => shift.date === target.date && shift.employee_ids.includes(target.employee_id || -1));
      const employee = result.employees.find((item) => item.employee_id === target.employee_id);
      const resolvedTarget: ScheduleLocateHandoff = {
        ...target,
        purpose: "version_check",
        week_start: identity.week_start,
        week_end: identity.week_end,
        version_id: identity.version_id || currentVersion.version_id,
        version_is_current: true,
        read_only: false,
        publication_id: identity.publication_id,
        position_scope: [...identity.position_scope],
        fingerprint: identity.fingerprint,
        employee_name: employee?.employee_name || target.employee_name,
        position_name: sameDayShift?.position_name || target.position_name,
        shift_id: sameDayShift?.shift_id ?? null,
        shift_code: sameDayShift?.shift_code || "",
        shift_name: sameDayShift?.shift_name || "",
      };
      pendingLocateRef.current = resolvedTarget;
      setLocateIntent((current) => current + 1);
      setSelectedVersionId(null);
      setWeekStart(identity.week_start);
      setEmployeeFilterId(target.employee_id);
      setPositionScope(joinMultiValue(identity.position_scope));
      setViewSummary(result);
      setVersionDifferenceTarget(null);
      setVersionResolveOutcome(exactShift
        ? "已按当前工作版本重新确认同一员工、日期与班次，接下来可在此处理。"
        : sameDayShift
          ? `执行版本中的 ${target.shift_name || "原班次"} 已变化；已定位当前工作版本同日安排 ${sameDayShift.shift_name}，请先复核再调整。`
          : `执行版本中的 ${target.shift_name || "原班次"} 在当前工作版本已不存在；已定位同一员工与日期，请先复核再调整。`);
      setHandoffNotice(`正在当前工作版本重新定位 ${target.date}${target.employee_name ? ` · ${target.employee_name}` : ""}`);
    } catch (error) {
      if (requestId === versionResolveRequestRef.current) setVersionResolveError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
    } finally {
      if (requestId === versionResolveRequestRef.current) setVersionResolveLoading(false);
    }
  }, [currentCycle, currentVersion, cycleId, versionDifferenceTarget]);
  const locateVersionIssue = useCallback((issue: ScheduleVersionIssue) => {
    const summary = viewSummary;
    const source = summary?.source;
    if (!summary || !source || viewSummaryLoading) return;
    const identity = summary.request_identity;
    const shift = summary.shifts.find((item) => (
      item.date === issue.conflict_date
      && (issue.shift_id === null || item.shift_id === issue.shift_id)
      && (!issue.position_name || item.position_name === issue.position_name)
    )) || summary.shifts.find((item) => item.date === issue.conflict_date && (!issue.position_name || item.position_name === issue.position_name));
    const target: ScheduleLocateHandoff = {
      kind: "locate",
      cycle_id: identity.cycle_id,
      purpose: "version_check",
      week_start: identity.week_start,
      week_end: identity.week_end,
      version_id: source.version_id,
      version_is_current: source.is_current,
      read_only: !source.is_current,
      publication_id: identity.publication_id,
      position_scope: [...identity.position_scope],
      fingerprint: identity.fingerprint,
      date: issue.conflict_date || identity.week_start,
      employee_id: issue.employee_id,
      employee_name: issue.employee_name,
      position_name: issue.position_name || shift?.position_name || "",
      shift_id: issue.shift_id ?? shift?.shift_id ?? null,
      shift_code: shift?.shift_code || "",
      shift_name: shift?.shift_name || "",
    };
    if (target.employee_id && !employeeFilterId) captureMatrixViewAnchor();
    pendingLocateRef.current = target;
    setLocateIntent((current) => current + 1);
    setWeekStart(identity.week_start);
    setEmployeeFilterId(target.employee_id);
    setEmployeeDetailOpen(false);
    setSelectedCell(null);
    setDecisionDrawerOpen(false);
    setHandoffNotice(`正在定位 ${target.date}${target.employee_name ? ` · ${target.employee_name}` : ""}${target.position_name ? ` · ${target.position_name}` : ""}`);
  }, [captureMatrixViewAnchor, employeeFilterId, viewSummary, viewSummaryLoading]);
  const adjustBodyForCandidate = useCallback((candidate: AssignmentCandidate, force: boolean, response = candidateResponse) => {
    if (!response) return null;
    return {
      schedule_date: response.date,
      employee_id: candidate.employee_id,
      shift_id: response.shift_id,
      position_name: response.position_name,
      current_employee_id: response.current_employee_id ?? undefined,
      is_locked: false,
      force,
      reason: `人工调班：${candidate.employee_name} 补位 ${response.shift_name}`,
      operator_name: "desktop",
    };
  }, [candidateResponse]);
  const previewCandidateAdjust = useCallback(async (candidate: AssignmentCandidate, force: boolean, responseOverride?: AssignmentCandidateResponse) => {
    if (!cycleId) return;
    const body = adjustBodyForCandidate(candidate, force, responseOverride);
    if (!body) return;
    const requestId = ++adjustRequestRef.current;
    setDecisionStage("candidate");
    setWorkflowResult("");
    setSessionPreviewExpired(false);
    if (responseOverride) setCandidateResponse(responseOverride);
    setCandidatePreview(candidate);
    setAdjustPreview(null);
    setAdjustError("");
    setAdjustLoading(true);
    try {
      const preview = await scheduler.post<AdjustPreviewDiff>(`/schedule/${cycleId}/adjust/preview`, body);
      if (requestId !== adjustRequestRef.current) return;
      setAdjustPreview(preview);
    } catch (error) {
      if (requestId !== adjustRequestRef.current) return;
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setAdjustError(message);
      notifyFailure(onToast, "调班预览", error);
    } finally {
      if (requestId === adjustRequestRef.current) setAdjustLoading(false);
    }
  }, [adjustBodyForCandidate, cycleId, onToast]);
  const handleCandidateForceChange = useCallback((nextForce: boolean) => {
    if (!candidateForceAllowed) return;
    setCandidateForce(nextForce);
    if (candidatePreview) void previewCandidateAdjust(candidatePreview, nextForce);
  }, [candidateForceAllowed, candidatePreview, previewCandidateAdjust]);
  const applyCandidateAdjust = useCallback(async () => {
    if (!cycleId || !candidatePreview || !adjustPreview) return;
    if (sessionPreviewExpired) {
      onToast("班表版本已变化，旧调班预览不能直接应用；请重新预览。");
      return;
    }
    const adjustBody = adjustBodyForCandidate(candidatePreview, candidateForce);
    if (!adjustBody) return;
    const body = { ...adjustBody, write_guard: adjustPreview.write_guard };
    const confirmed = window.confirm([
      "确认应用这次人工调班预览？",
      ...adjustPreview.changed_cells.slice(0, 3).map(adjustCellText),
      `共 ${adjustPreview.changed_cells.length} 项变化${adjustPreview.changed_cells.length > 3 ? "；完整变化已列在影响预览中" : ""}。`,
      `评分变化：${adjustPreview.score_delta >= 0 ? "+" : ""}${adjustPreview.score_delta}`,
      `新增冲突 ${adjustPreview.new_conflicts.length} 条，减少冲突 ${adjustPreview.resolved_conflicts.length} 条。`,
      candidateForce ? "高风险：本次允许覆盖锁定项。" : "锁定策略：尊重锁定项。",
    ].join("\n"));
    if (!confirmed) return;
    setAdjustApplyLoading(true);
    setAdjustError("");
    try {
      const result = await scheduler.post<{ conflicts: AnyRow[]; scorecard?: ScheduleScorecard }>(`/schedule/${cycleId}/adjust/apply`, body);
      setConflictRows(result.conflicts || []);
      if (result.scorecard) setScorecard(result.scorecard);
      onToast("人工调班已应用");
      await load();
      setWorkflowResult(`人工调班已应用：${candidatePreview.employee_name} 补位 ${candidateResponse?.shift_name || "目标班次"}；预览显示 ${adjustPreview.changed_cells.length} 个变化单元格，新增冲突 ${adjustPreview.new_conflicts.length} 条、减少冲突 ${adjustPreview.resolved_conflicts.length} 条。班表、冲突和检查记录已刷新；下一步请在矩阵复核结果。`);
      setCandidateResponse(null);
      setCandidatePreview(null);
      setCandidateTarget(null);
      setAdjustPreview(null);
      setCandidateForce(false);
      setCandidateForceAllowed(true);
      setSelectedCell(null);
      setDecisionStage("candidate");
      closeDecisionDrawer();
    } catch (error) {
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      if (message.includes("已过期")) setSessionPreviewExpired(true);
      setAdjustError(message);
      notifyFailure(onToast, "应用调班", error);
    } finally {
      setAdjustApplyLoading(false);
    }
  }, [adjustBodyForCandidate, adjustPreview, candidateForce, candidatePreview, candidateResponse?.shift_name, closeDecisionDrawer, cycleId, load, onToast, sessionPreviewExpired]);
  const previewShiftChange = useCallback(async (targetShiftId: number | null) => {
    if (!cycleId || !selectedCell?.employeeId || viewingHistoricalVersion) return;
    if (scheduleJobActive || candidateBatchActive || busy) {
      setShiftChangeTarget(targetShiftId);
      setShiftChangePreview(null);
      setShiftChangeError("当前正在处理班表，请稍后再改班。");
      return;
    }
    if (selectedCell.locked) {
      setShiftChangeTarget(targetShiftId);
      setShiftChangePreview(null);
      setShiftChangeError("当前班次已锁定，请先解除锁定再调整。");
      return;
    }
    const requestId = ++shiftChangeRequestRef.current;
    setShiftChangeTarget(targetShiftId);
    setShiftChangePreview(null);
    setShiftChangeError("");
    setShiftChangeLoading(true);
    try {
      const preview = await scheduler.post<AdjustPreviewDiff>(`/schedule/${cycleId}/adjust/preview`, {
        schedule_date: selectedCell.date,
        employee_id: selectedCell.employeeId,
        shift_id: targetShiftId,
        is_locked: false,
        force: false,
        position_name: "",
        reason: targetShiftId === null ? "人工改为休息" : "人工切换班次",
      });
      if (requestId !== shiftChangeRequestRef.current) return;
      setShiftChangePreview(preview);
    } catch (error) {
      if (requestId !== shiftChangeRequestRef.current) return;
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setShiftChangeError(message);
      notifyFailure(onToast, "切换班次预览", error);
    } finally {
      if (requestId === shiftChangeRequestRef.current) setShiftChangeLoading(false);
    }
  }, [busy, candidateBatchActive, cycleId, onToast, scheduleJobActive, selectedCell, viewingHistoricalVersion]);
  const applyShiftChange = useCallback(async () => {
    if (!cycleId || !selectedCell?.employeeId || shiftChangeTarget === undefined || !shiftChangePreview || shiftChangeApplying) return;
    if (scheduleJobActive || candidateBatchActive || busy) {
      setShiftChangeError("当前正在处理班表，请稍后再改班。");
      return;
    }
    const targetShift = shiftChangeTarget === null
      ? undefined
      : shifts.find((shift) => Number(rowValue(shift, "id") || rowValue(shift, "shift_id") || 0) === shiftChangeTarget);
    const targetName = shiftChangeTarget === null ? "休息" : String(targetShift ? rowValue(targetShift, "name") : "新班次") || "新班次";
    const body = {
      schedule_date: selectedCell.date,
      employee_id: selectedCell.employeeId,
      shift_id: shiftChangeTarget,
      is_locked: false,
      force: false,
      position_name: "",
      reason: shiftChangeTarget === null ? "人工改为休息" : "人工切换班次",
      write_guard: shiftChangePreview.write_guard,
    };
    setShiftChangeApplying(true);
    setShiftChangeError("");
    try {
      const result = await scheduler.post<{ conflicts: AnyRow[]; scorecard?: ScheduleScorecard }>(`/schedule/${cycleId}/adjust/apply`, body);
      setConflictRows(result.conflicts || []);
      if (result.scorecard) setScorecard(result.scorecard);
      await load();
      const conflictNote = shiftChangePreview.new_conflicts.length > 0
        ? `；新增 ${shiftChangePreview.new_conflicts.length} 条冲突，请复核`
        : "";
      onToast(`已将 ${selectedCell.employeeLabel} ${formatDate(selectedCell.date, dateFormat)} 改为${targetName}${conflictNote}`);
      setSelectedCell(null);
      closeDecisionDrawer();
    } catch (error) {
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setShiftChangeError(message);
      setShiftChangePreview(null);
      notifyFailure(onToast, "应用班次调整", error);
    } finally {
      setShiftChangeApplying(false);
    }
  }, [busy, candidateBatchActive, closeDecisionDrawer, cycleId, dateFormat, load, onToast, scheduleJobActive, selectedCell, shiftChangeApplying, shiftChangePreview, shiftChangeTarget, shifts]);
  const localRescheduleBody = useCallback(() => {
    if (!currentCycle) return null;
    const startDate = localStartDate || currentCycle.start_date;
    const endDate = localEndDate || startDate || currentCycle.end_date;
    const range = orderedDateRange(startDate, endDate);
    return {
      date_range: { start_date: range.start, end_date: range.end },
      positions: splitMultiValue(localPositions),
      employee_ids: localEmployeeIds,
      include_locked: localIncludeLocked,
      preserve_manual_adjustments: localPreserveManual,
      objective_mode: localObjectiveMode,
      row_axis: axis,
      column_axis: axis === "date" ? "employee" : "date",
      operator_name: "desktop",
    };
  }, [axis, currentCycle, localEmployeeIds, localEndDate, localIncludeLocked, localObjectiveMode, localPositions, localPreserveManual, localStartDate]);
  const previewLocalReschedule = useCallback(async () => {
    if (!cycleId) {
      onToast("请先选择周期");
      return;
    }
    const body = localRescheduleBody();
    if (!body) return;
    setDecisionStage("local");
    setDecisionDrawerOpen(true);
    setWorkflowResult("");
    setSessionPreviewExpired(false);
    setLocalPreview(null);
    setLocalLoading(true);
    setLocalError("");
    try {
      const preview = await scheduler.post<LocalReschedulePreview>(`/schedule/${cycleId}/local-reschedule/preview`, body);
      setLocalPreview(preview);
      onToast(preview.recommended_apply ? "局部重排预览已生成" : "局部重排预览已生成，系统不建议直接应用");
    } catch (error) {
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setLocalError(message);
      notifyFailure(onToast, "局部重排预览", error);
    } finally {
      setLocalLoading(false);
    }
  }, [cycleId, localRescheduleBody, onToast]);
  const applyLocalReschedule = useCallback(async () => {
    if (!cycleId || !localPreview) return;
    if (sessionPreviewExpired) {
      onToast("班表版本已变化，旧局部重排预览不能直接应用；请重新预览。");
      return;
    }
    const localBody = localRescheduleBody();
    if (!localBody) return;
    const body = { ...localBody, write_guard: localPreview.write_guard };
    const conflictTotal = Number(rowValue(localPreview.conflict_delta, "total") || 0);
    const confirmed = window.confirm([
      "确认应用局部重排预览？",
      `将改动 ${localPreview.changed_cells.length} 个单元格，并保存为一个新的工作版本；不会自动确认班表。`,
      `冲突变化：${conflictTotal >= 0 ? "+" : ""}${conflictTotal}。`,
      localIncludeLocked ? "预览包含锁定项；锁定保护仍然有效，不会被覆盖。" : "本次未包含锁定项。",
      localPreserveManual ? "人工调整会保留。" : "本次不保留人工调整，请重点复核变化单元格。",
      localPreview.recommended_apply ? "预览结果建议应用。" : "预览结果不建议直接应用；如业务上仍需继续，请重点复核后再应用。",
    ].join("\n"));
    if (!confirmed) return;
    setLocalApplyLoading(true);
    setLocalError("");
    try {
      const result = await scheduler.post<{ applied: boolean; applied_count: number; conflicts: AnyRow[]; scorecard?: ScheduleScorecard }>(`/schedule/${cycleId}/local-reschedule/apply`, body);
      setConflictRows(result.conflicts || []);
      if (result.scorecard) setScorecard(result.scorecard);
      onToast(result.applied ? `局部重排已应用 ${result.applied_count} 个单元格` : "局部重排没有可应用变化");
      await load();
      setLocalPreview(null);
      setLocalSelecting(false);
      setLocalRangeAnchor("");
      setMatrixLocalRange(null);
      setWorkflowResult(result.applied
        ? `局部重排已应用 ${result.applied_count} 个单元格；冲突变化 ${conflictTotal >= 0 ? "+" : ""}${conflictTotal}。班表、冲突和检查记录已刷新；下一步请在矩阵复核结果。`
        : "局部重排没有可应用变化，班表未写入。请调整范围或目标后重新预览。",
      );
      setDecisionStage("local");
      if (result.applied) closeDecisionDrawer();
    } catch (error) {
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      if (message.includes("已过期")) setSessionPreviewExpired(true);
      setLocalError(message);
      notifyFailure(onToast, "应用局部重排", error);
    } finally {
      setLocalApplyLoading(false);
    }
  }, [closeDecisionDrawer, cycleId, load, localIncludeLocked, localPreserveManual, localPreview, localRescheduleBody, onToast, sessionPreviewExpired]);
  const clearLocalSelection = useCallback(() => {
    setLocalEmployeeIds([]);
    setLocalRangeAnchor("");
    setMatrixLocalRange(null);
    if (currentCycle) {
      setLocalStartDate(currentCycle.start_date);
      setLocalEndDate(currentCycle.end_date);
    }
    setLocalPreview(null);
    setLocalError("");
    setWorkflowResult("");
  }, [currentCycle]);
  const clearCandidatePreview = useCallback(() => {
    adjustRequestRef.current += 1;
    setCandidatePreview(null);
    setAdjustPreview(null);
    setAdjustError("");
    setAdjustLoading(false);
    setWorkflowResult("");
  }, []);
  const closeCandidateWorkflow = useCallback(() => {
    candidateRequestRef.current += 1;
    adjustRequestRef.current += 1;
    setCandidateTarget(null);
    setCandidateResponse(null);
    setCandidatePreview(null);
    setCandidateError("");
    setCandidateForce(false);
    setCandidateForceAllowed(true);
    setAdjustPreview(null);
    setAdjustError("");
    setCandidateLoading(false);
    setAdjustLoading(false);
    setWorkflowResult("");
    setDecisionStage("cell");
  }, []);
  const clearAdjustmentRequestWorkflow = useCallback(() => {
    adjustmentRequestsLoadRef.current += 1;
    adjustmentRequestActionRef.current += 1;
    setAdjustmentRequests([]);
    setSelectedAdjustmentRequest(null);
    setAdjustmentRequestsLoading(false);
    setAdjustmentRequestsError("");
    setAdjustmentRequestPreview(null);
    setAdjustmentRequestPreviewLoading(false);
    setAdjustmentRequestApplyLoading(false);
    setAdjustmentRequestDecisionLoading(false);
    setAdjustmentRequestError("");
    setAdjustmentRequestResult("");
  }, []);
  const loadRelatedAdjustmentRequests = useCallback(async (cell: SelectedScheduleCell) => {
    const requestId = ++adjustmentRequestsLoadRef.current;
    setAdjustmentRequests([]);
    setSelectedAdjustmentRequest(null);
    setAdjustmentRequestPreview(null);
    setAdjustmentRequestError("");
    setAdjustmentRequestResult("");
    setAdjustmentRequestsError("");
    if (!cycleId || !cell.employeeId || viewingHistoricalVersion) {
      setAdjustmentRequestsLoading(false);
      return;
    }
    setAdjustmentRequestsLoading(true);
    const query = new URLSearchParams({
      schedule_date: cell.date,
      employee_id: String(cell.employeeId),
    });
    try {
      const rows = await scheduler.get<ScheduleAdjustmentRequest[]>(`/schedule/${cycleId}/adjustment-requests?${query.toString()}`);
      if (requestId !== adjustmentRequestsLoadRef.current) return;
      const visibleRows = rows.filter((item) => item.status === "recorded" || item.status === "expired");
      setAdjustmentRequests(visibleRows);
      setSelectedAdjustmentRequest(visibleRows.find((item) => item.status === "recorded") || visibleRows[0] || null);
    } catch (error) {
      if (requestId !== adjustmentRequestsLoadRef.current) return;
      setAdjustmentRequestsError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
    } finally {
      if (requestId === adjustmentRequestsLoadRef.current) setAdjustmentRequestsLoading(false);
    }
  }, [cycleId, viewingHistoricalVersion]);
  useEffect(() => {
    if (!selectedCell) {
      clearAdjustmentRequestWorkflow();
      return;
    }
    void loadRelatedAdjustmentRequests(selectedCell);
  }, [clearAdjustmentRequestWorkflow, loadRelatedAdjustmentRequests, selectedCell?.date, selectedCell?.employeeId]);
  const closeLocalWorkflow = useCallback(() => {
    setLocalSelecting(false);
    clearLocalSelection();
    setDecisionStage("cell");
  }, [clearLocalSelection]);
  const handleMatrixRangeSelect = useCallback(({ start, end }: MatrixCellRangeSelection) => {
    const startDate = dateFromMatrixCell(start);
    const endDate = dateFromMatrixCell(end);
    const startEmployeeId = employeeIdFromMatrixCell(start);
    const endEmployeeId = employeeIdFromMatrixCell(end);
    if (!startDate || !endDate || !startEmployeeId || startEmployeeId !== endEmployeeId) return;
    const range = orderedDateRange(startDate, endDate);
    const employeeLabel = start.column.key.startsWith("employee:") ? start.column.label : rowValue(start.row, "row_label");
    rememberMatrixDecisionOrigin(start);
    closeCandidateWorkflow();
    setLocalStartDate(range.start);
    setLocalEndDate(range.end);
    setLocalEmployeeIds([startEmployeeId]);
    setLocalSelecting(false);
    setLocalRangeAnchor("");
    setMatrixLocalRange({ employeeId: startEmployeeId, employeeLabel, startDate: range.start, endDate: range.end });
    setLocalPreview(null);
    setLocalError("");
    setWorkflowResult("");
    setSelectedCell(null);
    setDecisionStage("local");
    setDecisionDrawerOpen(true);
  }, [closeCandidateWorkflow, rememberMatrixDecisionOrigin]);
  const handleMatrixShiftDrop = useCallback(async ({ source, target }: MatrixShiftDrop) => {
    if (!cycleId || shiftDragDisabledReason) {
      onToast(shiftDragDisabledReason || "请先选择周期");
      return;
    }
    const sourceCell = selectedCellFromClick(source);
    const targetEmployeeId = employeeIdFromMatrixCell(target);
    const targetDate = dateFromMatrixCell(target);
    if (!sourceCell?.employeeId || !sourceCell.shiftLabel || sourceCell.locked || !targetEmployeeId || !targetDate) {
      onToast(sourceCell?.locked ? "锁定班次不能通过拖动改派" : "该拖动缺少可用的班次、日期或员工信息");
      return;
    }
    const targetPayload: CandidateTarget = {
      date: targetDate,
      current_employee_id: sourceCell.employeeId,
      respect_locked: true,
    };
    rememberMatrixDecisionOrigin(source);
    setSelectedCell(sourceCell);
    setDecisionStage("candidate");
    setDecisionDrawerOpen(true);
    setWorkflowResult("");
    setCandidateTarget(targetPayload);
    setCandidateResponse(null);
    setCandidatePreview(null);
    setCandidateError("");
    setCandidateForce(false);
    setCandidateForceAllowed(false);
    setAdjustPreview(null);
    setAdjustError("");
    adjustRequestRef.current += 1;
    setAdjustLoading(false);
    const requestId = ++candidateRequestRef.current;
    setCandidateLoading(true);
    try {
      const response = await scheduler.post<AssignmentCandidateResponse>(`/schedule/${cycleId}/candidates`, targetPayload);
      if (requestId !== candidateRequestRef.current) return;
      setCandidateResponse(response);
      setCandidateLoading(false);
      const droppedEmployee = response.candidates.find((candidate) => candidate.employee_id === targetEmployeeId);
      if (!droppedEmployee) {
        setCandidateError("服务端没有返回该目标员工；班表未改动，请重新选择目标。");
        return;
      }
      setCandidatePreview(droppedEmployee);
      if (droppedEmployee.candidate_status === "unavailable") {
        const reason = droppedEmployee.risks[0] || droppedEmployee.would_create_conflicts[0] || "服务端判定该员工不能接此班次";
        setAdjustError(`${droppedEmployee.employee_name} 不能接这个班次：${reason}`);
        onToast("目标员工不可用，班表未改动");
        return;
      }
      await previewCandidateAdjust(droppedEmployee, false, response);
    } catch (error) {
      if (requestId !== candidateRequestRef.current) return;
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setCandidateError(message);
      notifyFailure(onToast, "拖动调班预览", error);
    } finally {
      if (requestId === candidateRequestRef.current) setCandidateLoading(false);
    }
  }, [cycleId, onToast, previewCandidateAdjust, rememberMatrixDecisionOrigin, selectedCellFromClick, shiftDragDisabledReason]);
  const handleLocalSelectionCell = useCallback((cell: MatrixCellClick) => {
    setDecisionStage("local");
    setWorkflowResult("");
    setMatrixLocalRange(null);
    const selectedDate = dateFromMatrixCell(cell);
    if (selectedDate) {
      if (!localRangeAnchor) {
        setLocalRangeAnchor(selectedDate);
        setLocalStartDate(selectedDate);
        setLocalEndDate(selectedDate);
      } else {
        const range = orderedDateRange(localRangeAnchor, selectedDate);
        setLocalStartDate(range.start);
        setLocalEndDate(range.end);
        setLocalRangeAnchor("");
      }
    }
    const employeeId = employeeIdFromMatrixCell(cell);
    if (employeeId) {
      setLocalEmployeeIds((current) => current.includes(employeeId) ? current.filter((item) => item !== employeeId) : [...current, employeeId]);
    }
    setLocalPreview(null);
  }, [localRangeAnchor]);
  const requestCandidatesForSelectedCell = useCallback(() => {
    if (!selectedCell) return;
    setDecisionStage("candidate");
    setWorkflowResult("");
    const shift = shiftFromCellValue(selectedCell.rawValue);
    if (shift) {
      const shiftId = Number(rowValue(shift, "id") || 0);
      if (!shiftId) return;
      void requestCandidates({
        date: selectedCell.date,
        shift_id: shiftId,
        shift_code: rowValue(shift, "shift_code"),
        position_name: rowValue(shift, "position_name"),
        current_employee_id: selectedCell.employeeId || undefined,
        respect_locked: true,
      });
      return;
    }
    const inferred = singleGapTarget(selectedCell.date);
    if (inferred) {
      void requestCandidates(inferred);
      return;
    }
    setCandidateTarget({ date: selectedCell.date, respect_locked: true });
    setCandidateResponse(null);
    setCandidatePreview(null);
    setCandidateError("该空单元格无法唯一确定岗位和班次，请从供需缺口或冲突行发起推荐。");
  }, [requestCandidates, selectedCell, shiftFromCellValue, singleGapTarget]);
  const selectAdjustmentRequest = useCallback((request: ScheduleAdjustmentRequest) => {
    adjustmentRequestActionRef.current += 1;
    setSelectedAdjustmentRequest(request);
    setAdjustmentRequestPreview(null);
    setAdjustmentRequestError("");
    setAdjustmentRequestResult("");
  }, []);
  const previewAdjustmentRequest = useCallback(async (request: ScheduleAdjustmentRequest) => {
    if (!cycleId) return;
    selectAdjustmentRequest(request);
    setDecisionStage("request");
    if (!request.can_preview || request.is_expired) {
      setAdjustmentRequestError("班表已变化，请重新查看；这条登记没有改动班表，只能回看。");
      return;
    }
    const actionId = ++adjustmentRequestActionRef.current;
    setAdjustmentRequestPreviewLoading(true);
    setAdjustmentRequestError("");
    setAdjustmentRequestResult("");
    try {
      const preview = await scheduler.post<ScheduleAdjustmentRequestPreview>(`/schedule/${cycleId}/adjustment-requests/${request.request_id}/preview`);
      if (actionId !== adjustmentRequestActionRef.current) return;
      setSelectedAdjustmentRequest(preview.request);
      setAdjustmentRequestPreview(preview);
    } catch (error) {
      if (actionId !== adjustmentRequestActionRef.current) return;
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setAdjustmentRequestError(message);
      try {
        const refreshed = await scheduler.get<ScheduleAdjustmentRequest>(`/schedule/${cycleId}/adjustment-requests/${request.request_id}`);
        if (actionId === adjustmentRequestActionRef.current) setSelectedAdjustmentRequest(refreshed);
      } catch {
        // Keep the original request identity beside the server error.
      }
    } finally {
      if (actionId === adjustmentRequestActionRef.current) setAdjustmentRequestPreviewLoading(false);
    }
  }, [cycleId, selectAdjustmentRequest]);
  const returnFromAdjustmentRequest = useCallback(() => {
    adjustmentRequestActionRef.current += 1;
    setAdjustmentRequestPreview(null);
    setAdjustmentRequestPreviewLoading(false);
    setAdjustmentRequestError("");
    setAdjustmentRequestResult("");
    setDecisionStage("cell");
  }, []);
  const decideAdjustmentRequest = useCallback(async (action: "not_adopted" | "cancelled") => {
    if (!cycleId || !selectedAdjustmentRequest) return;
    const actionId = ++adjustmentRequestActionRef.current;
    setAdjustmentRequestDecisionLoading(true);
    setAdjustmentRequestError("");
    try {
      const result = await scheduler.post<ScheduleAdjustmentRequestDecisionResult>(`/schedule/${cycleId}/adjustment-requests/${selectedAdjustmentRequest.request_id}/decision`, { action });
      if (actionId !== adjustmentRequestActionRef.current) return;
      setSelectedAdjustmentRequest(result.request);
      setAdjustmentRequests((current) => current.filter((item) => item.request_id !== result.request.request_id));
      setAdjustmentRequestPreview(null);
      setAdjustmentRequestResult(action === "not_adopted" ? "已标记为暂不采用；班表没有改动。" : "登记已取消；班表没有改动。");
    } catch (error) {
      if (actionId !== adjustmentRequestActionRef.current) return;
      setAdjustmentRequestError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
      notifyFailure(onToast, action === "not_adopted" ? "暂不采用" : "取消登记", error);
    } finally {
      if (actionId === adjustmentRequestActionRef.current) setAdjustmentRequestDecisionLoading(false);
    }
  }, [cycleId, onToast, selectedAdjustmentRequest]);
  const applyAdjustmentRequest = useCallback(async () => {
    if (!cycleId || !selectedAdjustmentRequest || !adjustmentRequestPreview?.can_apply) return;
    const confirmed = window.confirm(`确认应用“${adjustmentRequestSentence(selectedAdjustmentRequest)}”？\n\n将改动 ${adjustmentRequestPreview.summary.changed_assignment_count} 处班次并创建一个新工作版本；不会自动确认班表。`);
    if (!confirmed) return;
    const actionId = ++adjustmentRequestActionRef.current;
    setAdjustmentRequestApplyLoading(true);
    setAdjustmentRequestError("");
    try {
      const result = await scheduler.post<ScheduleAdjustmentRequestApplyResult>(`/schedule/${cycleId}/adjustment-requests/${selectedAdjustmentRequest.request_id}/apply`, {
        preview_fingerprint: adjustmentRequestPreview.preview_fingerprint,
      });
      if (actionId !== adjustmentRequestActionRef.current) return;
      setPublicationStatus(result.publication_status);
      setAdjustmentRequestResult(result.next_action);
      onToast(`调整已保存为工作版本 ${result.version.version_id}；请检查后重新确认`);
      await load();
      if (actionId !== adjustmentRequestActionRef.current) return;
      setSelectedCell(null);
      clearAdjustmentRequestWorkflow();
      setDecisionStage("cell");
      closeDecisionDrawer();
    } catch (error) {
      if (actionId !== adjustmentRequestActionRef.current) return;
      setAdjustmentRequestError(confirmationLanguage(error instanceof Error ? error.message : String(error)));
      setAdjustmentRequestPreview(null);
      notifyFailure(onToast, "应用补班/换班调整", error);
    } finally {
      if (actionId === adjustmentRequestActionRef.current) setAdjustmentRequestApplyLoading(false);
    }
  }, [adjustmentRequestPreview, clearAdjustmentRequestWorkflow, closeDecisionDrawer, cycleId, load, onToast, selectedAdjustmentRequest]);
  const handleMatrixSelectionClick = useCallback((cell: MatrixCellClick) => {
    if (localSelecting) {
      handleLocalSelectionCell(cell);
      return;
    }
    if (cell.column.key === "row_label") return;
    rememberMatrixDecisionOrigin(cell);
    closeCandidateWorkflow();
    clearAdjustmentRequestWorkflow();
    setEmployeeDetailOpen(false);
    const nextSelectedCell = selectedCellFromClick(cell);
    if (nextSelectedCell) {
      setSelectedCell(nextSelectedCell);
      setLockResult("");
    }
    setDecisionStage("cell");
  }, [clearAdjustmentRequestWorkflow, closeCandidateWorkflow, handleLocalSelectionCell, localSelecting, rememberMatrixDecisionOrigin, selectedCellFromClick]);
  const applyLockChange = useCallback(async (isLocked: boolean, options?: { keepDrawerOpen?: boolean; skipConfirm?: boolean }) => {
    if (!cycleId || !selectedCell || !selectedCell.employeeId) return;
    if (viewingHistoricalVersion) {
      onToast("历史版本只读，请回到当前版本后再锁定或解锁");
      return;
    }
    if (candidateBatchActive) {
      onToast("候选方案正在顺序生成；完成、被中断或过期后才能锁定或解锁当前班表。");
      return;
    }
    if (!selectedCell.shiftLabel) {
      onToast("请先指定班次后再锁定。");
      return;
    }
    const action = isLocked ? "锁定" : "解锁";
    const confirmed = options?.skipConfirm ? true : window.confirm(`确认${action} ${selectedCell.employeeLabel} 在 ${selectedCell.date} 的班次？\n${isLocked ? "锁定后，改班和局部重排会避开该班次。" : "解锁后，该班次可以再次调整。"}操作会生成一个新的工作版本，不会自动确认班表。`);
    if (!confirmed) return;
    setLockLoading(true);
    setLockResult("");
    try {
      const result = await scheduler.post<{ conflicts: AnyRow[] }>(`/schedule/${cycleId}/lock`, {
        schedule_date: selectedCell.date,
        employee_id: selectedCell.employeeId,
        is_locked: isLocked,
        reason: `${action}单元格`,
        operator_name: "desktop",
      });
      setConflictRows(result.conflicts || []);
      onToast(`${action}已完成`);
      await load();
      setSelectedCell((current) => current ? { ...current, locked: isLocked } : current);
      setLockResult(`${action}已完成；当前单元格状态、冲突和检查记录已刷新。`);
      if (!options?.keepDrawerOpen) closeDecisionDrawer();
    } catch (error) {
      notifyFailure(onToast, action, error);
    } finally {
      setLockLoading(false);
    }
  }, [candidateBatchActive, closeDecisionDrawer, cycleId, load, onToast, selectedCell, viewingHistoricalVersion]);

  const currentVersionId = currentVersion?.version_id ?? null;
  // A baseline snapshot with no assignments is only an empty protection
  // artifact, not a working schedule or selectable history version.
  const timelineVersions = useMemo(() => {
    const visible = versions.filter((version) => !(version.created_by_action === "baseline" && version.assignment_count === 0));
    const current = visible.find((version) => version.is_current);
    return current ? [current, ...visible.filter((version) => !version.is_current)] : visible;
  }, [versions]);
  const rollbackVersionId = selectedVersionId || compareVersionId;
  const rollbackVersion = rollbackVersionId
    ? versions.find((version) => version.version_id === rollbackVersionId) || null
    : null;
  const selectVersion = useCallback((nextId: number | null) => {
    setSelectedVersionId(nextId);
    setCompareVersionId(nextId);
    setVersionCompare(null);
    setCompareError("");
    setVersionError("");
    setVersionDifferenceTarget(null);
    setVersionResolveError("");
    setVersionResolveOutcome("");
    setPositionScope("");
    setPreflight(EMPTY_PREFLIGHT);
    setPreflightError("");
    setSelectedCell(null);
    closeCandidateWorkflow();
    closeLocalWorkflow();
    setDecisionDrawerOpen(false);
    setMatrixLocalRange(null);
  }, [closeCandidateWorkflow, closeLocalWorkflow]);
  const compareVersionWithCurrent = useCallback(async (leftVersionId: number, notify = false) => {
    if (!cycleId || !currentVersionId || leftVersionId === currentVersionId) return;
    const requestId = ++compareRequestRef.current;
    setCompareBusy(true);
    setCompareError("");
    try {
      const result = await scheduler.post<VersionCompareResult>(`/schedule/${cycleId}/versions/compare`, {
        left_version_id: leftVersionId,
        right_version_id: currentVersionId,
      });
      if (requestId !== compareRequestRef.current) return;
      setVersionCompare(result);
    } catch (error) {
      if (requestId !== compareRequestRef.current) return;
      setVersionCompare(null);
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setCompareError(message);
      if (notify) notifyFailure(onToast, "版本对比", error);
    } finally {
      if (requestId === compareRequestRef.current) setCompareBusy(false);
    }
  }, [currentVersionId, cycleId, onToast]);
  useEffect(() => {
    setVersionCompare(null);
    setCompareError("");
    if (!cycleId || !currentVersionId || !selectedVersionId || selectedVersionId === currentVersionId) {
      compareRequestRef.current += 1;
      setCompareBusy(false);
      return;
    }
    void compareVersionWithCurrent(selectedVersionId);
    return () => { compareRequestRef.current += 1; };
  }, [compareVersionWithCurrent, currentVersionId, cycleId, selectedVersionId]);
  const retryVersionCompare = useCallback(() => {
    const leftVersionId = selectedVersionId || compareVersionId;
    if (!leftVersionId) return;
    void compareVersionWithCurrent(leftVersionId, true);
  }, [compareVersionId, compareVersionWithCurrent, selectedVersionId]);
  const rollbackSelectedVersion = useCallback(async () => {
    if (!cycleId || !rollbackVersionId || !rollbackVersion) return;
    const confirmed = window.confirm(`确认恢复“${rollbackVersion.version_name}”？\n系统会以它为基础创建一个新版本，不会覆盖或删除历史。\n恢复完成后，当前班表会切换到这个新版本。`);
    if (!confirmed) return;
    setVersionBusy(true);
    setVersionError("");
    try {
      await scheduler.post(`/schedule/${cycleId}/versions/${rollbackVersionId}/rollback`, {
        operator_name: "desktop",
      });
      onToast("已恢复并创建新版本");
      setSelectedVersionId(null);
      setCompareVersionId(null);
      setVersionCompare(null);
      setCompareError("");
      await load(null);
    } catch (error) {
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setVersionError(message);
      notifyFailure(onToast, "恢复历史版本", error);
    } finally {
      setVersionBusy(false);
    }
  }, [cycleId, load, onToast, rollbackVersion, rollbackVersionId]);
  async function runSchedule() {
    if (!cycleId) {
      onToast("请先选择周期");
      return;
    }
    if (viewingHistoricalVersion) {
      onToast("历史版本只读，请回到当前版本后再自动排班");
      return;
    }
    if (!positionScopeNames.length) {
      onToast("请至少选择一个本次排班岗位");
      return;
    }
    if (preflight.blocking_issues.length) {
      onToast(`先处理排班输入问题：${preflight.blocking_issues[0]?.title || "请查看页面提示"}`);
      return;
    }
    if (scheduleJobActive) {
      onToast("当前已有自动排班任务，请先查看进度或取消。");
      return;
    }
    if (candidateBatchActive) {
      onToast("候选方案正在顺序生成；完成、被中断或过期后才能启动自动排班。");
      return;
    }
    const profileLabel = schedulePerformanceProfileLabel(scheduleJobPerformanceProfile);
    const strategyLabel = staffingStrategyLabel(scheduleJobStaffingStrategy);
    try {
      const result = await scheduler.post<ScheduleJob>(`/schedule/${cycleId}/jobs`, {
        performance_profile: scheduleJobPerformanceProfile,
        staffing_strategy: scheduleJobStaffingStrategy,
        position_scope: positionScopeNames,
      });
      scheduleJobReloadedRef.current = "";
      setScheduleJob(result);
      onToast(`已按「电脑资源：${profileLabel} · 人员安排：${strategyLabel}」开始后台自动排班；可继续浏览其他页面。`);
    } catch (error) {
      notifyFailure(onToast, "自动排班", error);
    }
  }
  async function cancelScheduleJob() {
    if (!cycleId || !scheduleJob || !activeScheduleJobStatuses.has(scheduleJob.status)) return;
    const confirmed = window.confirm("确认取消本次自动排班？\n已经计算但尚未写入的结果会被丢弃，当前班表不会改变。");
    if (!confirmed) return;
    try {
      const result = await scheduler.post<ScheduleJob>(`/schedule/${cycleId}/jobs/${scheduleJob.job_id}/cancel`);
      setScheduleJob(result);
      onToast("正在取消自动排班；当前班表保持不变。");
    } catch (error) {
      notifyFailure(onToast, "取消自动排班", error);
    }
  }
  async function startCandidateBatch() {
    if (!cycleId) {
      onToast("请先选择周期");
      return;
    }
    if (viewingHistoricalVersion) {
      onToast("历史版本只读，请回到当前版本后再生成候选方案");
      return;
    }
    if (!positionScopeNames.length) {
      onToast("请至少选择一个本次排班岗位");
      return;
    }
    if (preflight.blocking_issues.length) {
      onToast(`先处理排班输入问题：${preflight.blocking_issues[0]?.title || "请查看页面提示"}`);
      return;
    }
    if (scheduleJobActive) {
      onToast("自动排班正在计算；完成或取消后才能生成候选方案。");
      return;
    }
    if (candidateBatchActive) {
      onToast("当前已有候选批次正在顺序生成。");
      return;
    }
    const profileLabel = schedulePerformanceProfileLabel(scheduleJobPerformanceProfile);
    const strategyLabel = staffingStrategyLabel(scheduleJobStaffingStrategy);
    try {
      const result = await scheduler.post<CandidateBatch>(`/schedule/${cycleId}/candidate-batches`, {
        performance_profile: scheduleJobPerformanceProfile,
        staffing_strategy: scheduleJobStaffingStrategy,
        position_scope: positionScopeNames,
      });
      setCandidateBatches((current) => [result, ...current.filter((batch) => batch.batch_id !== result.batch_id)]);
      setSelectedCandidateBatchId(result.batch_id);
      setSelectedCandidatePlanId(null);
      setReviewSection("candidates");
      setCandidatePlanMatrix(null);
      setCandidatePlanMatrixError("");
      setCandidatePlanApplyError("");
      setCandidatePlanApplyResult("");
      candidatePlanRequestRef.current = "";
      onToast(`已按「电脑资源：${profileLabel} · 人员安排：${strategyLabel}」顺序生成覆盖、精简用工、公平和偏好四份候选；当前班表保持不变。`);
    } catch (error) {
      notifyFailure(onToast, "生成候选方案", error);
    }
  }
  async function refreshCandidateBatch() {
    if (!cycleId || !selectedCandidateBatchId) return;
    try {
      const next = await scheduler.get<CandidateBatch>(`/schedule/${cycleId}/candidate-batches/${selectedCandidateBatchId}`);
      setCandidateBatches((current) => current.some((batch) => batch.batch_id === next.batch_id)
        ? current.map((batch) => batch.batch_id === next.batch_id ? next : batch)
        : [next, ...current],
      );
    } catch (error) {
      notifyFailure(onToast, "刷新候选方案", error);
    }
  }
  async function cancelCandidateBatch() {
    if (!cycleId || !selectedCandidateBatch || !activeCandidateBatchStatuses.has(selectedCandidateBatch.status)) return;
    const confirmed = window.confirm("确认取消本次候选生成？\n已经完成的候选会保留，未完成部分不会写入当前班表。");
    if (!confirmed) return;
    try {
      const result = await scheduler.post<CandidateBatch>(`/schedule/${cycleId}/candidate-batches/${selectedCandidateBatch.batch_id}/cancel`);
      setCandidateBatches((current) => current.map((batch) => batch.batch_id === result.batch_id ? result : batch));
      onToast("正在取消候选生成；当前班表保持不变，已完成候选会保留。");
    } catch (error) {
      notifyFailure(onToast, "取消候选生成", error);
    }
  }
  async function selectCandidateBatch(batchId: string) {
    if (!cycleId || !batchId) return;
    setSelectedCandidateBatchId(batchId);
    setSelectedCandidatePlanId(null);
    setCandidatePlanMatrix(null);
    setCandidatePlanMatrixError("");
    setCandidatePlanApplyError("");
    setCandidatePlanApplyResult("");
    candidatePlanRequestRef.current = "";
    try {
      const next = await scheduler.get<CandidateBatch>(`/schedule/${cycleId}/candidate-batches/${batchId}`);
      setCandidateBatches((current) => current.some((batch) => batch.batch_id === next.batch_id)
        ? current.map((batch) => batch.batch_id === next.batch_id ? next : batch)
        : [next, ...current],
      );
    } catch (error) {
      notifyFailure(onToast, "读取候选批次", error);
    }
  }
  async function selectCandidatePlan(plan: CandidatePlan) {
    if (!cycleId || !selectedCandidateBatch || (plan.status !== "succeeded" && plan.status !== "applied")) return;
    const requestKey = selectedCandidateBatch.batch_id + ":" + plan.plan_id;
    candidatePlanRequestRef.current = requestKey;
    setSelectedCandidatePlanId(plan.plan_id);
    setCandidatePlanMatrix(null);
    setCandidatePlanMatrixError("");
    setCandidatePlanApplyError("");
    setCandidatePlanApplyResult("");
    setCandidatePlanMatrixLoading(true);
    try {
      const next = await scheduler.get<MatrixResponse>(
        `/schedule/${cycleId}/candidate-batches/${selectedCandidateBatch.batch_id}/plans/${plan.plan_id}/matrix?row_axis=date&column_axis=employee`,
      );
      if (candidatePlanRequestRef.current === requestKey) setCandidatePlanMatrix(next);
    } catch (error) {
      if (candidatePlanRequestRef.current === requestKey) {
        const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
        setCandidatePlanMatrixError(message);
        notifyFailure(onToast, "读取候选班表", error);
      }
    } finally {
      if (candidatePlanRequestRef.current === requestKey) setCandidatePlanMatrixLoading(false);
    }
  }
  async function applyCandidatePlan() {
    if (!cycleId || !selectedCandidateBatch || !selectedCandidatePlan || selectedCandidatePlan.status !== "succeeded") return;
    if (candidatePlanApplyResult) return;
    const profileLabel = candidatePlanProfileLabel(selectedCandidatePlan.profile);
    const confirmed = window.confirm([
      "确认应用“" + profileLabel + "”候选方案？",
      "应用前会核对当前班表是否仍与候选所依据的班表一致；若期间已有改动，将无法应用。",
      "应用后会写入当前班表并生成一个新的工作版本；不会自动确认班表。",
      "已有的锁定、排后检查、公平和检查记录会继续保留。",
    ].join("\n"));
    if (!confirmed) return;
    setCandidatePlanApplyLoading(true);
    setCandidatePlanApplyError("");
    try {
      const result = await scheduler.post<CandidatePlanApplyResult>(
        `/schedule/${cycleId}/candidate-batches/${selectedCandidateBatch.batch_id}/plans/${selectedCandidatePlan.plan_id}/apply`,
        {
          operator_name: "desktop",
          note: "应用候选方案：" + profileLabel,
        },
      );
      if (result.batch) {
        setCandidateBatches((current) => current.some((batch) => batch.batch_id === result.batch?.batch_id)
          ? current.map((batch) => batch.batch_id === result.batch?.batch_id ? result.batch as CandidateBatch : batch)
          : [result.batch as CandidateBatch, ...current],
        );
      }
      if (result.conflicts) setConflictRows(result.conflicts);
      if (result.scorecard) setScorecard(result.scorecard);
      setSelectedVersionId(null);
      const versionName = result.version?.version_name || (typeof result.version_id === "number" ? "#" + result.version_id : "新的工作版本");
      setCandidatePlanApplyResult("已应用" + profileLabel + "候选；当前班表、检查记录和版本已刷新（" + versionName + "）。");
      onToast("候选方案已应用，并生成一个新的工作版本");
      try {
        await load();
      } catch (refreshError) {
        notifyFailure(onToast, "刷新已应用的候选结果", refreshError);
      }
    } catch (error) {
      const message = confirmationLanguage(error instanceof Error ? error.message : String(error));
      setCandidatePlanApplyError(message);
      notifyFailure(onToast, "应用候选方案", error);
    } finally {
      setCandidatePlanApplyLoading(false);
    }
  }
  const strongConflictCount = conflictRows.filter((row) => isOpenConflict(row) && rowValue(row, "severity") === "error").length;
  const workflowUnavailableReason = shiftDragDisabledReason;
  const rollbackDisabledReason = !cycleId
    ? "请先选择周期"
    : candidateBatchActive
      ? "多个方案正在生成；完成、被中断或过期后才能恢复历史版本"
    : versionBusy
      ? "正在恢复历史版本"
      : !viewingHistoricalVersion || !rollbackVersion || (selectedVersion?.created_by_action === "baseline" && selectedVersion.assignment_count === 0)
      ? "请先在历史版本时间线中选择要恢复的版本"
      : "";
  const candidateBatchStartDisabledReason = !cycleId
    ? "请先选择周期"
    : !positionScopeNames.length
      ? "请至少选择一个本次排班岗位"
    : viewingHistoricalVersion
      ? "历史版本只读，请回到当前版本后再生成候选"
      : scheduleJobActive
        ? "自动排班正在计算；完成或取消后才能生成候选"
        : candidateBatchActive
          ? "当前已有候选批次正在顺序生成"
          : busy
            ? "正在读取或更新班表"
            : preflightLoading
              ? "正在检查排班输入"
              : preflight.blocking_issues.length
                ? `先处理排班输入问题：${preflight.blocking_issues[0]?.title || "请查看页面提示"}`
                : "";
  const scheduleStartDisabledReason = !cycleId
    ? "请先选择周期"
    : !positionScopeNames.length
      ? "请至少选择一个本次排班岗位"
      : viewingHistoricalVersion
        ? "历史版本只读"
        : scheduleJobActive
          ? "后台任务正在计算"
          : candidateBatchActive
            ? "候选方案正在生成"
            : busy
              ? "正在读取班表"
              : preflightLoading
                ? "正在检查排班输入"
                : preflight.blocking_issues.length
                  ? `先处理排班输入问题：${preflight.blocking_issues[0]?.title || "请查看页面提示"}`
                  : "";
  const candidatePlanApplyDisabledReason = !selectedCandidateBatch
    ? "请选择一个候选批次"
    : !selectedCandidatePlan
      ? "请选择已完成的候选方案"
      : candidatePlanApplyLoading
        ? "正在应用候选方案"
        : candidatePlanApplyResult
          ? "这份候选已应用；如需再次排班，请重新生成候选方案"
          : selectedCandidatePlan.status === "applied" || selectedCandidateBatch.status === "applied"
            ? "这份候选已经应用；如需再次排班，请生成新的候选批次"
            : candidatePlanMatrixLoading
    ? "正在读取候选班表"
              : candidatePlanMatrixError
    ? "候选班表读取失败，请刷新后再应用"
                : !candidatePlanMatrix
    ? "请先读取候选班表"
                  : selectedCandidatePlan.status !== "succeeded"
                    ? "只有已完成的方案可应用"
                    : selectedCandidateBatch.status === "stale"
    ? "候选所依据的班表或上期已确认班表已变化，不能应用此候选"
                      : selectedCandidateBatch.base_version_id !== (currentVersion?.version_id ?? null)
    ? "当前班表已变化，此候选无法应用"
                          : selectedCandidateBatch.status === "queued" || selectedCandidateBatch.status === "running" || selectedCandidateBatch.status === "cancelling"
                            ? "候选批次仍在生成，完成后才能应用"
                          : selectedCandidateBatch.status !== "partial" && selectedCandidateBatch.status !== "succeeded" && selectedCandidateBatch.status !== "cancelled"
                            ? "当前候选批次未形成可应用结果"
                            : scheduleJobActive
                              ? "自动排班正在计算；完成或取消后才能应用候选"
                              : candidateBatchActive && activeCandidateBatch?.batch_id !== selectedCandidateBatch.batch_id
                                ? "另一个候选批次正在生成；完成后才能应用"
                                : viewingHistoricalVersion
                                  ? "历史版本只读，请回到当前版本后再应用"
                                  : busy
                                    ? "正在读取或更新班表"
                                    : "";
  const lockDisabledReason = !selectedCell?.shiftLabel
    ? "休息单元格没有可锁定班次"
    : lockLoading
    ? "正在刷新锁定状态、冲突和检查记录"
      : candidateBatchActive
        ? "候选方案正在顺序生成；完成、被中断或过期后才能锁定或解锁"
      : viewingHistoricalVersion
        ? "历史版本只读"
        : !matrix
          ? "当前班表矩阵未加载，请刷新后再锁定或解锁"
          : "";
  const candidateDisabledReason = (workflowUnavailableReason || !selectedCell)
    ? workflowUnavailableReason || "请先选择一个班表单元格"
    : !shiftFromCellValue(selectedCell.rawValue) && !singleGapTarget(selectedCell.date)
      ? "该空单元格无法唯一确定岗位和班次，请从供需缺口或冲突行发起推荐"
      : "";
  const expectedViewVersionId = selectedVersionId ?? currentVersion?.version_id ?? null;
  const viewSummaryMatchesCurrentRequest = Boolean(
    viewSummary
    && viewSummary.request_identity.purpose === "version_check"
    && viewSummary.request_identity.cycle_id === cycleId
    && viewSummary.request_identity.week_start === weekStart
    && viewSummary.request_identity.version_id === expectedViewVersionId
    && samePositionScope(viewSummary.request_identity.position_scope, versionCheckPositionScope),
  );
  const historicalVersionEmployeeCount = viewingHistoricalVersion && viewSummaryMatchesCurrentRequest
    ? viewSummary?.totals.employees ?? 0
    : null;
  const commandPositionScope = viewingHistoricalVersion
    ? joinMultiValue(selectedVersion?.position_scope || [])
    : positionScope;
  const commandScopeSummary = viewingHistoricalVersion
    ? viewSummaryLoading && historicalVersionEmployeeCount === null
      ? "正在读取历史版本范围…"
      : `${historicalVersionEmployeeCount ?? 0} 名员工 · 历史版本范围`
    : busy || preflightLoading
      ? "正在检查人员与需求…"
      : `${preflight.employee_count} 名员工 · ${preflight.request_status_summary.unrecognized ? `${preflight.request_status_summary.unrecognized} 项个人需求未识别` : "个人需求已检查"}`;
  const weekEmployeeIssues = useMemo<AnyRow[]>(
    () => (viewSummary?.issues ?? [])
      .filter((issue) => issue.employee_id !== null && issue.employee_id !== undefined)
      .map((issue) => ({ ...issue })),
    [viewSummary],
  );
  const cycleWideHints = useMemo(
    () => conflictRows.filter((row) => isOpenConflict(row) && !conflictEmployeeId(row)),
    [conflictRows],
  );
  const weekIssueCount = weekEmployeeIssues.length;
  const globalHintCount = cycleWideHints.length;
  const weekIssueGroups = useMemo(() => groupCheckIssues(weekEmployeeIssues), [weekEmployeeIssues]);
  const cycleWideHintGroups = useMemo(() => groupCheckIssues(cycleWideHints), [cycleWideHints]);
  const historicalVersionEmpty = viewingHistoricalVersion && Boolean(selectedVersion && selectedVersion.assignment_count === 0);
  const versionCheckSummary = busy || viewSummaryLoading
    ? viewSummary ? `正在更新，暂留 ${weekIssueCount + globalHintCount} 项` : "正在检查"
    : viewSummaryError
      ? viewSummary ? `更新失败，暂留 ${weekIssueCount + globalHintCount} 项` : "读取失败，可重试"
      : historicalVersionEmpty
        ? "该历史版本没有班表安排"
        : !viewSummary?.source
          ? viewingHistoricalVersion ? "该历史版本暂无可检查班表" : "当前还没有工作版本"
          : weekIssueCount && globalHintCount
            ? `本周 ${weekIssueCount} 项 · 周期提示 ${globalHintCount} 项`
            : weekIssueCount
              ? `本周 ${weekIssueCount} 项需复核`
              : globalHintCount
                ? `本周无问题 · 周期提示 ${globalHintCount} 项`
                : "本周未发现问题";
  const versionCheckTitle = historicalVersionEmpty
    ? "本版本检查：该历史版本没有班表安排，无需检查。"
    : `本版本检查：本周所选岗位范围内 ${weekIssueCount} 项具体问题；另有 ${globalHintCount} 项周期级提示（班次分布、跨岗支援等只在检查区查看，不标记到单元格）。`;
  const historySummary = viewingHistoricalVersion
    ? compareBusy
      ? "正在查看 · 对比中"
      : compareError
        ? "正在查看 · 对比失败"
        : versionCompare
          ? "正在查看 · 已对比当前"
          : "正在查看 · 只读"
    : timelineVersions.length > 1
      ? "时间线 · 对比与恢复"
      : "版本时间线";
  const historyTitle = "历史版本：按时间线查看只读版本，选中后自动与当前工作版本对比；恢复会创建新版本，不覆盖历史。";
  const scorecardAvailable = Boolean(displayedScoreSnapshot.cycle_id || displayedScoreSnapshot.generated_at);
  const requestAttentionCount = preflight.request_status_summary.unrecognized;
  const staffingIssue = [...preflight.blocking_issues, ...preflight.warnings].find((issue) => (
    issue.code === "missing_staffing_demand" || issue.code === "forecast_without_staffing_demand"
  ));
  const firstBlockingIssue = preflight.blocking_issues[0];
  const inputAttention = requestAttentionCount > 0
    ? {
        target: "cycleDemand" as const,
        title: `${requestAttentionCount} 项个人需求未识别`,
        detail: "请回到“周期与需求”修正未识别内容；没有个人需求的员工无需补填。",
        action: "去周期与需求",
      }
    : staffingIssue
      ? {
          target: "positionCpd" as const,
          title: staffingIssue.code === "forecast_without_staffing_demand" ? "缺少岗位最低人数" : "岗位班次人力还未配置",
          detail: staffingIssue.code === "forecast_without_staffing_demand"
            ? "当前主要依赖流入量预测，建议到基础配置补充岗位班次最低人数，避免只按产能排班。"
            : "请到基础配置配置岗位班次最低/最高人数，或回周期与需求导入本周期流入量预测。",
          action: "去基础配置",
        }
      : firstBlockingIssue
        ? (() => {
            const destination = blockingIssueDestination(String(firstBlockingIssue.code || ""));
            const message = String(firstBlockingIssue.message || "请先处理当前排班输入，再回来生成班表。");
            const nextAction = String(firstBlockingIssue.action || "");
            return {
              target: destination.target,
              title: String(firstBlockingIssue.title || "排班输入还未准备好"),
              detail: nextAction ? `${message} 下一步：${nextAction}` : message,
              action: destination.action,
            };
          })()
        : null;
  const fairnessAttentionCount = Math.max(
    scorecard.rest_debt_employee_count,
    scorecard.weekend_fairness_gap > 1 ? 1 : 0,
    scorecard.night_shift_fairness_gap > 1 ? 1 : 0,
  );
  const scheduleAttention = viewingHistoricalVersion || !onNavigate
    ? null
    : inputAttention
      ? inputAttention
      : strongConflictCount > 0
        ? {
            target: "conflicts" as const,
            title: `${strongConflictCount} 条强冲突影响当前版本`,
            detail: "完整原因、影响和处理建议已归到冲突页；班表保留当前工作位置。",
            action: "去处理冲突",
          }
        : pendingRequestCount > 0
          ? {
              target: "cycleDemand" as const,
              title: `${pendingRequestCount} 项个人需求待决定`,
              detail: "待决定的需求尚未用于排班；请到“周期与需求”逐项选择纳入排班或暂不采用。",
              action: "去周期与需求",
            }
          : fairnessAttentionCount > 0
            ? {
                target: "fairness" as const,
                title: "长期分配或补休仍需复核",
                detail: "公平趋势与欠休明细已归到“公平与欠休”，当前班表可以继续查看和调整。",
                action: "去公平与欠休",
              }
            : null;
  const matrixContextKey = `${cycleId ?? "none"}:${selectedVersionId ?? "current"}`;
  const [loadedMatrixContextKey, setLoadedMatrixContextKey] = useState("");
  useEffect(() => {
    if (busy || !displayedMatrix) return;
    setLoadedMatrixContextKey(matrixContextKey);
  }, [busy, displayedMatrix, matrixContextKey]);
  const hasWorkingSchedule = Boolean(currentVersion && currentVersion.assignment_count > 0);
  const hasReadableVersion = viewingHistoricalVersion
    ? Boolean(selectedVersion && selectedVersion.assignment_count > 0)
    : hasWorkingSchedule;
  const matrixContextReady = loadedMatrixContextKey === matrixContextKey;
  const scheduleReadable = hasReadableVersion && !loadError && matrixContextReady;
  const scheduleLoadingPlaceholder = !scheduleReadable && !loadError && Boolean(cycleId) && (busy || !primaryDataReady || !matrixContextReady);
  const showNoVersionEmpty = Boolean(currentCycle) && !scheduleReadable && !loadError && !scheduleLoadingPlaceholder && !viewingHistoricalVersion;
  const showReadonlyEmpty = Boolean(currentCycle) && !scheduleReadable && !loadError && !scheduleLoadingPlaceholder && viewingHistoricalVersion;
  const showLoadErrorState = !scheduleReadable && Boolean(loadError) && !scheduleLoadingPlaceholder;
  const showFocusToggle = scheduleReadable && Boolean(matrix?.rows.length) && !scheduleJobActive && !candidateBatchActive;
  const focusTable = compactTools && showFocusToggle;
  const emptyAttention = onNavigate ? inputAttention : null;
  const emptyNeedsPositions = Boolean(currentCycle) && !localPositionOptions.length;
  const emptyPrimaryIsGenerate = !emptyAttention && !emptyNeedsPositions;
  const emptyPrimaryLabel = emptyAttention
    ? emptyAttention.action
    : emptyNeedsPositions
      ? "前往基础配置添加岗位"
      : candidateBatchActive ? "正在生成多个方案" : "生成多个方案";
  const emptySecondaryIsGenerate = Boolean(emptyAttention) && emptyAttention?.target === "cycleDemand";
  const emptySecondaryLabel = emptyAttention
    ? emptyAttention.target === "cycleDemand" ? "仍要生成多个方案" : "去准备需求"
    : onNavigate ? "去准备需求" : "";
  const emptyBlockingNote = emptyAttention
    ? { title: emptyAttention.title, detail: emptyAttention.detail }
    : emptyNeedsPositions
      ? {
          title: "还没有可排班的岗位",
          detail: "请先到基础配置启用岗位与工作班次，再回来生成班表。",
        }
      : null;
  // A failed/interrupted batch without any completed plan is only noise on an
  // empty schedule; keep the review bar for active batches or batches that
  // actually contain a usable candidate.
  const candidateBatchesForEmptyState = candidateBatches.filter((batch) => (
    activeCandidateBatchStatuses.has(batch.status)
    || batch.plans.some((plan) => plan.status === "succeeded" || plan.status === "applied")
  ));
  const reviewSections: ScheduleReviewSection[] | undefined = showNoVersionEmpty
    ? [
        ...(candidateBatchesForEmptyState.length > 0 ? ["candidates" as const] : []),
        ...(versions.some((version) => version.assignment_count > 0) ? ["history" as const] : []),
      ]
    : undefined;
  const candidateSummaryBatch = showNoVersionEmpty
    ? candidateBatchesForEmptyState.find((batch) => batch.batch_id === selectedCandidateBatchId) || candidateBatchesForEmptyState[0] || null
    : selectedCandidateBatch;
  const candidateSummaryText = candidateBatchActive
    ? "生成中 · 可继续查看班表"
    : candidateSummaryBatch
      ? `${candidateBatchStatusLabels[candidateSummaryBatch.status]} · ${showNoVersionEmpty ? candidateBatchesForEmptyState.length : candidateBatches.length} 个批次`
      : "尚未生成";
  const showReviewWorkspace = Boolean(currentCycle)
    && (scheduleReadable || viewingHistoricalVersion || Boolean(reviewSections?.length));
  const effectiveReviewSection = reviewSection && (!reviewSections || reviewSections.includes(reviewSection))
    ? reviewSection
    : null;
  const versionContextVersion = viewingHistoricalVersion ? selectedVersion : hasWorkingSchedule ? currentVersion : null;
  const versionContextLoading = !primaryDataReady || (busy && !currentVersion && !viewingHistoricalVersion);
  const publishDisabledReason = !publicationStatus
    ? "正在读取确认状态"
    : !hasWorkingSchedule
      ? "生成班表后才能确认"
      : "";
  const confirmationActionNeeded = Boolean(publicationStatus && hasWorkingSchedule && (
    publicationStatus.can_publish
    || publicationStatus.delivery_summary.pending > 0
    || publicationStatus.delivery_summary.unconfirmed > 0
  ));
  const confirmationStatusTone = !publicationStatus
    ? "is-loading"
    : publicationStatus.can_publish
      ? publicationStatus.state === "draft" ? "is-pending" : "is-warning"
      : publicationStatus.delivery_summary.pending > 0 || publicationStatus.delivery_summary.unconfirmed > 0
        ? "is-warning"
        : "is-success";
  const generationPreferenceSummary = `电脑资源 ${schedulePerformanceProfileLabel(scheduleJobPerformanceProfile)} · 人员安排 ${staffingStrategyLabel(scheduleJobStaffingStrategy)}`;
  useEffect(() => {
    if (showNoVersionEmpty && reviewSection === "check") setReviewSection(null);
  }, [reviewSection, showNoVersionEmpty]);
  const versionActionsOpen = reviewSection === "history";
  const candidateDetailsOpen = reviewSection === "candidates";
  const supportDetailsOpen = reviewSection === "check";
  const hasDecisionContext = !viewingHistoricalVersion && Boolean(selectedCell || matrixLocalRange || localSelecting || candidateTarget || candidatePreview || adjustPreview || localPreview);
  const selectedCellHints = selectedCell
    ? requestHintIndex.get(requestHintCellKey(selectedCell.date, selectedCell.employeeId || 0)) ?? selectedCell.requestHints ?? []
    : [];
  const currentCellShift = selectedCell ? shiftFromCellValue(selectedCell.rawValue) : undefined;
  const currentCellShiftId = selectedCell?.shiftLabel
    ? (currentCellShift ? Number(rowValue(currentCellShift, "id") || rowValue(currentCellShift, "shift_id") || 0) || -1 : -1)
    : null;
  const shiftEditDisabledReason = viewingHistoricalVersion
    ? "历史版本只读"
    : scheduleJobActive
      ? "自动排班正在计算；停止任务后才能改班"
      : candidateBatchActive
        ? "候选方案正在生成；结束后才能改班"
        : busy
          ? "正在读取或更新班表"
          : "";
  const cellMoreSummary = selectedCell
    ? [
        selectedCell.relatedConflicts.length ? `冲突 ${selectedCell.relatedConflicts.length}` : "",
        selectedCell.requestBlockers.length ? `不可排 ${selectedCell.requestBlockers.length}` : "",
        adjustmentRequests.length ? `${adjustmentRequests.length} 条补班/换班登记` : "",
      ].filter(Boolean).join(" · ")
    : "";
  const versionDiffEntries = useMemo(() => {
    if (!versionCompare) return [];
    const entries: Array<{ key: string; date: string; text: string }> = [];
    const dateText = (value: string) => value ? formatDate(value, dateFormat) : "未记录日期";
    versionCompare.changed_cells.forEach((cell, index) => {
      const date = rowValue(cell, "date");
      const employee = rowValue(cell, "employee_name") || "员工";
      const before = rowValue(cell, "old_shift_name") || "休息";
      const after = rowValue(cell, "new_shift_name") || "休息";
      const oldPosition = rowValue(cell, "old_position_name");
      const newPosition = rowValue(cell, "new_position_name");
      const positionText = oldPosition !== newPosition && (oldPosition || newPosition)
        ? `（${oldPosition || "未指定"} → ${newPosition || "未指定"}）`
        : "";
      entries.push({
        key: `changed-${date}-${rowValue(cell, "employee_id")}-${index}`,
        date,
        text: `${dateText(date)} · ${employee}：${before} → ${after}${positionText}`,
      });
    });
    versionCompare.added_assignments.forEach((item, index) => {
      const date = rowValue(item, "date");
      const position = rowValue(item, "position_name");
      entries.push({
        key: `added-${date}-${rowValue(item, "employee_id")}-${index}`,
        date,
        text: `${dateText(date)} · ${rowValue(item, "employee_name") || "员工"}：新增 ${rowValue(item, "shift_name") || "班次"}${position ? `（${position}）` : ""}`,
      });
    });
    versionCompare.removed_assignments.forEach((item, index) => {
      const date = rowValue(item, "date");
      const position = rowValue(item, "position_name");
      entries.push({
        key: `removed-${date}-${rowValue(item, "employee_id")}-${index}`,
        date,
        text: `${dateText(date)} · ${rowValue(item, "employee_name") || "员工"}：移除 ${rowValue(item, "shift_name") || "班次"}${position ? `（${position}）` : ""}`,
      });
    });
    return entries.sort((left, right) => left.date.localeCompare(right.date) || left.text.localeCompare(right.text, "zh-CN"));
  }, [dateFormat, versionCompare]);
  const compareConflictTotal = versionCompare ? Number(rowValue(versionCompare.conflict_delta, "total") || 0) : 0;
  const compareConflictError = versionCompare ? Number(rowValue(versionCompare.conflict_delta, "error") || 0) : 0;
  const compareConflictWarning = versionCompare ? Number(rowValue(versionCompare.conflict_delta, "warning") || 0) : 0;
  const signedDelta = (value: number) => `${value > 0 ? "+" : ""}${value}`;
  const compareConflictValue = compareConflictTotal === 0 ? "无变化" : signedDelta(compareConflictTotal);
  const compareConflictDetail = compareConflictTotal === 0 && compareConflictError === 0 && compareConflictWarning === 0
    ? "与当前一致"
    : `强冲突 ${signedDelta(compareConflictError)} · 弱提示 ${signedDelta(compareConflictWarning)}`;
  useEffect(() => {
    sessionSnapshotRef.current = {
      cycleId,
      baseVersionId: currentVersion?.version_id ?? null,
      positionScope,
      selectedVersionId,
      compareVersionId,
      versionActionsOpen,
      candidateDetailsOpen,
      supportDetailsOpen,
      axis,
      requestAxis,
      matrixRowDensity,
      weekStart,
      employeeFilterId,
      employeeDetailOpen,
      selectedCandidateBatchId,
      selectedCandidatePlanId,
      candidatePlanMatrix,
      candidateTarget,
      candidateResponse,
      candidatePreview,
      candidateForce,
      candidateForceAllowed,
      adjustPreview,
      localPreview,
      localStartDate,
      localEndDate,
      localPositions,
      localEmployeeIds,
      localIncludeLocked,
      localPreserveManual,
      localObjectiveMode,
      localSelecting,
      localRangeAnchor,
      matrixLocalRange,
      selectedCell,
      decisionDrawerOpen,
      decisionStage: decisionStage === "request" ? "cell" : decisionStage,
      publicationDrawerOpen,
      versionDifferenceTarget,
      scrollTop: scrollTopRef.current,
    };
  }, [
    adjustPreview,
    axis,
    candidateDetailsOpen,
    candidateForce,
    candidateForceAllowed,
    candidatePlanMatrix,
    candidatePreview,
    candidateResponse,
    candidateTarget,
    compareVersionId,
    currentVersion?.version_id,
    cycleId,
    decisionDrawerOpen,
    decisionStage,
    employeeDetailOpen,
    employeeFilterId,
    localEmployeeIds,
    localEndDate,
    localIncludeLocked,
    localObjectiveMode,
    localPositions,
    localPreserveManual,
    localPreview,
    localRangeAnchor,
    localSelecting,
    localStartDate,
    matrixLocalRange,
    matrixRowDensity,
    positionScope,
    publicationDrawerOpen,
    requestAxis,
    selectedCandidateBatchId,
    selectedCandidatePlanId,
    selectedCell,
    selectedVersionId,
    supportDetailsOpen,
    versionActionsOpen,
    versionDifferenceTarget,
    weekStart,
  ]);
  useEffect(() => {
    const target = pendingScrollRestoreRef.current;
    if (!target || busy) return;
    const frame = window.requestAnimationFrame(() => {
      const page = pageRef.current;
      if (!page) return;
      const maximum = page.scrollHeight - page.clientHeight;
      if (maximum < target) return;
      page.scrollTop = target;
      scrollTopRef.current = page.scrollTop;
      pendingScrollRestoreRef.current = 0;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [busy, candidateDetailsOpen, decisionDrawerOpen, supportDetailsOpen, versionActionsOpen]);
  useEffect(() => () => {
    if (!sessionSnapshotRef.current) return;
    onSessionChange?.({
      ...sessionSnapshotRef.current,
      decisionDrawerOpen: false,
      publicationDrawerOpen: false,
      employeeDetailOpen: false,
    });
  }, [onSessionChange]);
  return (
    <section
      ref={pageRef}
      className="page schedule-page"
      onScroll={(event) => {
        scrollTopRef.current = event.currentTarget.scrollTop;
        if (sessionSnapshotRef.current) sessionSnapshotRef.current.scrollTop = scrollTopRef.current;
      }}
    >
      <PageHeader
        icon={Table}
        page="schedule"
        subtitle={focusTable
          ? `${viewingHistoricalVersion ? "历史版本 · 只读" : "当前班表"}${selectedVersion ? ` · ${versionActionLabel(selectedVersion.created_by_action)} · ${versionMomentLabel(selectedVersion.created_at)}` : ""}`
          : "选择岗位生成方案，核对安排后确认班表。"}
        actions={(
          <div className="schedule-page-context-actions">
            {canReturnToOverview && onReturnToOverview && <IconButton icon={ArrowLeft} label={returnToPageLabel("overview", "原位置")} onClick={onReturnToOverview} />}
            {showFocusToggle && (
              <button type="button" className="button schedule-focus-toggle" aria-pressed={focusTable} aria-controls="schedule-tools" onClick={() => setCompactTools(!focusTable)}>
                {focusTable ? <ArrowsIn size={16} /> : <ArrowsOut size={16} />}
                {focusTable ? "展开排班工具" : "专注看表"}
              </button>
            )}
            <button
              type="button"
              className={`button${confirmationActionNeeded ? " primary" : " secondary"} schedule-publish-trigger`}
              onClick={openPublicationDrawer}
              disabled={Boolean(publishDisabledReason)}
              title={publishDisabledReason || publicationActionLabel}
              aria-label={publicationActionLabel}
              aria-description={publishDisabledReason || undefined}
            >
              <Megaphone aria-hidden="true" className="icon-button-glyph" size={16} />
              <span>{publicationActionLabel}</span>
            </button>
          </div>
        )}
      />
      {currentCycle && (
        <div className="schedule-command-surface">
          <div className="schedule-tools-fold" id="schedule-tools" inert={focusTable}>
          <div className="schedule-tools-body">
          <div className={`schedule-command-bar${showNoVersionEmpty ? " is-empty" : ""}`} aria-label="班表主操作">
            <div className={`schedule-command-context-fields${showNoVersionEmpty ? " is-single" : ""}`} aria-label="当前班表与岗位范围">
                {!showNoVersionEmpty && (
                <div className={viewingHistoricalVersion ? "schedule-command-version is-historical" : "schedule-command-version"}>
                  <span>{viewingHistoricalVersion ? "正在查看 · 只读" : "当前班表"}</span>
                  <strong title={versionContextVersion ? `版本：${versionContextVersion.version_name}` : undefined}>
                    {versionContextVersion
                      ? `${versionActionLabel(versionContextVersion.created_by_action)} · ${versionMomentLabel(versionContextVersion.created_at)}`
                      : versionContextLoading
                        ? viewingHistoricalVersion ? "正在读取历史版本…" : "正在读取班表版本…"
                        : viewingHistoricalVersion ? "未找到该历史版本" : "尚未生成班表"}
                  </strong>
                  <small>
                    {viewingHistoricalVersion
                      ? `历史版本 · 只读${hasWorkingSchedule && currentVersion ? ` · 当前工作版本：${versionActionLabel(currentVersion.created_by_action)} · ${versionMomentLabel(currentVersion.created_at)}` : ""}`
                      : hasWorkingSchedule && currentVersion
                        ? `工作版本 · ${currentVersion.assignment_count} 条排班`
                        : "生成班表后会自动保存为工作版本"}
                  </small>
                  {!viewingHistoricalVersion && (
                    <small className={`schedule-command-confirmation ${confirmationStatusTone}`} title={publicationNextAction} aria-live="polite">
                      {publicationNextAction}
                    </small>
                  )}
                </div>
                )}
                <div className="schedule-command-scope">
                  <label>
                    <span>排班岗位</span>
                    <GlassMultiSelect
                      value={commandPositionScope}
                      options={localPositionOptions}
                      placeholder="选择一个或多个岗位"
                      ariaLabel="本次排班岗位"
                      onChange={(value) => {
                        if (!splitMultiValue(value).length) {
                          onToast("请至少保留一个本次排班岗位");
                          return;
                        }
                        setPositionScope(value);
                      }}
                      disabled={scheduleJobActive || candidateBatchActive || viewingHistoricalVersion}
                    />
                  </label>
                  <small className={preflight.request_status_summary.unrecognized ? "schedule-scope-summary needs-attention" : "schedule-scope-summary"} aria-live="polite">
                    {commandScopeSummary}
                  </small>
                  {preflightError && <small className="schedule-scope-error" role="alert">{preflightError}</small>}
                </div>
                <ScheduleBackupSummary
                  key={`${cycleId}:${commandPositionScope}:${selectedVersionId}`}
                  preflight={preflight}
                  employees={employees}
                  loading={busy || preflightLoading}
                  historical={viewingHistoricalVersion}
                  error={preflightError}
                />
            </div>
            {!showNoVersionEmpty && <div className="schedule-command-generation-actions" aria-label="生成班表">
              <div className="schedule-generation-action schedule-generation-action-compare">
                <IconButton icon={candidateBatchActive ? Loader2 : Sparkles} label={candidateBatchActive ? "正在生成多个方案" : "生成多个方案"} onClick={startCandidateBatch} disabled={Boolean(candidateBatchStartDisabledReason)} disabledReason={candidateBatchStartDisabledReason} primary={!confirmationActionNeeded} spinning={candidateBatchActive} />
              </div>
              <div className="schedule-generation-action schedule-generation-action-direct">
                <IconButton
                  icon={scheduleJobActive ? Loader2 : Play}
                  label={scheduleJobActive ? "正在生成一个方案" : "直接生成"}
                  title={`直接生成一个方案（使用设置中的偏好：${schedulePerformanceProfileLabel(scheduleJobPerformanceProfile)} · ${staffingStrategyLabel(scheduleJobStaffingStrategy)}）`}
                  onClick={runSchedule}
                  disabled={Boolean(scheduleStartDisabledReason)}
                  disabledReason={scheduleStartDisabledReason}
                  spinning={scheduleJobActive}
                />
              </div>
              {scheduleJobActive && scheduleJob && <div className="schedule-generation-cancel"><IconButton icon={StopCircle} label={scheduleJob.status === "cancelling" ? "正在取消" : "取消计算"} onClick={cancelScheduleJob} disabled={scheduleJob.status === "cancelling"} disabledReason="正在停止本机求解进程" /></div>}
              <div className="schedule-generation-preference-row">
                <span>生成偏好：{generationPreferenceSummary}</span>
                {onNavigate && (
                  <button
                    type="button"
                    className="mini-link-button"
                    title="打开设置 › 排班生成"
                    onClick={() => {
                      window.localStorage.setItem("scheduler:settings-section-request", "generation");
                      onNavigate("settings");
                    }}
                  >
                    去设置
                  </button>
                )}
              </div>
            </div>}
          </div>
          </div>
          </div>

          {viewingHistoricalVersion && (
            <div className="inline-warning schedule-command-readonly" role="status">
              <span>
                正在查看历史版本{selectedVersion ? `「${versionActionLabel(selectedVersion.created_by_action)} · ${versionMomentLabel(selectedVersion.created_at)}」` : ""}，班表只读；回到当前版本或恢复为新版本后才能调整。
              </span>
              <button type="button" className="button" onClick={() => selectVersion(null)} disabled={versionBusy}>
                <ArrowLeft size={15} aria-hidden="true" />回到当前版本
              </button>
            </div>
          )}
          {sessionPreviewExpired && <div className="inline-warning schedule-preview-expired" role="alert">班表版本已变化。已保留刚才的矩阵方向、选区和调整范围；旧调整预览已失效，请重新预览后再确认应用。</div>}

          {(scheduleJobActive || candidateBatchActive) && (
            <div className={`schedule-command-running ${candidateBatchActive ? "candidate-active" : ""}`} aria-live="polite">
              {candidateBatchActive && activeCandidateBatch ? (
                <>
                  <strong>候选生成中 · {activeCandidateBatch.phase}</strong>
                  <span>{activeCandidateBatch.progress_percent}% · 已运行 {elapsedLabel(activeCandidateBatch.elapsed_seconds || 0)} · 覆盖、精简用工、公平、偏好依次计算</span>
                  <small>{businessText(activeCandidateBatch.message) || "候选只保存供查看，当前班表保持不变。"}{activeCandidateBatch.phase === "求解中" ? " 求解器正在持续寻找最优解；这一阶段不会逐秒增加百分比，可继续浏览或取消。" : ""}</small>
                  <div className="schedule-generation-cancel"><IconButton icon={StopCircle} label={activeCandidateBatch.status === "cancelling" ? "正在取消" : "取消候选"} onClick={cancelCandidateBatch} disabled={activeCandidateBatch.status === "cancelling"} disabledReason="正在停止本机候选求解进程" /></div>
                </>
              ) : scheduleJob ? (
                <>
                  <strong>{scheduleJobStatusLabel(scheduleJob.status)} · {scheduleJob.phase}</strong>
                  <span>{elapsedLabel(scheduleJob.elapsed_seconds)} 已用时 · 电脑资源 {schedulePerformanceProfileLabel(scheduleJob.performance_profile)} · 人员安排 {staffingStrategyLabel(scheduleJob.staffing_strategy || scheduleJobStaffingStrategy)} · {scheduleJob.progress_percent}%</span>
                  <small>{businessText(scheduleJob.message) || "等待任务状态更新。"}</small>
                </>
              ) : null}
            </div>
          )}



          <AnimatePresence initial={false}>
          {scheduleJob && showScheduleJobOutcome && (
            <motion.section
              key={`${scheduleJob.job_id}-${scheduleJob.status}`}
              className={`schedule-job-outcome status-${scheduleJob.status}${scheduleOutcomeHighlight === scheduleJob.job_id ? " feedback-highlight" : ""}`}
              initial={{ opacity: 0, transform: "translateY(4px)" }}
              animate={{ opacity: 1, transform: "translateY(0px)" }}
              exit={{ opacity: 0, transform: "translateY(-4px)" }}
              transition={versionActionTransition}
              aria-label="最近一次自动排班结论"
            >
              <div className="schedule-job-outcome-summary">
                <div>
                  <span className="schedule-job-outcome-eyebrow">最近一次自动排班结论</span>
                  <strong>{scheduleJobOutcomeLabel(scheduleJob)}</strong>
                  <p>{businessText(scheduleJobResult?.summary || scheduleJob.message) || "服务端未返回本次计算说明。"}</p>
                  <small>{scheduleJob.status === "succeeded" ? "这是该次自动排班完成时的结果；当前工作版本及检查结果以页面下方显示为准。" : "当前班表、冲突、评分和版本均保持原状。"}</small>
                </div>
                <div className="schedule-job-outcome-metrics" aria-label="本次计算统计">
                  <div><span>求解耗时</span><strong>{elapsedLabel(scheduleJobResult?.elapsed_seconds ?? scheduleJob.elapsed_seconds)}</strong></div>
                  <div><span>目标差距</span><strong>{solveMetricLabel(scheduleJobResult?.objective_gap)}</strong></div>
                  <div><span>根因数</span><strong>{scheduleJobConflictRows.length || "—"}</strong></div>
                </div>
              </div>
            </motion.section>
          )}
          </AnimatePresence>
        </div>
      )}
      <div className={`schedule-workbench${employeeFilterId ? " is-employee-filtered" : ""}`}>
        <div className="schedule-matrix-pane">
          {handoffNotice && <div className="schedule-handoff-notice" role="status"><CalendarDays size={16} /><span>{handoffNotice}</span></div>}
          {versionDifferenceTarget && currentVersion && (
            <div className="inline-warning schedule-version-difference" role="status">
              <AlertTriangle size={17} aria-hidden="true" />
              <div>
              <strong>首页定位来自{versionDifferenceTarget.purpose === "execution" ? "执行版本" : "历史版本"}，当前工作版本已经不同</strong>
                <span>
                  当前查看：{selectedVersion ? `${versionActionLabel(selectedVersion.created_by_action)} · ${versionMomentLabel(selectedVersion.created_at)}` : `版本 #${versionDifferenceTarget.version_id}`}（只读）
                  {" · "}当前工作版本：{versionActionLabel(currentVersion.created_by_action)} · {versionMomentLabel(currentVersion.created_at)}
                </span>
                <small>不会静默切换。继续处理前，会用当前工作版本重新确认同一员工、日期与班次。</small>
              </div>
              <button type="button" className="button" onClick={() => void resolveExecutionTargetInCurrentVersion()} disabled={versionResolveLoading}>
                {versionResolveLoading ? <Loader2 className="spin" size={16} /> : <ArrowLeftRight size={16} />}
                <span>{versionResolveLoading ? "正在重新解析" : "在当前工作版本处理"}</span>
              </button>
              {versionResolveError && <div className="schedule-version-resolve-error" role="alert"><span>{versionResolveError}</span><button type="button" className="mini-link-button" onClick={() => void resolveExecutionTargetInCurrentVersion()}>重试</button></div>}
            </div>
          )}
          {versionResolveOutcome && <div className="schedule-version-resolve-outcome" role="status"><CheckCircle2 size={16} /><span>{versionResolveOutcome}</span></div>}
          {showReviewWorkspace && (
            <ScheduleReviewWorkspace
              activeSection={effectiveReviewSection}
              onSectionChange={setReviewSection}
              attention={scheduleAttention && onNavigate && (scheduleReadable || viewingHistoricalVersion) ? {
                title: scheduleAttention.title,
                detail: scheduleAttention.detail,
                action: scheduleAttention.action,
                onAction: () => onNavigate(scheduleAttention.target),
              } : null}
              visibleSections={reviewSections}
              candidateSummary={candidateSummaryText}
              historySummary={historySummary}
              checkSummary={versionCheckSummary}
              sectionTitles={{ history: historyTitle, check: versionCheckTitle }}
              history={(
                <div className="schedule-version-history">
                  <div className="schedule-version-history-head">
                    <div>
                      <strong>
                        {viewingHistoricalVersion
                          ? `正在查看历史版本${selectedVersion ? `：${versionActionLabel(selectedVersion.created_by_action)} · ${versionMomentLabel(selectedVersion.created_at)}` : ""}`
                          : currentVersion
                            ? `当前工作版本：${versionActionLabel(currentVersion.created_by_action)} · ${versionMomentLabel(currentVersion.created_at)}`
                            : "尚未生成班表版本"}
                      </strong>
                      <small>选择任一历史版本即可只读查看，并自动与当前工作版本对比；恢复会基于所选版本创建新版本，不会覆盖或删除历史。</small>
                    </div>
                  </div>
                  {timelineVersions.length === 0 ? (
                    <div className="quiet-empty compact">当前周期还没有可查看的班表版本。生成班表后，这里会按时间列出每个版本。</div>
                  ) : (
                    <ol className="schedule-version-timeline" aria-label="版本时间线">
                      {timelineVersions.map((version) => {
                        const isCurrent = version.is_current;
                        const isViewing = selectedVersionId === version.version_id;
                        const baseVersion = version.base_version_id
                          ? versions.find((item) => item.version_id === version.base_version_id) || null
                          : null;
                        return (
                          <li
                            key={version.version_id}
                            className={`schedule-version-entry${isCurrent ? " is-current" : ""}${isViewing ? " is-viewing" : ""}`}
                          >
                            <span className="schedule-version-node" aria-hidden="true" />
                            <div className="schedule-version-entry-body" title={`版本：${version.version_name}`}>
                              <div className="schedule-version-entry-head">
                                <strong>{versionActionLabel(version.created_by_action)}</strong>
                                <time dateTime={version.created_at}>{versionMomentLabel(version.created_at)}</time>
                                {isCurrent && <span className="schedule-version-badge">当前工作版本</span>}
                                {isViewing && <span className="schedule-version-badge is-reading">正在查看 · 只读</span>}
                              </div>
                              <small>
                                {version.assignment_count} 条排班
                                {baseVersion
                                  ? ` · 基于 ${versionActionLabel(baseVersion.created_by_action)}（${versionMomentLabel(baseVersion.created_at)}）`
                                  : " · 初始版本"}
                              </small>
                            </div>
                            {isCurrent ? (
                              viewingHistoricalVersion ? (
                                <button type="button" className="button schedule-version-view" onClick={() => selectVersion(null)} disabled={versionBusy}>
                                  <ArrowLeft size={15} aria-hidden="true" />回到当前版本
                                </button>
                              ) : (
                                <span className="schedule-version-current-note">当前查看</span>
                              )
                            ) : isViewing ? (
                              <span className="schedule-version-current-note">对比 / 恢复目标</span>
                            ) : (
                              <button
                                type="button"
                                className="button schedule-version-view"
                                onClick={() => selectVersion(version.version_id)}
                                disabled={versionBusy}
                                title="只读查看这个版本，并自动与当前工作版本对比"
                              >
                                查看并对比
                              </button>
                            )}
                          </li>
                        );
                      })}
                    </ol>
                  )}
                  {viewingHistoricalVersion && selectedVersion && (
                    <div className="schedule-version-compare" aria-live="polite">
                      <div className="schedule-version-compare-head">
                        <div>
                          <strong>{compareBusy ? "正在与当前工作版本对比…" : compareError ? "与当前工作版本对比失败" : "与当前工作版本对比"}</strong>
                          <small>
                            {currentVersion
                              ? `差异按「当前工作版本（${versionActionLabel(currentVersion.created_by_action)} · ${versionMomentLabel(currentVersion.created_at)}）」相对所查看版本计算；对比只读，不会改动班表。`
                              : "当前没有可对比的工作版本。"}
                          </small>
                        </div>
                        {compareBusy && <span className="schedule-version-compare-busy"><Loader2 className="spin" size={15} />正在对比</span>}
                      </div>
                      {compareError && (
                        <div className="inline-warning schedule-version-compare-error" role="alert">
                          <span>版本对比失败：{compareError}</span>
                          <button type="button" className="mini-link-button" onClick={retryVersionCompare}>重新对比</button>
                        </div>
                      )}
                      {versionCompare && (
                        <>
                          <div className="version-compare-summary">
                            <div><span>改动单元格</span><strong>{versionCompare.changed_cells.length}</strong></div>
                            <div><span>新增班次</span><strong>{versionCompare.added_assignments.length}</strong></div>
                            <div><span>移除班次</span><strong>{versionCompare.removed_assignments.length}</strong></div>
                            <div><span>冲突变化</span><strong>{compareConflictValue}</strong><small>{compareConflictDetail}</small></div>
                          </div>
                          {versionDiffEntries.length > 0 ? (
                            <details className="schedule-secondary-disclosure schedule-version-diff">
                              <summary><span>查看具体改动</span><small>共 {versionDiffEntries.length} 处 · 当前工作版本相对所查看版本</small></summary>
                              <ul className="schedule-version-diff-list">
                                {versionDiffEntries.map((entry) => <li key={entry.key}>{entry.text}</li>)}
                              </ul>
                            </details>
                          ) : (
                            <small className="schedule-version-compare-same">该版本与当前工作版本的班次安排一致。</small>
                          )}
                        </>
                      )}
                    </div>
                  )}
                  {viewingHistoricalVersion && selectedVersion && (
                    <div className="schedule-version-rollback">
                      {versionError && <div className="inline-warning" role="alert">{versionError}</div>}
                      <div className="version-action-guidance">
                        <strong>{rollbackVersion ? `恢复目标：${versionActionLabel(rollbackVersion.created_by_action)} · ${versionMomentLabel(rollbackVersion.created_at)}` : "先在时间线中选择一个历史版本"}</strong>
                        <span>当前班表只读。恢复后会以所选版本为基础创建一个新版本，不会覆盖或删除历史；恢复完成后当前班表会切换到新版本。</span>
                        {rollbackDisabledReason && <small className="version-disabled-reason">{rollbackDisabledReason}</small>}
                      </div>
                      <button
                        type="button"
                        className="button danger schedule-version-rollback-action"
                        onClick={() => void rollbackSelectedVersion()}
                        disabled={Boolean(rollbackDisabledReason)}
                        title={rollbackDisabledReason || "恢复后会创建一个新的可追溯版本"}
                      >
                        {versionBusy ? <Loader2 className="spin" size={16} /> : <RotateCcw size={16} />}
                        <span>{versionBusy ? "正在恢复" : "恢复为新版本"}</span>
                      </button>
                    </div>
                  )}
                </div>
              )}
              candidates={(
                <div className={`schedule-candidate-disclosure${candidateOutcomeHighlight === selectedCandidateBatch?.batch_id ? " feedback-highlight" : ""}`}>
                {selectedCandidateBatch ? (
                  <CandidateBatchPanel
                    batch={selectedCandidateBatch}
                    batches={candidateBatches}
                    selectedPlan={selectedCandidatePlan}
                    candidateMatrix={candidatePlanMatrix}
                    matrixLoading={candidatePlanMatrixLoading}
                    matrixError={candidatePlanMatrixError}
                    applyLoading={candidatePlanApplyLoading}
                    applyError={candidatePlanApplyError}
                    applyResult={candidatePlanApplyResult}
                    applyDisabledReason={candidatePlanApplyDisabledReason}
                    onBatchChange={(batchId) => void selectCandidateBatch(batchId)}
                    onPlanSelect={(plan) => void selectCandidatePlan(plan)}
                    onRefresh={() => void refreshCandidateBatch()}
                    onCancel={() => void cancelCandidateBatch()}
                    onApply={() => void applyCandidatePlan()}
                  />
                ) : <div className="quiet-empty compact">尚未生成候选方案。点击顶部“生成多个方案”后，在这里比较和查看候选；确认应用前不会改动当前班表。</div>}
                </div>
              )}
              check={(
                  <div className="schedule-version-check">
                    <div className="schedule-version-check-context">
                      <ListChecks size={20} aria-hidden="true" />
                      <div>
                        <span>{viewSummary?.source?.is_current ? "当前工作版本检查" : viewSummary?.source ? "历史版本检查（只读）" : "版本检查"}</span>
                        <strong>{viewSummary ? `${formatDate(viewSummary.week.start_date, dateFormat)}–${formatDate(viewSummary.week.end_date, dateFormat)}` : `${formatDate(weekStart, dateFormat)}–${formatDate(weekEnd, dateFormat)}`}</strong>
                        <small>{viewSummary ? `${viewSummary.cycle.name} · ${viewSummary.position_scope.join("、") || "全部启用岗位"}` : "正在确认岗位范围"}</small>
                      </div>
                      {viewSummaryLoading && <span className="schedule-version-check-updating"><Loader2 className="spin" size={15} />正在更新</span>}
                    </div>

                    {viewSummaryError && <div className="inline-warning schedule-version-check-error" role="alert"><span>{viewSummary ? "更新失败，已保留上一份版本结果。" : "本版本检查暂时无法读取。"}</span><button type="button" className="mini-link-button" onClick={() => void loadViewSummary()}>重试</button></div>}

                    <div className="schedule-version-check-scope">
                      <span><strong>本周具体问题</strong>：只看所选周和岗位范围，问题可定位回下方班表。</span>
                      <span><strong>周期级提示</strong>：班次分布、跨岗支援等跨整周期的提示不标记到单元格，只在检查区和冲突页查看。</span>
                    </div>

                    <AnimatePresence initial={false} mode="sync">
                      {viewSummary ? (
                        <motion.div
                          key={viewSummary.request_identity.fingerprint}
                          className="schedule-version-check-result"
                          initial={{ opacity: 0, x: versionCheckDirection * 8 }}
                          animate={{ opacity: 1, x: 0 }}
                          exit={{ opacity: 0, x: versionCheckDirection * -8 }}
                          transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
                        >
                          {!viewSummary.source || historicalVersionEmpty ? (
                            <div className="schedule-version-check-empty">
                              <AlertTriangle size={18} />
                              <span>
                                {historicalVersionEmpty
                                  ? "该历史版本没有班表安排，无需检查；请选择其他历史版本或回到当前版本。"
                                  : viewingHistoricalVersion
                                    ? "该历史版本没有可读取的班表结果。"
                                    : "当前还没有工作版本；生成班表后会在这里显示检查结果。"}
                              </span>
                            </div>
                          ) : (
                            <>
                              <section className="schedule-version-check-section" aria-label="本周具体问题">
                                <div className="schedule-version-check-raw-heading">
                                  <strong>本周具体问题</strong>
                                  <small>{weekIssueCount ? `${weekIssueCount} 项 · 可定位到班表` : "本周无员工级问题"}</small>
                                </div>
                                {weekIssueGroups.length ? (
                                  <div className="schedule-check-groups">
                                    {weekIssueGroups.map((group) => (
                                      <details key={group.key} className={group.severity === "error" ? "schedule-check-group is-error" : "schedule-check-group"}>
                                        <summary>
                                          <span>
                                            <strong>{group.label}</strong>
                                            <small>{group.severity === "error" ? "强冲突" : "弱提示"} · {group.items.length} 项</small>
                                          </span>
                                          <CaretDown size={12} aria-hidden="true" />
                                        </summary>
                                        <ul className="schedule-check-issue-list">
                                          {group.items.map((row, index) => {
                                            const date = rowValue(row, "conflict_date");
                                            const subject = versionIssueSubject(row as unknown as ScheduleVersionIssue);
                                            const hasEmployee = Number(rowValue(row, "employee_id") || 0) > 0;
                                            return (
                                              <li key={`${rowValue(row, "conflict_type")}-${date}-${rowValue(row, "employee_id") || "global"}-${index}`}>
                                                <div className="schedule-check-issue-copy">
                                                  <span>{date ? formatDate(date, dateFormat) : "未记录日期"} · {subject}</span>
                                                  <strong>{rowValue(row, "message")}</strong>
                                                  {rowValue(row, "next_action") && <small>{rowValue(row, "next_action")}</small>}
                                                </div>
                                                {date && hasEmployee && (
                                                  <button
                                                    type="button"
                                                    className="mini-link-button schedule-check-locate"
                                                    onClick={() => locateVersionIssue(row as unknown as ScheduleVersionIssue)}
                                                    title="在下方班表定位这一天和员工"
                                                  >
                                                    <Crosshair size={13} aria-hidden="true" />定位
                                                  </button>
                                                )}
                                              </li>
                                            );
                                          })}
                                        </ul>
                                      </details>
                                    ))}
                                  </div>
                                ) : (
                                  <div className="schedule-version-check-empty"><CheckCircle2 size={18} /><span>本周所选岗位范围内没有员工级问题。</span></div>
                                )}
                              </section>

                              <section className="schedule-version-check-section" aria-label="周期级提示">
                                <div className="schedule-version-check-raw-heading">
                                  <strong>周期级提示</strong>
                                  <small>{globalHintCount ? `${globalHintCount} 项 · 不标记到单日单元格` : "当前版本没有周期级提示"}</small>
                                  {onNavigate && globalHintCount > 0 && <button type="button" className="mini-link-button" onClick={() => onNavigate("conflicts")}>去冲突页查看</button>}
                                </div>
                                {cycleWideHintGroups.length ? (
                                  <div className="schedule-check-groups">
                                    {cycleWideHintGroups.map((group) => (
                                      <details key={group.key} className={group.severity === "error" ? "schedule-check-group is-error" : "schedule-check-group"}>
                                        <summary>
                                          <span>
                                            <strong>{group.label}</strong>
                                            <small>{group.severity === "error" ? "强冲突" : "弱提示"} · {group.items.length} 项 · 整周期</small>
                                          </span>
                                          <CaretDown size={12} aria-hidden="true" />
                                        </summary>
                                        <ul className="schedule-check-issue-list">
                                          {group.items.map((row, index) => {
                                            const date = rowValue(row, "conflict_date");
                                            const position = rowValue(row, "position_name");
                                            return (
                                              <li key={`${rowValue(row, "id") || index}`}>
                                                <div className="schedule-check-issue-copy">
                                                  <span>{date ? formatDate(date, dateFormat) : "整周期"}{position ? ` · ${position}` : ""}</span>
                                                  <strong>{rowValue(row, "message")}</strong>
                                                </div>
                                              </li>
                                            );
                                          })}
                                        </ul>
                                      </details>
                                    ))}
                                  </div>
                                ) : (
                                  <div className="schedule-version-check-empty"><CheckCircle2 size={18} /><span>当前版本没有周期级提示。</span></div>
                                )}
                              </section>

                              <details className="schedule-secondary-disclosure schedule-version-check-raw">
                                <summary>
                                   <span>评分与人力依据</span>
                                   <small>{scorecardAvailable ? "按需查看评分依据、用工量与策略" : "查看版本依据"}</small>
                                </summary>
                                <div className="schedule-version-check-raw-content">
                                  <ScorecardPanel scorecard={displayedScoreSnapshot} loading={busy} />
                                  <div className={displayedPolicyRecorded ? "schedule-policy-snapshot" : "schedule-policy-snapshot is-legacy"} aria-label="本版本人力策略与日期口径">
                                    {displayedPolicyRecorded ? (
                                      <>
                                        <span>本版本人力策略</span>
                                        <strong>{staffingStrategyLabel(displayedPolicySnapshot?.strategy)}</strong>
                                        <small>日期规则 {displayedPolicySnapshot?.holidays?.length || 0} 条 · 未登记日期按普通工作日</small>
                                      </>
                                    ) : (
                                      <>
                                        <span>本版本人力策略</span>
                                        <strong>未记录</strong>
                                        <small>该版本生成时未记录日期规则与人力策略。</small>
                                      </>
                                    )}
                                    {displayedStaffingMetricsRecorded && (
                                <div className="schedule-policy-metrics" aria-label="本版本额外人力与用工量">
                                        <span><small>计划额外</small><strong>{displayedScoreSnapshot.buffer_staff_planned ?? 0} 人次</strong></span>
                                        <span><small>实际补足</small><strong>{displayedScoreSnapshot.buffer_staff_actual ?? 0} 人次</strong></span>
                                        <span><small>未补足</small><strong>{displayedScoreSnapshot.buffer_staff_unmet ?? 0} 人次</strong></span>
                                        <span><small>总工时</small><strong>{displayedScoreSnapshot.scheduled_paid_hours ?? 0} 小时</strong></span>
                                        <span><small>排班人次</small><strong>{displayedScoreSnapshot.scheduled_assignment_count ?? 0}</strong></span>
                                      </div>
                                    )}
                                  </div>
                                </div>
                              </details>
                            </>
                          )}
                        </motion.div>
                      ) : viewSummaryLoading ? (
                        <motion.div key="version-check-loading" className="schedule-version-check-empty" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.18 }}><Loader2 className="spin" size={18} /><span>正在读取所选版本、周与岗位范围的检查结果。</span></motion.div>
                      ) : null}
                    </AnimatePresence>
                  </div>
              )}
            />
          )}

          {requestWorkflowError && (
            <div className="inline-warning schedule-request-hint-warning" role="status">
              <span>待决定需求暂时读取失败，当前只显示已生效的请假、不可排与班次意愿。</span>
              <button type="button" className="mini-link-button" onClick={() => void loadRequestWorkflow()}>重试</button>
            </div>
          )}
          {scheduleReadable ? (
            <>
              <div className="schedule-matrix-toolbar" aria-label="班表主区操作">
                {currentCycle && <ScheduleWeekPicker cycle={currentCycle} weekStart={weekStart} busy={busy} onChange={changeWeek} />}
                <div className="schedule-employee-filter" onPointerDownCapture={() => {
                  if (!employeeFilterId) captureMatrixViewAnchor();
                }}>
                  <label>
                    <span className="sr-only">选择一名员工</span>
                    <GlassSelect
                      className="schedule-employee-select"
                      value={employeeFilterId ? String(employeeFilterId) : ""}
                      options={employeeOptions}
                      placeholder={busy ? "正在读取员工" : "全部员工"}
                      ariaLabel="按员工筛选班表"
                      onChange={(value) => value ? selectEmployeeFilter(value) : clearEmployeeFilter()}
                      disabled={!cycleId || busy || !employees.length}
                      searchable
                      searchPlaceholder="搜索姓名、花名或工号"
                    />
                  </label>
                  {employeeFilterId && (
                    <><button type="button" className="icon-button schedule-clear-filter" title="显示全部员工" aria-label="显示全部员工" disabled={busy} onClick={clearEmployeeFilter}>
                      <X size={15} />
                    </button>
                    <button ref={employeeDetailTriggerRef} type="button" className="button schedule-employee-detail-button" onClick={() => {
                      setEmployeeDetailOpen((current) => !current);
                      setDecisionDrawerOpen(false);
                      if (!employeeDetailOpen) void loadViewSummary();
                    }} aria-expanded={employeeDetailOpen} aria-controls="schedule-employee-detail">
                      <UserCircle size={16} /><span>{employeeDetailOpen ? "收起详情" : "计划与风险"}</span>
                    </button></>
                  )}
                </div>
                <div className="schedule-matrix-actions">
                  <button
                    type="button"
                    className="button schedule-demand-toggle"
                    aria-pressed={showRequestHints}
                    title={showRequestHints ? "隐藏单元格里的个人需求提示；班次含义不变" : "在单元格里显示个人需求提示；不改变班次含义"}
                    onClick={() => setShowRequestHints((current) => !current)}
                  >
                    <Notepad size={16} aria-hidden="true" />
                    <span>需求提示</span>
                  </button>
                  <IconButton icon={ArrowLeftRight} label={axis === "date" ? "按员工查看" : "按日期查看"} onClick={toggleMatrixAxis} disabled={!cycleId || busy} disabledReason={!cycleId ? "请先选择周期" : "正在读取班表"} />
                  <MatrixDisplayControl rowDensity={matrixRowDensity} onRowDensityChange={setMatrixRowDensity} disabled={!cycleId || busy} disabledReason={!cycleId ? "请先选择周期" : "正在读取班表"} />
                </div>
              </div>
              <div ref={matrixContentRef} className={`schedule-matrix-content${employeeFilterId ? " is-employee-filtered" : ""}`} onFocusCapture={(event) => {
                const cell = (event.target as HTMLElement).closest<HTMLElement>("[data-matrix-cell]");
                if (cell?.dataset.matrixCell) lastMatrixFocusedCellRef.current = cell.dataset.matrixCell;
              }}>
                {displayedMatrix && matrixContainsSelectedEmployee ? <MatrixTable matrix={displayedMatrix} getCellMeta={matrixCellMeta} rowDensity={matrixRowDensity} onCellClick={viewingHistoricalVersion ? undefined : handleMatrixSelectionClick} onCellRangeSelect={viewingHistoricalVersion ? undefined : handleMatrixRangeSelect} onCellShiftDrop={viewingHistoricalVersion ? undefined : handleMatrixShiftDrop} shiftDragDisabledReason={shiftDragDisabledReason} /> : matrix && employeeFilterId ? (
                  <div className="quiet-empty tall schedule-matrix-empty">
                    <UserCircle size={18} />
                    <strong>此版本中没有 {selectedEmployeeOption?.label || "该员工"} 的班表行</strong>
                    <span>已保留所选周和版本。请从上方选择另一名员工，或选择“全部员工”恢复完整班表与原位置。</span>
                  </div>
                ) : (
                  <div className="quiet-empty tall schedule-matrix-empty">
                    {busy ? <><Loader2 className="spin" size={18} /><strong>正在读取班表</strong><span>读取完成后会自动显示当前周期和版本。</span></> : <>
                      <strong>当前版本暂无班表明细</strong>
                      <span>请刷新班表后重试；如问题持续，可回到当前版本重新生成。</span>
                      <button type="button" className="button" onClick={() => refreshMatrix("重试读取班表")} disabled={!cycleId || busy}>重试读取</button>
                    </>}
                  </div>
                )}
              </div>
            </>
          ) : showLoadErrorState ? (
            <div className="quiet-empty tall schedule-matrix-empty schedule-readonly-empty">
              {viewingHistoricalVersion ? <ClockCounterClockwise size={20} /> : <AlertTriangle size={20} />}
              <strong>{viewingHistoricalVersion ? "历史版本读取失败" : "班表读取失败"}</strong>
              <span>{loadError || "读取班表时出错，请重试。"}</span>
              <div className="schedule-empty-actions">
                <button type="button" className="button" onClick={() => refreshMatrix("重试读取班表")} disabled={!cycleId || busy} title={!cycleId ? "请先选择周期" : busy ? "正在读取班表" : "重新读取班表"}>
                  {busy ? <Loader2 className="spin" size={16} /> : null}重试读取
                </button>
                {viewingHistoricalVersion && (
                  <button type="button" className="button" onClick={() => selectVersion(null)} disabled={versionBusy}>
                    <ArrowLeft size={15} aria-hidden="true" />回到当前版本
                  </button>
                )}
              </div>
            </div>
          ) : scheduleLoadingPlaceholder ? (
            <div className="quiet-empty tall schedule-matrix-empty">
              <Loader2 className="spin" size={18} />
              <strong>正在读取班表</strong>
              <span>读取完成后会自动显示当前周期和版本。</span>
            </div>
          ) : showReadonlyEmpty ? (
            <div className="quiet-empty tall schedule-matrix-empty schedule-readonly-empty">
              <ClockCounterClockwise size={20} />
              <strong>{selectedVersion ? "这个历史版本没有班表安排" : "未找到这个历史版本"}</strong>
              <span>{selectedVersion ? "该版本没有可查看的班次明细，班表保持只读。请选择其他历史版本，或回到当前版本查看。" : "该版本可能已被移除或尚未完成读取。请回到当前版本，或在历史版本时间线中重新选择。"}</span>
              <div className="schedule-empty-actions">
                <button type="button" className="button" onClick={() => selectVersion(null)} disabled={versionBusy}>
                  <ArrowLeft size={15} aria-hidden="true" />回到当前版本
                </button>
                <button type="button" className="button" onClick={() => setReviewSection("history")}>
                  <ClockCounterClockwise size={15} aria-hidden="true" />查看历史版本
                </button>
              </div>
            </div>
          ) : showNoVersionEmpty ? (
            <section className="schedule-empty-state" aria-label="开始排班">
              <div className="schedule-empty-head">
                <h2>这个周期还没有班表</h2>
                <p>生成第一张班表后，可逐格调整、核对影响并确认；确认后的版本作为当前执行班表。</p>
              </div>
              {pendingRequestCount > 0 && (
                <div className="schedule-empty-pending">
                  <Notepad size={16} aria-hidden="true" />
                  <span><strong>{pendingRequestCount} 项个人需求待决定</strong>，可先去处理，也可直接按已纳入需求生成。</span>
                  {onNavigate && (
                    <button type="button" className="mini-link-button" onClick={() => onNavigate("cycleDemand")}>
                      去处理待决定<ArrowRight size={12} aria-hidden="true" />
                    </button>
                  )}
                </div>
              )}
              {emptyBlockingNote && (
                <div className="inline-warning schedule-empty-blocker" role="status">
                  <AlertTriangle size={16} aria-hidden="true" />
                  <div>
                    <strong>{emptyBlockingNote.title}</strong>
                    <span>{emptyBlockingNote.detail}</span>
                  </div>
                </div>
              )}
              <div className="schedule-empty-actions">
                {emptyPrimaryIsGenerate ? (
                  <IconButton
                    icon={candidateBatchActive ? Loader2 : Sparkles}
                    label={emptyPrimaryLabel}
                    onClick={startCandidateBatch}
                    disabled={Boolean(candidateBatchStartDisabledReason)}
                    disabledReason={candidateBatchStartDisabledReason}
                    primary
                    spinning={candidateBatchActive}
                  />
                ) : (
                  <button
                    type="button"
                    className="button primary"
                    onClick={() => {
                      if (emptyAttention) onNavigate?.(emptyAttention.target);
                      else onNavigate?.("positionCpd");
                    }}
                  >
                    {emptyAttention ? <AlertTriangle size={16} aria-hidden="true" /> : <ArrowRight size={16} aria-hidden="true" />}
                    <span>{emptyPrimaryLabel}</span>
                  </button>
                )}
                {emptySecondaryLabel && (
                  emptySecondaryIsGenerate ? (
                    <IconButton
                      icon={candidateBatchActive ? Loader2 : Sparkles}
                      label={emptySecondaryLabel}
                      onClick={startCandidateBatch}
                      disabled={Boolean(candidateBatchStartDisabledReason)}
                      disabledReason={candidateBatchStartDisabledReason}
                      spinning={candidateBatchActive}
                    />
                  ) : (
                    <button type="button" className="button" onClick={() => onNavigate?.("cycleDemand")}>
                      <Notepad size={16} aria-hidden="true" />
                      <span>{emptySecondaryLabel}</span>
                    </button>
                  )
                )}
              </div>
              {emptyPrimaryIsGenerate && candidateBatchStartDisabledReason && (
                <small className="schedule-empty-note">{candidateBatchStartDisabledReason}</small>
              )}
            </section>
          ) : (
            <div className="quiet-empty tall schedule-matrix-empty">
              <strong>尚未选择周期</strong>
              <span>请在顶栏选择周期后查看班表。</span>
            </div>
          )}
        </div>
        <AnimatePresence initial={false}>
          {employeeFilterId && employeeDetailOpen && (
            <motion.aside
              id="schedule-employee-detail"
              className="schedule-side-stack schedule-employee-detail is-open"
              aria-label={`${selectedEmployeeOption?.label || "所选员工"}的计划与风险`}
              initial={{ opacity: 0, x: 14 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: 14 }}
              transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
              onKeyDown={(event) => {
                if (event.key !== "Escape") return;
                event.preventDefault();
                setEmployeeDetailOpen(false);
                window.requestAnimationFrame(() => employeeDetailTriggerRef.current?.focus({ preventScroll: true }));
              }}
            >
              <div className="schedule-decision-drawer-heading">
                <div>
                  <span>计划与本版本风险</span>
                  <strong>{selectedEmployeeOption?.label || selectedEmployeeSummary?.employee_name || "所选员工"}</strong>
                </div>
                <button ref={employeeDetailCloseRef} type="button" className="icon-button schedule-decision-close" onClick={() => {
                  setEmployeeDetailOpen(false);
                  window.requestAnimationFrame(() => employeeDetailTriggerRef.current?.focus({ preventScroll: true }));
                }} title="关闭员工详情并回到班表工具栏" aria-label="关闭员工详情并回到班表工具栏">
                  <X size={16} />
                </button>
              </div>
              <div className="schedule-employee-detail-context">
                <span>{formatDate(weekStart, dateFormat)}–{formatDate(weekEnd, dateFormat)}</span>
                <strong>{viewSummary?.source?.version_name || selectedVersion?.version_name || "当前工作版本"}</strong>
                <small>{viewingHistoricalVersion ? "历史版本，只读" : "当前工作版本"}{viewSummaryLoading ? " · 正在更新" : ""}</small>
              </div>
              {viewSummaryError && <div className="inline-warning" role="alert">详情读取失败，已保留班表与上一份上下文。<button type="button" className="mini-link-button" onClick={() => void loadViewSummary()}>重试</button></div>}
              {selectedEmployeeSummary ? (
                <div className="schedule-employee-detail-body">
                  <div className="schedule-employee-metrics">
                    <div><span>计划工时</span><strong>{selectedEmployeeSummary.planned_hours.toLocaleString("zh-CN", { maximumFractionDigits: 2 })} 小时</strong></div>
                    <div><span>班次数</span><strong>{selectedEmployeeSummary.assignment_count}</strong></div>
                    <div><span>冲突</span><strong>{selectedEmployeeSummary.conflict_count}</strong></div>
                  </div>
                  <div className="schedule-employee-positions">
                    <span>岗位范围</span>
                    <strong>{selectedEmployeeSummary.positions.join("、") || "本周未记录岗位"}</strong>
                    {!selectedEmployeeSummary.hours_complete && <small>部分班次缺少可用时间定义；工时仅显示服务端可确认部分。</small>}
                  </div>
                  <section className="schedule-employee-risk-list" aria-label="本版本风险">
                    <div className="schedule-employee-risk-heading"><span>冲突、不可排与偏好</span><strong>{selectedEmployeeIssues.length ? `${selectedEmployeeIssues.length} 项` : "无"}</strong></div>
                    {selectedEmployeeIssues.length ? selectedEmployeeIssues.slice(0, 6).map((issue, index) => (
                      <article key={`${issue.conflict_date}-${issue.conflict_type}-${index}`} className={issue.severity === "error" ? "is-error" : "is-warning"}>
                        <span>{formatDate(issue.conflict_date, dateFormat)} · {ruleDisplayLabel(issue.conflict_type)}</span>
                        <strong>{issue.message}</strong>
                        <small>{issue.next_action}</small>
                      </article>
                    )) : <div className="quiet-empty compact">服务端未返回该员工在本周、本版本的冲突、不可排或偏好风险。</div>}
                    {selectedEmployeeIssues.length > 6 && <small>显示前 6 项，共 {selectedEmployeeIssues.length} 项。</small>}
                  </section>
                  <small className="schedule-hours-basis">工时依据：{viewSummary?.source?.hours_basis === "publication_frozen_times" ? "确认时保存的班次时间" : "当前班次时间"}。</small>
                </div>
              ) : viewSummaryLoading ? (
                <div className="quiet-empty compact"><Loader2 className="spin" size={17} />正在读取所选员工的计划与风险</div>
              ) : (
                <div className="quiet-empty compact">该员工在所选周、岗位范围和版本中没有服务端摘要。班表筛选保持不变，可重试或清除筛选。</div>
              )}
            </motion.aside>
          )}
        </AnimatePresence>
        {hasDecisionContext && (
          <>
            <button
              ref={decisionToggleRef}
              type="button"
              className="schedule-decision-toggle"
              aria-controls="schedule-decision-drawer"
              aria-expanded={decisionDrawerOpen}
              onClick={() => decisionDrawerOpen ? closeDecisionDrawer() : setDecisionDrawerOpen(true)}
            >
              <span>{decisionDrawerOpen ? "收起调整面板" : "继续调整"}</span>
              <small>{selectedCell ? `${formatDate(selectedCell.date, dateFormat)} · ${selectedCell.employeeLabel}` : decisionStage === "local" ? "已选范围" : "替换人员"}</small>
            </button>
            <ScheduleDecisionDrawerHost portal={decisionStage === "local"}>
            <div id="schedule-decision-drawer" className={`schedule-side-stack${decisionStage === "local" ? " schedule-local-reschedule-drawer" : ""}${decisionDrawerOpen ? " is-open" : ""}${selectedCell ? " has-selection" : ""}`} onKeyDown={(event) => {
              if (event.key !== "Escape" || !decisionDrawerOpen) return;
              event.preventDefault();
              closeDecisionDrawer();
            }}>
              <div className="schedule-decision-drawer-heading">
                <div>
                  <span>{decisionStage === "cell" ? "调整班次" : decisionStage === "candidate" ? "替换人员" : "局部重排"}</span>
                  <strong>{selectedCell ? `${formatDate(selectedCell.date, dateFormat)} · ${selectedCell.employeeLabel}` : decisionStage === "local" ? "选择范围并执行操作" : "选择替换人员"}</strong>
                </div>
                <button ref={decisionCloseRef} type="button" className="icon-button schedule-decision-close" onClick={closeDecisionDrawer} title="关闭调整面板并回到矩阵" aria-label="关闭调整面板并回到矩阵">
                  <X size={16} />
                </button>
              </div>
              <AnimatePresence initial={false} mode="sync">
                <motion.div key={decisionStage} className="schedule-decision-content" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}>
                {decisionStage === "cell" && <div className={selectedCell ? "panel selected-cell-inspector is-selected" : "panel selected-cell-inspector"}>
                  {selectedCell ? (
                    <div className="selected-cell-panel cell-shift-panel">
                      <CellShiftEditor
                        cell={selectedCell}
                        shifts={shifts}
                        currentShiftId={currentCellShiftId}
                        hints={selectedCellHints}
                        conflictCount={selectedCell.relatedConflicts.length}
                        hardConflict={selectedCell.relatedConflicts.some((row) => rowValue(row, "severity") === "error")}
                        blockerCount={selectedCell.requestBlockers.length}
                        targetShiftId={shiftChangeTarget}
                        preview={shiftChangePreview}
                        loading={shiftChangeLoading}
                        applying={shiftChangeApplying}
                        error={shiftChangeError}
                        locked={selectedCell.locked}
                        lockLoading={lockLoading}
                        editDisabledReason={shiftEditDisabledReason}
                        onChoose={(target) => void previewShiftChange(target)}
                        onApply={() => void applyShiftChange()}
                        onReset={resetShiftChange}
                        onUnlock={() => void applyLockChange(false, { keepDrawerOpen: true, skipConfirm: true })}
                        onOpenDemand={onNavigate ? () => onNavigate("cycleDemand") : undefined}
                      />
                      <details className="selected-cell-routine-actions cell-shift-more">
                        <summary>
                          <span>更多信息与操作</span>
                          <small>{cellMoreSummary || (selectedCell.locked ? "相关冲突、补班/换班、找人替换" : "相关冲突、补班/换班、找人替换与锁定")}</small>
                        </summary>
                        <div className="selected-cell-routine-actions-content">
                          {(selectedCell.relatedConflicts.length > 0 || selectedCell.requestBlockers.length > 0) && (
                            <section className="selected-cell-section" aria-label="当前相关冲突与不可排">
                              <span className="selected-cell-section-label">当前相关冲突与不可排</span>
                              {selectedCell.relatedConflicts.length > 0 && (
                                <div className="selected-cell-list">
                                  <strong>相关冲突</strong>
                                  {selectedCell.relatedConflicts.slice(0, 4).map((row, index) => (
                                    <span key={`${rowValue(row, "id") || index}`}>{severityLabel(rowValue(row, "severity"))}：{rowValue(row, "message")}</span>
                                  ))}
                                </div>
                              )}
                              {selectedCell.requestBlockers.length > 0 && (
                                <div className="selected-cell-list">
                                  <strong>不可排 / 休息</strong>
                                  {selectedCell.requestBlockers.slice(0, 4).map((row, index) => (
                                    <span key={`${rowValue(row, "id") || index}`}>{rowValue(row, "message") || requestCellLabel(row)}</span>
                                  ))}
                                </div>
                              )}
                            </section>
                          )}
                          {selectedCellHints.length > 3 && (
                            <section className="selected-cell-section" aria-label="全部需求提示">
                              <span className="selected-cell-section-label">全部需求提示</span>
                              <div className="selected-cell-list">
                                {selectedCellHints.map((hint, index) => (
                                  <span key={`${hint.tone}-${hint.fullLabel}-${index}`} className={`selected-cell-request tone-${hint.tone}`} title={hint.title}>{hint.fullLabel || hint.label}</span>
                                ))}
                              </div>
                            </section>
                          )}
                          {(adjustmentRequestsLoading || adjustmentRequestsError || adjustmentRequests.length > 0) && (
                            <section className="selected-cell-section adjustment-request-entry" aria-label="与当前班次有关的补班或换班登记">
                              <span className="selected-cell-section-label">补班 / 换班登记</span>
                              {adjustmentRequestsLoading ? (
                                <div className="selected-cell-quiet adjustment-request-entry-status"><Loader2 className="spin" size={16} />正在读取与这个班次有关的登记…</div>
                              ) : adjustmentRequestsError ? (
                                <div className="workflow-error-action">
                                  <div className="inline-warning" role="alert">{adjustmentRequestsError}</div>
                                  <button type="button" className="button" onClick={() => void loadRelatedAdjustmentRequests(selectedCell)}>重新读取</button>
                                </div>
                              ) : (
                                <>
                                  <div className="adjustment-request-options" aria-label="相关补班或换班登记">
                                    {adjustmentRequests.map((request) => (
                                      <button
                                        key={request.request_id}
                                        type="button"
                                        className={`adjustment-request-option${selectedAdjustmentRequest?.request_id === request.request_id ? " is-selected" : ""}`}
                                        onClick={() => selectAdjustmentRequest(request)}
                                        aria-pressed={selectedAdjustmentRequest?.request_id === request.request_id}
                                      >
                                        <span>{request.request_kind === "fill" ? "补班" : "换班"}</span>
                                        <strong>{adjustmentRequestSentence(request)}</strong>
                                        <small className={request.is_expired ? "is-expired" : ""}>{request.status_label}{request.is_expired ? " · 班表已变化" : ""}</small>
                                      </button>
                                    ))}
                                  </div>
                                  <button
                                    type="button"
                                    className="button primary adjustment-request-preview-action"
                                    onClick={() => selectedAdjustmentRequest && void previewAdjustmentRequest(selectedAdjustmentRequest)}
                                    disabled={!selectedAdjustmentRequest}
                                    title={selectedAdjustmentRequest?.is_expired ? "查看为什么这条登记已经过期" : "先查看会改变什么，再决定是否应用"}
                                  >
                                    查看调整结果
                                  </button>
                                </>
                              )}
                            </section>
                          )}
                          <section className="selected-cell-section" aria-label="其他班次操作">
                            <span className="selected-cell-section-label">其他操作</span>
                            <div className="selected-cell-actions">
                              <button type="button" className="button" onClick={requestCandidatesForSelectedCell} disabled={Boolean(candidateDisabledReason)} title={candidateDisabledReason || "找人替换当前班次"}>
                                <Sparkles size={16} />
                                <span>找人替换</span>
                              </button>
                              {!selectedCell.locked && (
                                <button type="button" className="button" onClick={() => void applyLockChange(true)} disabled={Boolean(lockDisabledReason)} title={lockDisabledReason || "锁定当前班次"}>
                                  <LockKeyhole size={16} />
                                  <span>{lockLoading ? "处理中" : "锁定"}</span>
                                </button>
                              )}
                            </div>
                            {lockDisabledReason && <small className="selected-cell-action-note">{lockDisabledReason}</small>}
                            {lockResult && <div className="selected-cell-result" aria-live="polite" aria-atomic="true">{lockResult}</div>}
                          </section>
                        </div>
                      </details>
                    </div>
                  ) : <div className="quiet-empty compact">点击班表中的单元格，切换班次或改为休息。</div>}
                </div>}
                {decisionStage === "request" && selectedAdjustmentRequest && (
                <AdjustmentRequestPanel
                  request={selectedAdjustmentRequest}
                  preview={adjustmentRequestPreview}
                  loading={adjustmentRequestPreviewLoading}
                  applyLoading={adjustmentRequestApplyLoading}
                  decisionLoading={adjustmentRequestDecisionLoading}
                  error={adjustmentRequestError}
                  result={adjustmentRequestResult}
                  onBackToCell={returnFromAdjustmentRequest}
                  onRetry={() => void previewAdjustmentRequest(selectedAdjustmentRequest)}
                  onApply={() => void applyAdjustmentRequest()}
                  onDecision={(action) => void decideAdjustmentRequest(action)}
                  onReturnSchedule={closeDecisionDrawer}
                />
                )}
                {decisionStage === "local" && (
                <LocalReschedulePanel
                  startDate={localStartDate}
                  endDate={localEndDate}
                  positions={localPositions}
                  positionOptions={localPositionOptions}
                  employeeIds={localEmployeeIds}
                  includeLocked={localIncludeLocked}
                  preserveManual={localPreserveManual}
                  objectiveMode={localObjectiveMode}
                  preview={localPreview}
                  loading={localLoading}
                  applyLoading={localApplyLoading}
                  error={localError}
                  result={decisionStage === "local" ? workflowResult : ""}
                  unavailableReason={workflowUnavailableReason}
                  previewExpired={sessionPreviewExpired}
                  cycleId={cycleId!}
                  employees={employees}
                  positionRows={positions}
                  shifts={shifts}
                  onBatchFinished={async () => {
                    await load();
                    setWorkflowResult("事项已保存；班表、冲突和版本已刷新。可继续框选另一段范围。");
                  }}
                  onToast={onToast}
                  onStartDateChange={(value) => { setLocalStartDate(value); setMatrixLocalRange(null); setLocalPreview(null); setWorkflowResult(""); }}
                  onEndDateChange={(value) => { setLocalEndDate(value); setMatrixLocalRange(null); setLocalPreview(null); setWorkflowResult(""); }}
                  onEmployeeIdsChange={(value) => { setLocalEmployeeIds(value); setMatrixLocalRange(null); setLocalPreview(null); setWorkflowResult(""); }}
                  onPositionsChange={(value) => { setLocalPositions(value); setLocalPreview(null); setWorkflowResult(""); }}
                  onIncludeLockedChange={(value) => { setLocalIncludeLocked(value); setLocalPreview(null); setWorkflowResult(""); }}
                  onPreserveManualChange={(value) => { setLocalPreserveManual(value); setLocalPreview(null); setWorkflowResult(""); }}
                  onObjectiveModeChange={(value) => { setLocalObjectiveMode(value); setLocalPreview(null); setWorkflowResult(""); }}
                  onClearPreview={() => { setLocalPreview(null); setLocalError(""); setWorkflowResult(""); }}
                  onPreview={() => void previewLocalReschedule()}
                  onApply={() => void applyLocalReschedule()}
                />
                )}
                {decisionStage === "candidate" && (
                <CandidateRecommendationPanel
                  target={candidateTarget}
                  response={candidateResponse}
                  preview={candidatePreview}
                  adjustPreview={adjustPreview}
                  loading={candidateLoading}
                  adjustLoading={adjustLoading}
                  applyLoading={adjustApplyLoading}
                  error={candidateError}
                  adjustError={adjustError}
                  force={candidateForce}
                  allowForce={candidateForceAllowed}
                  result={decisionStage === "candidate" ? workflowResult : ""}
                  unavailableReason={workflowUnavailableReason}
                  previewExpired={sessionPreviewExpired}
                  onForceChange={handleCandidateForceChange}
                  onBack={clearCandidatePreview}
                  onReturnToCell={closeCandidateWorkflow}
                  onRetry={() => { if (candidateTarget) void requestCandidates(candidateTarget); }}
                  onPreview={(candidate) => void previewCandidateAdjust(candidate, candidateForce)}
                  onApply={() => void applyCandidateAdjust()}
                />
                )}
                </motion.div>
              </AnimatePresence>
            </div>
            </ScheduleDecisionDrawerHost>
          </>
        )}
        {cycleId && publicationStatus && (
          <SchedulePublicationPanel
            cycleId={cycleId}
            status={publicationStatus}
            history={publicationHistory}
            open={publicationDrawerOpen}
            onClose={() => setPublicationDrawerOpen(false)}
            onChanged={refreshPublicationView}
            onToast={onToast}
          />
        )}
      </div>
    </section>
  );
}
