import { DownloadSimple as ArrowDownToLine, ArrowsClockwise as RefreshCw, CheckCircle, Gauge, Info, Users, Warning } from "@phosphor-icons/react";
import { useIsPresent } from "motion/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { scheduler } from "../api";
import { fairnessLedgerColumns, restDebtDetailColumns } from "../constants";
import type { AnyRow, ColumnDef, RestDebtDetail, ScheduleScorecard } from "../types";
import { useCurrentCycle } from "../contexts";
import { GlassSelect } from "../components/controls/GlassSelect";
import { PageHeader } from "../components/layout/PageHeader";
import { Panel } from "../components/layout/Panel";
import { EditableGrid } from "../components/tables/EditableGrid";
import { failureMessage, notifyFailure } from "../utils/errors";
import { rowValue } from "../utils/rows";
import { useActiveRequestGate } from "../navigationLifecycle";

const NUMERIC_REVIEW_COLUMNS = new Set([
  "total_work_days",
  "weekend_work_days",
  "night_shift_count",
  "rest_debt_cumulative",
]);

type FairnessFilter = "all" | "serverNote" | "debt";
type PageOperation = "load" | "refresh" | "path" | "export" | null;

export type FairnessPageSession = {
  cycleId: number | null;
  selectedEmployeeId: number | null;
  includeInactive: boolean;
  filter: FairnessFilter;
  secondaryDetailsOpen: boolean;
  scrollTop: number;
};

function fairnessNotes(row: AnyRow): string[] {
  const value = row.fairness_notes;
  if (Array.isArray(value)) return value.map((item) => String(item)).filter(Boolean);
  if (!value) return [];
  try {
    const parsed = JSON.parse(String(value));
    return Array.isArray(parsed) ? parsed.map((item) => String(item)).filter(Boolean) : [String(value)];
  } catch {
    return [String(value)];
  }
}

function displayFairnessNote(note: string): string {
  return note.replace(/Backup\s*支援/gi, "跨岗支援").replace(/Backup/gi, "跨岗支援").trim();
}

function restDebtDays(row: AnyRow): number {
  const cumulative = Number(rowValue(row, "rest_debt_cumulative"));
  const delta = Number(rowValue(row, "rest_debt_delta"));
  return Math.max(0, Number.isFinite(cumulative) ? cumulative : 0, Number.isFinite(delta) ? delta : 0);
}

function hasRestDebt(row: AnyRow): boolean {
  return restDebtDays(row) > 0;
}

function isDebtNote(note: string): boolean {
  return /欠休|补休/.test(note);
}

function allocationNotes(row: AnyRow): string[] {
  return fairnessNotes(row).filter((note) => !isDebtNote(note));
}

function debtNotes(row: AnyRow): string[] {
  return fairnessNotes(row).filter(isDebtNote);
}

function rowHasDebt(row: AnyRow, openDebtIds?: Set<number>): boolean {
  if (hasRestDebt(row) || debtNotes(row).length > 0) return true;
  return Boolean(openDebtIds?.has(Number(rowValue(row, "employee_id"))));
}

function fairnessTier(row: AnyRow, openDebtIds?: Set<number>): "debt" | "hint" | "clear" {
  if (rowHasDebt(row, openDebtIds)) return "debt";
  return allocationNotes(row).length > 0 ? "hint" : "clear";
}

function tierChip(row: AnyRow, openDebtIds?: Set<number>): { tone: "debt" | "hint" | "clear"; label: string } {
  const tier = fairnessTier(row, openDebtIds);
  if (tier === "debt") {
    const delta = Number(rowValue(row, "rest_debt_delta"));
    return { tone: "debt", label: Number.isFinite(delta) && delta > 0 ? "需要补休" : "历史欠休" };
  }
  if (tier === "hint") return { tone: "hint", label: "差异提示" };
  return { tone: "clear", label: "分配均衡" };
}

function sortFairnessRows(rows: AnyRow[], openDebtIds?: Set<number>): AnyRow[] {
  const tierOrder = { debt: 0, hint: 1, clear: 2 } as const;
  return [...rows].sort((left, right) => {
    const tierDiff = tierOrder[fairnessTier(left, openDebtIds)] - tierOrder[fairnessTier(right, openDebtIds)];
    if (tierDiff) return tierDiff;
    const debtDiff = restDebtDays(right) - restDebtDays(left);
    if (debtDiff) return debtDiff;
    const leftScore = Number(rowValue(left, "fairness_score"));
    const rightScore = Number(rowValue(right, "fairness_score"));
    if (Number.isFinite(leftScore) && Number.isFinite(rightScore) && leftScore !== rightScore) return leftScore - rightScore;
    return (rowValue(left, "employee_name") || "").localeCompare(rowValue(right, "employee_name") || "", "zh-CN");
  });
}

