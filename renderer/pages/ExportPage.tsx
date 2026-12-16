import {
  ArrowRight,
  ArrowClockwise as RetryIcon,
  CheckCircle,
  ClipboardText,
  ClockCounterClockwise,
  DownloadSimple as ArrowDownToLine,
  FileArrowUp as FileOutput,
  FileXls,
  FloppyDiskBack as SettingsBackupIcon,
  ListChecks,
  Package,
  Scales,
  SpinnerGap as Loader2,
  Table,
  WarningCircle as CircleAlert,
} from "@phosphor-icons/react";
import type { Icon as PhosphorIcon } from "@phosphor-icons/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { scheduler } from "../api";
import type { LocalPreferences, ScheduleVersion, SelectOption } from "../types";
import { useCurrentCycle } from "../contexts";
import { GlassSelect } from "../components/controls/GlassSelect";
import { IconButton } from "../components/controls/IconButton";
import { BusyOverlay } from "../components/feedback/BusyOverlay";
import { PageHeader } from "../components/layout/PageHeader";
import { failureMessage } from "../utils/errors";
import { readThemePreference } from "../theme";
import { readWindowSizePreference } from "../windowSize";

type ExportType = "final" | "existing_style" | "bundle" | "conflict" | "fairness_ledger" | "attendance_differences" | "request_template" | "settings_backup";

type ExportItem = {
  value: ExportType;
  label: string;
  summary: string;
  icon: PhosphorIcon;
  includes: string[];
  note: string;
  versionAware: boolean;
  requiresCycle: boolean;
  requiresWorkVersion: boolean;
};

type ExportGroup = {
  id: string;
  title: string;
  description: string;
  items: ExportType[];
};

const exportItems: ExportItem[] = [
  {
    value: "final",
    label: "班表",
    summary: "按所选版本生成最终班表工作簿。",
    icon: Table,
    includes: ["最终班表明细、日期×员工、员工×日期", "变更日志", "导出不会改动班表或确认状态"],
    note: "默认使用当前工作版本；选择历史版本会导出该版本当时的班表快照。",
    versionAware: true,
    requiresCycle: true,
    requiresWorkVersion: true,
  },
  {
    value: "existing_style",
    label: "现有样式班表",
    summary: "沿用现有工作簿样式的班表，便于直接交付。",
    icon: FileXls,
    includes: ["现有样式「最终班表」", "「最终班表-明细」", "导出不会改动班表或确认状态"],
    note: "按所选版本生成；不会改动班表或确认状态。",
    versionAware: true,
    requiresCycle: true,
    requiresWorkVersion: true,
  },
  {
    value: "bundle",
    label: "整包工作簿",
    summary: "一次交付班表、变更与复核记录。",
    icon: Package,
    includes: ["最终班表与变更日志", "冲突报告、公平性统计", "当前工作版本附带需求表模板；历史版本不含"],
    note: "按所选版本打包；历史版本使用该版本的冲突与公平快照。",
    versionAware: true,
    requiresCycle: true,
    requiresWorkVersion: true,
  },
  {
    value: "conflict",
    label: "冲突报告",
    summary: "导出冲突记录，供逐项复核与留档。",
    icon: ListChecks,
    includes: ["冲突级别、规则、日期与员工/班次", "业务解释、下一步与修复建议", "按当前工作版本或历史版本导出"],
    note: "冲突报告只读；不会改变线下处理状态。",
    versionAware: true,
    requiresCycle: true,
    requiresWorkVersion: true,
  },
  {
    value: "fairness_ledger",
    label: "公平账本",
    summary: "导出公平与欠休记录，供核对与留存。",
    icon: Scales,
    includes: ["工作天数、周末、晚班、跨岗支援、单休与欠休", "需求满足率、负担分与公平分", "历史版本使用该版本的公平快照"],
    note: "历史版本使用该版本的公平快照；当前工作版本取最新账本。",
    versionAware: true,
    requiresCycle: true,
    requiresWorkVersion: true,
  },
  {
    value: "attendance_differences",
    label: "出勤差异",
    summary: "导出本期的出勤差异记录与范围结论。",
    icon: ClockCounterClockwise,
    includes: ["范围结论：差异总数、集中日期与岗位", "逐条原计划与实际出勤对比", "全周期导出；不随班表版本变化"],
    note: "如需按员工、岗位或日期筛选后导出，请到「出勤差异」页操作。",
    versionAware: false,
    requiresCycle: true,
    requiresWorkVersion: true,
  },
  {
    value: "request_template",
    label: "需求模板",
    summary: "生成本期需求收集模板，发给员工填写。",
    icon: ClipboardText,
    includes: ["当前周期日期、岗位范围与填写说明", "用于收集休假、班次意愿与备注", "不使用班表版本"],
    note: "模板只反映当前周期的需求输入与岗位范围。",
    versionAware: false,
    requiresCycle: true,
    requiresWorkVersion: false,
  },
  {
    value: "settings_backup",
    label: "设置备份",
    summary: "备份本机设置与偏好，不含业务数据。",
    icon: SettingsBackupIcon,
    includes: ["显示偏好、节假日与调休、排班规则", "主题与窗口大小", "不包含员工、班表和出勤数据"],
    note: "备份文件可在设置页导入恢复；不绑定排班周期。",
    versionAware: false,
    requiresCycle: false,
    requiresWorkVersion: false,
  },
];

