import { Warning as AlertTriangle, ArrowRight, CalendarBlank as CalendarDays, CaretDown, CheckCircle as CheckCircle2, Clock, Crosshair, DownloadSimple as Download, Lock, LockKey as LockKeyhole, Palette, PencilSimple, Plus, ArrowsClockwise as RefreshCw, SlidersHorizontal as Settings2, UsersThree as UsersRound } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { scheduler } from "../api";
import { commitViewData, useActiveRequestGate } from "../navigationLifecycle";
import { BooleanSwitch } from "../components/controls/BooleanSwitch";
import { IconButton } from "../components/controls/IconButton";
import { GlassSelect } from "../components/controls/GlassSelect";
import { DutyDateStyles, DutyExclusions } from "../components/duty/DutyRuleDates";
import { DutyRosterSlots } from "../components/duty/DutyRosterSlots";
import { DutyRosterCellDialog, type DutyRosterCellEdit } from "../components/duty/DutyRosterCellDialog";
import { defaultDutySlot, defaultDutyWindow, dutyShiftLabel, dutyWindowCoveredByAny, dutyWorkShifts, suggestDutyShift, type DutyShiftWindow } from "../components/duty/dutyDefaults";
import { PageHeader } from "../components/layout/PageHeader";
import { useCurrentCycle, useDirtyRegistration } from "../contexts";
import type { AnyRow, DutyRosterAssignment, DutyRosterDisplayOptions, DutyRosterPlan, DutyRosterSlot, SchedulePublicationStatus } from "../types";
import { failureMessage, notifyFailure } from "../utils/errors";

type Draft = Pick<DutyRosterPlan, "name" | "task_groups" | "window_start" | "window_end" | "max_people_per_cell" | "name_separator" | "role_name" | "prefer_even" | "max_consecutive_days" | "display_options" | "exclusions" | "slots">;
type RuleSection = "slots" | "exclusions";
type LoadOptions = { preserveUi?: boolean };

const DATE_FORMATS: Array<{ value: DutyRosterDisplayOptions["date_format"]; label: string }> = [
  { value: "compact", label: "06-13" },
  { value: "month_day", label: "6月13日" },
  { value: "weekday", label: "周五 06-13" },
  { value: "month_day_weekday", label: "6月13日 周五" },
];
const RULE_SECTIONS = [
  { key: "slots", icon: Clock, label: "时段与人数" },
  { key: "exclusions", icon: CalendarDays, label: "排除人员" },
] as const;

const emptyDisplayOptions = (): DutyRosterDisplayOptions => ({ date_format: "compact", date_colors: {} });
const emptyDraft = (availableShifts: DutyShiftWindow[] = []): Draft => {
  const slot = defaultDutySlot(availableShifts);
  return {
    name: "值班方案",
    task_groups: [],
    window_start: slot.window_start,
    window_end: slot.window_end,
    max_people_per_cell: slot.max_people_per_cell,
    name_separator: slot.name_separator,
    role_name: slot.role_name,
    prefer_even: true,
    max_consecutive_days: slot.max_consecutive_days,
    display_options: emptyDisplayOptions(),
    exclusions: [],
    slots: [slot],
  };
};

function displayOptions(value?: Partial<DutyRosterDisplayOptions>): DutyRosterDisplayOptions {
  return {
    date_format: DATE_FORMATS.some((item) => item.value === value?.date_format) ? value!.date_format! : "compact",
    date_colors: { ...(value?.date_colors || {}) },
  };
}