function openDebtEmployeeIds(rows: RestDebtDetail[]): Set<number> {
  return new Set(rows.filter((row) => !row.is_repaid).map((row) => Number(row.employee_id)).filter((id) => Number.isFinite(id)));
}

function employeeStatusLabel(row: AnyRow): string {
  const status = rowValue(row, "employee_status").trim();
  const labels: Record<string, string> = { active: "在职", inactive: "离职" };
  return labels[status] || (status ? `未识别（原始值：${status}）` : "未提供状态");
}

function fairnessExplanation(row: AnyRow): string[] {
  const notes = fairnessNotes(row).map(displayFairnessNote);
  const debt = notes.filter(isDebtNote);
  const allocation = notes.filter((note) => !isDebtNote(note));
  const result = [...debt, ...allocation];
  if (!debt.length && hasRestDebt(row)) {
    result.unshift(`累计欠休 ${restDebtDays(row)} 天。`);
  }
  return result;
}

function fairnessHintTags(row: AnyRow): string[] {
  return fairnessExplanation(row).map((note) => {
    const text = displayFairnessNote(note).replace(/[。；;]+$/g, "");
    const singleRest = /出现\s*(\d+)\s*次单休被拆分/.exec(text);
    if (singleRest) return `单休拆分 ×${singleRest[1]}`;
    const unmet = /有\s*(\d+)\s*条个人需求未满足/.exec(text);
    if (unmet) return `需求未满足 ×${unmet[1]}`;
    if (text.startsWith("总工作天数高于团队均值")) return "工作偏高";
    if (text.startsWith("周末班高于团队均值")) return "周末偏高";
    if (text.startsWith("晚班高于团队均值")) return "晚班偏高";
    if (text.startsWith("跨岗支援高于团队均值")) return "跨岗偏高";
    if (text.startsWith("最长连续工作")) return "连续偏长";
    if (text.startsWith("累计欠休")) return text.replace("累计欠休", "欠休");
    return text;
  });
}

function fairnessMatches(row: AnyRow, filter: FairnessFilter, openDebtIds?: Set<number>): boolean {
  if (filter === "all") return true;
  if (filter === "serverNote") return rowHasDebt(row, openDebtIds) || allocationNotes(row).length > 0;
  if (filter === "debt") return rowHasDebt(row, openDebtIds);
  return true;
}

