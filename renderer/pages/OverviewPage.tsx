import {
  ArrowRight,
  CalendarBlank as CalendarDays,
  CaretDown,
  Check,
  CheckCircle,
  ClockCounterClockwise,
  DownloadSimple,
  LockKey as LockKeyhole,
  Sparkle,
  SquaresFour as LayoutDashboard,
  ListChecks,
  SpinnerGap as Loader2,
  UserCheck,
  Warning as AlertTriangle,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { scheduler, withPositionScope } from "../api";
import { DateFormatContext, useCurrentCycle } from "../contexts";
import type {
  DutyRosterPlan,
  Overview,
  RequestWorkflowSnapshot,
  ScheduleHandoff,
  SchedulePreflight,
  SchedulePublicationRecord,
  SchedulePublicationStatus,
  ScheduleVersion,
  ScheduleViewSummary,
} from "../types";
import { IconButton } from "../components/controls/IconButton";
import { PageHeader } from "../components/layout/PageHeader";
import { FirstSchedule } from "../components/layout/CycleStart";
import { emptyOverview } from "../constants";
import { formatDate } from "../utils/date";
import { failureMessage } from "../utils/errors";
import { businessText, versionActionLabel } from "../utils/schedule";

type OverviewDestination = "cycleDemand" | "schedule" | "employees" | "positionCpd" | "conflicts" | "fairness" | "attendance" | "dutyRoster" | "exports";
type ViewIssue = ScheduleViewSummary["issues"][number];

export type OverviewPageSession = {
  cycleId: number | null;
  selectedIssueKey: string;
  expandedIssueKey: string;
  scrollTop: number;
};

const summaryTransition = { duration: 0.18, ease: [0.16, 1, 0.3, 1] as [number, number, number, number] };
const detailTransition = { duration: 0.18, ease: [0.16, 1, 0.3, 1] as [number, number, number, number] };
const DELIVERY_ATTENTION_KEY = "employee-delivery-confirmation";
const summaryVariants = {
  initial: (direction: number) => ({ opacity: 0, x: direction * 8 }),
  animate: { opacity: 1, x: 0 },
  exit: (direction: number) => ({ opacity: 0, x: direction * -8 }),
};

function scopeLabel(scope: string[]): string {
  if (!scope.length) return "全部岗位";
  if (scope.length <= 2) return scope.join("、");
  return `${scope.slice(0, 2).join("、")}等 ${scope.length} 个岗位`;
}

function conclusion(summary: ScheduleViewSummary): { tone: "ok" | "warning" | "danger"; title: string; detail: string } {
  if (summary.status !== "ready" || !summary.source) {
    return { tone: "warning", title: "当前还没有已确认班表", detail: "请到班表生成、复核并确认班表；确认后可在这里跟进执行情况。" };
  }
  if (summary.totals.errors > 0 || summary.totals.gaps > 0) {
    return { tone: "danger", title: "本周仍有需要处理的问题", detail: "当前已确认班表有人员缺口或错误，请优先处理下方第一项。" };
  }
  if (summary.totals.warnings > 0) {
    return { tone: "warning", title: "本周班次可执行，但有需要关注的提醒", detail: "当前没有人员缺口或错误；请查看已确认班表中的提醒。" };
  }
  return { tone: "ok", title: "本周班次可执行", detail: `${summary.totals.assignments} 份员工班次安排已纳入本周执行。` };
}

function issueKey(issue: ViewIssue): string {
  return [
    issue.conflict_date,
    issue.employee_id ?? "gap",
    issue.shift_id ?? "shift",
    issue.position_name,
    issue.conflict_type,
    issue.message,
  ].join("|");
}

function issueSubject(issue: ViewIssue): string {
  if (issue.employee_name && issue.position_name) return `${issue.employee_name} · ${issue.position_name}`;
  return issue.employee_name || issue.position_name || "班次缺口";
}

/** Employee-level issues and date/shift staffing gaps can be located on the schedule matrix. */
function isActionableIssue(issue: ViewIssue): boolean {
  return issue.employee_id != null || issue.conflict_type === "demand_shortage" || issue.severity === "error";
}

function confirmationActionLabel(action: SchedulePublicationRecord["action"]): string {
  if (action === "publish") return "确认";
  if (action === "republish") return "重新确认";
  return "取消确认";
}

function displayDateTime(value: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value || "时间未记录";
  return parsed.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
}

function shiftForIssue(summary: ScheduleViewSummary, issue: ViewIssue | null) {
  if (!issue) return null;
  return summary.shifts.find((shift) => (
    shift.date === issue.conflict_date
    && (issue.shift_id === null || shift.shift_id === issue.shift_id)
    && (!issue.position_name || shift.position_name === issue.position_name)
  )) || summary.shifts.find((shift) => shift.date === issue.conflict_date && (issue.shift_id === null || shift.shift_id === issue.shift_id)) || null;
}

function shiftLabel(summary: ScheduleViewSummary, issue: ViewIssue): string {
  const shift = shiftForIssue(summary, issue);
  if (!shift) return "班次未指定";
  const name = shift.shift_name || shift.shift_code || "未命名班次";
  const time = shift.start_time && shift.end_time ? `${shift.start_time}–${shift.end_time}${shift.end_time <= shift.start_time ? "（次日结束）" : ""}` : "时间未记录";
  return `${name} · ${time}`;
}

type WorkspaceFlow = {
  cycleId: number;
  requests: RequestWorkflowSnapshot | null;
  preflight: SchedulePreflight | null;
  versions: ScheduleVersion[] | null;
  publication: SchedulePublicationStatus | null;
  dutyPlans: DutyRosterPlan[] | null;
  errors: string[];
};

type FlowTone = "done" | "active" | "warning" | "idle";
type FlowStepKey = "requests" | "schedule" | "check" | "publish";
type FlowStep = {
  key: FlowStepKey;
  number: number;
  title: string;
  summary: string;
  detail: string;
  tone: FlowTone;
  actionLabel: string;
  onAction: () => void;
};

function cycleDayCount(cycle: { start_date: string; end_date: string }): number {
  const start = new Date(`${cycle.start_date}T00:00:00Z`).getTime();
  const end = new Date(`${cycle.end_date}T00:00:00Z`).getTime();
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return 0;
  return Math.round((end - start) / 86400000) + 1;
}

/** A baseline snapshot only protects staleness; it is not a generated schedule. */
function isWorkingVersion(version: ScheduleVersion): boolean {
  return version.created_by_action !== "baseline" || version.assignment_count > 0;
}

export function OverviewPage({
  overview,
  onRefresh,
  onNavigate,
  session,
  onSessionChange,
}: {
  overview: Overview;
  onRefresh: () => void;
  onNavigate: (target: OverviewDestination, handoff?: ScheduleHandoff) => void;
  session?: OverviewPageSession | null;
  onSessionChange?: (session: OverviewPageSession) => void;
}) {
  const { currentCycle, currentCycleId, cycles } = useCurrentCycle();
  const dateFormat = useContext(DateFormatContext);
  const sessionMatchesCycle = session?.cycleId === currentCycleId;
  const [summary, setSummary] = useState<ScheduleViewSummary | null>(null);
  const [historyState, setHistoryState] = useState<{ cycleId: number; rows: SchedulePublicationRecord[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [historyError, setHistoryError] = useState("");
  const [selectedIssueKey, setSelectedIssueKey] = useState(() => sessionMatchesCycle ? session?.selectedIssueKey || "" : "");
  const [expandedIssueKey, setExpandedIssueKey] = useState(() => sessionMatchesCycle ? session?.expandedIssueKey || "" : "");
  const [showAllIssues, setShowAllIssues] = useState(false);
  const [summaryDirection, setSummaryDirection] = useState(0);
  const [openingPublicationId, setOpeningPublicationId] = useState<number | null>(null);
  const [historyOpenError, setHistoryOpenError] = useState("");
  const [flow, setFlow] = useState<WorkspaceFlow | null>(null);
  const [flowLoading, setFlowLoading] = useState(false);
  const [flowError, setFlowError] = useState("");
  const pageRef = useRef<HTMLElement | null>(null);
  const requestRef = useRef(0);
  const historyOpenRequestRef = useRef(0);
  const flowRequestRef = useRef(0);
  const previousIdentityRef = useRef<ScheduleViewSummary["request_identity"] | null>(null);
  const initialScrollTopRef = useRef(sessionMatchesCycle ? session?.scrollTop || 0 : 0);
  const scrollRestoreCompleteRef = useRef(false);
  const sessionSnapshotRef = useRef<OverviewPageSession>({
    cycleId: currentCycleId,
    selectedIssueKey,
    expandedIssueKey,
    scrollTop: initialScrollTopRef.current,
  });

  useEffect(() => {
    const nextSession = { ...sessionSnapshotRef.current, cycleId: currentCycleId, selectedIssueKey, expandedIssueKey };
    sessionSnapshotRef.current = nextSession;
    onSessionChange?.(nextSession);
  }, [currentCycleId, expandedIssueKey, onSessionChange, selectedIssueKey]);

  const loadSummary = useCallback(async () => {
    const requestId = ++requestRef.current;
    if (!currentCycleId || !currentCycle) {
      setSummary(null);
      setHistoryState(null);
      setLoadError("");
      setHistoryError("");
      setLoading(false);
      setHistoryLoading(false);
      return;
    }
    setLoading(true);
    setHistoryLoading(true);
    setLoadError("");
    setHistoryError("");
    const weekStart = currentCycle.start_date;
    const route = withPositionScope(`/schedule/${currentCycleId}/view-summary?purpose=execution&week_start=${encodeURIComponent(weekStart)}`, []);
    const [summaryResult, historyResult] = await Promise.allSettled([
      scheduler.get<ScheduleViewSummary>(route),
      scheduler.get<SchedulePublicationRecord[]>(`/schedule/${currentCycleId}/publications`),
    ]);
    if (requestId !== requestRef.current) return;

    if (summaryResult.status === "fulfilled") {
      const result = summaryResult.value;
      const identity = result.request_identity;
      if (identity.purpose === "execution" && identity.cycle_id === currentCycleId && identity.week_start === weekStart) {
        const previousIdentity = previousIdentityRef.current;
        const direction = previousIdentity
          ? identity.week_start === previousIdentity.week_start
            ? identity.publication_id === previousIdentity.publication_id ? 0 : 1
            : identity.week_start > previousIdentity.week_start ? 1 : -1
          : 0;
        setSummaryDirection(direction);
        previousIdentityRef.current = identity;
        setSummary(result);
      } else {
        setLoadError("返回结果与当前已确认班表不一致，请重试。");
      }
    } else {
      setLoadError(failureMessage("读取执行结论", summaryResult.reason));
    }

    if (historyResult.status === "fulfilled") {
      setHistoryState({ cycleId: currentCycleId, rows: historyResult.value.slice(0, 3) });
    } else {
      setHistoryError(failureMessage("读取最近确认记录", historyResult.reason));
    }
    setLoading(false);
    setHistoryLoading(false);
  }, [currentCycle, currentCycleId]);

  const loadFlow = useCallback(async () => {
    const requestId = ++flowRequestRef.current;
    if (!currentCycleId || !currentCycle) {
      setFlow(null);
      setFlowError("");
      setFlowLoading(false);
      return;
    }
    setFlowLoading(true);
    setFlowError("");
    const [requestsResult, preflightResult, versionsResult, publicationResult, dutyResult] = await Promise.allSettled([
      scheduler.get<RequestWorkflowSnapshot>(`/requests/${currentCycleId}/workflow`),
      scheduler.get<SchedulePreflight>(`/schedule/${currentCycleId}/preflight`),
      scheduler.get<ScheduleVersion[]>(`/schedule/${currentCycleId}/versions`),
      scheduler.get<SchedulePublicationStatus>(`/schedule/${currentCycleId}/publication`),
      scheduler.get<DutyRosterPlan[]>(`/schedule/${currentCycleId}/duty-rosters`),
    ]);
    if (requestId !== flowRequestRef.current) return;
    const errors: string[] = [];
    const settle = <T,>(result: PromiseSettledResult<T>, label: string): T | null => {
      if (result.status === "fulfilled") return result.value;
      errors.push(label);
      return null;
    };
    setFlow({
      cycleId: currentCycleId,
      requests: settle(requestsResult, "个人需求"),
      preflight: settle(preflightResult, "排班输入"),
      versions: settle(versionsResult, "班表版本"),
      publication: settle(publicationResult, "确认状态"),
      dutyPlans: settle(dutyResult, "值班方案"),
      errors,
    });
    setFlowError(errors.length ? `${errors.join("、")}暂时无法读取，其余进度仍可参考。` : "");
    setFlowLoading(false);
  }, [currentCycle, currentCycleId]);

  useEffect(() => {
    void loadSummary();
    void loadFlow();
    return () => {
      requestRef.current += 1;
      historyOpenRequestRef.current += 1;
      flowRequestRef.current += 1;
    };
  }, [loadFlow, loadSummary]);

  const visibleSummary = summary?.cycle_id === currentCycleId ? summary : null;
  const visibleHistory = historyState?.cycleId === currentCycleId ? historyState.rows : [];
  const visibleConclusion = visibleSummary ? conclusion(visibleSummary) : null;
  const visibleFlow = flow?.cycleId === currentCycleId ? flow : null;
  const hasWorkingSchedule = Boolean(visibleFlow?.versions?.some(isWorkingVersion));
  const employeeIssues = useMemo(() => (visibleSummary?.issues || []).filter(isActionableIssue), [visibleSummary]);
  const cycleHints = useMemo(() => (visibleSummary?.issues || []).filter((issue) => !isActionableIssue(issue)), [visibleSummary]);
  const issueKeys = useMemo(() => employeeIssues.map(issueKey), [employeeIssues]);
  const attentionKeys = useMemo(
    () => visibleSummary?.delivery_attention ? [...issueKeys, DELIVERY_ATTENTION_KEY] : issueKeys,
    [issueKeys, visibleSummary?.delivery_attention],
  );

  useEffect(() => {
    setShowAllIssues(false);
  }, [visibleSummary?.request_identity.fingerprint]);

  useEffect(() => {
    if (!visibleSummary) return;
    if (!attentionKeys.length) {
      setSelectedIssueKey("");
      setExpandedIssueKey("");
      return;
    }
    setSelectedIssueKey((current) => attentionKeys.includes(current) ? current : attentionKeys[0]);
    setExpandedIssueKey((current) => attentionKeys.includes(current) ? current : "");
  }, [attentionKeys, visibleSummary]);

  const selectedIssue = useMemo(() => {
    return employeeIssues.find((issue) => issueKey(issue) === selectedIssueKey) || null;
  }, [employeeIssues, selectedIssueKey]);
  const selectedDeliveryAttention = selectedIssueKey === DELIVERY_ATTENTION_KEY && Boolean(visibleSummary?.delivery_attention);

  useEffect(() => {
    if (!visibleSummary || scrollRestoreCompleteRef.current) return undefined;
    const page = pageRef.current;
    if (!page) return undefined;
    const targetScrollTop = initialScrollTopRef.current;
    let observer: ResizeObserver | null = null;
    let stopTimer: number | null = null;
    const restore = () => {
      page.scrollTop = targetScrollTop;
      if (Math.abs(page.scrollTop - targetScrollTop) <= 1) {
        scrollRestoreCompleteRef.current = true;
        observer?.disconnect();
        observer = null;
        if (stopTimer !== null) {
          window.clearTimeout(stopTimer);
          stopTimer = null;
        }
      }
    };
    const frame = window.requestAnimationFrame(() => {
      restore();
      if (!scrollRestoreCompleteRef.current) {
        observer = new ResizeObserver(restore);
        observer.observe(page);
        stopTimer = window.setTimeout(() => {
          restore();
          observer?.disconnect();
          observer = null;
          stopTimer = null;
        }, 420);
      }
    });
    return () => {
      window.cancelAnimationFrame(frame);
      observer?.disconnect();
      if (stopTimer !== null) window.clearTimeout(stopTimer);
    };
  }, [visibleSummary]);

  const goToSchedule = useCallback((issue: ViewIssue | null = selectedIssue) => {
    if (!currentCycleId || !visibleSummary?.source) {
      onNavigate("schedule");
      return;
    }
    const identity = visibleSummary.request_identity;
    const shift = shiftForIssue(visibleSummary, issue);
    onNavigate("schedule", {
      kind: "locate",
      cycle_id: currentCycleId,
      purpose: identity.purpose,
      week_start: identity.week_start,
      week_end: identity.week_end,
      version_id: visibleSummary.source.version_id,
      version_is_current: visibleSummary.source.is_current,
      publication_id: visibleSummary.source.publication_id,
      position_scope: identity.position_scope,
      fingerprint: identity.fingerprint,
      date: issue?.conflict_date || identity.week_start,
      employee_id: issue?.employee_id ?? null,
      employee_name: issue?.employee_name || "",
      position_name: issue?.position_name || shift?.position_name || "",
      shift_id: issue?.shift_id ?? shift?.shift_id ?? null,
      shift_code: shift?.shift_code || "",
      shift_name: shift?.shift_name || "",
    });
  }, [currentCycleId, onNavigate, selectedIssue, visibleSummary]);

  const goToDeliveryConfirmation = useCallback(() => {
    if (!currentCycleId || !visibleSummary?.delivery_attention) {
      onNavigate("schedule");
      return;
    }
    onNavigate("schedule", {
      kind: "publication",
      cycle_id: currentCycleId,
      publication_id: visibleSummary.delivery_attention.publication_id,
    });
  }, [currentCycleId, onNavigate, visibleSummary]);

  const openPublicationHistory = useCallback(async (record: SchedulePublicationRecord) => {
    if (!currentCycleId || !currentCycle) return;
    const requestId = ++historyOpenRequestRef.current;
    setOpeningPublicationId(record.publication_id);
    setHistoryOpenError("");
    const params = new URLSearchParams({
      purpose: "version_check",
      week_start: currentCycle.start_date,
      version_id: String(record.version_id),
    });
    try {
      const result = await scheduler.get<ScheduleViewSummary>(`/schedule/${currentCycleId}/view-summary?${params.toString()}`);
      if (requestId !== historyOpenRequestRef.current) return;
      const identity = result.request_identity;
      if (identity.purpose !== "version_check" || identity.cycle_id !== currentCycleId || identity.version_id !== record.version_id || !result.source) {
        throw new Error("该确认记录对应的班表版本暂时无法定位。");
      }
      const firstShift = result.shifts[0] || null;
      onNavigate("schedule", {
        kind: "locate",
        cycle_id: currentCycleId,
        purpose: identity.purpose,
        week_start: identity.week_start,
        week_end: identity.week_end,
        version_id: record.version_id,
        version_is_current: result.source.is_current,
        read_only: true,
        publication_id: record.publication_id,
        position_scope: identity.position_scope,
        fingerprint: identity.fingerprint,
        date: firstShift?.date || identity.week_start,
        employee_id: null,
        employee_name: "",
        position_name: firstShift?.position_name || "",
        shift_id: firstShift?.shift_id ?? null,
        shift_code: firstShift?.shift_code || "",
        shift_name: firstShift?.shift_name || "",
      });
    } catch (error) {
      if (requestId === historyOpenRequestRef.current) setHistoryOpenError(failureMessage("打开历史已确认班表", error));
    } finally {
      if (requestId === historyOpenRequestRef.current) setOpeningPublicationId(null);
    }
  }, [currentCycle, currentCycleId, onNavigate]);

  const workspaceFlow = (() => {
    if (!currentCycle) return null;
    const flowPending = flowLoading && !visibleFlow;
    const requestsSummary = visibleFlow?.requests?.summary || null;
    const preflight = visibleFlow?.preflight || null;
    const versions = (visibleFlow?.versions || []).filter(isWorkingVersion);
    const publishedVersion = visibleFlow?.publication?.current_version && isWorkingVersion(visibleFlow.publication.current_version)
      ? visibleFlow.publication.current_version
      : null;
    const currentVersion = versions.find((version) => version.is_current) || publishedVersion;
    const publication = visibleFlow?.publication || null;
    const publicationState = publication?.state;
    const deliverySummary = publication?.delivery_summary || null;
    const dutyPlans = visibleFlow?.dutyPlans || [];
    const forecastCount = Number(preflight?.forecast_capacity_summary?.interval_count || 0);
    const blockingIssue = preflight?.blocking_issues?.[0] || null;
    const hardConflictCount = Number(preflight?.conflict_preview?.strong || 0);
    const weakConflictCount = Number(preflight?.conflict_preview?.weak || 0);
    const totalRequests = requestsSummary?.total ?? 0;
    const pendingRequests = requestsSummary?.pending_decision ?? 0;
    const mustFollowRequests = requestsSummary?.must_follow ?? 0;
    const hasSchedule = Boolean(currentVersion || versions.length);
    const published = publicationState === "published";
    const changedAfterPublication = publicationState === "changed_after_publication";
    const deliveryNeedsAttention = Boolean(deliverySummary && deliverySummary.unconfirmed > 0);
    const deliveryProgress = deliverySummary?.total
      ? `${deliverySummary.confirmed}/${deliverySummary.total} 人已回执${deliverySummary.pending > 0 ? ` · ${deliverySummary.pending} 人尚未通知` : ""}${deliverySummary.delivered > 0 ? ` · ${deliverySummary.delivered} 人已通知待回执` : ""}`
      : "";
    const deliveryStepDetail = deliverySummary?.total
      ? `${deliverySummary.confirmed}/${deliverySummary.total} 人已回执${deliverySummary.unconfirmed > 0 ? ` · ${deliverySummary.unconfirmed} 人待回执` : ""}`
      : "已确认班表已生效";
    const blockingIssueText = blockingIssue ? (businessText(blockingIssue.title || blockingIssue.message) || "排班输入还有阻塞项") : "";
    const configIssue = Boolean(blockingIssue && /master|position|shift|staffing|employee|cpd|department/i.test(`${blockingIssue.code || ""} ${blockingIssue.title || ""}`));
    const openRequests = () => onNavigate("cycleDemand");
    const openSchedule = () => onNavigate("schedule");
    const openDuty = () => onNavigate("dutyRoster");
    const openExports = () => onNavigate("exports");
    const openConflicts = () => onNavigate("conflicts");
    const openPublicationDrawer = () => {
      if (!currentCycleId) return;
      const publicationId = publication?.execution_publication?.publication_id ?? publication?.latest_event?.publication_id ?? null;
      if (publicationId) onNavigate("schedule", { kind: "publication", cycle_id: currentCycleId, publication_id: publicationId });
      else onNavigate("schedule");
    };

    let nextAction: { key: FlowStepKey; label: string; hint: string; run: () => void } = {
      key: "requests",
      label: "正在读取本期进度",
      hint: "正在核对需求、班表和确认状态",
      run: () => undefined,
    };
    if (!flowPending) {
      if (published) {
        if (deliveryNeedsAttention && deliverySummary) {
          nextAction = {
            key: "publish",
            label: "跟进员工回执",
            hint: deliveryProgress || "员工尚未全部回执，跟进通知与回执",
            run: openPublicationDrawer,
          };
        } else {
          nextAction = {
            key: "publish",
            label: "查看已确认班表",
            hint: "本期班表已确认，执行中暂无需处理",
            run: openSchedule,
          };
        }
      } else if (changedAfterPublication) {
        nextAction = {
          key: "publish",
          label: "重新确认改动",
          hint: "确认后工作版本又有改动，员工仍看到上一次确认的班表",
          run: openPublicationDrawer,
        };
      } else if (blockingIssue) {
        nextAction = {
          key: "requests",
          label: configIssue ? "补齐基础配置" : "补齐排班输入",
          hint: blockingIssueText,
          run: configIssue ? () => onNavigate("positionCpd") : openRequests,
        };
      } else if (hasSchedule && hardConflictCount > 0) {
        nextAction = {
          key: "check",
          label: "去班表处理强冲突",
          hint: `${hardConflictCount} 条强冲突会阻塞确认，先修正安排`,
          run: openSchedule,
        };
      } else if (pendingRequests > 0) {
        nextAction = {
          key: "requests",
          label: "处理待决定需求",
          hint: `还有 ${pendingRequests} 项需求等待决定是否纳入排班`,
          run: openRequests,
        };
      } else if (totalRequests === 0 && forecastCount === 0) {
        nextAction = {
          key: "requests",
          label: "导入排班需求",
          hint: "先导入客服填写的需求表和流入量预测",
          run: openRequests,
        };
      } else if (!hasSchedule) {
        nextAction = {
          key: "schedule",
          label: "去生成班表",
          hint: "需求已就绪，可以生成方案并比较",
          run: openSchedule,
        };
      } else if (publicationState === "withdrawn") {
        nextAction = {
          key: "publish",
          label: "重新确认班表",
          hint: "已取消确认，员工当前看不到班表；核对后重新确认并通知员工",
          run: openPublicationDrawer,
        };
      } else if (!published) {
        nextAction = {
          key: "publish",
          label: "检查并确认班表",
          hint: "工作版本已生成，核对无误后确认班表并通知员工",
          run: openPublicationDrawer,
        };
      } else {
        nextAction = {
          key: "publish",
          label: "查看已确认班表",
          hint: "本期班表已确认，执行中暂无需处理",
          run: openSchedule,
        };
      }
    }

    let requestTone: FlowTone = "idle";
    let requestSummary = "正在读取需求";
    let requestDetail = "正在核对个人需求与流入量预测";
    let requestAction = "查看需求";
    if (!flowPending) {
      if (blockingIssue) {
        requestTone = "warning";
        requestSummary = "排班输入还有阻塞项";
        requestDetail = blockingIssueText || "请先处理排班输入";
        requestAction = configIssue ? "补齐基础配置" : "去处理";
      } else if (pendingRequests > 0) {
        requestTone = "warning";
        requestSummary = `${pendingRequests} 项需求待决定`;
        requestDetail = `已收到 ${totalRequests} 项需求 · 必须遵守 ${mustFollowRequests} 项${forecastCount ? ` · 预测 ${forecastCount} 条` : " · 尚未导入预测"}${published ? "；已确认班表不受影响" : ""}`;
        requestAction = "处理需求";
      } else if (totalRequests === 0 && forecastCount === 0) {
        requestTone = "warning";
        requestSummary = "尚未导入需求";
        requestDetail = "导入客服填写的需求表与流入量预测";
        requestAction = "导入需求";
      } else {
        requestTone = "done";
    requestSummary = totalRequests ? `${totalRequests} 项需求已处理` : `预测 ${forecastCount} 条已就绪`;
        requestDetail = totalRequests
          ? `必须遵守 ${mustFollowRequests} 项 · 预测 ${forecastCount} 条`
          : "暂无个人需求；如需收集可继续导入需求表";
        requestAction = "查看需求";
      }
    }

    let scheduleTone: FlowTone = "idle";
    let scheduleSummary = "正在读取班表";
    let scheduleDetail = "正在核对当前工作版本";
    if (!flowPending) {
      if (!hasSchedule) {
        scheduleTone = "warning";
        scheduleSummary = "尚未生成班表";
        scheduleDetail = "按岗位生成方案，比较后再应用";
      } else {
        scheduleTone = "done";
        scheduleSummary = "班表已生成";
        scheduleDetail = currentVersion
          ? `当前工作版本：${versionActionLabel(currentVersion.created_by_action)} · ${displayDateTime(currentVersion.created_at)}`
          : "生成后自动保存";
      }
    }

    let checkTone: FlowTone = "idle";
    let checkSummary = "正在读取检查结果";
    let checkDetail = "正在核对冲突、覆盖与本周问题";
    if (!flowPending) {
      if (!hasSchedule) {
        checkSummary = "生成班表后检查";
        checkDetail = "冲突、覆盖与本周问题会集中在这里";
      } else if (!preflight) {
        checkTone = "warning";
        checkSummary = "检查结果暂未读取";
        checkDetail = "到检查页重新读取冲突与风险";
      } else if (hardConflictCount > 0) {
        checkTone = "warning";
        checkSummary = `全周期 · ${hardConflictCount} 条强冲突`;
        checkDetail = "按当前工作版本统计；先处理强冲突，再确认班表";
      } else if (weakConflictCount > 0) {
        checkTone = "warning";
        checkSummary = `全周期 · 0 强冲突 · ${weakConflictCount} 弱提示`;
        checkDetail = "按当前工作版本统计；弱提示不阻塞确认，可在检查页按需复核";
      } else {
        checkTone = "done";
        checkSummary = "未发现冲突";
        checkDetail = "覆盖与规则检查通过";
      }
    }

    let confirmTone: FlowTone = "idle";
    let confirmSummary = "正在读取确认状态";
    let confirmDetail = "正在核对当前已确认班表";
    let confirmAction = "查看确认记录";
    if (!flowPending) {
      if (!hasSchedule) {
        confirmSummary = "生成班表后确认";
        confirmDetail = "确认班表后通知员工，并进入执行";
        confirmAction = "去生成班表";
      } else if (published) {
        confirmTone = deliveryNeedsAttention ? "warning" : "done";
        confirmSummary = "班表已确认";
        confirmDetail = deliveryStepDetail;
        confirmAction = deliveryNeedsAttention ? "跟进员工回执" : "查看确认记录";
      } else if (changedAfterPublication) {
        confirmTone = "warning";
        confirmSummary = "确认后有改动";
        confirmDetail = "需重新确认，员工才会看到最新安排";
        confirmAction = "重新确认";
      } else if (publicationState === "withdrawn") {
        confirmTone = "warning";
        confirmSummary = "已取消确认";
        confirmDetail = "员工当前看不到班表，需重新确认";
        confirmAction = "去确认";
      } else {
        confirmTone = "warning";
    confirmSummary = "尚未确认";
        confirmDetail = "核对检查结果后确认班表并通知员工";
        confirmAction = "去确认";
      }
    }

    const flowSteps: FlowStep[] = [
      {
        key: "requests",
        number: 1,
        title: "准备需求",
        summary: requestSummary,
        detail: requestDetail,
        tone: requestTone,
        actionLabel: requestAction,
        onAction: blockingIssue && configIssue ? () => onNavigate("positionCpd") : openRequests,
      },
      {
        key: "schedule",
        number: 2,
        title: "生成班表",
        summary: scheduleSummary,
        detail: scheduleDetail,
        tone: scheduleTone,
        actionLabel: hasSchedule ? "查看班表" : "生成班表",
        onAction: openSchedule,
      },
      {
        key: "check",
        number: 3,
        title: "检查",
        summary: checkSummary,
        detail: checkDetail,
        tone: checkTone,
        actionLabel: "查看检查",
        onAction: openConflicts,
      },
      {
        key: "publish",
        number: 4,
        title: "确认",
        summary: confirmSummary,
        detail: confirmDetail,
        tone: confirmTone,
        actionLabel: confirmAction,
        onAction: hasSchedule ? openPublicationDrawer : openSchedule,
      },
    ];
    const activeStepKey: FlowStepKey = flowPending ? "requests" : nextAction.key;
    const dutyPlansFailed = Boolean(visibleFlow?.errors.includes("值班方案"));
    const dutyConfirmedCount = dutyPlans.filter((plan) => plan.status === "published").length;
    const dutySummary = flowPending
      ? "正在读取值班方案"
      : dutyPlansFailed
        ? "值班方案暂时无法读取"
        : dutyPlans.length
          ? `${dutyPlans.length} 个方案 · ${dutyConfirmedCount ? `${dutyConfirmedCount} 个已确认` : "尚未确认"}`
          : "尚未创建值班方案";
    const exportSummary = !hasSchedule
      ? "生成班表后可导出"
      : published
        ? "导出已确认班表或当前工作版本"
        : "导出当前工作版本";
    const cycleRange = `${formatDate(currentCycle.start_date, dateFormat)} 至 ${formatDate(currentCycle.end_date, dateFormat)}`;
    const totalDays = cycleDayCount(currentCycle);
    const phaseLabel = published
      ? "已确认"
      : changedAfterPublication
        ? "确认后有改动，待重新确认"
        : publicationState === "withdrawn"
          ? "已取消确认"
    : hasSchedule ? "尚未确认" : "待生成";

    return (
      <section className={`overview-flow${flowPending ? " is-loading" : ""}`} aria-label="本期排班进度">
        <div className="overview-flow-head">
          <div className="overview-flow-title">
            <span className="overview-eyebrow"><Sparkle size={14} weight="fill" aria-hidden="true" />本期排班进度</span>
            <h2 title={currentCycle.name}>{currentCycle.name}</h2>
            <p>{cycleRange} · 共 {totalDays} 天 · {phaseLabel}</p>
          </div>
          <div className="overview-next">
            <span className="overview-next-copy">
              <small>下一步</small>
              <strong>{nextAction.hint}</strong>
            </span>
            <button type="button" className="button primary overview-next-button" onClick={nextAction.run} disabled={flowPending}>
              {nextAction.label}
              <ArrowRight size={16} aria-hidden="true" />
            </button>
          </div>
        </div>
        {flowError && (
          <div className="overview-flow-error" role="alert">
            <AlertTriangle size={15} aria-hidden="true" />
            <span>{flowError}</span>
            <button type="button" className="mini-link-button" onClick={() => void loadFlow()} disabled={flowLoading}>重新读取</button>
          </div>
        )}
        <ol className="overview-steps" aria-label="排班步骤">
          {flowSteps.map((step) => (
            <li key={step.key}>
              <button
                type="button"
                className={`overview-step tone-${step.tone}${activeStepKey === step.key ? " is-current" : ""}`}
                onClick={step.onAction}
                aria-current={activeStepKey === step.key ? "step" : undefined}
              >
                <span className="overview-step-head">
                  <span className="overview-step-number">
                    {step.tone === "done" ? <Check size={13} weight="bold" aria-hidden="true" /> : step.number}
                  </span>
                  <span className="overview-step-title">{step.title}</span>
                  {activeStepKey === step.key && !flowPending && <span className="overview-step-now">下一步</span>}
                </span>
                <span className="overview-step-summary">{step.summary}</span>
                <span className="overview-step-detail">{step.detail}</span>
                <span className="overview-step-action">{step.actionLabel}<ArrowRight size={13} aria-hidden="true" /></span>
              </button>
            </li>
          ))}
        </ol>
        <div className="overview-quick-links">
          <button type="button" className="overview-quick-card" onClick={openDuty}>
            <span className="overview-quick-icon"><LockKeyhole size={17} aria-hidden="true" /></span>
            <span className="overview-quick-copy"><small>值班安排</small><strong>{dutySummary}</strong></span>
            <span className="overview-quick-action">安排值班<ArrowRight size={13} aria-hidden="true" /></span>
          </button>
          <button type="button" className="overview-quick-card" onClick={openExports}>
            <span className="overview-quick-icon"><DownloadSimple size={17} aria-hidden="true" /></span>
            <span className="overview-quick-copy"><small>导出与交付</small><strong>{exportSummary}</strong></span>
            <span className="overview-quick-action">打开导出<ArrowRight size={13} aria-hidden="true" /></span>
          </button>
        </div>
      </section>
    );
  })();

  return (
    <section
      ref={pageRef}
      className="page overview-page"
      onScroll={(event) => {
        const nextSession = { ...sessionSnapshotRef.current, scrollTop: event.currentTarget.scrollTop };
        sessionSnapshotRef.current = nextSession;
        onSessionChange?.(nextSession);
      }}
    >
      <PageHeader icon={LayoutDashboard} page="overview" subtitle={cycles.length ? "按步骤准备需求、生成班表、检查并确认；确认后在这里跟进执行与员工回执。" : "从这里开始准备第一张班表，确认后可跟进执行与员工回执。"} />

      {overview === emptyOverview ? (
        <section className="overview-execution-empty">
          <ListChecks size={20} />
          <div><strong>等待本地数据</strong><span>连接成功后将显示排班信息。</span></div>
          <IconButton icon={ArrowRight} label="重新连接" onClick={onRefresh} />
        </section>
      ) : !cycles.length ? <FirstSchedule navigate={onNavigate} /> : !currentCycle ? (
        <section className="overview-execution-empty" aria-label="尚未选择周期">
          <ListChecks size={20} />
          <div><strong>尚未选择排班周期</strong><span>从右上角打开周期列表，或前往「周期与需求」建立本期周期。</span></div>
          <IconButton icon={ArrowRight} label="前往周期与需求" onClick={() => onNavigate("cycleDemand")} primary />
        </section>
      ) : (
        <>
          {workspaceFlow}
          {!visibleSummary?.source && !loading && !loadError ? (
            <section className="overview-execution-pending" aria-label="等待确认班表">
              <span className="overview-execution-pending-icon"><ClockCounterClockwise size={20} aria-hidden="true" /></span>
              <div>
                <strong>确认班表后查看执行与员工回执</strong>
                <span>确认班表并通知员工后，这里会显示员工回执、执行中的问题与最近确认记录。</span>
              </div>
              <button type="button" className="button" onClick={() => onNavigate("schedule")}>
                {hasWorkingSchedule ? "去检查并确认" : "去生成班表"}
                <ArrowRight size={15} aria-hidden="true" />
              </button>
            </section>
          ) : (
        <section className={`overview-execution-shell${visibleSummary?.source ? "" : " is-idle"}`} aria-busy={loading}>
          <div className="overview-execution-context" aria-label="已确认班表信息">
            <div>
              <span>{visibleSummary?.source ? "当前已确认班表" : "当前周期"}</span>
              <strong title={visibleSummary?.cycle.name || currentCycle.name}>{visibleSummary?.cycle.name || currentCycle.name}</strong>
              {visibleSummary?.source && <small>确认于 {displayDateTime(visibleSummary.source.published_at)}</small>}
            </div>
            <div>
              <span>本周日期</span>
              <strong>{visibleSummary ? `${formatDate(visibleSummary.week.start_date, dateFormat)} 至 ${formatDate(visibleSummary.week.end_date, dateFormat)}` : `${formatDate(currentCycle.start_date, dateFormat)} 至 ${formatDate(currentCycle.end_date, dateFormat)}`}</strong>
            </div>
            <div>
              <span>岗位范围</span>
              <strong title={visibleSummary?.source ? visibleSummary.position_scope.join("、") : undefined}>{visibleSummary?.source ? scopeLabel(visibleSummary.position_scope) : "确认后显示"}</strong>
              {visibleSummary?.source && <small>{visibleSummary.scheduling_mode_label}</small>}
            </div>
            {loading && <span className="overview-execution-sync" role="status"><Loader2 className="spin" size={14} />正在同步</span>}
          </div>

          {loadError && !visibleSummary ? (
            <div className="overview-execution-error" role="alert">
              <AlertTriangle size={19} />
              <div><strong>执行结论暂时无法读取</strong><span>{loadError}</span></div>
              <button type="button" className="button" onClick={() => void loadSummary()}>重试</button>
            </div>
          ) : visibleSummary && visibleConclusion ? (
            <AnimatePresence initial={false} mode="sync" custom={summaryDirection}>
              <motion.div
                key={visibleSummary.request_identity.fingerprint}
                className="overview-execution-result"
                custom={summaryDirection}
                variants={summaryVariants}
                initial="initial"
                animate="animate"
                exit="exit"
                transition={summaryTransition}
              >
                <section className={`overview-execution-conclusion tone-${visibleConclusion.tone}`} aria-label="本周执行结论">
                  {visibleConclusion.tone === "ok" ? <CheckCircle size={22} /> : <AlertTriangle size={22} />}
                  <div><span>当前结论</span><strong>{visibleConclusion.title}</strong><p>{visibleConclusion.detail}</p></div>
                  {!visibleSummary.source && <IconButton icon={ArrowRight} label="去班表处理" onClick={() => goToSchedule()} primary />}
                </section>

                {visibleSummary.source && (
                  <section className="overview-execution-attention" aria-label="执行中需处理">
                    <div className="overview-execution-heading">
                      <div><span>执行中需处理</span><strong>{attentionKeys.length ? `本周 ${attentionKeys.length} 项来自当前已确认班表` : cycleHints.length ? "没有需要逐项处理的员工或缺口" : "目前没有需要处理的问题"}</strong></div>
                    </div>
                    {attentionKeys.length ? (
                      <div className="overview-execution-issues">
                        {(showAllIssues ? employeeIssues : employeeIssues.slice(0, 4)).map((issue) => {
                          const key = issueKey(issue);
                          const expanded = expandedIssueKey === key;
                          const selected = selectedIssueKey === key;
                          const message = businessText(issue.message) || "服务端未提供补充原因";
                          return (
                            <article key={key} className={`${selected ? "is-selected" : ""} severity-${issue.severity === "error" ? "error" : "warning"}`}>
                              <button
                                type="button"
                                className="overview-execution-issue-summary"
                                aria-expanded={expanded}
                                onClick={() => {
                                  setSelectedIssueKey(key);
                                  setExpandedIssueKey((current) => current === key ? "" : key);
                                }}
                              >
                                <CalendarDays size={17} />
                                <span className="overview-execution-issue-copy">
                                  <strong title={`${issue.conflict_date} · ${issueSubject(issue)}`}>{formatDate(issue.conflict_date || visibleSummary.week.start_date, dateFormat)} · {issueSubject(issue)}</strong>
                                  <span title={shiftLabel(visibleSummary, issue)}>{shiftLabel(visibleSummary, issue)}</span>
                                  <em title={message}>{message}</em>
                                </span>
                                <span className="overview-execution-issue-state">{selected && <small>将定位</small>}<CaretDown size={14} /></span>
                              </button>
                              <motion.div
                                className="overview-execution-issue-detail"
                                initial={false}
                                animate={{ height: expanded ? "auto" : 0, opacity: expanded ? 1 : 0 }}
                                transition={detailTransition}
                                aria-hidden={!expanded}
                              >
                                <div>
                                  <span><small>业务原因</small><strong>{message}</strong></span>
                                  <span><small>下一步</small><strong>{businessText(issue.next_action) || "前往班表核对该日期与班次"}</strong></span>
                                  {(issue.required_count !== null || issue.assigned_count !== null) && <span><small>已确认班表记录</small><strong>需要 {issue.required_count ?? "—"} 人 · 已排 {issue.assigned_count ?? "—"} 人</strong></span>}
                                </div>
                              </motion.div>
                            </article>
                          );
                        })}
                        {visibleSummary.delivery_attention && (
                          <article className={`${selectedDeliveryAttention ? "is-selected" : ""} severity-warning`}>
                            <button
                              type="button"
                              className="overview-execution-issue-summary"
                              aria-expanded={expandedIssueKey === DELIVERY_ATTENTION_KEY}
                              onClick={() => {
                                setSelectedIssueKey(DELIVERY_ATTENTION_KEY);
                                setExpandedIssueKey((current) => current === DELIVERY_ATTENTION_KEY ? "" : DELIVERY_ATTENTION_KEY);
                              }}
                            >
                              <UserCheck size={17} />
                              <span className="overview-execution-issue-copy">
                                <strong>员工通知与回执</strong>
                                <span>{visibleSummary.delivery_attention.unconfirmed} 人尚未回执</span>
                                <em>{visibleSummary.delivery_attention.needs_reconfirmation > 0 ? `${visibleSummary.delivery_attention.needs_reconfirmation} 人因班次变化需要重新通知并记录回执` : "通知和回执分别记录，未回执不代表拒绝上班"}</em>
                              </span>
                              <span className="overview-execution-issue-state">{selectedDeliveryAttention && <small>将打开确认面板</small>}<CaretDown size={14} /></span>
                            </button>
                            <motion.div
                              className="overview-execution-issue-detail"
                              initial={false}
                              animate={{ height: expandedIssueKey === DELIVERY_ATTENTION_KEY ? "auto" : 0, opacity: expandedIssueKey === DELIVERY_ATTENTION_KEY ? 1 : 0 }}
                              transition={detailTransition}
                              aria-hidden={expandedIssueKey !== DELIVERY_ATTENTION_KEY}
                            >
                              <div>
                                <span><small>当前记录</small><strong>{visibleSummary.delivery_attention.pending} 人尚未通知 · {visibleSummary.delivery_attention.delivered} 人已通知待回执 · {visibleSummary.delivery_attention.confirmed} 人已回执</strong></span>
                                <span><small>下一步</small><strong>前往确认面板，逐一通知员工并记录回执</strong></span>
                              </div>
                            </motion.div>
                          </article>
                        )}
                        {employeeIssues.length > 4 && (
                          <button type="button" className="mini-link-button overview-execution-more" onClick={() => setShowAllIssues((current) => !current)}>
                            {showAllIssues ? "收起问题列表" : `查看全部 ${employeeIssues.length} 项员工问题`}
                          </button>
                        )}
                      </div>
                    ) : <div className="overview-execution-quiet"><CheckCircle size={17} /><span>{cycleHints.length ? "当前已确认班表没有员工级问题或缺口。" : "当前已确认班表没有服务端报告的缺口、错误或提醒。"}</span></div>}
                    {cycleHints.length > 0 && (
                      <div className="overview-execution-cycle-hints">
                        <div>
                          <strong>另有 {cycleHints.length} 条周期级提示</strong>
                          <span>班次分布、跨岗支援等整周期提示不标记到单日单元格；可在检查页按需复核。</span>
                        </div>
                        <button type="button" className="button quiet" onClick={() => onNavigate("conflicts")}>去检查页查看<ArrowRight size={14} aria-hidden="true" /></button>
                      </div>
                    )}
                  </section>
                )}

                {visibleSummary.source && (attentionKeys.length > 0 || cycleHints.length === 0) && <div className="overview-execution-action">
                  <div>
                    <strong>{selectedDeliveryAttention ? "处理：员工通知与回执" : selectedIssue ? `处理：${formatDate(selectedIssue.conflict_date || visibleSummary.week.start_date, dateFormat)} · ${issueSubject(selectedIssue)}` : "查看具体班次安排"}</strong>
                    <span>{selectedDeliveryAttention ? "进入确认面板，逐一通知员工，并记录员工回执。" : selectedIssue ? "进入班表定位所选问题，查看依据和处理入口。" : "进入对应已确认班表核对人员和日期。"}</span>
                  </div>
                  <IconButton icon={ArrowRight} label="去班表处理" onClick={() => selectedDeliveryAttention ? goToDeliveryConfirmation() : goToSchedule()} primary />
                </div>}

                {(visibleHistory.length > 0 || historyLoading || historyError) && (
                  <section className="overview-execution-history" aria-label="最近确认记录">
                    <div className="overview-execution-history-heading">
                      <span><ClockCounterClockwise size={15} />最近确认记录</span>
                      <small>最多显示 3 条</small>
                    </div>
                    {visibleHistory.length > 0 && <div className="overview-execution-history-list">
                      {visibleHistory.map((record) => (
                        <button type="button" key={record.publication_id} onClick={() => void openPublicationHistory(record)} disabled={openingPublicationId !== null}>
                          <span>
                            <strong>{confirmationActionLabel(record.action)} · {record.brief?.cycle_name || visibleSummary.cycle.name}</strong>
                            <small>{displayDateTime(record.created_at)}</small>
                          </span>
                          <em>{openingPublicationId === record.publication_id ? <Loader2 className="spin" size={14} /> : <>查看当时班表 <ArrowRight size={13} /></>}</em>
                        </button>
                      ))}
                    </div>}
                    {historyLoading && !visibleHistory.length && <div className="overview-execution-history-loading"><Loader2 className="spin" size={14} />正在读取最近确认记录</div>}
                    {historyError && <div className="overview-execution-history-error" role="alert"><span>最近确认记录暂时无法读取。</span><button type="button" className="mini-link-button" onClick={() => void loadSummary()}>重试</button></div>}
                    {historyOpenError && <div className="overview-execution-history-error" role="alert"><span>{historyOpenError}</span></div>}
                  </section>
                )}
              </motion.div>
            </AnimatePresence>
          ) : (
            <div className="overview-execution-loading" role="status"><Loader2 className="spin" size={18} /><div><strong>正在读取执行结论</strong><span>周期与日期位置保持不变，结果就绪后会在原处显示。</span></div></div>
          )}

          <AnimatePresence initial={false}>
            {loadError && visibleSummary && <motion.div className="inline-warning overview-execution-stale" role="alert" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={summaryTransition}>同步失败，已保留上一份执行结论。<button type="button" className="mini-link-button" onClick={() => void loadSummary()}>重试</button></motion.div>}
          </AnimatePresence>
        </section>
          )}
        </>
      )}
    </section>
  );
}
