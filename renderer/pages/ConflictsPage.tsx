import {
  ArrowClockwise as RefreshCw,
  CaretRight,
  CheckCircle,
  Funnel as Filter,
  ListChecks,
  MagnifyingGlass,
  SpinnerGap,
  Warning as AlertTriangle,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { scheduler } from "../api";
import type { AnyRow, SelectOption } from "../types";
import { useCurrentCycle } from "../contexts";
import { GlassSelect } from "../components/controls/GlassSelect";
import { BusyOverlay } from "../components/feedback/BusyOverlay";
import { PageHeader } from "../components/layout/PageHeader";
import { Panel } from "../components/layout/Panel";
import { ConflictRootCausePanel } from "../components/schedule/ConflictRootCausePanel";
import { failureMessage, notifyFailure } from "../utils/errors";
import { rowValue } from "../utils/rows";
import { conflictField, isResolvedConflict, ruleDisplayLabel, ruleLabel } from "../utils/schedule";

const CYCLE_LEVEL_RULES = new Set(["S08", "S09", "S10"]);

const RULE_HINTS: Record<string, string> = {
  S03: "工作日之间只休一天；可按员工意愿与连续工作节奏判断是否接受。",
  S09: "同一岗位、同一班次在可选员工之间的次数差异较大。",
  S10: "跨岗支援次数在员工之间的分布差异较大。",
  S08: "周末工作天数在员工之间的差异较大。",
};

type ConflictGroup = {
  key: string;
  code: string;
  title: string;
  hint: string;
  rows: AnyRow[];
  scope: string;
  openCount: number;
  resolvedCount: number;
};

function conflictRule(row: AnyRow): string {
  const code = ruleLabel(row);
  return code ? ruleDisplayLabel(code, rowValue(row, "message") || rowValue(row, "conflict_type")) : "其他提示";
}

function conflictGroupKey(row: AnyRow): string {
  return ruleLabel(row) || "other";
}

function conflictEmployeeLabel(row: AnyRow): string {
  const snapshotName = rowValue(row, "employee_name");
  const currentName = rowValue(row, "current_employee_name");
  if (snapshotName && currentName && snapshotName !== currentName) return `${snapshotName}（现名：${currentName}）`;
  return snapshotName || currentName;
}

function conflictPosition(row: AnyRow): string {
  return String(conflictField(row, "position_name", "") || "").trim();
}

function conflictShift(row: AnyRow): string {
  const shift = rowValue(row, "shift_name");
  if (shift) return shift;
  const match = /的(.+?)班次分布/.exec(rowValue(row, "message"));
  return match ? match[1].trim() : "";
}

function isCycleLevelRow(row: AnyRow): boolean {
  return CYCLE_LEVEL_RULES.has(ruleLabel(row));
}

function conflictDateLabel(row: AnyRow): string {
  return isCycleLevelRow(row) ? "全周期" : rowValue(row, "conflict_date") || "未定日期";
}

function isHardConflict(row: AnyRow): boolean {
  return rowValue(row, "severity") === "error";
}

function conflictCounts(row: AnyRow): number[] {
  const raw = conflictField<Record<string, unknown> | null>(row, "counts", null);
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return [];
  return Object.values(raw).map((value) => Number(value)).filter((value) => Number.isFinite(value));
}

function listPreview(items: string[], limit: number): string {
  return items.length <= limit ? items.join("、") : `${items.slice(0, limit).join("、")} 等`;
}

function countRange(values: number[]): string {
  const min = Math.min(...values);
  const max = Math.max(...values);
  return min === max ? `${min}` : `${min}–${max}`;
}

function buildGroup(rows: AnyRow[]): ConflictGroup {
  const first = rows[0];
  const code = ruleLabel(first) || "";
  const employees = [...new Set(rows.map(conflictEmployeeLabel).filter(Boolean))];
  const positions = [...new Set(rows.map(conflictPosition).filter(Boolean))];
  const shifts = [...new Set(rows.map(conflictShift).filter(Boolean))];
  const dates = [...new Set(rows.filter((row) => !isCycleLevelRow(row)).map((row) => rowValue(row, "conflict_date")).filter(Boolean))].sort();
  const countValues = code === "S08" || code === "S10" ? rows.flatMap(conflictCounts) : [];
  const scopeParts: string[] = [];
  if (code === "S10") {
    if (countValues.length) {
      scopeParts.push(`涉及 ${countValues.length} 位员工`);
      scopeParts.push(`跨岗支援 ${countRange(countValues)} 次`);
    }
  } else if (code === "S08") {
    if (countValues.length) {
      scopeParts.push(`涉及 ${countValues.length} 位员工`);
      scopeParts.push(`周末工作 ${countRange(countValues)} 天`);
    }
  } else {
    if (employees.length) scopeParts.push(`涉及 ${employees.length} 位员工（${listPreview(employees, 3)}）`);
    if (positions.length) scopeParts.push(`涉及 ${positions.length} 个岗位（${listPreview(positions, 3)}）`);
    if (shifts.length) scopeParts.push(`${shifts.length} 个班次（${listPreview(shifts, 5)}）`);
    if (dates.length) scopeParts.push(dates.length === 1 ? `日期 ${dates[0]}` : `${dates.length} 个日期（${dates[0]} 至 ${dates[dates.length - 1]}）`);
  }
  if (!scopeParts.length) scopeParts.push(`共 ${rows.length} 条记录`);
  const resolvedCount = rows.filter(isResolvedConflict).length;
  return {
    key: code || "other",
    code,
    title: code ? ruleDisplayLabel(code, rowValue(first, "message") || rowValue(first, "conflict_type")) : "其他提示",
    hint: RULE_HINTS[code] || "",
    rows,
    scope: scopeParts.join(" · "),
    openCount: rows.length - resolvedCount,
    resolvedCount,
  };
}

function buildGroups(rows: AnyRow[]): ConflictGroup[] {
  const buckets = new Map<string, AnyRow[]>();
  for (const row of rows) {
    const key = conflictGroupKey(row);
    const bucket = buckets.get(key);
    if (bucket) bucket.push(row);
    else buckets.set(key, [row]);
  }
  return [...buckets.values()]
    .map(buildGroup)
    .sort((left, right) => right.rows.length - left.rows.length || left.title.localeCompare(right.title, "zh-CN"));
}

function conflictSearchText(row: AnyRow): string {
  return [
    conflictDateLabel(row),
    conflictRule(row),
    ruleLabel(row),
    rowValue(row, "conflict_type"),
    rowValue(row, "message"),
    String(conflictField(row, "explain_text", "")),
    String(conflictField(row, "next_best_action", "")),
    conflictEmployeeLabel(row),
    conflictShift(row),
    conflictPosition(row),
  ].join(" ").toLowerCase();
}

function ConflictRowButton({
  row,
  variant,
  selected,
  onSelect,
}: {
  row: AnyRow;
  variant: "hard" | "soft";
  selected: boolean;
  onSelect: () => void;
}) {
  const message = rowValue(row, "message") || String(conflictField(row, "explain_text", "")) || "未提供问题描述";
  const employee = conflictEmployeeLabel(row);
  const shift = conflictShift(row);
  const resolved = isResolvedConflict(row);
  const employeeInMessage = Boolean(employee) && message.includes(employee.replace(/（.*$/, ""));
  const shiftInMessage = Boolean(shift) && message.includes(shift);
  return (
    <button
      type="button"
      className={["conflict-row", variant === "hard" ? "is-hard" : "is-soft", selected ? "is-selected" : ""].filter(Boolean).join(" ")}
      aria-pressed={selected}
      onClick={onSelect}
    >
      <span className="conflict-row-meta">
        <strong>{conflictDateLabel(row)}</strong>
        {employee && !employeeInMessage && <span>{employee}</span>}
        {shift && !shiftInMessage && <span>{shift}</span>}
      </span>
      <span className="conflict-row-message">{message}</span>
      <span className="conflict-row-side">
        {resolved && <span className="conflict-row-status is-resolved">已线下处理</span>}
        {selected && <span className="conflict-row-status is-viewing">查看中</span>}
      </span>
    </button>
  );
}

export function ConflictsPage({ onToast }: { onToast: (message: string) => void }) {
  const { currentCycleId: cycleId } = useCurrentCycle();
  const [rows, setRows] = useState<AnyRow[]>([]);
  const [selectedKey, setSelectedKey] = useState<string>("");
  const [severityFilter, setSeverityFilter] = useState("");
  const [ruleFilter, setRuleFilter] = useState("");
  const [dateFilter, setDateFilter] = useState("");
  const [employeeFilter, setEmployeeFilter] = useState("");
  const [shiftFilter, setShiftFilter] = useState("");
  const [search, setSearch] = useState("");
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(() => new Set());
  const [lastError, setLastError] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [isResolving, setIsResolving] = useState(false);
  const busy = isLoading || isResolving;
  const groupIdBase = useId();
  const previousCycleRef = useRef(cycleId);
  const rowKey = useCallback((row: AnyRow) => String(
    row.id ?? [
      rowValue(row, "conflict_type"),
      rowValue(row, "conflict_date"),
      rowValue(row, "employee_id") || rowValue(row, "employee_name"),
      rowValue(row, "shift_id") || rowValue(row, "shift_name"),
      rowValue(row, "message"),
    ].join("-"),
  ), []);
  const load = useCallback(async () => {
    if (!cycleId) {
      setRows([]);
      setSelectedKey("");
      setLastError("");
      return;
    }
    setIsLoading(true);
    try {
      const nextRows = await scheduler.get<AnyRow[]>(`/conflicts/${cycleId}`);
      setLastError("");
      setRows(nextRows);
      setSelectedKey((current) => {
        if (current && nextRows.some((row) => rowKey(row) === current)) return current;
        const firstHard = nextRows.find((row) => isHardConflict(row) && !isResolvedConflict(row)) ?? nextRows.find(isHardConflict);
        return firstHard ? rowKey(firstHard) : "";
      });
    } finally {
      setIsLoading(false);
    }
  }, [cycleId, rowKey]);
  const refreshConflicts = useCallback((action = "读取冲突") => {
    setLastError("");
    void load().catch((error) => {
      setLastError(failureMessage(action, error));
      notifyFailure(onToast, action, error);
    });
  }, [load, onToast]);
  useEffect(() => {
    refreshConflicts("读取冲突");
  }, [refreshConflicts]);
  useEffect(() => {
    if (previousCycleRef.current === cycleId) return;
    previousCycleRef.current = cycleId;
    setSeverityFilter("");
    setRuleFilter("");
    setDateFilter("");
    setEmployeeFilter("");
    setShiftFilter("");
    setSearch("");
    setExpandedGroups(new Set());
  }, [cycleId]);
  const ruleOptions: SelectOption[] = useMemo(() => [
    ...[...new Set(rows.map(conflictRule).filter(Boolean))].sort((left, right) => left.localeCompare(right, "zh-CN")).map((rule) => ({ value: rule, label: rule })),
  ], [rows]);
  const dateOptions: SelectOption[] = useMemo(() => [
    ...[...new Set(rows.filter((row) => !isCycleLevelRow(row)).map((row) => rowValue(row, "conflict_date")).filter(Boolean))]
      .sort()
      .map((date) => ({ value: date, label: date })),
  ], [rows]);
  const employeeOptions: SelectOption[] = useMemo(() => [
    ...[...new Set(rows.map(conflictEmployeeLabel).filter(Boolean))]
      .sort((left, right) => left.localeCompare(right, "zh-CN"))
      .map((name) => ({ value: name, label: name })),
  ], [rows]);
  const shiftOptions: SelectOption[] = useMemo(() => [
    ...[...new Set(rows.map(conflictShift).filter(Boolean))]
      .sort((left, right) => left.localeCompare(right, "zh-CN"))
      .map((name) => ({ value: name, label: name })),
  ], [rows]);
  const normalizedSearch = search.trim().toLowerCase();
  const filteredRows = useMemo(() => rows.filter((row) => {
    if (severityFilter && rowValue(row, "severity") !== severityFilter) return false;
    if (ruleFilter && conflictRule(row) !== ruleFilter) return false;
    if (dateFilter && (isCycleLevelRow(row) || rowValue(row, "conflict_date") !== dateFilter)) return false;
    if (employeeFilter && conflictEmployeeLabel(row) !== employeeFilter) return false;
    if (shiftFilter && conflictShift(row) !== shiftFilter) return false;
    if (normalizedSearch && !conflictSearchText(row).includes(normalizedSearch)) return false;
    return true;
  }), [dateFilter, employeeFilter, normalizedSearch, rows, ruleFilter, severityFilter, shiftFilter]);
  const hardAll = useMemo(() => rows.filter(isHardConflict), [rows]);
  const softAll = useMemo(() => rows.filter((row) => !isHardConflict(row)), [rows]);
  const allGroups = useMemo(() => buildGroups(softAll), [softAll]);
  const filteredHard = useMemo(() => filteredRows.filter(isHardConflict), [filteredRows]);
  const filteredSoft = useMemo(() => filteredRows.filter((row) => !isHardConflict(row)), [filteredRows]);
  const visibleGroups = useMemo(() => buildGroups(filteredSoft), [filteredSoft]);
  const hardOpen = useMemo(() => hardAll.filter((row) => !isResolvedConflict(row)), [hardAll]);
  const selectedRow = useMemo(
    () => filteredRows.find((row) => rowKey(row) === selectedKey) ?? null,
    [filteredRows, rowKey, selectedKey],
  );
  const firstVisibleHard = useMemo(
    () => filteredHard.find((row) => !isResolvedConflict(row)) ?? filteredHard[0] ?? null,
    [filteredHard],
  );
  const focusRow = selectedRow ?? firstVisibleHard;
  const focusKey = focusRow ? rowKey(focusRow) : "";
  const selectedSoftGroupKey = selectedRow && !isHardConflict(selectedRow) ? conflictGroupKey(selectedRow) : "";
  useEffect(() => {
    if (!selectedSoftGroupKey) return;
    setExpandedGroups((current) => current.has(selectedSoftGroupKey) ? current : new Set(current).add(selectedSoftGroupKey));
  }, [selectedSoftGroupKey]);
  const extraFilters = [ruleFilter, dateFilter, employeeFilter, shiftFilter].filter(Boolean).length;
  const hasActiveFilters = Boolean(severityFilter || extraFilters || normalizedSearch);
  const clearFilters = useCallback(() => {
    setSeverityFilter("");
    setRuleFilter("");
    setDateFilter("");
    setEmployeeFilter("");
    setShiftFilter("");
    setSearch("");
  }, []);
  const summary = useMemo(() => {
    if (!cycleId) return { tone: "idle", title: "请选择周期", detail: "选择周期后查看该周期的冲突与提示。" };
    if (isLoading && !rows.length) return { tone: "loading", title: "正在读取冲突", detail: "正在核对本周期的问题列表。" };
    if (lastError && !rows.length) return { tone: "error", title: "暂时无法读取冲突", detail: "请重新读取后再判断。" };
    if (lastError) return { tone: "error", title: "读取失败，当前显示上次结果", detail: "请重新读取以确认最新状态。" };
    if (hardOpen.length) return {
      tone: "hard",
      title: `${hardOpen.length} 条强冲突待处理`,
      detail: softAll.length ? `先处理强冲突；另有 ${softAll.length} 条弱提示按规则分组供复核。` : "先处理强冲突，再回班表复核当前工作版本。",
    };
    if (hardAll.length) {
      const parts = [`共 ${hardAll.length} 条强冲突均标记为已线下处理`];
      if (softAll.length) parts.push(`仍有 ${softAll.length} 条弱提示可分组复核`);
      return { tone: "clear", title: "强冲突已全部线下处理", detail: `${parts.join("；")}。` };
    }
    if (softAll.length) return {
      tone: "clear",
      title: "没有强冲突",
      detail: `${softAll.length} 条弱提示分为 ${allGroups.length} 组，可按规则展开逐条复核；弱提示是优化建议，可按影响范围取舍。`,
    };
    return { tone: "clear", title: "没有强冲突", detail: "本周期没有发现强冲突或弱提示。" };
  }, [allGroups.length, cycleId, hardAll.length, hardOpen.length, isLoading, lastError, rows.length, softAll.length]);
  const heading = useMemo(() => {
    if (!cycleId) return { title: "请选择周期", detail: "选择周期后查看冲突与提示。" };
    if (isLoading && !rows.length) return { title: "正在读取冲突", detail: "稍候片刻。" };
    if (lastError && !rows.length) return { title: "冲突暂时不可用", detail: "读取失败，请重新读取。" };
    if (!filteredRows.length) {
      if (!rows.length) return { title: "本周期没有冲突", detail: "没有需要处理的强冲突或弱提示。" };
      return { title: "当前筛选下没有冲突", detail: "调整或清空筛选条件后再查看。" };
    }
    if (filteredHard.length) return { title: `强冲突 · ${filteredHard.length} 条`, detail: "先选择一条，查看原因、影响和下一步。" };
    return { title: `弱提示 · ${visibleGroups.length} 组`, detail: "展开任一规则组，逐条选择查看原因与处理入口。" };
  }, [cycleId, filteredHard.length, filteredRows.length, isLoading, lastError, rows.length, visibleGroups.length]);
  function toggleGroup(group: ConflictGroup) {
    const isOpen = expandedGroups.has(group.key);
    const next = new Set(expandedGroups);
    if (isOpen) next.delete(group.key);
    else next.add(group.key);
    setExpandedGroups(next);
    if (isOpen) {
      if (focusRow && group.rows.some((row) => rowKey(row) === focusKey)) {
        setSelectedKey(firstVisibleHard ? rowKey(firstVisibleHard) : "");
      }
      return;
    }
    if (!focusRow && group.rows.length) {
      const first = group.rows.find((row) => !isResolvedConflict(row)) ?? group.rows[0];
      setSelectedKey(rowKey(first));
    }
  }
  async function resolve(row: AnyRow) {
    if (isResolving) return;
    setIsResolving(true);
    try {
      await scheduler.post(`/conflicts/${row.id}/resolve`, { note: "React desktop marked offline resolved", operator_name: "desktop" });
      onToast("已标记线下处理");
      await load();
    } catch (error) {
      notifyFailure(onToast, "线下处理", error);
    } finally {
      setIsResolving(false);
    }
  }
  const showHard = filteredHard.length > 0;
  const showGroups = visibleGroups.length > 0;
  const showEmpty = !showHard && !showGroups;
  const renderState = () => {
    if (!cycleId) {
      return (
        <div className="conflict-state">
          <AlertTriangle size={21} aria-hidden="true" />
          <div><strong>请选择周期</strong><span>选择周期后查看该周期的冲突与提示。</span></div>
        </div>
      );
    }
    if (isLoading && !rows.length) {
      return (
        <div className="conflict-state is-loading" role="status">
          <SpinnerGap className="spin" size={21} aria-hidden="true" />
          <div><strong>正在读取冲突</strong><span>正在核对本周期的问题列表。</span></div>
        </div>
      );
    }
    if (lastError && !rows.length) {
      return (
        <div className="conflict-state is-error" role="alert">
          <WarningCircle size={21} aria-hidden="true" />
          <div><strong>暂时无法读取冲突</strong><span>{lastError}</span></div>
          <button type="button" className="button" onClick={() => refreshConflicts("重新读取冲突")} disabled={busy}><RefreshCw size={15} aria-hidden="true" />重新读取</button>
        </div>
      );
    }
    if (!rows.length) {
      return (
        <div className="conflict-state is-clear">
          <CheckCircle size={21} aria-hidden="true" />
          <div><strong>本周期没有冲突记录</strong><span>发现冲突或弱提示后，会按强冲突与规则分组显示在这里。</span></div>
        </div>
      );
    }
    return (
      <div className="conflict-state is-filtered" role="status">
        <Filter size={21} aria-hidden="true" />
        <div><strong>当前筛选下没有冲突</strong><span>调整筛选条件，或清空后查看全部冲突。</span></div>
        <button type="button" className="button" onClick={clearFilters}>清空筛选</button>
      </div>
    );
  };
  return (
    <section className="page conflict-page">
      <PageHeader
        icon={AlertTriangle}
        page="conflicts"
        subtitle="先处理违反硬规则的强冲突；弱提示按规则分组，展开后逐条复核。"
      />
      <section className="conflict-workbench">
        <div className={`conflict-queue-summary is-${summary.tone}`} role={summary.tone === "error" && rows.length > 0 ? "alert" : undefined}>
          <div>
            <span>当前结论</span>
            <strong>{summary.title}</strong>
            <small>{summary.detail}</small>
          </div>
          {lastError && rows.length > 0 && (
            <button type="button" className="button quiet" onClick={() => refreshConflicts("重新读取冲突")} disabled={busy}>
              <RefreshCw size={15} aria-hidden="true" />重新读取
            </button>
          )}
        </div>
        <div className="conflict-filter-toolbar" aria-label="筛选冲突">
          <div className="conflict-filter-toolbar-head"><Filter size={15} aria-hidden="true" /><strong>筛选</strong></div>
          <GlassSelect value={severityFilter} options={[{ value: "", label: "全部问题" }, { value: "error", label: "强冲突" }, { value: "warning", label: "弱提示" }]} placeholder="全部问题" ariaLabel="按问题级别筛选" onChange={setSeverityFilter} />
          <div className="conflict-search">
            <MagnifyingGlass size={15} aria-hidden="true" />
            <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索员工、日期、班次或问题" aria-label="搜索冲突" disabled={!cycleId} />
            {search && <button type="button" className="conflict-search-clear" aria-label="清空搜索" title="清空搜索" onClick={() => setSearch("")}><X size={13} aria-hidden="true" /></button>}
          </div>
          <details className="conflict-filter-disclosure">
            <summary>更多筛选{extraFilters ? ` · ${extraFilters}` : ""}</summary>
            <div className="filter-select-row">
              <GlassSelect value={ruleFilter} options={[{ value: "", label: "全部规则" }, ...ruleOptions]} placeholder="全部规则" ariaLabel="按规则筛选冲突" onChange={setRuleFilter} />
              <GlassSelect value={dateFilter} options={[{ value: "", label: "全部日期" }, ...dateOptions]} placeholder="全部日期" ariaLabel="按日期筛选冲突" onChange={setDateFilter} />
              <GlassSelect value={employeeFilter} options={[{ value: "", label: "全部员工" }, ...employeeOptions]} placeholder="全部员工" ariaLabel="按员工筛选冲突" onChange={setEmployeeFilter} />
              <GlassSelect value={shiftFilter} options={[{ value: "", label: "全部班次" }, ...shiftOptions]} placeholder="全部班次" ariaLabel="按班次筛选冲突" onChange={setShiftFilter} />
            </div>
          </details>
          {hasActiveFilters && <button type="button" className="button quiet" onClick={clearFilters}>清空筛选</button>}
        </div>
        <div className={showHard || showGroups ? "conflict-review-layout" : "conflict-review-layout is-empty"}>
          <section className="conflict-results-queue" aria-label="冲突结果队列">
            <div className="conflict-results-queue-head">
              <div>
                <strong>{heading.title}</strong>
                <small>{heading.detail}</small>
              </div>
              {cycleId && rows.length > 0 && hasActiveFilters && <span className="conflict-queue-count">筛选 {filteredRows.length} / {rows.length} 条</span>}
            </div>
            {showHard && (
              <div className="conflict-hard-list" aria-label="强冲突列表">
                {filteredHard.map((row) => (
                  <ConflictRowButton
                    key={rowKey(row)}
                    row={row}
                    variant="hard"
                    selected={rowKey(row) === focusKey}
                    onSelect={() => setSelectedKey(rowKey(row))}
                  />
                ))}
              </div>
            )}
            {showHard && showGroups && (
              <div className="conflict-soft-section-head">
                <strong>弱提示 · 按规则分组</strong>
                <small>{filteredSoft.length} 条，共 {visibleGroups.length} 组；展开后逐条查看。</small>
              </div>
            )}
            {showGroups && (
              <div className="conflict-group-list">
                {visibleGroups.map((group, index) => {
                  const expanded = expandedGroups.has(group.key);
                  const bodyId = `${groupIdBase}-group-${index}`;
                  return (
                    <article key={group.key} className={["conflict-group-card", expanded ? "is-open" : "", group.openCount === 0 ? "is-resolved" : ""].filter(Boolean).join(" ")}>
                      <button
                        type="button"
                        className="conflict-group-toggle"
                        aria-expanded={expanded}
                        aria-controls={expanded ? bodyId : undefined}
                        onClick={() => toggleGroup(group)}
                      >
                        <span className="conflict-group-chevron" aria-hidden="true"><CaretRight size={15} /></span>
                        <span className="conflict-group-main">
                          <span className="conflict-group-title-line">
                            <strong>{group.title}</strong>
                            {group.code && <span className="conflict-group-code">{group.code}</span>}
                            <span className="conflict-group-count">{group.rows.length} 条</span>
                            {group.resolvedCount > 0 && <span className="conflict-group-handled">已线下处理 {group.resolvedCount}</span>}
                          </span>
                          <span className="conflict-group-scope">{group.scope}</span>
                          {group.hint && <span className="conflict-group-hint">{group.hint}</span>}
                        </span>
                        <span className="conflict-group-action">{expanded ? "收起" : "展开逐条查看"}</span>
                      </button>
                      <AnimatePresence initial={false}>
                        {expanded && (
                          <motion.div
                            key="body"
                            id={bodyId}
                            className="conflict-group-body"
                            initial={{ height: 0, opacity: 0 }}
                            animate={{ height: "auto", opacity: 1 }}
                            exit={{ height: 0, opacity: 0 }}
                            transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
                          >
                            <div className="conflict-group-body-inner">
                              {group.rows.map((row) => (
                                <ConflictRowButton
                                  key={rowKey(row)}
                                  row={row}
                                  variant="soft"
                                  selected={rowKey(row) === focusKey}
                                  onSelect={() => setSelectedKey(rowKey(row))}
                                />
                              ))}
                            </div>
                          </motion.div>
                        )}
                      </AnimatePresence>
                    </article>
                  );
                })}
              </div>
            )}
            {showEmpty && renderState()}
          </section>
          {focusRow ? (
            <aside className="conflict-inspector" aria-label="选中冲突检查器">
              <ConflictRootCausePanel row={focusRow} busy={busy} onResolve={() => { void resolve(focusRow); }} />
            </aside>
          ) : showGroups ? (
            <aside className="conflict-inspector conflict-inspector-guide" aria-label="复核提示">
              <Panel title="下一步" icon={ListChecks} className="conflict-guide-panel">
                <div className="conflict-guide-content">
                  <strong>展开一组弱提示，逐条复核</strong>
                  <p>左侧弱提示已按规则分组，组头显示数量与影响范围。展开后选择一条，这里会显示原因、影响、下一步和“标记已线下处理”。</p>
                  <p>弱提示是优化建议；需要调整时，请回到班表处理当前工作版本。</p>
                </div>
              </Panel>
            </aside>
          ) : null}
        </div>
      </section>
      <BusyOverlay show={busy} label={isResolving ? "正在同步线下处理状态" : "正在读取冲突"} />
    </section>
  );
}