export function FairnessPage({
  onToast,
  session,
  onSessionChange,
}: {
  onToast: (message: string) => void;
  session?: FairnessPageSession | null;
  onSessionChange?: (session: FairnessPageSession) => void;
}) {
  const isPresent = useIsPresent();
  const isPresentRef = useRef(isPresent);
  isPresentRef.current = isPresent;
  const {
    begin: beginOverviewRequest,
    isCurrent: isOverviewRequestCurrent,
  } = useActiveRequestGate(isPresent);
  const {
    begin: beginDetailRequest,
    invalidate: invalidateDetailRequests,
    isCurrent: isDetailRequestCurrent,
  } = useActiveRequestGate(isPresent);
  const { currentCycleId: cycleId } = useCurrentCycle();
  const sessionMatchesCycle = Boolean(session && session.cycleId === cycleId);
  const [ledgerRows, setLedgerRows] = useState<AnyRow[]>([]);
  const [rankingRows, setRankingRows] = useState<AnyRow[]>([]);
  const [detailRows, setDetailRows] = useState<AnyRow[]>([]);
  const [restDebtRows, setRestDebtRows] = useState<RestDebtDetail[]>([]);
  const [scorecard, setScorecard] = useState<ScheduleScorecard | null>(null);
  const [selectedEmployeeId, setSelectedEmployeeId] = useState<number | null>(() => sessionMatchesCycle ? session?.selectedEmployeeId ?? null : null);
  const [includeInactive, setIncludeInactive] = useState(() => sessionMatchesCycle ? Boolean(session?.includeInactive) : false);
  const [filter, setFilter] = useState<FairnessFilter>(() => sessionMatchesCycle ? session?.filter ?? "all" : "all");
  const [secondaryDetailsOpen, setSecondaryDetailsOpen] = useState(() => sessionMatchesCycle ? Boolean(session?.secondaryDetailsOpen) : false);
  const [ledgerError, setLedgerError] = useState("");
  const [rankingError, setRankingError] = useState("");
  const [scorecardError, setScorecardError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [restDebtError, setRestDebtError] = useState("");
  const [actionError, setActionError] = useState("");
  const [operation, setOperation] = useState<PageOperation>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const selectedEmployeeIdRef = useRef<number | null>(sessionMatchesCycle ? session?.selectedEmployeeId ?? null : null);
  const sessionSnapshotRef = useRef<FairnessPageSession | null>(null);
  const pageRef = useRef<HTMLElement | null>(null);
  const evidenceRef = useRef<HTMLDetailsElement | null>(null);
  const evidenceScrollRequestedRef = useRef(false);
  const scrollTopRef = useRef(sessionMatchesCycle ? session?.scrollTop ?? 0 : 0);
  const pendingScrollRestoreRef = useRef(sessionMatchesCycle ? session?.scrollTop ?? 0 : 0);
  const pageBusy = operation !== null;

  const setSelectedEmployee = useCallback((employeeId: number | null) => {
    selectedEmployeeIdRef.current = employeeId;
    setSelectedEmployeeId(employeeId);
  }, []);

  const clearDetail = useCallback(() => {
    invalidateDetailRequests();
    setSelectedEmployee(null);
    setDetailRows([]);
    setDetailError("");
  }, [invalidateDetailRequests, setSelectedEmployee]);

  const loadEmployeeDetail = useCallback(async (employeeId: number, targetCycleId: number, announceError = false) => {
    if (!isPresentRef.current) return;
    const requestId = beginDetailRequest();
    setDetailLoading(true);
    setDetailRows([]);
    setDetailError("");
    try {
      const detail = await scheduler.get<{ rows: AnyRow[] }>(`/fairness-ledger/employees/${employeeId}?through_cycle_id=${targetCycleId}`);
      if (!isDetailRequestCurrent(requestId)) return;
      setDetailRows(detail.rows || []);
    } catch (error) {
      if (!isDetailRequestCurrent(requestId)) return;
      setDetailError(failureMessage("读取员工明细", error));
      if (announceError) notifyFailure(onToast, "读取员工明细", error);
    } finally {
      if (isDetailRequestCurrent(requestId)) setDetailLoading(false);
    }
  }, [beginDetailRequest, isDetailRequestCurrent, onToast]);

  const loadOverview = useCallback(async () => {
    const generation = beginOverviewRequest();
    if (!cycleId) {
      setLedgerRows([]);
      setRankingRows([]);
      setRestDebtRows([]);
      setScorecard(null);
      setLedgerError("");
      setRankingError("");
      setScorecardError("");
      setRestDebtError("");
      clearDetail();
      return;
    }
    const [ledgerResult, rankingResult, scorecardResult, restDebtResult] = await Promise.allSettled([
      scheduler.get<AnyRow[]>(`/schedule/${cycleId}/fairness-ledger`),
      scheduler.get<{ rows: AnyRow[] }>(`/fairness-ledger/ranking?through_cycle_id=${cycleId}&include_inactive=${includeInactive ? "true" : "false"}`),
      scheduler.get<ScheduleScorecard>(`/schedule/${cycleId}/scorecard`),
      scheduler.get<RestDebtDetail[]>(`/rest-debts?detail=true&through_cycle_id=${cycleId}`),
    ]);
    if (!isOverviewRequestCurrent(generation)) return;
    if (ledgerResult.status === "fulfilled") {
      setLedgerRows(ledgerResult.value);
      setLedgerError("");
    } else {
      setLedgerError(failureMessage("读取当前周期账本", ledgerResult.reason));
    }
    if (scorecardResult.status === "fulfilled") {
      setScorecard(scorecardResult.value);
      setScorecardError("");
    } else {
      setScorecardError(failureMessage("读取评分卡", scorecardResult.reason));
    }
    if (restDebtResult.status === "fulfilled") {
      setRestDebtRows(restDebtResult.value || []);
      setRestDebtError("");
    } else {
      setRestDebtError(failureMessage("读取逐日欠休记录", restDebtResult.reason));
    }
    const nextRanking = rankingResult.status === "fulfilled" ? rankingResult.value.rows || [] : [];
    if (rankingResult.status === "fulfilled") {
      setRankingRows(nextRanking);
      setRankingError("");
    } else {
      setRankingError(failureMessage("读取跨周期员工记录", rankingResult.reason));
    }
    const nextLedger = ledgerResult.status === "fulfilled" ? ledgerResult.value : [];
    const nextReviewRows = [...nextLedger, ...nextRanking.filter((candidate) => !nextLedger.some((row) => Number(rowValue(row, "employee_id")) === Number(rowValue(candidate, "employee_id"))))];
    const nextRestDebt = restDebtResult.status === "fulfilled" ? restDebtResult.value || [] : [];
    const nextOpenDebtIds = openDebtEmployeeIds(nextRestDebt);
    const nextVisibleRows = sortFairnessRows(nextReviewRows.filter((row) => fairnessMatches(row, filter, nextOpenDebtIds)), nextOpenDebtIds);
    const currentEmployeeId = selectedEmployeeIdRef.current;
    const selectedStillVisible = currentEmployeeId && nextVisibleRows.some((row) => Number(rowValue(row, "employee_id")) === currentEmployeeId);
    const nextEmployeeId = selectedStillVisible ? currentEmployeeId : Number(rowValue(nextVisibleRows[0] || {}, "employee_id")) || null;
    setSelectedEmployee(nextEmployeeId);
    if (nextEmployeeId) await loadEmployeeDetail(nextEmployeeId, cycleId);
    else clearDetail();
  }, [beginOverviewRequest, clearDetail, cycleId, filter, includeInactive, isOverviewRequestCurrent, loadEmployeeDetail, setSelectedEmployee]);

  const runLoad = useCallback(async () => {
    setOperation("load");
    try {
      await loadOverview();
    } finally {
      setOperation(null);
    }
  }, [cycleId, loadOverview]);

  useEffect(() => {
    void runLoad();
  }, [runLoad]);

  async function refreshLedger() {
    if (!cycleId) {
      onToast("请先选择周期");
      return;
    }
    setOperation("refresh");
    setActionError("");
    try {
      const result = await scheduler.post<{ rows: AnyRow[] }>(`/schedule/${cycleId}/fairness-ledger/refresh`);
      await loadOverview();
      const count = result.rows?.length ?? 0;
      const message = `已重新核算公平账本：${count} 名员工`;
      onToast(message);
    } catch (error) {
      setActionError(failureMessage("重新核算公平账本", error));
    } finally {
      setOperation(null);
    }
  }

  async function exportLedger() {
    if (!cycleId) {
      onToast("请先选择周期");
      return;
    }
    setOperation("path");
    setActionError("");
    try {
      const path = await scheduler.chooseExportPath(`fairness_ledger_${cycleId}.xlsx`);
      if (!path) return;
      setOperation("export");
      const result = await scheduler.post<{ path: string }>("/exports/fairness_ledger", { cycle_id: cycleId, path });
      const message = `已导出公平账本：${result.path}`;
      onToast(message);
    } catch (error) {
      setActionError(failureMessage("导出公平账本", error));
    } finally {
      setOperation(null);
    }
  }

  function selectEmployee(row: AnyRow) {
    const employeeId = Number(rowValue(row, "employee_id"));
    if (!employeeId || !cycleId) return;
    setSelectedEmployee(employeeId);
    void loadEmployeeDetail(employeeId, cycleId, true);
  }

  const reviewSourceRows = useMemo(() => {
    const rowsByEmployee = new Map<number, AnyRow>();
    rankingRows.forEach((row) => rowsByEmployee.set(Number(rowValue(row, "employee_id")), row));
    ledgerRows.forEach((row) => rowsByEmployee.set(Number(rowValue(row, "employee_id")), row));
    return [...rowsByEmployee.values()].filter((row) => Number(rowValue(row, "employee_id")) > 0);
  }, [ledgerRows, rankingRows]);
  const openDebtIds = useMemo(() => openDebtEmployeeIds(restDebtRows), [restDebtRows]);
  const debtRows = useMemo(() => reviewSourceRows.filter((row) => rowHasDebt(row, openDebtIds)), [openDebtIds, reviewSourceRows]);
  const allocationHintRows = useMemo(() => reviewSourceRows.filter((row) => fairnessTier(row, openDebtIds) === "hint"), [openDebtIds, reviewSourceRows]);
  const hiddenDebtEmployeeIds = useMemo(
    () => [...openDebtIds].filter((employeeId) => !reviewSourceRows.some((row) => Number(rowValue(row, "employee_id")) === employeeId)),
    [openDebtIds, reviewSourceRows],
  );
  const totalDebtDays = useMemo(() => debtRows.reduce((total, row) => total + restDebtDays(row), 0), [debtRows]);
  const newDebtCount = useMemo(() => debtRows.filter((row) => Number(rowValue(row, "rest_debt_delta")) > 0).length, [debtRows]);
  const debtSignal = debtRows.length > 0 || hiddenDebtEmployeeIds.length > 0 || Number(scorecard?.rest_debt_employee_count || 0) > 0;
  const hasScorecardAllocationGap = Boolean(scorecard && (scorecard.weekend_fairness_gap > 1 || scorecard.night_shift_fairness_gap > 1));
  const hasPartialError = Boolean(ledgerError || scorecardError || restDebtError || (includeInactive && rankingError));
  const summaryBusy = operation === "load" || operation === "refresh";
  const summaryTone = summaryBusy ? "loading" : hasPartialError ? "error" : !cycleId || !reviewSourceRows.length ? "neutral" : debtSignal ? "debt" : "clear";
  const showTiers = !summaryBusy && !hasPartialError && Boolean(cycleId) && reviewSourceRows.length > 0;
  const debtTitle = debtRows.length
    ? `${debtRows.length} 位员工需要补休`
    : hiddenDebtEmployeeIds.length && !includeInactive
      ? `有 ${hiddenDebtEmployeeIds.length} 位离职员工需要补休`
      : "发现欠休记录，暂未定位到员工";
  const debtDetail = (() => {
    if (!debtRows.length) {
      if (hiddenDebtEmployeeIds.length) {
        return includeInactive
          ? `另有 ${hiddenDebtEmployeeIds.length} 位员工的补休记录未列入名单，请核对逐日欠休记录。`
          : `勾选“包含离职”可查看并确认这 ${hiddenDebtEmployeeIds.length} 位员工的补休日期。`;
      }
      return "评分卡或逐日欠休记录显示仍有欠休，请重新核算账本或核对逐日欠休记录。";
    }
    const parts = [`累计欠休 ${totalDebtDays} 天`, newDebtCount ? `其中 ${newDebtCount} 人本期新增欠休` : "均为历史欠休"];
    if (hiddenDebtEmployeeIds.length) {
      parts.push(includeInactive ? `另有 ${hiddenDebtEmployeeIds.length} 位员工的补休记录未列入名单` : `另有 ${hiddenDebtEmployeeIds.length} 位离职员工有未还休记录，可勾选“包含离职”查看`);
    }
    if (allocationHintRows.length) parts.push(`另有 ${allocationHintRows.length} 位员工有分配差异提示（参考）`);
    return `${parts.join("；")}。先确认补休安排，再参考分配差异。`;
  })();
  const noDebtDetail = allocationHintRows.length
    ? `${allocationHintRows.length} 位员工存在分配差异提示，仅供参考，不需要补休。`
    : hasScorecardAllocationGap
      ? "评分卡显示周末或晚班分配仍有差异，暂未定位到具体员工；可切换「全部员工」核对。"
      : "分配较均衡，暂无需要补休或关注的差异。";
  const busyReason = operation === "path" ? "正在选择保存路径" : operation === "export" ? "正在导出账本" : operation === "refresh" ? "正在重新核算账本" : "正在读取公平数据";
  const reviewColumns = useMemo<ColumnDef[]>(() => [

    { key: "employee_name", label: "员工", readOnly: true },
    { key: "employee_status", label: "状态", readOnly: true },
    { key: "total_work_days", label: "工作", readOnly: true },
    { key: "weekend_work_days", label: "周末", readOnly: true },
    { key: "night_shift_count", label: "晚班", readOnly: true },
    { key: "rest_debt_cumulative", label: "累计欠休", readOnly: true },
    { key: "fairness_notes", label: "提示依据", readOnly: true, sortable: false },
  ], []);
  const reviewRows = useMemo(
    () => sortFairnessRows(reviewSourceRows.filter((row) => fairnessMatches(row, filter, openDebtIds)), openDebtIds),
    [filter, openDebtIds, reviewSourceRows],
  );
  function changeReviewFilter(value: string) {
    const nextFilter = value as FairnessFilter;
    setFilter(nextFilter);
    const nextRows = sortFairnessRows(reviewSourceRows.filter((row) => fairnessMatches(row, nextFilter, openDebtIds)), openDebtIds);
    const currentStillVisible = nextRows.find((row) => Number(rowValue(row, "employee_id")) === selectedEmployeeId);
    const nextEmployeeId = Number(rowValue(currentStillVisible || nextRows[0] || {}, "employee_id")) || null;
    if (!nextEmployeeId || !cycleId) {
      clearDetail();
      return;
    }
    setSelectedEmployee(nextEmployeeId);
    void loadEmployeeDetail(nextEmployeeId, cycleId, true);
  }
  const selectedReviewRow = useMemo(
    () => reviewSourceRows.find((item) => Number(rowValue(item, "employee_id")) === selectedEmployeeId) || null,
    [reviewSourceRows, selectedEmployeeId],
  );
  const selectedEmployeeLabel = useMemo(() => {
    return selectedReviewRow ? rowValue(selectedReviewRow, "employee_name") || rowValue(selectedReviewRow, "employee_id") : "未选择员工";
  }, [selectedReviewRow]);
  const selectedRestDebtRows = useMemo(
    () => restDebtRows
      .filter((row) => Number(row.employee_id) === selectedEmployeeId)
      .sort((left, right) => Number(left.is_repaid) - Number(right.is_repaid) || String(left.debt_date || "9999-12-31").localeCompare(String(right.debt_date || "9999-12-31")) || left.detail_id - right.detail_id),
    [restDebtRows, selectedEmployeeId],
  );
  const selectedEvidenceRow = detailLoading ? selectedReviewRow : detailRows[detailRows.length - 1] || selectedReviewRow;
  const selectedReasons = selectedEvidenceRow ? fairnessExplanation(selectedEvidenceRow) : [];
  const selectedOpenDebtCount = selectedRestDebtRows.filter((row) => !row.is_repaid).length;
  const selectedHasDebt = selectedOpenDebtCount > 0 || (selectedReviewRow ? rowHasDebt(selectedReviewRow, openDebtIds) : false);
  const selectedHasHint = !selectedHasDebt && selectedReasons.some((reason) => !isDebtNote(reason));
  const selectedTone = selectedHasDebt ? "debt" : selectedHasHint ? "hint" : "clear";
  const selectedTierLabel = selectedHasDebt
    ? (Number(rowValue(selectedReviewRow || {}, "rest_debt_delta")) > 0 ? "需要补休" : "历史欠休")
    : selectedHasHint
      ? "差异提示（参考）"
      : "分配均衡";
  const selectedNextAction = selectedHasDebt
    ? selectedOpenDebtCount
      ? `先确认 ${selectedOpenDebtCount} 条未还休记录的可补休日期，再回到班表调整当前工作版本。`
      : "先核对累计欠休的逐日记录，确认补休日期后再回到班表调整当前工作版本。"
    : selectedHasHint
      ? "这些是分配差异提示，不涉及补休；可作为下一周期均衡安排的参考。需要调整时回到班表处理当前工作版本。"
      : "当前没有待补休或分配差异，无需额外处理。";
  useEffect(() => {
    sessionSnapshotRef.current = {
      cycleId,
      selectedEmployeeId,
      includeInactive,
      filter,
      secondaryDetailsOpen,
      scrollTop: scrollTopRef.current,
    };
  }, [cycleId, filter, includeInactive, secondaryDetailsOpen, selectedEmployeeId]);
  useEffect(() => {
    const target = pendingScrollRestoreRef.current;
    if (!target || !secondaryDetailsOpen || pageBusy) return;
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
  }, [ledgerRows.length, pageBusy, rankingRows.length, restDebtRows.length, secondaryDetailsOpen]);
  useEffect(() => () => {
    if (sessionSnapshotRef.current) onSessionChange?.(sessionSnapshotRef.current);
  }, [onSessionChange]);

  useEffect(() => {
    if (!isPresent || !secondaryDetailsOpen || !evidenceScrollRequestedRef.current) return;
    // Wait for the existing 180ms disclosure motion before measuring the scroll target.
    const timer = window.setTimeout(() => {
      evidenceScrollRequestedRef.current = false;
      evidenceRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      evidenceRef.current?.querySelector("summary")?.focus({ preventScroll: true });
    }, 200);
    return () => window.clearTimeout(timer);
  }, [isPresent, secondaryDetailsOpen]);

  return (
    <section
      ref={pageRef}
      className="page fairness-page"
      onScroll={(event) => {
        scrollTopRef.current = event.currentTarget.scrollTop;
        if (sessionSnapshotRef.current) sessionSnapshotRef.current.scrollTop = scrollTopRef.current;
      }}
    >
      <PageHeader
        icon={Gauge}
        page="fairness"
        subtitle="先确认谁需要补休，再参考晚班、周末与跨岗支援的分配差异。"
        actions={
          <>
            <button type="button" className="button quiet fairness-recalc-action" onClick={() => void refreshLedger()} disabled={!cycleId || pageBusy} title={!cycleId ? "请先选择周期" : "重新计算本周期公平账本与欠休记录"}>
              <RefreshCw size={15} aria-hidden="true" />重新核算账本
            </button>
            <button type="button" className="button fairness-export-action" onClick={() => void exportLedger()} disabled={!cycleId || pageBusy} title={!cycleId ? "请先选择周期" : "导出公平与欠休账本"}>
              <ArrowDownToLine size={15} aria-hidden="true" />导出账本
            </button>
          </>
        }
      />
      <div className="fairness-content">
      {scorecardError && <div className="fairness-summary-feedback" role="alert">{scorecardError}</div>}
      {includeInactive && rankingError && <div className="inline-warning" role="alert">离职员工的跨周期记录暂时无法读取；当前周期员工仍可复核。</div>}
      {actionError && <div className="inline-warning" role="alert">{actionError}</div>}
      <section className={`fairness-review-summary is-${summaryTone}`} aria-label="当前公平与欠休结论">
        <div className="fairness-summary-main">
          <span>当前结论</span>
          {!cycleId ? <>
            <strong>请选择周期</strong>
            <small>选择周期后查看谁需要补休。</small>
          </> : summaryBusy ? <strong role="status">{busyReason}</strong>
            : hasPartialError ? <>
              <strong>部分记录未能读取，暂时无法判断</strong>
              <button type="button" className="mini-link-button" onClick={() => void runLoad()} disabled={pageBusy}>重新读取</button>
            </> : !reviewSourceRows.length ? <>
              <strong>本周期暂无可复核的员工记录</strong>
              <small>请核对周期和班表，生成安排后再查看。</small>
            </> : debtSignal ? <>
              <strong>{debtTitle}</strong>
              <small>{debtDetail}</small>
            </> : <>
              <strong>本期无需补休</strong>
              <small>{noDebtDetail}</small>
            </>}
        </div>
        {showTiers && (
          <div className="fairness-tier-strip" aria-label="补休与分配差异提示分层">
            <div className={`fairness-tier is-debt${debtRows.length || hiddenDebtEmployeeIds.length ? " has-items" : ""}`}>
              <span className="fairness-tier-icon" aria-hidden="true">{debtRows.length || hiddenDebtEmployeeIds.length ? <Warning size={16} /> : <CheckCircle size={16} />}</span>
              <div>
                <span>需要补休</span>
                <strong>{debtRows.length} 人</strong>
                <small>{debtRows.length ? `累计欠休 ${totalDebtDays} 天${newDebtCount ? ` · 本期新增 ${newDebtCount} 人` : " · 历史欠休"}` : hiddenDebtEmployeeIds.length ? `另有 ${hiddenDebtEmployeeIds.length} 位离职员工未列入` : "本期无需补休"}</small>
              </div>
            </div>
            <div className={`fairness-tier is-hint${allocationHintRows.length ? " has-items" : ""}`}>
              <span className="fairness-tier-icon" aria-hidden="true"><Info size={16} /></span>
              <div>
                <span>分配差异提示</span>
                <strong>{allocationHintRows.length} 人</strong>
                <small>高于均值、晚班、单休等，仅供参考</small>
              </div>
            </div>
          </div>
        )}
      </section>
      <div className={selectedEmployeeId ? "fairness-review-workbench" : "fairness-review-workbench is-empty"}>
        <Panel
          title="员工列表"
          description={`当前显示 ${reviewRows.length} 人；需要补休 ${debtRows.length} 人，差异提示 ${allocationHintRows.length} 人。选择员工查看详细依据。`}
          icon={Gauge}
          className="fairness-review-matrix-panel"
          actions={<>
            <label className="checkbox-line">
              <input type="checkbox" checked={includeInactive} onChange={(event) => setIncludeInactive(event.target.checked)} />
              <span>包含离职</span>
            </label>
            <GlassSelect className="fairness-review-filter" value={filter} options={[
            { value: "debt", label: "需要补休" },
            { value: "serverNote", label: "待复核（含差异提示）" },
            { value: "all", label: "全部员工" },
          ]} ariaLabel="筛选员工与提示层级" onChange={changeReviewFilter} allowEmpty={false} /></>}
        >
          <EditableGrid
            tableId="fairness-review-matrix"
            columns={reviewColumns}
            rows={reviewRows}
            resultFeedbackKey={filter}
            compact
            loading={operation === "load" && !reviewRows.length}
            loadingLabel="正在读取员工记录"
            errorMessage={ledgerError}
            onRetry={() => void runLoad()}
            emptyLabel={!cycleId ? "请选择周期后查看公平记录" : filter === "all" ? "本周期暂无员工记录" : filter === "debt" ? (debtSignal ? "当前名单中没有需要补休的员工" : "本期无需补休") : "当前没有需要补休或分配差异提示的员工"}
            filteredEmptyLabel="当前筛选下暂无员工记录"
            onRowClick={selectEmployee}
            getColumnClassName={(_column, index) => index >= 2 && index <= 5 ? "numeric-cell" : ""}
            getRowClassName={(row) => Number(rowValue(row, "employee_id")) === selectedEmployeeId ? "selected-row" : ""}
            renderCell={(row, column) => {
              if (column.key === "employee_name") {
                const chip = tierChip(row, openDebtIds);
                return (
                  <span className="fairness-employee-cell">
                    <strong>{rowValue(row, "employee_name") || rowValue(row, "employee_code") || "未命名员工"}</strong>
                    <span className={`fairness-tier-chip is-${chip.tone}`}>{chip.label}</span>
                  </span>
                );
              }
              if (column.key === "employee_status") {
                return <span className="status-chip">{employeeStatusLabel(row)}</span>;
              }
              if (column.key === "fairness_notes") {
                const tags = fairnessHintTags(row);
                return tags.length
                  ? <span className="fairness-hint-tags">{tags.map((tag, index) => <span className="fairness-hint-tag" key={`${tag}-${index}`}>{tag}</span>)}</span>
                  : <span className="fairness-hint-empty">—</span>;
              }
              return undefined;
            }}
            getCellClassName={(row, column) => {
              if (!NUMERIC_REVIEW_COLUMNS.has(column.key)) return "";
              if (column.key === "rest_debt_cumulative") return restDebtDays(row) > 0 ? "numeric-cell metric-emphasis-cell" : "numeric-cell";
              const notes = allocationNotes(row);
              if (column.key === "weekend_work_days" && notes.some((note) => note.includes("周末班高于"))) return "numeric-cell metric-emphasis-cell";
              if (column.key === "night_shift_count" && notes.some((note) => note.includes("晚班高于"))) return "numeric-cell metric-emphasis-cell";
              return "numeric-cell";
            }}
          />
        </Panel>
        {selectedEmployeeId && <Panel title="员工结论" description="先看原因和下一步，完整依据在下方展开。" icon={Users} className="fairness-inspector-panel">
          <>
            <div className="fairness-inspector-heading"><span>当前对象</span><strong>{selectedEmployeeLabel}</strong><span className={`fairness-tier-chip is-${selectedTone}`}>{selectedTierLabel}</span></div>
            <div className={selectedReasons.length ? `fairness-inspector-reasons is-${selectedTone}` : "fairness-inspector-reasons is-clear"}>{selectedReasons.length ? selectedReasons.map((reason) => <span key={reason}>{displayFairnessNote(reason)}</span>) : detailLoading ? <span>正在读取跨周期说明。</span> : <span>未标记具体失衡原因。</span>}</div>
            <div className="fairness-next-action"><span>下一步</span><strong>{selectedNextAction}</strong></div>
            <button type="button" className="button primary fairness-evidence-action" onClick={() => { if (secondaryDetailsOpen) { evidenceRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }); evidenceRef.current?.querySelector("summary")?.focus({ preventScroll: true }); } else { evidenceScrollRequestedRef.current = true; setSecondaryDetailsOpen(true); } }}>查看所选员工依据</button>
          </>
        </Panel>}
        {selectedEmployeeId && <details ref={evidenceRef} className="fairness-context-disclosure fairness-evidence-wide" open={secondaryDetailsOpen} onToggle={(event) => setSecondaryDetailsOpen(event.currentTarget.open)}>
              <summary>查看 {selectedEmployeeLabel} 的趋势、账本与欠休依据</summary>
              <div className="fairness-context-content">
                <p className="fairness-metric-guide">工作天数看总体安排；周末、晚班、跨岗支援看任务是否集中；单休和最长连续工作看休息节奏；需求满足率看个人希望的满足情况；欠休变化与累计欠休看待补休负担；负担分、公平分用于跨周期复核。以上均沿用系统结果，不在此重新计算。</p>
                <EditableGrid
                  tableId="fairness-employee-detail"
                  columns={fairnessLedgerColumns}
                  rows={detailRows}
                  compact
                  loading={detailLoading && detailRows.length === 0}
                  loadingLabel="正在读取员工公平明细"
                  errorMessage={detailError}
                  onRetry={() => { if (cycleId) void loadEmployeeDetail(selectedEmployeeId, cycleId, true); }}
                  emptyLabel="当前员工暂无可显示的跨周期明细"
                  renderCell={(row, column) => column.key === "employee_status" ? employeeStatusLabel(row) : undefined}
                  getCellClassName={(_row, column) => ["burden_score", "fairness_score", "weekend_work_days", "night_shift_count", "rest_debt_cumulative"].includes(column.key) ? "metric-emphasis-cell" : ""}
                />
                <p className="fairness-metric-guide">逐日欠休记录用于核对哪天产生欠休、何时还休及备注；员工和周期用于确认记录归属。</p>
                <EditableGrid tableId="fairness-rest-debt-details" columns={restDebtDetailColumns} rows={selectedRestDebtRows} compact sortable={false} errorMessage={restDebtError} onRetry={() => void runLoad()} emptyLabel="该员工截至当前周期没有欠休记录" getRowKey={(row) => String(row.detail_id)} getCellClassName={(row, column) => column.key === "repayment_display" ? (Boolean(row.is_repaid) ? "rest-debt-repaid-cell" : "rest-debt-unpaid-cell") : ""} />
              </div>
            </details>}
      </div>
      </div>
    </section>
  );
}
