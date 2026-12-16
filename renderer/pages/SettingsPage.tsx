import { Warning as AlertTriangle, ArrowCounterClockwise, ArrowRight, CalendarBlank as CalendarDays, CheckCircle, GearSix as SettingsIcon, Info, Moon, ArrowsClockwise as RefreshCw, FloppyDisk as Save, SlidersHorizontal, Sparkle as Sparkles, Sun, UploadSimple as ImportIcon } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { scheduler } from "../api";
import { commitViewData, useActiveRequestGate } from "../navigationLifecycle";
import { DATE_FORMAT_OPTIONS, IDENTITY_PAIR_OPTIONS } from "../constants";
import type { ViewKey } from "../pageRegistry";
import type { AnyRow, DateFormat, IdentityField, LocalPreferences, RulePriorityLayer, RuleSettingsPayload, RuleTemplate, RuleTemplatePreview, RuleWeightOption, SettingsBackupApplyResult, SettingsBackupPreview, UiSettings } from "../types";
import { useDirtyRegistration } from "../contexts";
import { IconButton } from "../components/controls/IconButton";
import { BusyOverlay } from "../components/feedback/BusyOverlay";
import { PageHeader } from "../components/layout/PageHeader";
import { Panel } from "../components/layout/Panel";
import { RulePriorityWorkbench } from "../components/settings/RuleControls";
import { SettingsBackupDialog } from "../components/settings/SettingsBackupDialog";
import { failureMessage, messageFromUnknown, notifyFailure } from "../utils/errors";
import { sameIdentityFields } from "../utils/date";
import { normalizeGenerationPreferences, readGenerationPreferences, sameGenerationPreferences, writeGenerationPreferences, type GenerationPreferences } from "../utils/generationPreferences";
import { schedulePerformanceProfiles, staffingStrategies } from "../utils/schedulePage";
import { applyLocalPreferenceParts } from "../utils/settingsBackup";
import { THEME_STORAGE_KEY, THEME_TRANSITION_SECONDS, type ThemePreference } from "../theme";
import { applyWindowSizePreference, readWindowSizePreference, WINDOW_SIZE_OPTIONS, WINDOW_SIZE_STORAGE_KEY, type WindowSizePreset } from "../windowSize";

function cloneRows(rows: AnyRow[]): AnyRow[] {
  return JSON.parse(JSON.stringify(rows)) as AnyRow[];
}




type SettingsFeedback = {
  source: string;
  message: string;
};

type LocalPreferenceRetry = {
  preferences: LocalPreferences;
  failures: string[];
};

type SettingsSection = "display" | "rules" | "generation";
const SETTINGS_SECTION_ORDER: SettingsSection[] = ["display", "rules", "generation"];
const localStorageMatches = (key: string, expected: string): boolean => {
  try {
    return window.localStorage.getItem(key) === expected;
  } catch {
    return false;
  }
};
const generationStorageFailureReason = (): string => {
  const probeKey = "scheduler:generation-preferences:probe";
  try {
    window.localStorage.setItem(probeKey, "1");
    const readable = window.localStorage.getItem(probeKey) === "1";
    try {
      window.localStorage.removeItem(probeKey);
    } catch {
      // The probe is diagnostic only; a failed cleanup must not hide the real write failure.
    }
    return readable ? "本机存储未接受生成偏好写入，请稍后重试。" : "本机存储读回校验失败，生成偏好未保存。";
  } catch (error) {
    if (error instanceof DOMException) {
      if (error.name === "QuotaExceededError" || error.name === "NS_ERROR_DOM_QUOTA_REACHED") return "本机存储空间不足，生成偏好未保存；请清理磁盘空间后重试。";
      if (error.name === "SecurityError") return "客户端禁止访问本机存储，生成偏好未保存；请检查存储权限后重试。";
    }
    const detail = messageFromUnknown(error).trim();
    return detail ? `本机存储写入失败（${detail}），生成偏好未保存。` : "本机存储写入失败，生成偏好未保存；请稍后重试。";
  }
};
const settingsSurfaceVariants = {
  enter: (direction: number) => ({
    opacity: 0,
    x: direction * 16,
  }),
  active: {
    opacity: 1,
    x: 0,
  },
  exit: (direction: number) => ({
    opacity: 0,
    x: direction * -16,
  }),
};
const settingsSurfaceTransition = { duration: 0.2, ease: [0.16, 1, 0.3, 1] } as const;