const exportGroups: ExportGroup[] = [
  { id: "schedule", title: "班表与交付", description: "对外交付的班表与完整工作簿", items: ["final", "existing_style", "bundle"] },
  { id: "review", title: "复核与记录", description: "冲突、公平账本与出勤差异留档", items: ["conflict", "fairness_ledger", "attendance_differences"] },
  { id: "request", title: "需求收集", description: "发给员工填写的需求模板", items: ["request_template"] },
  { id: "settings", title: "本机设置", description: "不绑定周期的设置备份", items: ["settings_backup"] },
];

const exportItemByValue = new Map<ExportType, ExportItem>(exportItems.map((item) => [item.value, item]));

type ExportPhase = "idle" | "choosing" | "generating";

function currentLocalPreferences(): LocalPreferences {
  return {
    theme: readThemePreference(),
    window_size: readWindowSizePreference() || "1440x900",
  };
}

export function ExportPage({ onToast, onGoToCycles, onGoToSchedule }: { onToast: (message: string) => void; onGoToCycles: () => void; onGoToSchedule?: () => void }) {
  const { currentCycleId: cycleId, currentCycle, cycles } = useCurrentCycle();
  const [exportType, setExportType] = useState<ExportType>("final");
  const [versions, setVersions] = useState<ScheduleVersion[]>([]);
  const [versionId, setVersionId] = useState<number | null>(null);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [versionError, setVersionError] = useState("");
  const [phase, setPhase] = useState<ExportPhase>("idle");
  const [lastError, setLastError] = useState("");
  const exportButtonRef = useRef<HTMLButtonElement | null>(null);

  const loadVersions = useCallback(async () => {
    if (!cycleId) {
      setVersions([]);
      setVersionError("");
      return;
    }
    setVersionsLoading(true);
    setVersionError("");
    try {
      setVersions(await scheduler.get<ScheduleVersion[]>(`/schedule/${cycleId}/versions`));
    } catch (error) {
      const message = failureMessage("读取版本", error);
      setVersionError(message);
    } finally {
      setVersionsLoading(false);
    }
  }, [cycleId]);

  useEffect(() => {
    setVersions([]);
    setVersionId(null);
    setLastError("");
    void loadVersions();
  }, [cycleId, loadVersions]);

  const selectedItem = exportItemByValue.get(exportType) ?? exportItems[0];
  const SelectedIcon = selectedItem.icon;
  const realVersions = useMemo(
    () => versions.filter((version) => version.created_by_action !== "baseline" || version.assignment_count > 0),
    [versions],
  );
  const currentVersion = realVersions.find((version) => version.is_current) || null;
  const hasRealWorkVersion = Boolean(currentVersion);
  const settingsBackup = exportType === "settings_backup";
  const requiresCycle = selectedItem.requiresCycle;
  const requiresWorkVersion = selectedItem.requiresWorkVersion;
  const needsFirstCycle = requiresCycle && !cycles.length;
  const versionAwareExport = selectedItem.versionAware;
  const exportLabel = selectedItem.label;
  const versionOptions: SelectOption[] = useMemo(() => [
    ...(currentVersion ? [{ value: "", label: `当前工作版本 · ${currentVersion.version_name}` }] : []),
    ...realVersions.filter((version) => !version.is_current).map((version) => ({ value: String(version.version_id), label: `历史版本 · ${version.version_name}` })),
  ], [currentVersion, realVersions]);
  const workVersionState: "loading" | "missing" | "ready" = !requiresWorkVersion
    ? "ready"
    : versionsLoading
      ? "loading"
      : hasRealWorkVersion
        ? "ready"
        : "missing";
  const workVersionBlocked = requiresWorkVersion && workVersionState !== "ready";
  const blockedReason = workVersionState === "loading"
    ? "正在读取班表版本"
    : versionError
      ? "请先确认班表版本"
      : "请先生成班表";
  const versionNote = (() => {
    if (!requiresWorkVersion) return selectedItem.note;
    if (cycleId === null) return "选择周期并生成班表后，可核对当前工作版本与历史版本。";
    if (versionsLoading) return "正在读取班表版本。";
    if (versionError && !hasRealWorkVersion) return versionError;
    if (!hasRealWorkVersion) return "当前周期还没有可导出的班表；生成并保存工作版本后，这里会显示当前工作版本与历史版本。";
    if (versionError && versionAwareExport) return versionError;
    return selectedItem.note;
  })();
  const versionErrorVisible = Boolean(versionError && cycleId !== null && requiresWorkVersion && (versionAwareExport || !hasRealWorkVersion));
  const showHeaderVersionRetry = Boolean(versionError && versionAwareExport && cycleId !== null && hasRealWorkVersion);
  const busy = phase !== "idle";
  const canExport = !busy && (!requiresCycle || Boolean(cycleId)) && !workVersionBlocked;
  const buttonLabel = phase === "choosing" ? "正在打开保存位置" : phase === "generating" ? "正在生成文件" : lastError ? "重试导出" : "开始导出";
  const ButtonIcon = busy ? Loader2 : lastError ? RetryIcon : ArrowDownToLine;
  const goGenerateSchedule = onGoToSchedule ?? onGoToCycles;
  const contextLabel = settingsBackup ? "本机设置与偏好" : currentCycle?.name || (needsFirstCycle ? "尚未创建排班周期" : "未选择周期");
  const contextDetail = settingsBackup
    ? "不绑定排班周期"
    : currentCycle
      ? `${currentCycle.start_date} 至 ${currentCycle.end_date}`
      : needsFirstCycle
        ? "请先创建周期，再导出班表与记录"
        : "请先在顶栏选择周期";

  function selectExport(value: ExportType) {
    setExportType(value);
    setLastError("");
    const item = exportItemByValue.get(value);
    if (item && !item.versionAware) setVersionId(null);
  }

  async function runExport() {
    if (!canExport) return;
    setLastError("");
    setPhase("choosing");
    try {
      const defaultName = settingsBackup ? "scheduler-settings.json" : `${exportType}_${cycleId}.xlsx`;
      const path = settingsBackup
        ? await scheduler.chooseSettingsBackupPath(defaultName)
        : await scheduler.chooseExportPath(defaultName);
      if (!path) return;

      setPhase("generating");
      const result = settingsBackup
        ? await scheduler.post<{ path: string }>("/settings-backups/export", {
            path,
            local_preferences: currentLocalPreferences(),
          })
        : await scheduler.post<{ path: string }>(`/exports/${exportType}`, {
            cycle_id: cycleId,
            path,
            version_id: versionAwareExport ? versionId || undefined : undefined,
          });
      const message = settingsBackup ? `设置备份已生成：${result.path}` : `已导出：${result.path}`;
      onToast(message);
    } catch (error) {
      const action = settingsBackup ? "备份设置" : "导出";
      setLastError(failureMessage(action, error));
    } finally {
      setPhase("idle");
      window.requestAnimationFrame(() => exportButtonRef.current?.focus({ preventScroll: true }));
      window.setTimeout(() => exportButtonRef.current?.focus({ preventScroll: true }), 160);
    }
  }

  return (
    <section className="page export-page">
      <PageHeader
        icon={FileOutput}
        page="exports"
        subtitle="按用途选择要交付的内容，核对周期与来源后保存到本机。"
        actions={showHeaderVersionRetry ? <IconButton icon={RetryIcon} label="重试读取版本" onClick={() => void loadVersions()} disabled={versionsLoading || busy} disabledReason="正在读取版本" /> : undefined}
      />

      <div className="export-center">
        <section className="export-center-catalog" aria-label="可导出内容">
          {exportGroups.map((group) => (
            <div className="export-group" key={group.id}>
              <div className="export-group-head">
                <strong>{group.title}</strong>
                <small>{group.description}</small>
              </div>
              <div className="export-group-items" role="radiogroup" aria-label={group.title}>
                {group.items.map((value) => {
                  const item = exportItemByValue.get(value);
                  if (!item) return null;
                  const ItemIcon = item.icon;
                  const checked = exportType === value;
                  return (
                    <label key={value} className={["export-choice", checked ? "is-selected" : ""].filter(Boolean).join(" ")}>
                      <input
                        type="radio"
                        name="export-type"
                        value={value}
                        checked={checked}
                        disabled={busy}
                        onChange={() => selectExport(value)}
                      />
                      <span className="export-choice-icon" aria-hidden="true"><ItemIcon size={18} /></span>
                      <span className="export-choice-copy">
                        <strong>{item.label}</strong>
                        <small>{item.summary}</small>
                      </span>
                      <span className="export-choice-mark" aria-hidden="true">{checked ? <CheckCircle size={18} weight="fill" /> : <span className="export-choice-dot" />}</span>
                    </label>
                  );
                })}
              </div>
            </div>
          ))}
        </section>

        <section className="export-center-detail" aria-label="导出设置与操作">
          <div className="export-detail-heading">
            <div>
              <span>{contextLabel}</span>
              <strong>{exportLabel}</strong>
              <small>{contextDetail}</small>
            </div>
            <span className="export-detail-icon" aria-hidden="true"><SelectedIcon size={20} /></span>
          </div>

          <div className="export-field-list">
            <div className="export-field-row">
              <span>内容来源</span>
              {requiresWorkVersion ? (
                !cycleId ? (
                  <div className="export-field-value is-muted">请先选择周期</div>
                ) : versionsLoading ? (
                  <div className="export-field-value is-muted">正在读取班表版本…</div>
                ) : !hasRealWorkVersion ? (
                  <div className="export-field-value is-muted">{versionError ? "版本列表暂时无法读取" : "尚未生成班表"}</div>
                ) : versionAwareExport ? (
                  <GlassSelect
                    value={versionId ? String(versionId) : ""}
                    options={versionOptions}
                    placeholder={hasRealWorkVersion ? "当前工作版本" : "尚未生成班表"}
                    ariaLabel="导出版本"
                    onChange={(value) => {
                      setVersionId(value ? Number(value) : null);
                      setLastError("");
                    }}
                    disabled={!cycleId || versionsLoading || busy}
                  />
                ) : (
                  <div className="export-field-value">当前周期记录（全周期）</div>
                )
              ) : (
                <div className="export-field-value">
                  {settingsBackup ? "本机设置与偏好" : "当前周期的需求输入（不使用班表版本）"}
                </div>
              )}
            </div>
            <p className={versionErrorVisible ? "export-flow-note error" : "export-flow-note"} role={versionErrorVisible ? "alert" : undefined}>
              {versionErrorVisible ? versionError : versionNote}
            </p>
          </div>

          <div className="export-includes">
            <span>包含什么</span>
            <ul>
              {selectedItem.includes.map((line) => <li key={line}>{line}</li>)}
            </ul>
          </div>

          {requiresCycle && !cycleId ? (
            <div className="export-action-row export-needs-cycle">
              <div>
                <strong>此文件需要排班周期</strong>
                <span>要备份本机设置，可在左侧选择「设置备份」。</span>
              </div>
              <button type="button" className="button primary" onClick={onGoToCycles}>{needsFirstCycle ? "前往周期与需求" : "选择已有周期"}<ArrowRight size={16} aria-hidden="true" /></button>
            </div>
          ) : workVersionBlocked ? (
            <div className="export-action-row export-work-version-blocked">
              <div>
                <strong>{workVersionState === "loading" ? "正在读取班表版本" : versionError ? "版本列表暂不可用" : "请先生成班表"}</strong>
                <span>{workVersionState === "loading" ? "读取完成后即可确认当前工作版本与历史版本。" : versionError ? "请重试读取版本；确认当前周期已有班表后再导出。" : "当前周期还没有可导出的班表；生成并保存工作版本后，即可导出班表与复核记录。"}</span>
              </div>
              <div className="export-action-buttons">
                {workVersionState === "loading" ? null : versionError ? (
                  <button type="button" className="button" onClick={() => void loadVersions()} disabled={versionsLoading || busy}>重试读取版本</button>
                ) : (
                  <button type="button" className="button" onClick={goGenerateSchedule} disabled={busy}>去生成班表</button>
                )}
                <button type="button" className="button primary" disabled title={blockedReason}>
                  {workVersionState === "loading" ? <Loader2 className="spin" size={16} aria-hidden="true" /> : <ArrowDownToLine size={16} aria-hidden="true" />}
                  <span>开始导出</span>
                </button>
              </div>
            </div>
          ) : (
            <div className="export-action-row">
              <div>
                <strong>下一步选择文件名和保存位置</strong>
                <span>确认后立即生成，取消不会创建文件。</span>
              </div>
              <button
                ref={exportButtonRef}
                type="button"
                className="button primary"
                onClick={() => void runExport()}
                disabled={!canExport}
                aria-busy={busy || undefined}
                title={!canExport && requiresCycle && !cycleId ? "请先选择周期" : buttonLabel}
              >
                <ButtonIcon className={busy ? "spin" : undefined} size={16} aria-hidden="true" />
                <span>{buttonLabel}</span>
              </button>
            </div>
          )}

          <AnimatePresence initial={false} mode="wait">
            {lastError && (
              <motion.div
                key={`error:${lastError}`}
                className="export-result-state error"
                initial={{ opacity: 0, y: 5 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
                role="alert"
              >
                <CircleAlert size={17} aria-hidden="true" />
                <div>
                  <strong>文件未生成</strong>
                  <p>{lastError}</p>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </section>
      </div>
      <BusyOverlay show={busy} label={phase === "choosing" ? "打开保存位置" : "生成文件"} />
    </section>
  );
}
