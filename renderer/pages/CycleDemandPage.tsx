import { Archive, ArrowsClockwise as RefreshCw, CalendarPlus, CaretDown, CaretUp, CheckCircle as CheckCircle2, DownloadSimple as ArrowDownToLine, FileArrowDown as FileInput, FileXls, FloppyDisk as Save, Info, ListChecks, Scales, Sparkle as Sparkles, SpinnerGap, Table as Table2, WarningCircle as CircleAlert, X } from "@phosphor-icons/react";
import type { Icon as PhosphorIcon } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { createPortal } from "react-dom";
import { useCallback, useContext, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type SetStateAction } from "react";
import { scheduler } from "../api";
import { EmployeeLabelFieldsContext, saveMatrixAxis, storedMatrixAxis, useCurrentCycle, useDirtyRegistration, useLeaveGuard } from "../contexts";
import type { AnyRow, MatrixAxis, RequestWorkflowHistoryEntry, RequestWorkflowItem } from "../types";
import { useCycleDemandData } from "../hooks/useCycleDemandData";
import { ForecastImportDialog } from "../components/controls/ForecastImportDialog";
import { GlassDatePicker } from "../components/controls/GlassDatePicker";
import { GlassMultiSelect } from "../components/controls/GlassMultiSelect";
import { IconButton } from "../components/controls/IconButton";
import { NumericInput } from "../components/controls/NumericInput";
import { InfoTip } from "../components/controls/InfoTip";
import { ImportButton } from "../components/controls/ImportButton";
import { MatrixAxisToggle } from "../components/controls/MatrixAxisToggle";
import { BusyOverlay } from "../components/feedback/BusyOverlay";
import { PageHeader } from "../components/layout/PageHeader";
import { RequestItemList } from "../components/cycle/RequestItemList";
import { RequestRemarks } from "../components/cycle/RequestRemarks";
import { StaffingComparisonOverlay } from "../components/cycle/StaffingComparisonOverlay";
import { EditableGrid } from "../components/tables/EditableGrid";
import { MatrixTable } from "../components/tables/MatrixTable";
import { failureMessage, notifyFailure } from "../utils/errors";
import { buildRequestMatrix } from "../utils/schedule";
import { activePositionOptions, rowValue, splitMultiValue } from "../utils/rows";
import {
  CYCLE_DEMAND_REQUEST_MATRIX_AXIS_STORAGE_KEY,
  EMPTY_REQUEST_WORKFLOW,
  REQUEST_TEMPLATE_SCOPE_STORAGE_KEY,
  automaticCycleName,
  importStatusLabel,
  importTone,
  previewForecastDraftRows,
  validDate,
  type ImportState,
  type ImportStateStatus,
  type OperationFeedback,
  type RequestDecisionFeedback,
  type RequestHistoryState,
} from "../utils/cycleDemandPage";

const REQUEST_TABS = ["overview", "pending", "all"] as const;
type RequestTab = typeof REQUEST_TABS[number];
type PrepAction = "loading" | "error" | "pick" | "import" | "decide" | "save" | "schedule" | "form";
type PrepConclusion = {
  tone: "loading" | "ready" | "warning" | "blocked";
  icon: PhosphorIcon;
  headline: string;
  detail: string;
};