function dateLabels(dateText: string, format: DutyRosterDisplayOptions["date_format"]) {
  const date = new Date(`${dateText}T00:00:00`);
  const compact = `${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
  const monthDay = `${date.getMonth() + 1}月${date.getDate()}日`;
  const weekday = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"][date.getDay()];
  if (format === "month_day") return [monthDay, weekday];
  if (format === "weekday") return [`${weekday} ${compact}`, weekday];
  if (format === "month_day_weekday") return [`${monthDay} ${weekday}`, weekday];
  return [compact, weekday];
}

function tint(color: string) {
  const hex = color.replace("#", "");
  if (hex.length !== 6) return "";
  const red = Number.parseInt(hex.slice(0, 2), 16);
  const green = Number.parseInt(hex.slice(2, 4), 16);
  const blue = Number.parseInt(hex.slice(4, 6), 16);
  return `rgba(${red}, ${green}, ${blue}, 0.08)`;
}

function hoursText(value: number) {
  if (!Number.isFinite(value)) return "0";
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(2)));
}

export function DutyRosterPage({ onToast, onGoSchedule, isActive = true }: { onGoSchedule: () => void; onToast: (message: string) => void; isActive?: boolean }) {
  const { currentCycleId: cycleId } = useCurrentCycle();
  const [plans, setPlans] = useState<DutyRosterPlan[]>([]);
  const [plan, setPlan] = useState<DutyRosterPlan | null>(null);
  const [draft, setDraft] = useState<Draft>(() => emptyDraft());
  const [positions, setPositions] = useState<AnyRow[]>([]);
  const [employees, setEmployees] = useState<AnyRow[]>([]);
  const [shifts, setShifts] = useState<DutyShiftWindow[]>([]);
  const [hasScheduleVersion, setHasScheduleVersion] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const [configOpen, setConfigOpen] = useState(false);
  const [ruleSection, setRuleSection] = useState<RuleSection>("slots");
  const [editingPlanName, setEditingPlanName] = useState(false);
  const nameBeforeEdit = useRef({ name: "", dirty: false });
  const matrixRef = useRef<HTMLDivElement>(null);
  const shiftsRef = useRef<DutyShiftWindow[]>([]);
  shiftsRef.current = shifts;
  const [gapIndex, setGapIndex] = useState(-1);
  const [jumpDate, setJumpDate] = useState("");
  const processing = Boolean(busy) || loading;
  const [ruleSlotIndex, setRuleSlotIndex] = useState(0);
  const [selectedDate, setSelectedDate] = useState("");
  const [dirty, setDirty] = useState(false);
  const [previewRefreshId, setPreviewRefreshId] = useState(0);
  const [editingCell, setEditingCell] = useState<{ slotId: number; dutyDate: string } | null>(null);
  const [cellError, setCellError] = useState("");
  const lastCellTriggerRef = useRef<HTMLButtonElement | null>(null);
  const loadedCycleIdRef = useRef<number | null | undefined>(undefined);
  const wasActiveRef = useRef(false);
  useDirtyRegistration("duty-roster-rules", "值班规则", dirty);
  const { begin: beginDataRequest, isCurrent: isDataRequestCurrent } = useActiveRequestGate(isActive);

  const applyPlan = useCallback((next: DutyRosterPlan, availableShifts?: DutyShiftWindow[]) => {
    setPlan(next);
    const first = next.slots[0] || defaultDutySlot(availableShifts ?? shiftsRef.current);
    setDraft({
      name: next.name,
      task_groups: first.eligible_positions,
      window_start: first.window_start,
      window_end: first.window_end,
      max_people_per_cell: first.max_people_per_cell,
      name_separator: first.name_separator,
      role_name: first.role_name,
      prefer_even: next.prefer_even,
      max_consecutive_days: first.max_consecutive_days,
      display_options: displayOptions(next.display_options),
      exclusions: next.exclusions || [],
      slots: next.slots.length ? next.slots : [first],
    });
    setDirty(false);
    setEditingPlanName(false);
    setGapIndex(-1);
    setJumpDate("");
  }, []);

  const load = useCallback(async (selectedId?: number, options?: LoadOptions) => {
    if (!isActive) return false;
    const generation = beginDataRequest();
    if (!cycleId) {
      return commitViewData("dutyRoster", () => isDataRequestCurrent(generation), () => {
        setPlans([]);
        setPlan(null);
        setHasScheduleVersion(null);
        setLoading(false);
      });
    }
    loadedCycleIdRef.current = undefined;
    setLoading(true); setError(""); setReadError("");
    try {
      const [nextPlans, nextPositions, nextEmployees, nextShiftRows, nextPublication] = await Promise.all([
        scheduler.get<DutyRosterPlan[]>(`/schedule/${cycleId}/duty-rosters`),
        scheduler.get<AnyRow[]>("/positions"),
        scheduler.get<AnyRow[]>("/employees"),
        scheduler.get<AnyRow[]>("/shifts"),
        scheduler.get<SchedulePublicationStatus>(`/schedule/${cycleId}/publication`),
      ]);
      if (!isDataRequestCurrent(generation)) return false;
      const nextShifts = dutyWorkShifts(nextShiftRows);
      const requested = selectedId ?? plan?.id;
      const target = nextPlans.find((item) => item.id === requested)?.id ?? nextPlans[0]?.id;
      const nextPlan = target ? await scheduler.get<DutyRosterPlan>(`/schedule/${cycleId}/duty-rosters/${target}`) : null;
      return commitViewData("dutyRoster", () => isDataRequestCurrent(generation), () => {
        loadedCycleIdRef.current = cycleId;
        setPlans(nextPlans); setPositions(nextPositions); setEmployees(nextEmployees); setShifts(nextShifts);
        const currentVersion = nextPublication?.current_version;
        setHasScheduleVersion(Boolean(currentVersion && (currentVersion.created_by_action !== "baseline" || currentVersion.assignment_count > 0)));
        if (nextPlan) {
          applyPlan(nextPlan, nextShifts);
          if (!options?.preserveUi) {
            setConfigOpen(!nextPlan.base_version_id);
            setRuleSection("slots");
            setRuleSlotIndex(0);
            setSelectedDate("");
          }
          setEditingCell(null);
          setCellError("");
        }
        else { setPlan(null); setDraft(emptyDraft(nextShifts)); setDirty(false); setEditingCell(null); }
        setLoading(false);
      });
    } catch (loadError) {
      if (isDataRequestCurrent(generation)) {
        const message = failureMessage("读取值班表", loadError); setReadError(message); notifyFailure(onToast, "读取值班表", loadError); setLoading(false);
      }
      return false;
    }
  }, [applyPlan, beginDataRequest, cycleId, isActive, isDataRequestCurrent, onToast, plan?.id]);

  useEffect(() => {
    if (!isActive) {
      wasActiveRef.current = false;
      return;
    }
    const cycleChanged = loadedCycleIdRef.current !== cycleId;
    const reactivated = !wasActiveRef.current;
    wasActiveRef.current = true;
    if (!cycleChanged && (!reactivated || dirty)) return;
    void load(reactivated && !cycleChanged ? plan?.id : undefined, reactivated && !cycleChanged ? { preserveUi: true } : undefined);
  }, [cycleId, isActive, load, dirty, plan?.id]);

  const payload = useMemo(() => ({ ...draft, exclusions: draft.exclusions.map(({ employee_id, start_date, end_date, reason }) => ({ employee_id, start_date, end_date, reason })) }), [draft]);
  const dates = plan?.matrix[0]?.cells.map((cell) => cell.date) || [];
  const activeDate = selectedDate && dates.includes(selectedDate) ? selectedDate : dates[0] || "";
  const gaps = useMemo(() => plan?.base_version_id
    ? plan.matrix.flatMap((slot) => slot.cells.filter((cell) => cell.gap > 0))
    : [], [plan]);
  const missingPeople = gaps.reduce((total, cell) => total + cell.gap, 0);
  const resultIsCurrent = Boolean(plan && !dirty && !plan.is_stale);
  const gapReason = useMemo(() => {
    if (!plan || !gaps.length) return "";
    const notes = [...new Set(gaps.map((cell) => cell.candidate_note).filter(Boolean))];
    return notes.slice(0, 2).join("；");
  }, [gaps, plan]);
  const emptySlotIndex = plan?.matrix.length ? 0 : -1;
  const emptyTarget = plan?.matrix[0] || null;
  const gapSlotIndex = plan ? plan.matrix.findIndex((slot) => slot.cells.some((cell) => cell.gap > 0)) : -1;
  const gapTarget = gapSlotIndex >= 0 && plan ? plan.matrix[gapSlotIndex] : null;
  const emptyTimeSuggestion = emptyTarget ? suggestDutyShift(emptyTarget.window_start, emptyTarget.window_end, shifts) : null;
  const gapTimeSuggestion = gapTarget && (!dutyWindowCoveredByAny(gapTarget.window_start, gapTarget.window_end, shifts) || /没有覆盖/.test(gapReason))
    ? suggestDutyShift(gapTarget.window_start, gapTarget.window_end, shifts)
    : null;
  const emptyPositionSuggestion = Boolean(emptyTarget?.eligible_positions.length);
  const gapPositionSuggestion = Boolean(gapTarget?.eligible_positions.length);
  const defaultShift = defaultDutyWindow(shifts).shift;
  const stats = plan?.employee_stats || [];
  const statCounts = stats.map((item) => item.duty_count);
  const minStatCount = statCounts.length ? Math.min(...statCounts) : 0;
  const maxStatCount = statCounts.length ? Math.max(...statCounts) : 0;
  const statSpread = minStatCount === maxStatCount ? `每人 ${minStatCount} 次` : `最少 ${minStatCount} 次，最多 ${maxStatCount} 次`;
  const noScheduleVersion = hasScheduleVersion === false;

  function locateGap() {
    const next = (gapIndex + 1) % gaps.length;
    const target = matrixRef.current?.querySelectorAll<HTMLButtonElement>("[data-has-gap]")[next];
    if (!target) return;
    setGapIndex(next);
    setJumpDate("");
    target.scrollIntoView({ block: "nearest", inline: "center", behavior: "smooth" });
    target.focus({ preventScroll: true });
  }

  function locateDate(date: string) {
    setJumpDate(date);
    setGapIndex(-1);
    const target = matrixRef.current?.querySelectorAll("thead th")[dates.indexOf(date) + 2];
    target?.scrollIntoView({ block: "nearest", inline: "center", behavior: "smooth" });
  }

  function reloadPlan(id?: number) {
    if (dirty && !window.confirm("值班规则有未保存的修改。要放弃修改并重新读取方案吗？")) return;
    setEditingCell(null);
    void load(id);
  }

  function openRuleEditor(section: RuleSection = "slots", slotIndex = 0) {
    setRuleSection(section);
    setRuleSlotIndex(slotIndex);
    setConfigOpen(true);
  }

  const previewNeedsUpdate = Boolean(plan && (dirty || plan.is_stale || !plan.assignment_count));
  const statusCopy = plan?.is_stale
    ? plan?.status === "published" ? "已确认 · 需重新确认" : "人员班表已变化"
    : dirty ? "有未保存修改" : plan?.status === "published" ? "已确认" : plan?.assignment_count ? "待确认" : plan?.base_version_id ? "暂无可用人员" : "待生成";
  const selectedSlot = editingCell && plan ? plan.matrix.find((slot) => Number(slot.id) === editingCell.slotId) || null : null;
  const selectedCell = editingCell && selectedSlot ? selectedSlot.cells.find((cell) => cell.date === editingCell.dutyDate) || null : null;
  const selectedDateLabel = selectedCell ? dateLabels(selectedCell.date, "month_day_weekday")[0] : "";
  const emptyResultReasons = useMemo(() => [...new Set(plan?.matrix.flatMap((slot) => slot.cells.map((cell) => cell.candidate_note).filter(Boolean)) || [])].slice(0, 3), [plan]);

  const updateDraft = <K extends keyof Draft>(key: K, value: Draft[K]) => {
    setGapIndex(-1);
    setDraft((current) => ({ ...current, [key]: value }));
    setDirty(true);
  };

  async function createPlan() {
    if (!cycleId || processing || dirty) return;
    setBusy("create"); setError("");
    try {
      const next = await scheduler.post<DutyRosterPlan>(`/schedule/${cycleId}/duty-rosters`, payload);
      applyPlan(next, shifts);
      await load(next.id);
      onToast(noScheduleVersion
        ? "方案已建立。本周期还没有人员班表，请先查看人员班表并生成，再回来生成值班表。"
        : "方案已建立。核对时段、人数和参与岗位后，点击「生成值班表」；值班不会改动人员班表。");
    } catch (actionError) {
      setError(failureMessage("新建值班方案", actionError)); notifyFailure(onToast, "新建值班方案", actionError);
    } finally { setBusy(""); }
  }

  async function saveAndPreview(override?: { slots?: DutyRosterSlot[]; toast?: string }) {
    if (!cycleId || !plan) return;
    setBusy("save-preview"); setError("");
    const requestPayload = override?.slots ? { ...payload, slots: override.slots } : payload;
    try {
      const saved = await scheduler.put<DutyRosterPlan>(`/schedule/${cycleId}/duty-rosters/${plan.id}`, requestPayload);
      const next = await scheduler.post<DutyRosterPlan>(`/schedule/${cycleId}/duty-rosters/${saved.id ?? plan.id}/preview`);
      applyPlan(next, shifts);
      setPlans((current) => current.map((item) => item.id === next.id ? next : item));
      if (next.base_version_id) setHasScheduleVersion(true);
      setPreviewRefreshId((current) => current + 1);
      setConfigOpen(false);
      onToast(override?.toast || "值班规则已保存，值班表已更新。人员班表保持不变。");
    } catch (actionError) {
      const message = failureMessage("生成值班表", actionError); setError(message); notifyFailure(onToast, "生成值班表", actionError);
    } finally { setBusy(""); }
  }

  async function applySuggestion(index: number, changes: Partial<DutyRosterSlot>, message: string) {
    if (!plan || processing || !draft.slots.length) return;
    const targetIndex = Math.min(Math.max(index, 0), draft.slots.length - 1);
    const nextSlots = draft.slots.map((slot, i) => i === targetIndex ? { ...slot, ...changes } : slot);
    setRuleSection("slots");
    setRuleSlotIndex(targetIndex);
    await saveAndPreview({ slots: nextSlots, toast: message });
  }

  async function publish() {
    if (!cycleId || !plan) return;
    setBusy("publish"); setError("");
    try { applyPlan(await scheduler.post<DutyRosterPlan>(`/schedule/${cycleId}/duty-rosters/${plan.id}/publish`)); await load(plan.id); onToast("值班表已确认；它不会改动人员班表、请假记录或公平账本。"); }
    catch (actionError) { notifyFailure(onToast, "确认值班表", actionError); } finally { setBusy(""); }
  }

  async function toggleLock(slotId: number, dutyDate: string, employeeId: number, locked: boolean) {
    if (!cycleId || !plan) return;
    setBusy(`lock-${dutyDate}-${employeeId}`);
    setCellError("");
    try {
      const next = await scheduler.post<DutyRosterPlan>(`/schedule/${cycleId}/duty-rosters/${plan.id}/assignments/${slotId}/${dutyDate}/${employeeId}/lock`, { is_locked: !locked, base_version_id: plan.base_version_id });
      applyPlan(next);
      setPlans((current) => current.map((item) => item.id === next.id ? next : item));
      onToast(locked ? "已解除人员锁定" : "已锁定人员；重新生成不会覆盖这条安排");
    } catch (actionError) {
      const message = failureMessage("更新人员锁定", actionError); setCellError(message); notifyFailure(onToast, "更新人员锁定", actionError);
    } finally { setBusy(""); }
  }

  async function editAssignment(edit: DutyRosterCellEdit) {
    if (!cycleId || !plan || !editingCell || !plan.base_version_id) return false;
    setBusy("cell-edit"); setCellError("");
    try {
      const next = await scheduler.post<DutyRosterPlan>(`/schedule/${cycleId}/duty-rosters/${plan.id}/assignments/edit`, {
        ...edit,
        slot_id: editingCell.slotId,
        duty_date: editingCell.dutyDate,
        base_version_id: plan.base_version_id,
      });
      applyPlan(next);
      setPlans((current) => current.map((item) => item.id === next.id ? next : item));
      onToast(edit.action === "add" ? "已增加值班人员" : edit.action === "remove" ? "已移除值班人员" : "已替换值班人员");
      return true;
    } catch (actionError) {
      const message = failureMessage("调整值班人员", actionError); setCellError(message); notifyFailure(onToast, "调整值班人员", actionError); return false;
    } finally { setBusy(""); }
  }

  async function exportPlan() {
    if (!cycleId || !plan) return;
    const path = await scheduler.chooseExportPath(`duty_roster_${cycleId}.xlsx`);
    if (!path) return;
    setBusy("export");
    try { const result = await scheduler.post<{ path: string }>("/exports/duty_roster", { cycle_id: cycleId, duty_roster_id: plan.id, path }); onToast(`已导出：${result.path}`); }
    catch (actionError) { notifyFailure(onToast, "导出值班表", actionError); } finally { setBusy(""); }
  }

  const publishPrimary = !previewNeedsUpdate && plan?.status !== "published";
  const exportPrimary = !previewNeedsUpdate && plan?.status === "published";

  return <section className="page duty-roster-page">
    <PageHeader icon={LockKeyhole} page="dutyRoster" subtitle="从本期人员班表里为每天挑选值班人员，按职能和时段分配并尽量均分次数与小时；不会改动人员班表。" actions={plans.length > 0 ? <>
      <IconButton icon={Plus} label="新建值班方案" title="沿用当前方案的值班职能新建方案" onClick={() => void createPlan()} disabled={!cycleId || processing || dirty} disabledReason={dirty ? "请先生成值班表或还原修改" : "正在处理当前方案"} />
    </> : undefined} />
    {!cycleId && <div className="quiet-empty">请先选择排班周期。</div>}
    {cycleId && loading && !plans.length && <div className="quiet-empty compact">正在读取值班方案。</div>}
    {cycleId && !loading && !plans.length && readError && <div className="inline-warning" role="alert">{readError} <button type="button" className="mini-link-button" onClick={() => reloadPlan()}>重新读取</button></div>}
    {cycleId && !loading && !plans.length && !readError && <motion.section className="duty-roster-start" aria-labelledby="duty-start-heading" initial={{ opacity: 0, y: 5 }} animate={{ opacity: 1, y: 0 }} transition={{ type: "spring", bounce: 0, duration: 0.26 }}>
      <div className="duty-start-head">
        <div className="duty-start-intro">
          <h2 id="duty-start-heading">三步生成值班表</h2>
          <p>按值班职能和时段分配，并尽量均分次数与小时。值班安排独立成表，不会改动人员班表、请假记录或公平账本。</p>
        </div>
        <div className="duty-start-actions">
          {noScheduleVersion ? (
            <button type="button" className="button primary" onClick={onGoSchedule}>查看人员班表<ArrowRight size={15} /></button>
          ) : (
            <>
              <button type="button" className="button primary" onClick={() => void createPlan()} disabled={Boolean(busy)}><Plus size={16} />新建值班方案</button>
              <button type="button" className="button" onClick={onGoSchedule}>查看人员班表<ArrowRight size={15} /></button>
            </>
          )}
        </div>
      </div>
      {noScheduleVersion && <div className="duty-start-prerequisite" role="status">
        <AlertTriangle size={16} aria-hidden />
        <span>本周期还没有人员班表。值班人员只会从人员班表中产生，请先生成班表，再回来新建值班方案。</span>
      </div>}
      <ol className="duty-start-steps">
        <li className="duty-start-step">
          <span className="duty-start-step-number" aria-hidden>1</span>
          <div className="duty-start-step-copy">
            <strong>选值班时段与职能</strong>
            <small>{defaultShift
              ? `已按本周期「${defaultShift.name || "最早班次"}」预填 ${defaultShift.start}–${defaultShift.end}；需要多个时段时可添加多个职能。`
              : "还没有可用班次；请先在「基础配置」维护班次时间，再回来设置值班时段。"}</small>
          </div>
        </li>
        <li className="duty-start-step">
          <span className="duty-start-step-number" aria-hidden>2</span>
          <div className="duty-start-step-copy">
            <strong>限定参与岗位和每天人数</strong>
            <small>默认全体岗位、每天 1 人；可按岗位限定参与人员，也可排除特定人员或日期，并设置最多连续天数。</small>
          </div>
        </li>
        <li className="duty-start-step">
          <span className="duty-start-step-number" aria-hidden>3</span>
          <div className="duty-start-step-copy">
            <strong>从本期班表自动排班并均衡次数</strong>
            <small>系统只挑选当天在班、班次覆盖该时段且未被排除的人员，并尽量均分次数和小时；生成后可单格调整、锁定、确认和导出。</small>
          </div>
        </li>
      </ol>
      <p className="duty-start-footnote">值班规则和值班安排都不会改动人员班表；修改人员班表后，值班表会提示重新生成。</p>
    </motion.section>}
    {cycleId && plan && <motion.div className={`duty-roster-workspace ${configOpen ? "" : "config-collapsed"}`} initial={{ opacity: 0, y: 5 }} animate={{ opacity: 1, y: 0 }} transition={{ type: "spring", bounce: 0, duration: 0.3 }}>
      <section className="duty-roster-plan-toolbar" aria-label="值班方案操作">
        <div className="duty-roster-plan-select">
          <span>当前方案</span>
          <div className="duty-roster-plan-select-control">
            {editingPlanName ? (
              <input autoFocus aria-label="方案名称" value={draft.name} onChange={(event) => updateDraft("name", event.target.value)}
                onBlur={() => setEditingPlanName(false)} onKeyDown={(event) => {
                  if (event.nativeEvent.isComposing) return;
                  if (event.key === "Escape") {
                    setDraft((current) => ({ ...current, name: nameBeforeEdit.current.name }));
                    setDirty(nameBeforeEdit.current.dirty);
                  }
                  if (event.key === "Enter" || event.key === "Escape") event.currentTarget.blur();
                }} disabled={processing} />
            ) : (
              <GlassSelect className="duty-roster-select" ariaLabel="切换值班方案" value={String(plan.id)}
                options={plans.map((item) => ({ value: String(item.id), label: `${item.id === plan.id ? draft.name || "未命名" : item.name} · #${item.id}` }))}
                onChange={(value) => { if (Number(value) !== plan.id) reloadPlan(Number(value)); }} disabled={processing} allowEmpty={false} />
            )}
            <button type="button" className="duty-roster-plan-name-edit" onMouseDown={(event) => event.preventDefault()}
              onClick={() => { nameBeforeEdit.current = { name: draft.name, dirty }; setEditingPlanName(true); }}
              aria-label="编辑方案名称" title="编辑方案名称" disabled={processing}><PencilSimple size={15} /></button>
          </div>
        </div>
        <div className="duty-roster-plan-state" aria-live="polite">
          <span className={plan.is_stale ? "warning" : dirty ? "dirty" : plan.status === "published" ? "success" : ""}>
            {plan.is_stale ? <AlertTriangle size={14} /> : dirty ? <PencilSimple size={14} /> : plan.assignment_count ? <CheckCircle2 size={14} /> : <Clock size={14} />}{statusCopy}
          </span>
          <small>{loading ? "正在同步值班方案…" : dirty ? "生成时保存修改" : plan.base_version_id ? `依据人员班表 · 第 ${plan.base_version_id} 版` : noScheduleVersion ? "本周期还没有人员班表" : "设置规则后生成"}</small>
        </div>
        <div className="duty-roster-plan-actions">
          {dirty && <button type="button" className="button quiet" disabled={processing} onClick={() => reloadPlan()}>还原修改</button>}
          <button type="button" className={`button${previewNeedsUpdate ? " primary" : ""}`} onClick={() => void saveAndPreview()} disabled={processing} aria-busy={busy === "save-preview" || undefined}>
            <RefreshCw size={15} className={busy === "save-preview" ? "spin" : ""} />{busy === "save-preview" ? "正在生成" : plan.base_version_id ? "重新生成值班表" : "生成值班表"}
          </button>
        <IconButton icon={plan.status === "published" ? CheckCircle2 : Lock} label={busy === "publish" ? "正在确认值班表" : plan.is_stale && plan.status === "published" ? "需重新确认" : plan.status === "published" ? "已确认" : "确认值班表"} primary={publishPrimary} onClick={() => void publish()} disabled={previewNeedsUpdate || processing || plan.status === "published"} disabledReason={plan.is_stale ? "人员班表已变化，请先重新生成值班表，核对后再确认" : plan.status === "published" ? "值班表已确认；重新生成后如需更新再确认" : processing ? "正在处理值班方案" : dirty ? "规则有未保存修改，请先生成值班表" : "请先生成有人员安排的值班表"} />
          <IconButton icon={Download} label="导出 Excel" primary={exportPrimary} onClick={() => void exportPlan()} disabled={!plan.assignment_count || processing} disabledReason={processing ? "正在处理值班方案" : "生成值班安排后可导出"} title={dirty ? "导出上次生成的安排，未保存的修改不会导出" : "导出 Excel"} />
        </div>
      </section>

    <AnimatePresence initial={false}>{(error || readError || plan.is_stale) && <motion.div className="duty-roster-warning" initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ type: "spring", bounce: 0, duration: 0.24 }} role="alert"><AlertTriangle size={16} /><span>{error || readError || "人员班表已变化。请重新生成值班表，核对安排后再确认。"}</span>{readError && <button type="button" className="mini-link-button" onClick={() => reloadPlan()} disabled={processing}>重试读取</button>}</motion.div>}</AnimatePresence>

      <section className="duty-roster-config-panel">
        <button type="button" className="duty-roster-config-toggle" onClick={() => setConfigOpen((current) => !current)} aria-expanded={configOpen}><span><Settings2 size={16} aria-hidden="true" />值班规则</span><small>{draft.slots.length} 个值班职能 · {draft.exclusions.length} 项排除 <CaretDown className={configOpen ? "open" : ""} size={14} aria-hidden="true" /></small></button>
        <AnimatePresence initial={false}>{configOpen && <motion.div className="duty-roster-config-content" inert={processing} initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={{ duration: 0.2, ease: "easeOut" }}>
          <div className="duty-roster-config-intro">
            <div className="duty-rule-switch" role="group" aria-label="规则分类">
              {RULE_SECTIONS.map(({ key, label, icon: Icon }) => (
                <button type="button" key={key} aria-pressed={ruleSection === key} onClick={() => setRuleSection(key)}>
                  <Icon size={15} />{label}{key === "exclusions" && draft.exclusions.length > 0 ? ` (${draft.exclusions.length})` : ""}
                </button>
              ))}
            </div>
            <div className="duty-roster-even-toggle">
              <span className="duty-roster-even-label"><UsersRound size={15} aria-hidden="true" />均衡分配</span>
              <small className="duty-roster-even-hint">{draft.prefer_even ? "优先安排当前值班次数和小时较少的人" : "关闭后按工号顺序安排，不参考值班次数"}</small>
              <BooleanSwitch value={draft.prefer_even ? "是" : "否"} ariaLabel="均衡分配值班次数和小时" labels={{ on: "开启", off: "关闭" }} onChange={(value) => updateDraft("prefer_even", value === "是")} />
            </div>
          </div>
          <AnimatePresence mode="wait" initial={false}>
            <motion.div key={ruleSection} className="duty-rule-section" inert={processing}
              initial={{ opacity: 0, y: 3 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -3 }}
              transition={{ duration: 0.14, ease: "easeOut" }}>
              {ruleSection === "slots" && <DutyRosterSlots key={plan.id} slots={draft.slots} positions={positions}
                index={ruleSlotIndex} setIndex={setRuleSlotIndex}
                onChange={(slots) => updateDraft("slots", slots)} createSlot={() => ({ ...defaultDutySlot(shifts), task_group_name: `值班职能 ${draft.slots.length + 1}` })} />}
              {ruleSection === "exclusions" && <DutyExclusions employees={employees} rows={draft.exclusions}
                onChange={(rows) => updateDraft("exclusions", rows)} />}
            </motion.div>
          </AnimatePresence>
          <details className="duty-roster-more">
            <summary><Palette size={15} aria-hidden />更多设置<small>日期样式与列颜色</small><CaretDown size={14} aria-hidden /></summary>
            <DutyDateStyles dates={dates} active={activeDate} selectDate={setSelectedDate}
              value={draft.display_options} formats={DATE_FORMATS.map((format) => activeDate
                ? { ...format, label: dateLabels(activeDate, format.value)[0] } : format)}
              onChange={(value) => updateDraft("display_options", value)} />
          </details>
        </motion.div>}</AnimatePresence>
      </section>

      {!plan.base_version_id && <div className="duty-roster-prerequisite">
        <span className="duty-roster-prerequisite-icon" aria-hidden><Clock size={18} /></span>
        <div className="duty-roster-prerequisite-copy">
          <strong>{noScheduleVersion ? "先准备本期人员班表" : "下一步：生成值班表"}</strong>
          <p>{noScheduleVersion
            ? "值班人员只会从本期人员班表中挑选。请先查看并生成人员班表，再回来生成值班表；值班不会改动人员班表。"
            : "核对时段、人数和参与岗位后，点击上方「生成值班表」。系统会从本期人员班表中挑选班次覆盖该时段、当天在班的人员；值班不会改动人员班表。"}</p>
        </div>
        {noScheduleVersion && <button type="button" className="button" onClick={onGoSchedule}>查看人员班表<ArrowRight size={15} /></button>}
      </div>}

      {plan.base_version_id && <section className="duty-roster-matrix-panel">
        <div className="duty-roster-panel-heading">
          <div>
            <h2>{dirty || plan.is_stale ? "上次生成的值班安排" : "值班安排"}</h2>
            <span>{dirty || plan.is_stale ? "重新生成后可编辑人员" : plan.assignment_count ? "点击单元格调整或锁定人员" : "按建议调整规则后重新生成"}</span>
          </div>
          <div className="duty-roster-matrix-kpis">
            {dates.length > 7 && <GlassSelect value={jumpDate} className="duty-date-jump"
              placeholder="定位日期" ariaLabel="定位值班日期" allowEmpty={false}
              options={dates.map((date) => ({ value: date, label: dateLabels(date, "month_day_weekday")[0] }))}
              onChange={locateDate} />}
            <span>已排 {plan.assignment_count} 人次</span>
            <div className="duty-roster-gap-summary">
              <AnimatePresence initial={false} mode="popLayout">
                <motion.strong key={previewRefreshId} className={gaps.length ? "" : "ok"} initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.2 }}>
                  {gaps.length ? `${gaps.length} 格缺 ${missingPeople} 人次` : "无缺口"}
                </motion.strong>
              </AnimatePresence>
            </div>
            {gaps.length > 0 && !dirty && !plan.is_stale && (
              <button type="button" className="button duty-gap-jump" disabled={processing} onClick={locateGap}>
                <Crosshair size={15} />{gapIndex < 0 || gaps.length === 1 ? "定位缺口" : `下一处 · ${gapIndex + 1}/${gaps.length}`}
              </button>
            )}
          </div>
        </div>
        {!plan.assignment_count && !plan.is_stale && <div className="duty-roster-result-empty">
          <div className="duty-roster-result-empty-copy">
            <strong>没有符合当前规则的值班人员</strong>
            <span>值班人员只从本期人员班表中挑选：当天在班、班次完整覆盖值班时段，且没有请假或被排除。</span>
            {emptyResultReasons.map((reason) => <span key={reason} className="duty-roster-reason">{reason}</span>)}
          </div>
          {resultIsCurrent && (emptyTimeSuggestion || emptyPositionSuggestion) && (
            <div className="duty-roster-suggestion-row">
              {emptyTimeSuggestion && <button type="button" className="button" disabled={processing} onClick={() => void applySuggestion(emptySlotIndex, { window_start: emptyTimeSuggestion.start, window_end: emptyTimeSuggestion.end }, `已改用 ${dutyShiftLabel(emptyTimeSuggestion)}并重新生成。人员班表保持不变。`)}><Clock size={15} aria-hidden />改用 {dutyShiftLabel(emptyTimeSuggestion)}</button>}
              {emptyPositionSuggestion && <button type="button" className="button" disabled={processing} onClick={() => void applySuggestion(emptySlotIndex, { eligible_positions: [] }, "已改为全部岗位并重新生成。人员班表保持不变。")}><UsersRound size={15} aria-hidden />改为全部岗位</button>}
            </div>
          )}
          <div className="duty-roster-result-empty-actions">
            <button type="button" className="mini-link-button" onClick={() => openRuleEditor("slots", emptySlotIndex < 0 ? 0 : emptySlotIndex)}>检查时段与岗位</button>
            {!resultIsCurrent && <span>规则已修改，重新生成后可查看新的结果。</span>}
          </div>
          <p className="duty-roster-empty-note">调整值班规则和值班安排，都不会改动人员班表、请假记录或公平账本。</p>
        </div>}
        <AnimatePresence initial={false}>{plan.assignment_count > 0 && gaps.length > 0 && resultIsCurrent && (gapReason || gapTimeSuggestion || gapPositionSuggestion) && <motion.div className="duty-roster-gap-advice" initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: "easeOut" }}>
          <AlertTriangle size={15} aria-hidden />
          <span>{gapReason ? `缺口原因：${gapReason}` : "当天符合条件的人员不足。"}</span>
          {gapTimeSuggestion && <button type="button" className="button" disabled={processing} onClick={() => void applySuggestion(gapSlotIndex, { window_start: gapTimeSuggestion.start, window_end: gapTimeSuggestion.end }, `已改用 ${dutyShiftLabel(gapTimeSuggestion)}并重新生成。人员班表保持不变。`)}><Clock size={14} aria-hidden />改用 {dutyShiftLabel(gapTimeSuggestion)}</button>}
          {gapPositionSuggestion && <button type="button" className="button" disabled={processing} onClick={() => void applySuggestion(gapSlotIndex, { eligible_positions: [] }, "已改为全部岗位并重新生成。人员班表保持不变。")}><UsersRound size={14} aria-hidden />改为全部岗位</button>}
        </motion.div>}</AnimatePresence>
        <div className="duty-roster-matrix-scroll scroll-region" ref={matrixRef} tabIndex={0} role="region" aria-label="值班安排表">
          <table>
            <thead><tr>
              <th scope="col">值班职能</th><th scope="col">时段</th>
              {dates.map((date) => {
                const color = draft.display_options.date_colors[date];
                const [title, weekday] = dateLabels(date, draft.display_options.date_format);
                return <th scope="col" key={date} className={color ? "colored" : ""} style={color ? ({ "--duty-date-color": color } as CSSProperties) : undefined}>
                  <strong>{title}</strong>{!title.includes(weekday) && <small>{weekday}</small>}
                </th>;
              })}
            </tr></thead>
            <tbody>{plan.matrix.map((slot) => <tr key={slot.id}>
              <th scope="row"><strong title={slot.task_group_name}>{slot.task_group_name}</strong>{slot.role_name && slot.role_name !== slot.task_group_name && <small>{slot.role_name}</small>}</th>
              <th className="duty-roster-time-cell">{slot.window_start}–{slot.window_end}</th>
              {slot.cells.map((cell) => {
                const color = draft.display_options.date_colors[cell.date];
                const locked = cell.assignments.some((assignment) => Boolean(assignment.is_locked));
                const highlighted = gaps[gapIndex] === cell;
                return <td key={cell.date} data-target-date={jumpDate === cell.date || undefined} style={color ? ({ "--duty-date-tint": tint(color) } as CSSProperties) : undefined}>
                  <button type="button" className="duty-roster-cell-trigger"
                    data-has-gap={cell.gap > 0 || undefined} aria-current={highlighted || undefined}
                    aria-label={`编辑 ${cell.date} ${slot.task_group_name} ${cell.names || "待安排"}${cell.gap ? " 缺 " + cell.gap + " 人" : ""}${locked ? " 含锁定人员" : ""}`}
                    title={dirty || plan.is_stale ? "请先重新生成值班表" : cell.candidate_note || "编辑值班人员"}
                    onClick={(event) => {
                      lastCellTriggerRef.current = event.currentTarget;
                      setCellError("");
                      setEditingCell({ slotId: Number(slot.id), dutyDate: cell.date });
                    }} disabled={dirty || plan.is_stale || processing}>
                    <span className="duty-roster-cell-names">{cell.assignments.length ? cell.assignments.map((assignment, index) => (
                      <span key={assignment.employee_id}>
                        {Boolean(assignment.is_locked) && <Lock size={12} aria-label="已锁定" />}{assignment.employee_name}
                        {index < cell.assignments.length - 1 && <i>{slot.name_separator}</i>}
                      </span>
                    )) : <em>待安排</em>}</span>
                    {cell.gap > 0 && <em>缺 {cell.gap} 人</em>}
                  </button>
                </td>;
              })}
            </tr>)}</tbody>
          </table>
        </div>
      </section>}

      {stats.length > 0 && <section className="duty-roster-stats" aria-label="每人值班次数">
        <div className="duty-roster-stats-heading">
          <div>
            <UsersRound size={16} aria-hidden />
            <h2>每人值班次数</h2>
            <span>{dirty || plan.is_stale ? "来自上次生成结果" : "来自本次生成结果"} · 按次数从少到多</span>
          </div>
          <small>{stats.length} 人参与 · {statSpread}</small>
        </div>
        <ul className="duty-roster-stats-list">
          {stats.map((stat) => <li key={stat.employee_id}>
            <span className="duty-roster-stat-person">
              <strong>{stat.employee_name}</strong>
              {stat.roles.length > 1 && <small>{stat.roles.join("、")}</small>}
            </span>
            <span className="duty-roster-stat-value">
              <strong>{stat.duty_count} 次</strong>
              <small>{hoursText(stat.duty_hours)} 小时</small>
            </span>
          </li>)}
        </ul>
      </section>}
    </motion.div>}
    <DutyRosterCellDialog slot={selectedSlot} cell={selectedCell} dateLabel={selectedDateLabel} busy={Boolean(busy)} error={cellError} returnFocusRef={lastCellTriggerRef} onClose={() => { if (busy) return; setEditingCell(null); setCellError(""); }} onSubmit={editAssignment} onToggleLock={async (assignment: DutyRosterAssignment) => { if (!selectedSlot || !selectedCell) return; await toggleLock(Number(selectedSlot.id), selectedCell.date, assignment.employee_id, assignment.is_locked); }} />
  </section>;
}