export function SettingsPage({
  settings,
  theme,
  onThemeChange,
  onSettingsSaved,
  onToast,
  onNavigate,
  isActive = true,
}: {
  settings: UiSettings;
  theme: ThemePreference;
  onThemeChange: (theme: ThemePreference, trigger?: HTMLElement | null) => void;
  onSettingsSaved: (settings: UiSettings) => void;
  onToast: (message: string) => void;
  onNavigate?: (view: ViewKey) => void;
  isActive?: boolean;
}) {
  const [rows, setRows] = useState<AnyRow[]>([]);
  const [ruleBaseline, setRuleBaseline] = useState<AnyRow[]>([]);
  const [templates, setTemplates] = useState<RuleTemplate[]>([]);
  const [activeTemplate, setActiveTemplate] = useState<RuleTemplate | null>(null);
  const [draftTemplate, setDraftTemplate] = useState<RuleTemplate | null>(null);
  const [priorityLayers, setPriorityLayers] = useState<RulePriorityLayer[]>([]);
  const [weightOptions, setWeightOptions] = useState<RuleWeightOption[]>([]);
  const [ruleUndoStack, setRuleUndoStack] = useState<Array<{ rows: AnyRow[]; template: RuleTemplate | null }>>([]);
  const [ruleDraftNotice, setRuleDraftNotice] = useState("");
  const [dateFormat, setDateFormat] = useState<DateFormat>(settings.date_format);
  const [employeeLabelFields, setEmployeeLabelFields] = useState<IdentityField[]>(settings.employee_label_fields);
  const [busy, setBusy] = useState(false);
  const [loadErrors, setLoadErrors] = useState<SettingsFeedback[]>([]);
  const [rulesSaveError, setRulesSaveError] = useState("");
  const [displaySaveError, setDisplaySaveError] = useState("");
  const [generationBaseline, setGenerationBaseline] = useState<GenerationPreferences>(() => readGenerationPreferences());
  const [generationDraft, setGenerationDraft] = useState<GenerationPreferences>(() => readGenerationPreferences());
  const [generationSaveError, setGenerationSaveError] = useState("");
  const [templateError, setTemplateError] = useState("");
  const [activeSettingsSection, setActiveSettingsSection] = useState<SettingsSection>("display");
  const [windowSizePreset, setWindowSizePreset] = useState<WindowSizePreset | null>(() => readWindowSizePreference());
  const [windowSizeBusy, setWindowSizeBusy] = useState(false);
  const [settingsBackupPicking, setSettingsBackupPicking] = useState(false);
  const [settingsBackupApplying, setSettingsBackupApplying] = useState(false);
  const [settingsBackupPath, setSettingsBackupPath] = useState("");
  const [settingsBackupPreview, setSettingsBackupPreview] = useState<SettingsBackupPreview | null>(null);
  const [settingsBackupDialogOpen, setSettingsBackupDialogOpen] = useState(false);
  const [settingsBackupRestoreFocus, setSettingsBackupRestoreFocus] = useState(true);
  const [settingsBackupError, setSettingsBackupError] = useState("");
  const [settingsBackupEntryError, setSettingsBackupEntryError] = useState("");
  const [localPreferenceRetry, setLocalPreferenceRetry] = useState<LocalPreferenceRetry | null>(null);
  const [localPreferenceRetrying, setLocalPreferenceRetrying] = useState(false);
  const [settingsSectionDirection, setSettingsSectionDirection] = useState(1);
  const initialLoadStartedRef = useRef(false);
  const dataLoadedRef = useRef(false);
  const { begin: beginDataRequest, isCurrent: isDataRequestCurrent } = useActiveRequestGate(isActive);
  const settingsNavigationRef = useRef<HTMLElement | null>(null);
  const settingsBackupTriggerRef = useRef<HTMLButtonElement | null>(null);
  const settingsTabRefs = useRef(new Map<SettingsSection, HTMLButtonElement>());
  const [settingsTabIndicator, setSettingsTabIndicator] = useState<{ x: number; width: number } | null>(null);
  const displaySettingsDirty = dateFormat !== settings.date_format || !sameIdentityFields(employeeLabelFields, settings.employee_label_fields);
  const rulesDirty = JSON.stringify(rows) !== JSON.stringify(ruleBaseline);
  const generationDirty = !sameGenerationPreferences(generationDraft, generationBaseline);
  const anySettingsDirty = displaySettingsDirty || rulesDirty || generationDirty;

  function activateSettingsSection(section: SettingsSection) {
    if (section === activeSettingsSection) return;
    setSettingsSectionDirection(SETTINGS_SECTION_ORDER.indexOf(section) > SETTINGS_SECTION_ORDER.indexOf(activeSettingsSection) ? 1 : -1);
    setActiveSettingsSection(section);
  }

  useEffect(() => {
    if (!isActive) return;
    const requested = window.localStorage.getItem("scheduler:settings-section-request");
    if (!requested || !SETTINGS_SECTION_ORDER.includes(requested as SettingsSection)) return;
    window.localStorage.removeItem("scheduler:settings-section-request");
    if (requested === activeSettingsSection) return;
    setSettingsSectionDirection(SETTINGS_SECTION_ORDER.indexOf(requested as SettingsSection) > SETTINGS_SECTION_ORDER.indexOf(activeSettingsSection) ? 1 : -1);
    setActiveSettingsSection(requested as SettingsSection);
  }, [activeSettingsSection, isActive]);

  const updateSettingsTabIndicator = useCallback(() => {
    const navigation = settingsNavigationRef.current;
    const tab = settingsTabRefs.current.get(activeSettingsSection);
    if (!navigation || !tab) return;
    const navigationBounds = navigation.getBoundingClientRect();
    const tabBounds = tab.getBoundingClientRect();
    const next = {
      x: tabBounds.left - navigationBounds.left + 10,
      width: Math.max(0, tabBounds.width - 20),
    };
    setSettingsTabIndicator((current) => current && Math.abs(current.x - next.x) < 0.5 && Math.abs(current.width - next.width) < 0.5 ? current : next);
  }, [activeSettingsSection]);

  useLayoutEffect(() => {
    if (!isActive) return;
    updateSettingsTabIndicator();
    const navigation = settingsNavigationRef.current;
    if (!navigation) return;
    const observer = new ResizeObserver(updateSettingsTabIndicator);
    observer.observe(navigation);
    window.addEventListener("resize", updateSettingsTabIndicator);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", updateSettingsTabIndicator);
    };
  }, [isActive, updateSettingsTabIndicator]);

  useDirtyRegistration("settings-display", "显示设置", displaySettingsDirty);
  useDirtyRegistration("settings-rules", "排班规则", rulesDirty);
  useDirtyRegistration("settings-generation", "排班生成偏好", generationDirty);

  const changeWindowSize = useCallback(async (preset: WindowSizePreset) => {
    if (windowSizeBusy || preset === windowSizePreset) return;
    setWindowSizeBusy(true);
    try {
      const result = await applyWindowSizePreference(preset);
      setWindowSizePreset(preset);
      const presetLabel = WINDOW_SIZE_OPTIONS.find((option) => option.value === preset)?.label || preset;
      onToast(result?.constrained ? "已按当前屏幕可用范围调整并保存窗口尺寸" : `已调整并保存为 ${presetLabel}`);
    } catch (error) {
      notifyFailure(onToast, "调整窗口尺寸", error);
    } finally {
      setWindowSizeBusy(false);
    }
  }, [onToast, windowSizeBusy, windowSizePreset]);

  const currentLocalPreferences = useCallback((): LocalPreferences => ({
    theme,
    window_size: windowSizePreset || "1440x900",
  }), [theme, windowSizePreset]);

  const applyImportedLocalPreferences = useCallback(async (preferences: LocalPreferences): Promise<string[]> => {
    return applyLocalPreferenceParts(preferences, {
      applyTheme: (nextTheme) => onThemeChange(nextTheme),
      themeIsStored: (nextTheme) => localStorageMatches(THEME_STORAGE_KEY, nextTheme),
      applyWindowSize: async (preset) => {
        await applyWindowSizePreference(preset);
        setWindowSizePreset(preset);
      },
      windowSizeIsStored: (preset) => localStorageMatches(WINDOW_SIZE_STORAGE_KEY, preset),
      errorMessage: failureMessage,
    });
  }, [onThemeChange]);

  const adoptRuleSettings = useCallback((result: RuleSettingsPayload) => {
    setRows(result.rows || []);
    setRuleBaseline(cloneRows(result.rows || []));
    setTemplates(result.templates || []);
    setActiveTemplate(result.active_template || null);
    setDraftTemplate(result.active_template || null);
    setPriorityLayers(result.priority_layers || []);
    setWeightOptions(result.weight_options || []);
    setRuleUndoStack([]);
    setRuleDraftNotice("");
  }, []);

  const openSettingsBackup = useCallback(async () => {
    if (settingsBackupPicking || settingsBackupApplying || busy || anySettingsDirty) return;
    setSettingsBackupEntryError("");
    setSettingsBackupError("");
    setSettingsBackupPicking(true);
    let openedPreview = false;
    try {
      const path = await scheduler.pickSettingsBackup();
      if (!path) return;
      const preview = await scheduler.post<SettingsBackupPreview>("/settings-backups/preview", {
        path,
        current_local_preferences: currentLocalPreferences(),
      });
      setSettingsBackupPath(path);
      setSettingsBackupPreview(preview);
      setSettingsBackupRestoreFocus(true);
      setSettingsBackupDialogOpen(true);
      openedPreview = true;
    } catch (error) {
      const failure = failureMessage("预览设置备份", error);
      const message = failure.includes("设置备份 JSON 已损坏") ? "备份文件已损坏，未导入任何设置。请重新选择设置备份。" : failure;
      setSettingsBackupEntryError(message);
    } finally {
      setSettingsBackupPicking(false);
      if (!openedPreview) window.requestAnimationFrame(() => settingsBackupTriggerRef.current?.focus({ preventScroll: true }));
    }
  }, [anySettingsDirty, busy, currentLocalPreferences, onToast, settingsBackupApplying, settingsBackupPicking]);

  const applySettingsBackup = useCallback(async () => {
    if (!settingsBackupPreview || settingsBackupApplying) return;
    setSettingsBackupApplying(true);
    setSettingsBackupError("");
    try {
      const result = await scheduler.post<SettingsBackupApplyResult>("/settings-backups/apply", {
        preview_id: settingsBackupPreview.preview_id,
        content_digest: settingsBackupPreview.content_digest,
        baseline_version: settingsBackupPreview.baseline_version,
        current_local_preferences: currentLocalPreferences(),
      });
      const display = result.server.display;
      onSettingsSaved(display);
      setDateFormat(display.date_format);
      setEmployeeLabelFields(display.employee_label_fields);
      adoptRuleSettings(result.rule_settings);

      const localFailures = await applyImportedLocalPreferences(result.local_preferences);
      setLocalPreferenceRetry(localFailures.length ? { preferences: result.local_preferences, failures: localFailures } : null);
      setSettingsBackupDialogOpen(false);
      setSettingsBackupEntryError("");
      onToast(
        localFailures.length
          ? "服务端设置已恢复；部分本机偏好未保存，请在设置页重试。"
          : result.schedule_input_changed
            ? "设置已恢复；排班输入已变化，旧任务或候选需重新生成。"
            : "设置与本机偏好已恢复",
      );
    } catch (error) {
      const message = failureMessage("应用设置备份", error);
      setSettingsBackupError(message);
    } finally {
      setSettingsBackupApplying(false);
    }
  }, [adoptRuleSettings, applyImportedLocalPreferences, currentLocalPreferences, onSettingsSaved, onToast, settingsBackupApplying, settingsBackupPreview]);

  useEffect(() => {
    if (isActive || !settingsBackupDialogOpen || settingsBackupApplying) return;
    setSettingsBackupRestoreFocus(false);
    setSettingsBackupDialogOpen(false);
  }, [isActive, settingsBackupApplying, settingsBackupDialogOpen]);

  const retryLocalPreferences = useCallback(async () => {
    if (!localPreferenceRetry || localPreferenceRetrying) return;
    setLocalPreferenceRetrying(true);
    try {
      const failures = await applyImportedLocalPreferences(localPreferenceRetry.preferences);
      if (failures.length) {
        setLocalPreferenceRetry({ ...localPreferenceRetry, failures });
        onToast("本机偏好仍有未保存项目，请稍后重试。");
      } else {
        setLocalPreferenceRetry(null);
        onToast("本机偏好已保存");
      }
    } finally {
      setLocalPreferenceRetrying(false);
    }
  }, [applyImportedLocalPreferences, localPreferenceRetry, localPreferenceRetrying, onToast]);

  const load = useCallback(async () => {
    if (!isActive) return null;
    const generation = beginDataRequest();
    const [ruleResult] = await Promise.allSettled([
      scheduler.get<RuleSettingsPayload>("/rule-settings"),
    ]);
    const nextErrors: SettingsFeedback[] = [];

    if (ruleResult.status === "rejected") {
      nextErrors.push({ source: "排班规则", message: failureMessage("读取排班规则", ruleResult.reason) });
    }


    const committed = await commitViewData("settings", () => isDataRequestCurrent(generation), () => {
      if (ruleResult.status === "fulfilled") {
        setRows(ruleResult.value.rows || []);
        setRuleBaseline(cloneRows(ruleResult.value.rows || []));
        setTemplates(ruleResult.value.templates || []);
        setActiveTemplate(ruleResult.value.active_template || null);
        setDraftTemplate(ruleResult.value.active_template || null);
        setPriorityLayers(ruleResult.value.priority_layers || []);
        setWeightOptions(ruleResult.value.weight_options || []);
        setRuleUndoStack([]);
        setRuleDraftNotice("");
      }
      setLoadErrors(nextErrors);
      dataLoadedRef.current = true;
    });
    if (!committed) initialLoadStartedRef.current = false;
    return committed ? nextErrors : null;
  }, [beginDataRequest, isActive, isDataRequestCurrent]);

  const refreshRules = useCallback(async (action = "刷新") => {
    setBusy(true);
    try {
      const failures = await load();
      if (failures?.length) onToast(`${action}完成，但部分数据未更新，请查看页面顶部反馈。`);
    } catch (error) {
      const message = failureMessage(action, error);
      setLoadErrors([{ source: action, message }]);
      notifyFailure(onToast, action, error);
    } finally {
      setBusy(false);
    }
  }, [load, onToast]);

  useEffect(() => {
    if (!isActive || dataLoadedRef.current || initialLoadStartedRef.current) return;
    initialLoadStartedRef.current = true;
    void refreshRules("读取规则");
  }, [isActive, refreshRules]);

  async function saveRules() {
    setBusy(true);
    setRulesSaveError("");
    try {
      const result = await scheduler.put<RuleSettingsPayload>("/rule-settings", { rows, template_id: draftTemplate?.template_id || "" });
      setRows(result.rows || []);
      setRuleBaseline(cloneRows(result.rows || []));
      setTemplates(result.templates || []);
      setActiveTemplate(result.active_template || null);
      setDraftTemplate(result.active_template || null);
      setPriorityLayers(result.priority_layers || []);
      setWeightOptions(result.weight_options || []);
      setRuleUndoStack([]);
      setRuleDraftNotice("");
      onToast(result.active_template ? `已保存规则模板：${result.active_template.template_name}` : "已保存自定义排班规则");
    } catch (error) {
      const message = failureMessage("保存规则", error);
      setRulesSaveError(message);
      notifyFailure(onToast, "保存规则", error);
    } finally {
      setBusy(false);
    }
  }

  async function applyTemplate(template: RuleTemplate) {
    if (draftTemplate?.template_id === template.template_id) return;
    setBusy(true);
    setTemplateError("");
    try {
      const result = await scheduler.post<RuleTemplatePreview>("/rule-templates/preview", { template_id: template.template_id });
      setRuleUndoStack((current) => [...current, { rows: cloneRows(rows), template: draftTemplate }].slice(-8));
      setRows(result.rows || []);
      setDraftTemplate(result.template);
      setRuleDraftNotice(`已套用「${result.template.template_name}」到草稿；点击“保存规则”后才影响下一次排班。`);
      onToast(`已套用草稿：${result.template.template_name}，尚未保存`);
    } catch (error) {
      const message = failureMessage("切换规则模板", error);
      setTemplateError(message);
      notifyFailure(onToast, "切换规则模板", error);
    } finally {
      setBusy(false);
    }
  }

  function undoRuleDraft() {
    const previous = ruleUndoStack[ruleUndoStack.length - 1];
    if (!previous) return;
    setRows(cloneRows(previous.rows));
    setDraftTemplate(previous.template);
    setRuleUndoStack((current) => current.slice(0, -1));
    const restoredSavedState = JSON.stringify(previous.rows) === JSON.stringify(ruleBaseline);
    setRuleDraftNotice(restoredSavedState ? "已撤销上一次模板切换，并恢复到当前已保存规则。" : "已撤销上一次模板切换；已恢复之前的未保存草稿。");
  }

  function updateRuleRows(nextRows: AnyRow[]) {
    setRows(nextRows);
    setDraftTemplate(null);
    setRuleDraftNotice("已调整为自定义草稿；点击“保存规则”后才影响下一次排班。");
  }

  async function saveDisplaySettings() {
    setBusy(true);
    setDisplaySaveError("");
    try {
      const saved = await scheduler.put<UiSettings>("/settings", { date_format: dateFormat, employee_label_fields: employeeLabelFields });
      onSettingsSaved(saved);
      onToast("已保存显示设置");
    } catch (error) {
      const message = failureMessage("保存显示设置", error);
      setDisplaySaveError(message);
      notifyFailure(onToast, "保存显示设置", error);
    } finally {
      setBusy(false);
    }
  }

  function saveGenerationPreferences() {
    setGenerationSaveError("");
    const next = normalizeGenerationPreferences(generationDraft);
    const persisted = writeGenerationPreferences(next) && sameGenerationPreferences(readGenerationPreferences(), next);
    if (!persisted) {
      const reason = generationStorageFailureReason();
      setGenerationSaveError(reason);
      notifyFailure(onToast, "保存生成偏好", new Error(reason));
      return;
    }
    setGenerationDraft(next);
    setGenerationBaseline(next);
    onToast("排班生成偏好已保存；下一次生成生效。");
  }

  const feedback: SettingsFeedback[] = [
    ...loadErrors,
    ...(rulesSaveError ? [{ source: "保存规则", message: rulesSaveError }] : []),
    ...(displaySaveError ? [{ source: "保存显示", message: displaySaveError }] : []),
    ...(generationSaveError ? [{ source: "保存生成偏好", message: generationSaveError }] : []),
    ...(templateError ? [{ source: "切换规则模板", message: templateError }] : []),
    ...(settingsBackupEntryError ? [{ source: "导入设置", message: settingsBackupEntryError }] : []),
  ];
  const settingsSubtitle = activeSettingsSection === "display"
    ? "调整本机显示方式。主题和窗口大小可直接切换。"
    : activeSettingsSection === "rules"
      ? "保存后用于下一次排班，已有班表保持不变。"
      : "设置默认的电脑资源和人员安排；保存后用于之后的生成，已有班表不变。";
  const primaryAction = activeSettingsSection === "display"
    ? <IconButton icon={Save} label="保存显示" onClick={() => void saveDisplaySettings()} disabled={busy || !displaySettingsDirty} disabledReason={busy ? "正在保存显示设置" : "没有显示设置变更"} primary />
    : activeSettingsSection === "rules"
      ? <IconButton icon={Save} label="保存规则" onClick={() => void saveRules()} disabled={busy || !rulesDirty} disabledReason={busy ? "正在保存规则" : "没有规则变更"} primary />
      : <IconButton icon={Save} label="保存生成偏好" onClick={saveGenerationPreferences} disabled={!generationDirty} disabledReason="没有生成偏好变更" primary />;
  const feedbackTitle = feedback.length === 1 && settingsBackupEntryError
    ? "设置备份未导入"
    : feedback.length === 1 && generationSaveError
      ? "排班生成偏好尚未保存"
      : "设置尚未完全保存或刷新";

  return (
    <section className="page settings-page">
      <PageHeader
        icon={SettingsIcon}
        page="settings"
        subtitle={settingsSubtitle}
        actions={(
          <div className="settings-page-utilities">
            <button
              ref={settingsBackupTriggerRef}
              type="button"
              className="button secondary"
              onClick={() => void openSettingsBackup()}
              disabled={busy || settingsBackupPicking || settingsBackupApplying || anySettingsDirty}
              title={anySettingsDirty ? "请先保存或撤销当前设置修改" : settingsBackupPicking ? "正在选择设置备份" : "导入设置备份"}
            >
              <ImportIcon size={16} />
              <span>{settingsBackupPicking ? "正在选择" : "导入设置备份"}</span>
            </button>
            {activeSettingsSection === "rules" && <IconButton icon={RefreshCw} label="重新读取规则" onClick={() => void refreshRules()} disabled={busy || rulesDirty} disabledReason={rulesDirty ? "请先保存或撤销规则草稿" : "正在同步规则"} />}
          </div>
        )}
        primaryAction={primaryAction}
      />

      <AnimatePresence initial={false}>
        {!!feedback.length && (
          <motion.div
            className="settings-feedback"
            role="alert"
            initial={false}
            animate={{ opacity: 1, y: 0 }}
            exit={undefined}
            transition={{ duration: 0 }}
          >
            <AlertTriangle size={18} />
            <div>
              <strong>{feedbackTitle}</strong>
              {feedback.map(({ source, message }) => <span key={`${source}-${message}`}><b>{source}</b>{message}</span>)}
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      <AnimatePresence initial={false}>
        {localPreferenceRetry && (
          <motion.div
            className="settings-local-retry"
            role="alert"
            initial={{ opacity: 0, y: 5 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
          >
            <AlertTriangle size={18} />
            <div>
              <strong>服务端设置已恢复，本机偏好尚未完全保存</strong>
              {localPreferenceRetry.failures.map((failure) => <span key={failure}>{failure}</span>)}
            </div>
            <button type="button" className="button secondary" onClick={() => void retryLocalPreferences()} disabled={localPreferenceRetrying}>
              <RefreshCw className={localPreferenceRetrying ? "spin" : undefined} size={16} />
              <span>{localPreferenceRetrying ? "正在重试" : "重试本机偏好"}</span>
            </button>
          </motion.div>
        )}
      </AnimatePresence>

      <section className="settings-workbench">
        <nav ref={settingsNavigationRef} className="settings-navigation" aria-label="设置类别">
          <button
            type="button"
            ref={(node) => { if (node) settingsTabRefs.current.set("display", node); else settingsTabRefs.current.delete("display"); }}
            aria-pressed={activeSettingsSection === "display"}
            aria-controls="settings-display-panel"
            className={activeSettingsSection === "display" ? "active" : ""}
            onClick={() => activateSettingsSection("display")}
          >
            <SettingsIcon size={16} />
            <span>显示偏好</span>
            {displaySettingsDirty && <i aria-label="有未保存修改" title="有未保存修改" />}
          </button>
          <button
            type="button"
            ref={(node) => { if (node) settingsTabRefs.current.set("rules", node); else settingsTabRefs.current.delete("rules"); }}
            aria-pressed={activeSettingsSection === "rules"}
            aria-controls="settings-rules-panel"
            className={activeSettingsSection === "rules" ? "active" : ""}
            onClick={() => activateSettingsSection("rules")}
          >
            <SlidersHorizontal size={16} />
            <span>排班规则</span>
            {rulesDirty && <i aria-label="有未保存修改" title="有未保存修改" />}
          </button>
          <button
            type="button"
            ref={(node) => { if (node) settingsTabRefs.current.set("generation", node); else settingsTabRefs.current.delete("generation"); }}
            aria-pressed={activeSettingsSection === "generation"}
            aria-controls="settings-generation-panel"
            className={activeSettingsSection === "generation" ? "active" : ""}
            onClick={() => activateSettingsSection("generation")}
          >
            <Sparkles size={16} />
            <span>排班生成</span>
            {generationDirty && <i aria-label="有未保存修改" title="有未保存修改" />}
          </button>
          {settingsTabIndicator && <motion.span className="settings-navigation-indicator" aria-hidden="true" initial={false} animate={settingsTabIndicator} transition={{ type: "spring", duration: 0.27, bounce: 0 }} />}
        </nav>
        <div className="settings-workbench-content">
          <AnimatePresence mode="wait" initial={false} custom={settingsSectionDirection}>
            {activeSettingsSection === "display" && (
              <motion.section key="display" id="settings-display-panel" className="settings-active-surface" custom={settingsSectionDirection} variants={settingsSurfaceVariants} initial="enter" animate="active" exit="exit" transition={settingsSurfaceTransition}>
                <Panel className="display-preferences-panel" title="显示偏好" description="日期格式只影响客户端显示；人员标识用于排班页和需求页。" icon={SettingsIcon}>
                  <div className="settings-display-options">
                    <fieldset className="setting-block" disabled={busy} aria-label="日期格式" aria-describedby={busy ? "settings-display-busy" : undefined}>
                      <legend>日期格式</legend>
                      <p className="setting-block-hint">只影响客户端里的日期显示，不改动任何排班数据。</p>
                      <div className="format-options">
                        {DATE_FORMAT_OPTIONS.map((option) => (
                          <label key={option.value} className={dateFormat === option.value ? "format-option active" : "format-option"}>
                            <input type="radio" name="date-format" value={option.value} checked={dateFormat === option.value} onChange={() => setDateFormat(option.value)} />
                            <span className="format-option-copy"><span>{option.label}</span><small>{option.value}</small></span>
                          </label>
                        ))}
                      </div>
                    </fieldset>
                    <fieldset className="setting-block theme-setting-block" aria-label="界面主题">
                      <legend>界面主题</legend>
                      <p className="setting-block-hint">亮色与深色可随时切换，不改变数据。</p>
                      <div className="theme-segmented-control" role="group" aria-label="选择亮色或深色主题">
                        <button type="button" data-theme-value="light" aria-pressed={theme === "light"} className={theme === "light" ? "active" : ""} onClick={(event) => onThemeChange("light", event.currentTarget)}><Sun size={16} /><span>亮色</span></button>
                        <button type="button" data-theme-value="dark" aria-pressed={theme === "dark"} className={theme === "dark" ? "active" : ""} onClick={(event) => onThemeChange("dark", event.currentTarget)}><Moon size={16} /><span>深色</span></button>
                        <motion.span className="theme-segmented-indicator" aria-hidden="true" animate={{ x: theme === "dark" ? "100%" : "0%" }} transition={{ type: "spring", duration: THEME_TRANSITION_SECONDS, bounce: 0 }} />
                      </div>
                    </fieldset>
                    <fieldset className="setting-block" disabled={busy} aria-label="人员显示" aria-describedby={busy ? "settings-display-busy" : undefined}>
                      <legend>人员显示</legend>
                      <p className="setting-block-hint">排班页、需求页里人员名称的显示组合。</p>
                      <div className="format-options identity-options">
                        {IDENTITY_PAIR_OPTIONS.map((option) => (
                          <label key={option.value.join("+")} className={sameIdentityFields(employeeLabelFields, option.value) ? "format-option active" : "format-option"}>
                            <input type="radio" name="employee-label-fields" checked={sameIdentityFields(employeeLabelFields, option.value)} onChange={() => setEmployeeLabelFields(option.value)} />
                            <span className="format-option-copy"><span>{option.label}</span><small>排班页 / 需求页</small></span>
                          </label>
                        ))}
                      </div>
                    </fieldset>
                    <fieldset className="setting-block window-size-setting-block" aria-label="窗口尺寸">
                      <legend>窗口尺寸</legend>
                      <p className="setting-block-hint">点选后立即调整并保存，下次启动沿用。</p>
                      <div className="window-size-options" role="group" aria-label="选择并保存窗口尺寸">
                        {WINDOW_SIZE_OPTIONS.map((option) => (
                          <button key={option.value} type="button" className={windowSizePreset === option.value ? "active" : ""} aria-pressed={windowSizePreset === option.value} disabled={windowSizeBusy} onClick={() => void changeWindowSize(option.value)}>
                            <span>{option.label}</span><small>{option.description}</small>
                          </button>
                        ))}
                      </div>
                    </fieldset>
                  </div>
                  {busy && <p id="settings-display-busy" className="setting-controls-note">正在同步规则配置，暂不能修改显示偏好。</p>}
                </Panel>
              </motion.section>
            )}

            {activeSettingsSection === "rules" && (
              <motion.section key="rules" id="settings-rules-panel" className="settings-active-surface rule-board settings-rule-board" custom={settingsSectionDirection} variants={settingsSurfaceVariants} initial="enter" animate="active" exit="exit" transition={settingsSurfaceTransition}>
                <div className="panel-title"><div className="panel-title-copy"><SlidersHorizontal size={17} /><div><strong>排班规则</strong><span>规则决定自动排班先照顾谁；保存后用于下一次排班。</span></div></div>{rulesDirty && <span className="rule-dirty-note">有未保存修改</span>}</div>
                <section className="rule-template-workbench" aria-labelledby="rule-template-title">
                  <div className="rule-template-heading">
                    <div className="rule-section-copy"><h2 id="rule-template-title">规则模板</h2><p>三种模板共用同一套优先顺序，只改启停和影响力。</p></div>
                    <div className="rule-template-utilities">
                      <AnimatePresence initial={false}>
                        {ruleUndoStack.length > 0 && <motion.button key="undo" type="button" className="button secondary rule-template-action" onClick={undoRuleDraft} disabled={busy} initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -3 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}><ArrowCounterClockwise size={16} /><span>撤销上次切换</span></motion.button>}
                      </AnimatePresence>
                      <button type="button" className="button secondary rule-template-action" onClick={() => { const balanced = templates.find((template) => template.template_id === "balanced"); if (balanced) void applyTemplate(balanced); }} disabled={busy}><RefreshCw size={16} /><span>恢复日常平衡草稿</span></button>
                    </div>
                  </div>
                  <div className="rule-template-list" aria-label="可选规则模板">
                    {templates.length ? templates.map((template) => {
                      const selected = draftTemplate?.template_id === template.template_id;
                      const saved = activeTemplate?.template_id === template.template_id;
                      const state = selected ? (rulesDirty ? "当前草稿" : "当前已保存") : saved ? "已保存来源" : "点击套用";
                      return (
                        <button key={template.template_id} type="button" className={selected ? "rule-template-option active" : "rule-template-option"} onClick={() => void applyTemplate(template)} disabled={busy} title={`套用${template.template_name}到当前草稿`} aria-pressed={selected}>
                          <span className="rule-template-option-head">
                            <strong>{template.template_name}</strong>
                            <AnimatePresence initial={false}>
                              {selected && <motion.span key="check" className="rule-template-check" aria-hidden="true" initial={{ opacity: 0, scale: 0.55 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0, scale: 0.7 }} transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}><CheckCircle size={17} weight="fill" /></motion.span>}
                            </AnimatePresence>
                          </span>
                          <span className="rule-template-option-desc">{template.description}</span>
                          <span className="rule-template-option-fit">{template.suitable_for.slice(0, 2).join(" · ")}</span>
                          <span className="rule-template-option-state">{state}</span>
                        </button>
                      );
                    }) : <div className="quiet-empty compact">暂无可用规则模板</div>}
                  </div>
                  <div className="rule-draft-status" aria-live="polite">
                    <div className="rule-draft-pair">
                      <span className="rule-draft-pill"><span>当前已保存</span><strong>{activeTemplate?.template_name || "自定义规则"}</strong></span>
                      <AnimatePresence initial={false}>
                        {rulesDirty && (
                          <motion.span key="draft-pair" className="rule-draft-change" initial={{ opacity: 0, x: -5 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -4 }} transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}>
                            <ArrowRight size={14} aria-hidden="true" />
                            <span className="rule-draft-pill draft"><span>待保存草稿</span><strong>{draftTemplate?.template_name || "自定义规则"}</strong></span>
                          </motion.span>
                        )}
                      </AnimatePresence>
                    </div>
                    <p className="rule-draft-hint">{ruleDraftNotice || draftTemplate?.description || "可展开下方优先层细调；自定义后不再属于某个模板。"}</p>
                    {draftTemplate && <em className="rule-draft-risk">{draftTemplate.risk_note}</em>}
                  </div>
                </section>
                <RulePriorityWorkbench rows={rows} setRows={updateRuleRows} layers={priorityLayers} weightOptions={weightOptions} />
                <p className="rule-related-note">
                  <CalendarDays size={15} />
                  <span>节假日与调休工作日、岗位与 CPD 属于排班输入，在「基础配置」中维护。</span>
                  {onNavigate && <button type="button" className="button quiet rule-related-link" onClick={() => onNavigate("positionCpd")}>前往基础配置</button>}
                </p>
              </motion.section>
            )}

            {activeSettingsSection === "generation" && (
              <motion.section key="generation" id="settings-generation-panel" className="settings-active-surface" custom={settingsSectionDirection} variants={settingsSurfaceVariants} initial="enter" animate="active" exit="exit" transition={settingsSurfaceTransition}>
                <Panel className="display-preferences-panel" title="排班生成偏好" description="只影响之后发起的生成；已有班表、历史版本和正在运行的任务都不会改变。" icon={Sparkles}>
                  <div className="settings-display-options settings-generation-options">
                    <fieldset className="setting-block" aria-label="电脑资源">
                      <legend>电脑资源</legend>
                      <p className="setting-block-hint">用于自动排班和多方案生成；推荐适合日常使用，优先完成会占用更多电脑资源。</p>
                      <div className="format-options generation-resource-options">
                        {schedulePerformanceProfiles.map((profile) => (
                          <label key={profile.value} className={generationDraft.performance_profile === profile.value ? "format-option active" : "format-option"}>
                            <input
                              type="radio"
                              name="generation-performance-profile"
                              value={profile.value}
                              checked={generationDraft.performance_profile === profile.value}
                              onChange={() => setGenerationDraft((current) => ({ ...current, performance_profile: profile.value }))}
                            />
                            <span className="format-option-copy"><span>{profile.label}</span><small>{profile.description}</small></span>
                          </label>
                        ))}
                      </div>
                    </fieldset>
                    <fieldset className="setting-block" aria-label="人员安排">
                      <legend>人员安排</legend>
                      <p className="setting-block-hint">生成方案时用人偏紧，还是预留更多替补应对变化。</p>
                      <div className="format-options">
                        {staffingStrategies.map((strategy) => (
                          <label key={strategy.value} className={generationDraft.staffing_strategy === strategy.value ? "format-option active" : "format-option"}>
                            <input
                              type="radio"
                              name="generation-staffing-strategy"
                              value={strategy.value}
                              checked={generationDraft.staffing_strategy === strategy.value}
                              onChange={() => setGenerationDraft((current) => ({ ...current, staffing_strategy: strategy.value }))}
                            />
                            <span className="format-option-copy"><span>{strategy.label}</span><small>{strategy.description}</small></span>
                          </label>
                        ))}
                      </div>
                    </fieldset>
                  </div>
                  <p className="settings-generation-note">
                    <Info size={15} aria-hidden="true" />
                    <span>保存后，班表页的「生成多个方案」「直接生成」会按这里的偏好运行；已有班表和正在运行的任务不受影响。</span>
                  </p>
                </Panel>
              </motion.section>
            )}
          </AnimatePresence>
        </div>
      </section>
      {settingsBackupPreview && (
        <SettingsBackupDialog
          open={settingsBackupDialogOpen}
          path={settingsBackupPath}
          preview={settingsBackupPreview}
          busy={settingsBackupApplying}
          error={settingsBackupError}
          restoreFocus={settingsBackupRestoreFocus}
          returnFocusTo={settingsBackupTriggerRef.current}
          onConfirm={() => void applySettingsBackup()}
          onClose={() => {
            if (!settingsBackupApplying) {
              setSettingsBackupRestoreFocus(true);
              setSettingsBackupDialogOpen(false);
            }
          }}
          onExitComplete={() => {
            if (settingsBackupDialogOpen) return;
            setSettingsBackupPreview(null);
            setSettingsBackupPath("");
            setSettingsBackupError("");
          }}
        />
      )}
      <BusyOverlay show={busy || settingsBackupPicking} label={settingsBackupPicking ? "读取设置备份" : "同步规则配置"} active={isActive} />
    </section>
  );
}