export function CycleDemandPage({
  onRefresh,
  onToast,
  onGoSchedule,
  isActive = true,
}: {
  onRefresh: () => void | Promise<void>;
  onToast: (message: string) => void;
  onGoSchedule: () => void;
  isActive?: boolean;
}) {
  const { cycles, currentCycle, currentCycleId: cycleId, requestCycleChange } = useCurrentCycle();
  const { confirmLeave } = useLeaveGuard();
  const today = new Date().toISOString().slice(0, 10);
  const [form, setForm] = useState(() => ({ name: automaticCycleName(today, today), start_date: today, end_date: today }));
  const [formBaseline, setFormBaseline] = useState(() => JSON.stringify({ name: automaticCycleName(today, today), start_date: today, end_date: today }));
  const {
    legacyDemandPreview,
    rowsLoaded,
    setRowsLoaded,
    requestWorkflow,
    setRequestWorkflow,
    positions,
    requestPositionScope,
    setRequestPositionScope,
    requestWorkflowLoading,
    requestWorkflowError,
    setRequestWorkflowError,
    forecastRows,
    setForecastRows,
    forecastBaseline,
    selectedForecastRows,
    setSelectedForecastRows,
    busy,
    setBusy,
    loadError,
    setLoadError,
    load,
    refreshRequestWorkflow,
  } = useCycleDemandData({ cycleId, isActive });
  const [decidingRequestId, setDecidingRequestId] = useState<number | null>(null);
  const [requestDecisionFeedback, setRequestDecisionFeedback] = useState<RequestDecisionFeedback | null>(null);
  const [requestHistories, setRequestHistories] = useState<Record<number, RequestHistoryState>>({});
  const [requestTemplateBusy, setRequestTemplateBusy] = useState(false);
  const [requestTab, setRequestTab] = useState<RequestTab>("overview");
  const [forecastExpanded, setForecastExpanded] = useState(false);
  const [forecastBatchPercent, setForecastBatchPercent] = useState("0");
  const [showForecastImport, setShowForecastImport] = useState(false);
  const [newCycleOpen, setNewCycleOpen] = useState(false);
  const firstCycle = !cycles.length && !cycleId;
  const [staffingComparisonOpen, setStaffingComparisonOpen] = useState(false);
  const [retiringLegacyDemand, setRetiringLegacyDemand] = useState(false);
  const [shellNoticeHost, setShellNoticeHost] = useState<HTMLElement | null>(null);
  const [requestAxis, setRequestAxis] = useState<MatrixAxis>(() => storedMatrixAxis(CYCLE_DEMAND_REQUEST_MATRIX_AXIS_STORAGE_KEY, "employee"));
  const [importStates, setImportStates] = useState<Record<string, ImportState>>({});
  const [operationFeedback, setOperationFeedback] = useState<OperationFeedback | null>(null);
  const loadedCycleIdRef = useRef<number | null | undefined>(undefined);
  const newCycleTriggerRef = useRef<HTMLButtonElement>(null);
  const newCycleSurfaceRef = useRef<HTMLElement>(null);
  const staffingComparisonTriggerRef = useRef<HTMLButtonElement>(null);
  const requestPanelRef = useRef<HTMLElement>(null);
  const requestTabRefs = useRef<Record<RequestTab, HTMLButtonElement | null>>({ overview: null, pending: null, all: null });
  const previousPendingCountRef = useRef(0);
  const employeeLabelFields = useContext(EmployeeLabelFieldsContext);
  const shortTransition = { duration: 0.18, ease: [0.16, 1, 0.3, 1] as const };
  const smoothDisclosureTransition = { duration: 0.38, ease: [0.16, 1, 0.3, 1] as const };
  const surfaceSpring = { type: "spring" as const, bounce: 0, duration: 0.42 };
  const formDirty = JSON.stringify(form) !== formBaseline;
  const forecastDirty = rowsLoaded && JSON.stringify(forecastRows) !== forecastBaseline;
  useDirtyRegistration("cycle-demand-new-cycle", "未创建的新周期草稿", formDirty);
  useDirtyRegistration("cycle-demand-forecast", "当前周期的预测修正", forecastDirty);
  const requestMatrix = useMemo(
    () => buildRequestMatrix(
      requestWorkflow.items
        .filter((item) => item.requirement_level !== "note" && item.decision_status !== "cancelled")
        .map((item) => ({ ...item })),
      requestAxis,
      currentCycle ?? undefined,
      employeeLabelFields,
    ),
    [currentCycle, employeeLabelFields, requestAxis, requestWorkflow.items],
  );
  const requestPositionOptions = useMemo(() => activePositionOptions(positions), [positions]);
  const requestPositionNames = useMemo(() => {
    const activeValues = new Set(requestPositionOptions.map((option) => option.value));
    return splitMultiValue(requestPositionScope).filter((position) => activeValues.has(position));
  }, [requestPositionOptions, requestPositionScope]);
  const staffingComparisonScope = useMemo(
    () => requestPositionOptions.map((option) => option.value),
    [requestPositionOptions],
  );
  useEffect(() => {
    saveMatrixAxis(CYCLE_DEMAND_REQUEST_MATRIX_AXIS_STORAGE_KEY, requestAxis);
  }, [requestAxis]);
  useEffect(() => {
    try {
      window.localStorage.setItem(REQUEST_TEMPLATE_SCOPE_STORAGE_KEY, requestPositionScope);
    } catch {
      // A local preference failure must not block template collection.
    }
  }, [requestPositionScope]);
  const requestRemarks = useMemo(
    () => requestWorkflow.items.filter((item) => item.requirement_level === "note"),
    [requestWorkflow.items],
  );
  const requestItems = useMemo(
    () => [...requestWorkflow.items]
      .filter((item) => item.requirement_level !== "note")
      .sort((left, right) => left.request_date.localeCompare(right.request_date)
        || left.employee_name.localeCompare(right.employee_name, "zh-CN")
        || left.request_id - right.request_id),
    [requestWorkflow.items],
  );
  const visibleRemarks = useMemo(
    () => requestRemarks.filter((item) => item.decision_status !== "cancelled"),
    [requestRemarks],
  );
  const pendingRequests = useMemo(
    () => requestItems.filter((item) => item.decision_status === "pending"),
    [requestItems],
  );
  const decisionSummary = useMemo(() => ({
    adopted: requestItems.filter((item) => item.decision_status === "adopted").length,
    rejected: requestItems.filter((item) => item.decision_status === "rejected").length,
    applied: requestItems.filter((item) => item.decision_status === "applied").length,
    cancelled: requestItems.filter((item) => item.decision_status === "cancelled").length,
  }), [requestItems]);
  const requestTotal = requestWorkflow.summary.total;
  const pendingCount = requestWorkflow.summary.pending_decision;
  const noteCount = visibleRemarks.length;
  const requestEntryCount = Math.max(0, requestTotal - noteCount);
  const requestCheckSummary = requestEntryCount > 0
    ? `已核对 ${requestEntryCount} 项需求${noteCount ? `、${noteCount} 条备注` : ""}`
    : `已导入 ${noteCount} 条员工备注，没有休假或班次意愿需要纳入排班`;
  const forecastCount = forecastRows.length;
  const riskForecastCount = useMemo(
    () => forecastRows.filter((row) => Boolean(row.over_maximum_risk)).length,
    [forecastRows],
  );
  const correctedForecastCount = useMemo(
    () => forecastRows.filter((row) => {
      const percent = Number(rowValue(row, "correction_percent"));
      return Number.isFinite(percent) && percent !== 0;
    }).length,
    [forecastRows],
  );
  const importEntries = useMemo(() => Object.values(importStates).filter((state) => state.status !== "idle"), [importStates]);
  const cycleComplete = Boolean(
    currentCycle
      && currentCycle.name
      && validDate(currentCycle.start_date)
      && validDate(currentCycle.end_date)
      && currentCycle.start_date <= currentCycle.end_date,
  );
  const attentionItems = useMemo(() => {
    const items: Array<{ title: string; detail: string; tone: "blocked" | "warning" }> = [];
    if (firstCycle) return items;
    if (!currentCycle) {
      items.push({ title: "尚未选择周期", detail: "请选择已有周期，或新建一个周期后导入流入量预测。", tone: "blocked" });
    } else if (!cycleComplete) {
      items.push({ title: "当前周期信息不完整", detail: "请检查周期名称和起止日期。", tone: "blocked" });
    }
    importEntries.forEach((state) => {
      const tone = importTone(state.status);
      if (tone !== "blocked") return;
      items.push({
        title: `${state.label}：${importStatusLabel(state.status)}`,
        detail: state.detail,
        tone: "blocked",
      });
    });
    return items;
  }, [currentCycle, cycleComplete, firstCycle, importEntries]);
  const attentionTone = attentionItems.some((item) => item.tone === "blocked") ? "blocked" : "warning";
  const OperationFeedbackIcon = operationFeedback?.tone === "success" ? CheckCircle2 : operationFeedback?.tone === "error" ? CircleAlert : Info;

  const noCycleSelected = !firstCycle && !cycleId;
  const dataLoadFailed = Boolean(loadError) && !rowsLoaded && forecastCount === 0;
  const requestLoadFailed = Boolean(requestWorkflowError) && requestWorkflow.items.length === 0;
  const loadingDemand = !dataLoadFailed && !requestLoadFailed && (!rowsLoaded || (requestWorkflowLoading && requestWorkflow.items.length === 0));
  const hasRequests = requestTotal > 0;
  const formActive = firstCycle || newCycleOpen;
  const baseAction: PrepAction = firstCycle
    ? "form"
    : noCycleSelected
      ? "pick"
      : dataLoadFailed || requestLoadFailed
        ? "error"
        : loadingDemand
          ? "loading"
          : forecastDirty
            ? "save"
            : pendingCount > 0
              ? "decide"
              : !hasRequests
                ? "import"
                : "schedule";
  const nextAction: PrepAction = formActive ? "form" : baseAction;
  const importIsPrimary = nextAction === "import";
  const prep: PrepConclusion = (() => {
    if (noCycleSelected) {
      return { tone: "blocked", icon: CircleAlert, headline: "尚未选择周期", detail: "请在顶部选择已有周期；需要新周期时点右上角「新建周期」。" };
    }
    if (dataLoadFailed || requestLoadFailed) {
      return {
        tone: "blocked",
        icon: CircleAlert,
        headline: dataLoadFailed ? "本期数据读取失败" : "个人需求读取失败",
        detail: "请重新读取；已导入的预测和需求不会被修改。",
      };
    }
    if (loadingDemand) {
      return { tone: "loading", icon: SpinnerGap, headline: "正在读取本期准备情况", detail: "正在读取个人需求和流入量预测。" };
    }
    if (forecastDirty) {
      return {
        tone: "warning",
        icon: CircleAlert,
        headline: "预测修正尚未保存",
        detail: `${correctedForecastCount > 0 ? `已修改 ${correctedForecastCount} 条预测修正，` : ""}保存后再离开本页${pendingCount > 0 ? `；另有 ${pendingCount} 项需求待决定` : ""}。`,
      };
    }
    if (pendingCount > 0) {
      return {
        tone: "warning",
        icon: CircleAlert,
        headline: `${pendingCount} 项需求待决定`,
        detail: `客服填写的休假、班次意愿已导入，决定是否纳入排班后再生成班表${forecastCount === 0 ? "；本期还没有流入量预测" : ""}。`,
      };
    }
    if (!hasRequests) {
      return {
        tone: "warning",
        icon: FileInput,
        headline: "还没有导入需求表",
        detail: `先下载需求模板发给客服填写，或直接导入填好的 Excel。${forecastCount > 0 ? `流入量预测已导入 ${forecastCount} 条。` : "没有个人需求时，也可按岗位最低人数直接生成班表。"}`,
      };
    }
    if (forecastCount === 0) {
      return {
        tone: "warning",
        icon: CircleAlert,
        headline: "需求已核对完，还缺流入量预测",
        detail: `${requestCheckSummary}。没有预测时按岗位最低人数兜底；可在下方导入预测。`,
      };
    }
    return {
      tone: "ready",
      icon: CheckCircle2,
      headline: "本期需求已就绪",
      detail: `${requestCheckSummary}；流入量预测 ${forecastCount} 条${riskForecastCount > 0 ? `，其中 ${riskForecastCount} 条超过岗位上限` : ""}。下一步：前往班表生成安排。`,
    };
  })();

  const updateImportState = useCallback((key: string, label: string, status: ImportStateStatus, detail = importStatusLabel(status)) => {
    if (status === "dismissed") {
      setImportStates((current) => {
        if (!(key in current)) return current;
        const next = { ...current };
        delete next[key];
        return next;
      });
      setOperationFeedback((current) => current?.source === "import" ? null : current);
      return;
    }
    setImportStates((current) => ({
      ...current,
      [key]: { label, status, detail },
    }));
    if (status !== "failed") return;
    setOperationFeedback({
      source: "import",
      tone: "error",
      title: `${label}：${importStatusLabel(status)}`,
      detail,
    });
  }, []);

  const refreshDemand = useCallback((action = "刷新", requireGuard = false, refreshShell = true) => {
    if (requireGuard && !confirmLeave(action, ["cycle-demand-new-cycle", "cycle-demand-forecast"])) return;
    if (refreshShell) void onRefresh();
    void Promise.all([load(), refreshRequestWorkflow()]).then(([loaded]) => {
      if (loaded) loadedCycleIdRef.current = cycleId;
    }).catch((error) => notifyFailure(onToast, action, error));
  }, [confirmLeave, load, onRefresh, onToast, refreshRequestWorkflow]);

  useEffect(() => {
    if (!isActive || loadedCycleIdRef.current === cycleId) return;
    setImportStates({});
    setOperationFeedback(null);
    setRequestWorkflow(EMPTY_REQUEST_WORKFLOW);
    setRequestDecisionFeedback(null);
    setRequestHistories({});
    setRequestTab("overview");
    setForecastExpanded(false);
    setDecidingRequestId(null);
    setRowsLoaded(false);
    setLoadError("");
    refreshDemand("读取周期与需求", false, false);
  }, [cycleId, isActive, refreshDemand]);

  useEffect(() => {
    if (!isActive || !newCycleOpen) return;
    const frame = window.requestAnimationFrame(() => newCycleSurfaceRef.current?.querySelector<HTMLButtonElement>(".glass-date-picker-trigger")?.focus({ preventScroll: true }));
    return () => window.cancelAnimationFrame(frame);
  }, [isActive, newCycleOpen]);

  useEffect(() => {
    setShellNoticeHost(isActive ? document.getElementById("app-page-notice-host") : null);
  }, [isActive]);

  useEffect(() => {
    const previous = previousPendingCountRef.current;
    previousPendingCountRef.current = pendingRequests.length;
    if (requestTab !== "pending" || pendingRequests.length >= previous) return undefined;
    const frame = window.requestAnimationFrame(() => {
      const firstAction = requestPanelRef.current?.querySelector<HTMLButtonElement>(".cycle-request-list .request-decision-action:not(:disabled)");
      (firstAction ?? requestTabRefs.current.pending)?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [pendingRequests.length, requestTab]);

  function updateCycleDate(key: "start_date" | "end_date", value: string) {
    setForm((current) => {
      const next = { ...current, [key]: value };
      return { ...next, name: automaticCycleName(next.start_date, next.end_date) };
    });
  }

  async function create() {
    if (!confirmLeave("创建并切换到新周期", ["cycle-demand-new-cycle"])) return;
    setBusy(true);
    try {
      const result = await scheduler.post<{ id: number }>("/cycles", form);
      setFormBaseline(JSON.stringify(form));
      onToast(`已创建周期 #${result.id}`);
      await onRefresh();
      setNewCycleOpen(false);
      requestCycleChange(result.id, { skipGuard: true });
      window.requestAnimationFrame(() => newCycleTriggerRef.current?.focus({ preventScroll: true }));
    } catch (error) {
      notifyFailure(onToast, "创建周期", error);
    } finally {
      setBusy(false);
    }
  }

  async function retireLegacyDemandRows() {
    if (!cycleId || !legacyDemandPreview?.write_guard || retiringLegacyDemand) return;
    if (!window.confirm(`确认停用当前草稿周期的 ${Number(legacyDemandPreview.row_count || 0)} 条旧周期人数？\n\n原记录会保留可追溯，岗位页人数上下限将成为唯一长期人数来源；已确认班表不会改变。`)) return;
    setRetiringLegacyDemand(true);
    try {
      const result = await scheduler.post<{ retired: number }>(`/demand/${cycleId}/retire`, {
        write_guard: legacyDemandPreview.write_guard,
      });
      onToast(`已停用 ${result.retired} 条旧周期人数`);
      await load();
      setOperationFeedback((current) => current?.source === "save" ? null : current);
    } catch (error) {
      const detail = failureMessage("停用旧周期人数", error);
      setOperationFeedback({ source: "save", tone: "error", title: "旧周期人数未停用", detail });
      await load().catch(() => undefined);
    } finally {
      setRetiringLegacyDemand(false);
    }
  }

  const updateForecastRows = useCallback((next: SetStateAction<AnyRow[]>) => {
    setForecastRows((current) => previewForecastDraftRows(typeof next === "function" ? next(current) : next));
    setOperationFeedback((current) => current?.source === "save" ? null : current);
  }, []);

  async function saveForecastCorrections() {
    if (!cycleId || !forecastRows.length) return;
    setBusy(true);
    try {
      const rowsToSave = forecastRows.map((row) => ({ id: row.id, correction_percent: rowValue(row, "correction_percent") }));
      const result = await scheduler.put<{ saved: number }>(`/forecast/${cycleId}/corrections`, { rows: rowsToSave });
      onToast(`已保存 ${result.saved} 条预测修正`);
      await load();
      setOperationFeedback((current) => current?.source === "save" ? null : current);
    } catch (error) {
      setOperationFeedback({ source: "save", tone: "error", title: "预测修正未保存", detail: failureMessage("保存预测修正", error) });
    } finally {
      setBusy(false);
    }
  }

  function applyForecastBatchPercent() {
    const percent = Number(forecastBatchPercent);
    if (!Number.isFinite(percent) || percent < -100) {
      onToast("请输入不低于 -100 的有效百分比");
      return;
    }
    if (!selectedForecastRows.length) {
      onToast("请先勾选要批量修正的预测记录");
      return;
    }
    const ids = new Set(selectedForecastRows.map((row) => row.id));
    updateForecastRows((current) => current.map((row) => ids.has(row.id) ? { ...row, correction_percent: String(percent) } : row));
  }

  const goPending = useCallback(() => {
    setRequestTab("pending");
    window.requestAnimationFrame(() => {
      requestPanelRef.current?.scrollIntoView({ block: "nearest" });
      const firstAction = requestPanelRef.current?.querySelector<HTMLButtonElement>(".cycle-request-list .request-decision-action:not(:disabled)");
      (firstAction ?? requestTabRefs.current.pending)?.focus({ preventScroll: true });
    });
  }, []);

  function handleRequestTabKeyDown(event: ReactKeyboardEvent<HTMLButtonElement>, tab: RequestTab) {
    const index = REQUEST_TABS.indexOf(tab);
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") nextIndex = (index + 1) % REQUEST_TABS.length;
    else if (event.key === "ArrowLeft") nextIndex = (index - 1 + REQUEST_TABS.length) % REQUEST_TABS.length;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = REQUEST_TABS.length - 1;
    if (nextIndex === null) return;
    event.preventDefault();
    const nextTab = REQUEST_TABS[nextIndex];
    setRequestTab(nextTab);
    window.requestAnimationFrame(() => requestTabRefs.current[nextTab]?.focus({ preventScroll: true }));
  }

  async function decideRequest(item: RequestWorkflowItem, decision: string, actionLabel: string) {
    if (!cycleId || decidingRequestId !== null) return;
    setDecidingRequestId(item.request_id);
    setRequestWorkflowError("");
    try {
      const updated = await scheduler.patch<RequestWorkflowItem>(`/requests/${cycleId}/${item.request_id}/decision`, {
        decision,
        write_guard: item.write_guard,
      });
      setRequestWorkflow((current) => ({
        ...current,
        items: current.items.map((row) => row.request_id === updated.request_id ? updated : row),
      }));
      setRequestDecisionFeedback({
        requestId: item.request_id,
        employeeName: item.employee_name,
        previousStatus: item.decision_status,
        message: decision === "adopted"
          ? `已将${item.employee_name || "该员工"}的希望纳入排班`
          : `暂不采用${item.employee_name || "该员工"}的希望`,
      });
      await refreshRequestWorkflow();
    } catch (error) {
      const message = failureMessage(actionLabel, error);
      setRequestWorkflowError(message);
      notifyFailure(onToast, actionLabel, error);
    } finally {
      setDecidingRequestId(null);
    }
  }

  async function undoRequestDecision() {
    if (!cycleId || !requestDecisionFeedback || decidingRequestId !== null) return;
    const item = requestWorkflow.items.find((row) => row.request_id === requestDecisionFeedback.requestId);
    if (!item) return;
    setDecidingRequestId(item.request_id);
    setRequestWorkflowError("");
    try {
      await scheduler.patch<RequestWorkflowItem>(`/requests/${cycleId}/${item.request_id}/decision`, {
        decision: requestDecisionFeedback.previousStatus,
        write_guard: item.write_guard,
      });
      setRequestDecisionFeedback(null);
      await refreshRequestWorkflow();
      onToast("已撤销刚才的决定");
    } catch (error) {
      const message = failureMessage("撤销决定", error);
      setRequestWorkflowError(message);
      notifyFailure(onToast, "撤销决定", error);
    } finally {
      setDecidingRequestId(null);
    }
  }

  async function loadRequestHistory(requestId: number) {
    if (!cycleId) return;
    const current = requestHistories[requestId];
    if (current?.loading || current?.rows.length) return;
    setRequestHistories((items) => ({
      ...items,
      [requestId]: { loading: true, error: "", rows: [] },
    }));
    try {
      const rows = await scheduler.get<RequestWorkflowHistoryEntry[]>(`/requests/${cycleId}/${requestId}/history`);
      setRequestHistories((items) => ({
        ...items,
        [requestId]: { loading: false, error: "", rows },
      }));
    } catch (error) {
      setRequestHistories((items) => ({
        ...items,
        [requestId]: { loading: false, error: failureMessage("读取修改记录", error), rows: [] },
      }));
    }
  }

  async function downloadRequestTemplate() {
    if (!cycleId || !requestPositionNames.length) {
      onToast(!cycleId ? "请先选择周期" : "请至少选择一个岗位");
      return;
    }
    setRequestTemplateBusy(true);
    try {
      const path = await scheduler.chooseExportPath(`个人需求标准模板_${cycleId}.xlsx`);
      if (!path) return;
      const result = await scheduler.post<{ path: string }>("/exports/request_template", {
        cycle_id: cycleId,
        path,
        position_scope: requestPositionNames,
      });
      onToast(`已生成需求模板：${result.path}`);
      setOperationFeedback((current) => current?.source === "template" ? null : current);
    } catch (error) {
      setOperationFeedback({ source: "template", tone: "error", title: "需求模板未生成", detail: failureMessage("生成需求模板", error) });
    } finally {
      setRequestTemplateBusy(false);
    }
  }

  const closeNewCycle = () => {
    setNewCycleOpen(false);
    window.requestAnimationFrame(() => newCycleTriggerRef.current?.focus({ preventScroll: true }));
  };

  const newCycleButton = (primary: boolean) => (
    <button
      ref={newCycleTriggerRef}
      type="button"
      className={primary ? "button primary" : "button"}
      aria-expanded={newCycleOpen}
      aria-controls="cycle-create-surface"
      onClick={() => setNewCycleOpen((open) => !open)}
    >
      <CalendarPlus size={16} aria-hidden="true" />
      <span>新建周期</span>
    </button>
  );

  const scheduleButton = (primary: boolean) => (
    <button
      type="button"
      className={primary ? "button primary cycle-next-schedule" : "button cycle-next-schedule"}
      onClick={onGoSchedule}
      disabled={!cycleComplete || busy}
      title={!cycleComplete ? "请先选择完整周期" : busy ? "正在同步周期数据" : "前往班表"}
      aria-description={!cycleComplete ? "请先选择完整周期" : busy ? "正在同步周期数据" : undefined}
    >
      <Table2 size={16} aria-hidden="true" />
      <span>前往班表</span>
    </button>
  );

  const importRequestButton = (
    <span className={importIsPrimary ? "cycle-import-requests is-primary" : "cycle-import-requests"}>
      <ImportButton
        importType="requests"
        cycleId={cycleId}
        beforeImport={() => confirmLeave("导入需求表", ["cycle-demand-new-cycle"])}
        onImported={(msg) => { onToast(msg); refreshDemand("刷新个人需求"); }}
        onError={onToast}
        label="导入需求表"
        requestPayload={{ position_scope: requestPositionNames }}
        onCommitted={() => void refreshRequestWorkflow()}
        onStatusChange={(status, detail) => updateImportState("requests", "个人需求导入", status, detail)}
        active={isActive}
      />
    </span>
  );

  const requestEmpty = dataLoadFailed
    ? { title: "未能读取本期数据", detail: "请先重新读取周期与需求，再核对个人需求。" }
    : !cycleId
    ? { title: "尚未选择周期", detail: "在顶部选择已有周期，或新建一个周期后导入需求表。" }
    : requestWorkflowLoading
      ? { title: "正在读取个人需求", detail: "读取后会在表格中按员工和日期展示。" }
      : noteCount > 0
        ? { title: "本期只有员工备注", detail: "没有休假或班次意愿需要纳入排班；备注列在表格旁，可直接前往班表。" }
        : requestItems.length > 0
          ? { title: "当前没有有效的个人需求", detail: "本期的个人需求都已取消，可在「全部事项」中查看。" }
          : { title: "还没有导入需求表", detail: "点「下载需求模板」发给客服填写休假、班次意愿和备注，填好后点右上角「导入需求表」。" };
  const PrepIcon = prep.icon;

  return (
    <section className="page cycle-input-page">
      {shellNoticeHost && createPortal(
        <AnimatePresence initial={false}>
          {attentionItems.length > 0 && (
            <motion.aside
              key={attentionItems.map((item) => `${item.title}-${item.detail}`).join("|")}
              className={`cycle-demand-exception shell-cycle-demand-exception ${attentionTone}`}
              initial={{ opacity: 0, scale: 0.96, y: -5 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.96, y: -5 }}
              transition={{ type: "spring", bounce: 0.16, duration: 0.42 }}
              role={attentionTone === "blocked" ? "alert" : "status"}
              aria-live="polite"
            >
              <div className="cycle-demand-exception-head">
                <motion.span animate={{ scale: [1, 1.14, 1] }} transition={{ duration: 1.7, repeat: 1, ease: "easeInOut" }}><CircleAlert size={16} /></motion.span>
                <strong>{attentionTone === "blocked" ? "请先处理这些输入问题" : "当前有待完成的输入操作"}</strong>
              </div>
              <div className="cycle-demand-exception-list">
                {attentionItems.map((item) => (
                  <div key={`${item.title}-${item.detail}`} className={item.tone}>
                    <strong>{item.title}</strong>
                    <span title={item.detail}>{item.detail}</span>
                  </div>
                ))}
              </div>
            </motion.aside>
          )}
        </AnimatePresence>,
        shellNoticeHost,
      )}
      <PageHeader
        icon={ListChecks}
        page="cycleDemand"
        subtitle={firstCycle ? "选择本期起止日期，创建后导入需求表和流入量预测。" : "导入并核对本期需求与流入量预测，准备好后去生成班表。"}
        secondaryActions={!firstCycle ? (
          nextAction === "pick" ? undefined : newCycleButton(false)
        ) : undefined}
        actions={!firstCycle ? (
          <>
            {!importIsPrimary && importRequestButton}
            {(nextAction === "import" || nextAction === "form" || nextAction === "pick" || nextAction === "error" || nextAction === "loading") && scheduleButton(false)}
          </>
        ) : undefined}
        primaryAction={!firstCycle ? (
          nextAction === "import" ? importRequestButton
            : nextAction === "pick" ? newCycleButton(true)
              : nextAction === "decide" ? (
                <>
                  {scheduleButton(false)}
                  <button type="button" className="button primary" onClick={goPending}>
                    <ListChecks size={16} aria-hidden="true" />
                    <span>处理待决定</span>
                  </button>
                </>
              )
                : nextAction === "save" ? (
                  <>
                    {scheduleButton(false)}
                    <IconButton icon={Save} label="保存输入" primary onClick={() => void saveForecastCorrections()} disabled={busy} disabledReason="正在同步周期数据" />
                  </>
                )
                  : nextAction === "schedule" ? scheduleButton(true)
                    : nextAction === "error" ? (
                      <IconButton icon={RefreshCw} label="重新读取" primary onClick={() => refreshDemand("重新读取周期与需求")} disabled={busy} disabledReason="正在同步周期数据" />
                    ) : undefined
        ) : undefined}
      />
      <AnimatePresence initial={false}>
        {operationFeedback && (
          <motion.section
            key={`${operationFeedback.source}-${operationFeedback.title}-${operationFeedback.detail}`}
            className={`operation-feedback cycle-operation-feedback cycle-demand-feedback ${operationFeedback.tone}`}
            initial={{ opacity: 0, transform: "translateY(-5px) scale(0.96)" }}
            animate={{ opacity: 1, transform: "translateY(0px) scale(1)" }}
            exit={{ opacity: 0, transform: "translateY(-5px) scale(0.96)" }}
            transition={shortTransition}
            role={operationFeedback.tone === "error" ? "alert" : "status"}
            aria-live={operationFeedback.tone === "error" ? "assertive" : "polite"}
            aria-atomic="true"
          >
            <span className="operation-feedback-icon">
              <OperationFeedbackIcon size={17} />
            </span>
            <div>
              <strong>{operationFeedback.title}</strong>
              <span>{operationFeedback.detail}</span>
            </div>
            <button type="button" className="icon-only-button" aria-label="关闭操作错误" title="关闭操作错误" onClick={() => setOperationFeedback(null)}>
              <X size={16} />
            </button>
          </motion.section>
        )}
      </AnimatePresence>
      <AnimatePresence initial={false} onExitComplete={() => { if (!isActive) setNewCycleOpen(false); }}>
        {(newCycleOpen || firstCycle) && isActive && (
          <motion.div
            className="cycle-create-reveal"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={smoothDisclosureTransition}
          >
            <motion.section
              ref={newCycleSurfaceRef}
              id="cycle-create-surface"
              className="cycle-create-surface"
              aria-label="新建周期"
              initial={{ opacity: 0, y: -8, scale: 0.992 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -8, scale: 0.992 }}
              transition={surfaceSpring}
            >
              <div className="cycle-create-surface-head">
                <div>
                  <span>{firstCycle ? "第一个排班周期" : "新建周期"}</span>
                  <strong>创建后自动切换到这个周期</strong>
                </div>
                {!firstCycle && <button type="button" className="button ghost" onClick={closeNewCycle}>
                  <X size={16} aria-hidden="true" />
                  <span>关闭</span>
                </button>}
              </div>
              {firstCycle && (
                <p className="cycle-create-intro">选好本期第一天和最后一天，名称会自动生成。创建后下一步是下载需求模板、导入需求表，再准备流入量预测。</p>
              )}
              <div className="cycle-create-fields">
                <label>
                  <span>开始日期</span>
                  <GlassDatePicker value={form.start_date} ariaLabel="新周期开始日期" onChange={(value) => updateCycleDate("start_date", value)} disabled={busy} />
                </label>
                <label>
                  <span>结束日期</span>
                  <GlassDatePicker value={form.end_date} ariaLabel="新周期结束日期" onChange={(value) => updateCycleDate("end_date", value)} disabled={busy} />
                </label>
                <div className="cycle-create-name" aria-live="polite">
                  <span>自动生成名称</span>
                  <strong>{form.name}</strong>
                </div>
                <IconButton icon={Sparkles} label="创建并切换" onClick={create} disabled={busy} disabledReason="正在创建周期" primary />
              </div>
            </motion.section>
          </motion.div>
        )}
      </AnimatePresence>
      {!firstCycle && (
        <section className={`cycle-prep-conclusion tone-${prep.tone}`} aria-label="本期准备结论">
          <span className="cycle-prep-conclusion-icon" aria-hidden="true">
            <PrepIcon size={18} className={prep.tone === "loading" ? "spin" : undefined} />
          </span>
          <div className="cycle-prep-conclusion-copy">
            <strong>{prep.headline}</strong>
            <p>{prep.detail}</p>
          </div>
        </section>
      )}
      {!firstCycle && (
        <div className="stacked-sections cycle-demand-panels">
          <section ref={requestPanelRef} className="panel cycle-demand-secondary-panel cycle-request-panel" aria-labelledby="cycle-request-heading">
            <div className="panel-title cycle-request-panel-title">
              <div className="panel-title-copy">
                <FileInput size={17} aria-hidden="true" />
                <div>
                  <div className="panel-title-heading">
                    <strong id="cycle-request-heading">个人需求</strong>
                    <InfoTip label="个人需求表格说明">表格的行是员工、列是日期；格子里的「休」「早班」等来自客服填写的需求表，括号内是处理状态。底部列出员工备注。</InfoTip>
                  </div>
                  <small>客服填写的休假、班次意愿与备注；导入后像 Excel 一样按员工和日期核对。</small>
                </div>
              </div>
              <div className="panel-actions">
                <div className="request-template-toolbar">
                  <label>
                    <span>模板岗位</span>
                    <GlassMultiSelect
                      value={requestPositionScope}
                      options={requestPositionOptions}
                      placeholder="选择一个或多个岗位"
                      ariaLabel="标准个人需求模板岗位"
                      onChange={(value) => {
                        if (!splitMultiValue(value).length) {
                          onToast("请至少保留一个岗位");
                          return;
                        }
                        setRequestPositionScope(value);
                      }}
                      disabled={requestTemplateBusy}
                    />
                  </label>
                  <div className="request-template-actions">
                    <IconButton
                      icon={requestTemplateBusy ? RefreshCw : FileXls}
                      label={requestTemplateBusy ? "正在生成模板" : "下载需求模板"}
                      onClick={() => void downloadRequestTemplate()}
                      disabled={!cycleId || !requestPositionNames.length || requestTemplateBusy}
                      disabledReason={!cycleId ? "请先选择周期" : !requestPositionNames.length ? "请至少选择一个岗位" : "正在生成需求模板"}
                      spinning={requestTemplateBusy}
                    />
                  </div>
                </div>
              </div>
            </div>
            {requestWorkflowError && (
              <div className="inline-warning request-workflow-error" role="alert">
                <span>{requestWorkflowError}</span>
                <button type="button" className="button" onClick={() => void refreshRequestWorkflow()}>重新读取</button>
              </div>
            )}
            <div className="cycle-request-tabs" role="tablist" aria-label="需求视图">
              {REQUEST_TABS.map((tab) => {
                const label = tab === "overview" ? "需求总览" : tab === "pending" ? "待决定" : "全部事项";
                const count = tab === "overview" ? null : tab === "pending" ? pendingRequests.length : requestItems.length;
                return (
                  <button
                    key={tab}
                    ref={(node) => { requestTabRefs.current[tab] = node; }}
                    id={`cycle-request-tab-${tab}`}
                    type="button"
                    role="tab"
                    aria-selected={requestTab === tab}
                    aria-controls="cycle-request-panel"
                    tabIndex={requestTab === tab ? 0 : -1}
                    className={`cycle-request-tab${requestTab === tab ? " active" : ""}${tab === "pending" && pendingCount > 0 ? " has-pending" : ""}`}
                    onClick={() => setRequestTab(tab)}
                    onKeyDown={(event) => handleRequestTabKeyDown(event, tab)}
                  >
                    <span>{label}</span>
                    {count !== null && <span className="cycle-request-tab-count">{count}</span>}
                  </button>
                );
              })}
            </div>
            <AnimatePresence initial={false}>
              {requestDecisionFeedback && (
                <motion.div
                  key={`${requestDecisionFeedback.requestId}-${requestDecisionFeedback.message}`}
                  className="request-decision-feedback"
                  initial={{ opacity: 0, y: -4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={shortTransition}
                  role="status"
                >
                  <CheckCircle2 size={16} aria-hidden="true" />
                  <span>{requestDecisionFeedback.message}</span>
                  <button type="button" onClick={() => void undoRequestDecision()} disabled={decidingRequestId !== null}>撤销</button>
                </motion.div>
              )}
            </AnimatePresence>
            <AnimatePresence initial={false} mode="wait">
              <motion.div
                key={requestTab}
                id="cycle-request-panel"
                role="tabpanel"
                aria-labelledby={`cycle-request-tab-${requestTab}`}
                className="cycle-request-panel-body"
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={shortTransition}
              >
                {requestTab === "overview" && (
                  <div className="cycle-request-overview">
                    {requestEntryCount > 0 && (
                      <div className="cycle-request-overview-bar">
                        <div className="cycle-request-legend" aria-label="处理状态说明">
                          <span className="cycle-request-legend-label">格内括号是处理状态</span>
                          <span className="cycle-request-legend-item state-pending">待决定</span>
                          <span className="cycle-request-legend-item state-adopted">已纳入排班</span>
                          <span className="cycle-request-legend-item state-applied">已用于排班</span>
                          <span className="cycle-request-legend-item state-rejected">暂不采用</span>
                        </div>
                        <div className="cycle-request-overview-tools">
                          <span>{requestAxis === "employee" ? "行：员工，列：日期" : "行：日期，列：员工"}</span>
                          <MatrixAxisToggle axis={requestAxis} onToggle={() => setRequestAxis((axis) => axis === "date" ? "employee" : "date")} />
                        </div>
                      </div>
                    )}
                    <div className={noteCount > 0 ? "cycle-request-overview-body has-remarks" : "cycle-request-overview-body"}>
                      <div className="cycle-request-overview-main">
                        {requestEntryCount > 0 ? (
                          <MatrixTable
                            matrix={requestMatrix}
                            tableId="cycle-requests-matrix"
                            compact
                            loading={requestWorkflowLoading}
                            loadingLabel="正在读取个人需求"
                            errorMessage={requestWorkflowError}
                            onRetry={() => void refreshRequestWorkflow()}
                            emptyLabel={cycleId ? "暂无当前个人需求" : "请先选择周期"}
                          />
                        ) : (
                          <div className="cycle-request-empty">
                            {requestWorkflowLoading ? <SpinnerGap size={22} className="spin" aria-hidden="true" /> : <FileInput size={22} aria-hidden="true" />}
                            <strong>{requestEmpty.title}</strong>
                            <p>{requestEmpty.detail}</p>
                          </div>
                        )}
                      </div>
                      {noteCount > 0 && <RequestRemarks items={visibleRemarks} employeeLabelFields={employeeLabelFields} />}
                    </div>
                    {pendingCount > 0 && (
                      <div className="cycle-request-pending-callout" role="status">
                        <CircleAlert size={16} aria-hidden="true" />
                        <span>表格中标注「待决定」的 {pendingCount} 项需求，决定后才会纳入排班。</span>
                        <button type="button" className="button" onClick={goPending}>去处理</button>
                      </div>
                    )}
                  </div>
                )}
                {requestTab === "pending" && (
                  <div className="cycle-request-pending">
                    {pendingRequests.length > 0 ? (
                      <>
                        <p className="cycle-request-list-intro">以下 {pendingRequests.length} 项希望需要你决定是否纳入排班；决定后可以立即撤销。</p>
                        <RequestItemList
                          items={pendingRequests}
                          employeeLabelFields={employeeLabelFields}
                          decidingRequestId={decidingRequestId}
                          onDecide={(item, decision, actionLabel) => void decideRequest(item, decision, actionLabel)}
                          histories={requestHistories}
                          onLoadHistory={(requestId) => void loadRequestHistory(requestId)}
                          ariaLabel="待决定的需求"
                          className="cycle-request-list-scroll"
                        />
                      </>
                    ) : (
                      <div className="cycle-request-empty">
                        {requestWorkflowLoading ? <SpinnerGap size={22} className="spin" aria-hidden="true" /> : <CheckCircle2 size={22} aria-hidden="true" />}
                        <strong>{requestWorkflowLoading ? "正在读取个人需求" : "本期没有待决定的需求"}</strong>
                        <p>{requestWorkflowLoading ? "读取完成后会列出需要取舍的申请。" : !cycleId ? "请先选择排班周期。" : "所有希望都已处理。可以回到需求总览核对，或直接前往班表生成安排。"}</p>
                        {!requestWorkflowLoading && (
                          <button type="button" className="button" onClick={() => setRequestTab("overview")}>查看需求总览</button>
                        )}
                      </div>
                    )}
                  </div>
                )}
                {requestTab === "all" && (
                  <div className="cycle-request-all">
                    {requestItems.length > 0 ? (
                      <>
                        <p className="cycle-request-list-intro">
                          共 {requestEntryCount} 项需求{noteCount ? `、${noteCount} 条备注` : ""}；已纳入排班 {decisionSummary.adopted} 项，暂不采用 {decisionSummary.rejected} 项，已用于排班 {decisionSummary.applied} 项{decisionSummary.cancelled ? `，已取消 ${decisionSummary.cancelled} 项` : ""}。
                        </p>
                        <RequestItemList
                          items={requestItems}
                          employeeLabelFields={employeeLabelFields}
                          decidingRequestId={decidingRequestId}
                          onDecide={(item, decision, actionLabel) => void decideRequest(item, decision, actionLabel)}
                          histories={requestHistories}
                          onLoadHistory={(requestId) => void loadRequestHistory(requestId)}
                          ariaLabel="全部个人需求"
                          className="cycle-request-list-scroll"
                        />
                      </>
                    ) : (
                      <div className="cycle-request-empty">
                        {requestWorkflowLoading ? <SpinnerGap size={22} className="spin" aria-hidden="true" /> : <FileInput size={22} aria-hidden="true" />}
                        <strong>{requestWorkflowLoading ? "正在读取个人需求" : !cycleId ? "尚未选择周期" : "还没有个人需求"}</strong>
                        <p>{requestWorkflowLoading ? "读取完成后会列出全部需求与处理记录。" : !cycleId ? "在顶部选择已有周期，或新建一个周期后导入需求表。" : "导入需求表后，这里会列出每项需求、决定和修改记录。"}</p>
                        {!requestWorkflowLoading && (
                          <button type="button" className="button" onClick={() => setRequestTab("overview")}>查看需求总览</button>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </motion.div>
            </AnimatePresence>
          </section>
          <section className="panel cycle-demand-primary-panel cycle-forecast-panel" aria-labelledby="cycle-forecast-heading">
            <div className="panel-title cycle-forecast-title">
              <div className="panel-title-copy">
                <Table2 size={17} aria-hidden="true" />
                <div>
                  <div className="panel-title-heading">
                    <strong id="cycle-forecast-heading">流入量预测</strong>
                    <InfoTip label="流入量说明">周期页只维护日期、时段、岗位和预测流入量；应配人数由服务端结合 CPD 与岗位页人数上下限计算。</InfoTip>
                  </div>
                  <small>导入预估流入量并按需修正；生成班表时按岗位 CPD 换算应配人数。</small>
                </div>
              </div>
              <div className="panel-actions">
                <span className="cycle-import-forecast">
                  <IconButton
                    icon={ArrowDownToLine}
                    label="导入流入量预测"
                    onClick={() => {
                      if (confirmLeave("导入流入量预测", ["cycle-demand-new-cycle", "cycle-demand-forecast"])) {
                        updateImportState("forecast", "流入量预测导入", "choosing", "已打开预测导入对话框");
                        setShowForecastImport(true);
                      }
                    }}
                    disabled={!cycleId || busy}
                    disabledReason={!cycleId ? "请先选择周期" : "正在同步周期数据"}
                  />
                </span>
                <button
                  ref={staffingComparisonTriggerRef}
                  type="button"
                  className="button"
                  aria-haspopup="dialog"
                  aria-expanded={staffingComparisonOpen}
                  onClick={() => setStaffingComparisonOpen(true)}
                  disabled={!cycleId || !currentCycle || !staffingComparisonScope.length}
                  title={!cycleId || !currentCycle ? "请先选择周期" : !staffingComparisonScope.length ? "请先设置可用岗位" : "临时比较预测流入量或人员变化的影响"}
                >
                  <Scales size={16} aria-hidden="true" />
                  <span>比较人力方案</span>
                </button>
              </div>
            </div>
            {Number(legacyDemandPreview?.row_count || 0) > 0 && legacyDemandPreview?.cycle_status === "draft" && (
              <div className="cycle-demand-exception cycle-legacy-warning warning" role="status">
                <Archive size={18} aria-hidden="true" />
                <div><strong>发现 {Number(legacyDemandPreview?.row_count || 0)} 条旧周期人数</strong><span>这些旧值目前仍参与草稿求解。停用后原记录继续保留，人数改由岗位页上下限和流入量预测决定。</span></div>
                <button type="button" className="button" onClick={() => void retireLegacyDemandRows()} disabled={retiringLegacyDemand || busy}>{retiringLegacyDemand ? "正在停用" : "预览并停用"}</button>
              </div>
            )}
            {loadError && (
              <div className="inline-warning" role="alert">
                <span>{loadError}</span>
                <button type="button" className="button" onClick={() => refreshDemand("重新读取周期与需求")}>重新读取</button>
              </div>
            )}
            <div className="cycle-forecast-summary" aria-label="流入量预测状态">
              {loadError && !rowsLoaded ? (
                <div className="cycle-forecast-facts">
                  <span><strong>未能读取周期数据</strong></span>
                  <span>请先重新读取周期、个人需求和预测，再判断是否需要导入。</span>
                </div>
              ) : !rowsLoaded && busy ? (
                <div className="cycle-forecast-facts">
                  <span className="cycle-forecast-loading"><SpinnerGap size={16} className="spin" aria-hidden="true" />正在读取已确认的流入量预测…</span>
                </div>
              ) : forecastCount > 0 ? (
                <>
                  <div className="cycle-forecast-facts">
                      <span>已保存 <strong>{forecastCount}</strong> 条预测</span>
                    <span className={forecastDirty ? "cycle-forecast-state is-warning" : correctedForecastCount > 0 ? "cycle-forecast-state is-ok" : "cycle-forecast-state"}>
                      {forecastDirty ? "修正待保存" : correctedForecastCount > 0 ? `已修正 ${correctedForecastCount} 条` : "未做修正"}
                    </span>
                    <span className={riskForecastCount > 0 ? "cycle-forecast-state is-warning" : "cycle-forecast-state"}>
                      {riskForecastCount > 0 ? `${riskForecastCount} 条超过岗位上限` : "未超过岗位上限"}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="button cycle-forecast-toggle"
                    aria-expanded={forecastExpanded}
                    aria-controls="cycle-forecast-detail"
                    onClick={() => setForecastExpanded((open) => !open)}
                  >
                    {forecastExpanded ? <CaretUp size={16} aria-hidden="true" /> : <CaretDown size={16} aria-hidden="true" />}
                    <span>{forecastExpanded ? "收起预测明细" : "展开预测明细"}</span>
                  </button>
                </>
              ) : (
                <div className="cycle-forecast-facts">
                  <span><strong>{cycleId ? "尚未导入流入量预测" : "尚未选择周期"}</strong></span>
                  <span>{cycleId ? "没有预测时，排班按岗位最低人数兜底；导入后可按日期、时段和岗位核对应配人数。" : "选择周期后显示本期预测状态。"}</span>
                </div>
              )}
            </div>
            <AnimatePresence initial={false}>
              {forecastExpanded && forecastCount > 0 && (
                <motion.div
                  id="cycle-forecast-detail"
                  className="cycle-forecast-detail"
                  initial={{ opacity: 0, y: -8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -8 }}
                  transition={smoothDisclosureTransition}
                >
                  <div className="forecast-adjustment-toolbar" role="group" aria-label="批量预测修正">
                    <span>已选 <strong>{selectedForecastRows.length}</strong> 条</span>
                    <label>批量修正 %<NumericInput min={-100} step={1} value={forecastBatchPercent} aria-label="批量修正百分比" onValueChange={setForecastBatchPercent} /></label>
                    <button type="button" className="button" onClick={applyForecastBatchPercent} disabled={!selectedForecastRows.length || busy}>应用到所选</button>
                  </div>
                  <EditableGrid
                    tableId="cycle-forecast"
                    rows={forecastRows}
                    setRows={updateForecastRows}
                    compact
                    loading={!rowsLoaded && busy}
                    loadingLabel="正在读取已确认的流入量预测"
                    errorMessage={loadError}
                    onRetry={() => refreshDemand("重新读取周期与需求")}
                    emptyLabel="尚未导入流入量预测"
                    columns={[
                      { key: "forecast_date", label: "日期", type: "date", readOnly: true },
                      { key: "time_range", label: "时段", readOnly: true },
                      { key: "position_name", label: "岗位", readOnly: true },
                      { key: "raw_forecast_volume", label: "原始预测", readOnly: true },
                      { key: "correction_percent", label: "修正 %", type: "number", min: -100, step: 1 },
                      { key: "effective_forecast_volume", label: "有效预测", readOnly: true },
                      { key: "staffing_minimum_staff", label: "岗位下限", readOnly: true },
                      { key: "staffing_maximum_staff", label: "岗位上限", readOnly: true },
                      { key: "required_staff", label: "应配人数", readOnly: true },
                      { key: "maximum_risk_label", label: "上限风险", readOnly: true },
                    ]}
                    selection={{
                      getRowKey: (row) => String(row.id),
                      onDeleteSelected: () => undefined,
                      onSelectionChange: setSelectedForecastRows,
                      hideToolbar: true,
                      allowContextDelete: false,
                    }}
                  />
                  <div className="forecast-adjustment-note" role="note">
                    <span>保存后原始预测仍会保留；人数上下限在岗位页维护。</span>
                    {forecastDirty && (
                      <button type="button" className="button quiet" onClick={() => void saveForecastCorrections()} disabled={busy}>{busy ? "正在保存" : "保存输入"}</button>
                    )}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </section>
        </div>
      )}
      {currentCycle && (
        <StaffingComparisonOverlay
          open={staffingComparisonOpen}
          isActive={isActive}
          cycle={currentCycle}
          positionOptions={requestPositionOptions}
          positionScope={staffingComparisonScope}
          identityFields={employeeLabelFields}
          inputsDirty={forecastDirty}
          onClose={() => setStaffingComparisonOpen(false)}
        />
      )}
      {showForecastImport && cycleId && (
        <ForecastImportDialog
          cycleId={cycleId}
          onClose={() => setShowForecastImport(false)}
          onImported={(message) => { onToast(message); refreshDemand("刷新流入量预测"); }}
          onError={onToast}
          onStatusChange={(status, detail) => updateImportState("forecast", "流入量预测导入", status, detail)}
          active={isActive}
        />
      )}
      <BusyOverlay show={busy} label="同步周期与需求" active={isActive} />
    </section>
  );
}
