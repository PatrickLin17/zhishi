import { AnimatePresence, motion, usePresence } from "motion/react";
import { Warning as AlertTriangle, Briefcase as BriefcaseBusiness, ClockCounterClockwise, FileArrowUp as FileOutput, Gauge, SquaresFour as LayoutDashboard, ListChecks, GearSix as SettingsIcon, ShieldCheck, Sparkle as Sparkles, Table as Table2, Users, LockKey as LockKeyhole, type Icon as PhosphorIcon } from "@phosphor-icons/react";
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { scheduler } from "./api";
import { DEFAULT_SETTINGS, emptyOverview } from "./constants";
import { CurrentCycleProvider, DateFormatContext, EmployeeLabelFieldsContext, LeaveGuardProvider, useCurrentCycle, useLeaveGuard } from "./contexts";
import type { Cycle, Notify, Overview, ScheduleHandoff, ToastTone, UiSettings } from "./types";
import { BusyOverlay } from "./components/feedback/BusyOverlay";
import { Toast } from "./components/feedback/Toast";
import { CycleNavigator } from "./components/layout/CycleNavigator";
import { WorkspaceTabs } from "./components/layout/WorkspaceTabs";
import { WorkspaceHelp } from "./components/layout/WorkspaceHelp";
import { CycleRequired } from "./components/layout/CycleStart";
import { notifyFailure } from "./utils/errors";
import { OverviewPage, type OverviewPageSession } from "./pages/OverviewPage";
import { EmployeePage } from "./pages/EmployeePage";
import { PositionCpdPage, POSITION_EDITOR_DIRTY_ID } from "./pages/PositionCpdPage";
import { SettingsPage } from "./pages/SettingsPage";
import { CycleDemandPage } from "./pages/CycleDemandPage";
import { SchedulePage, type SchedulePageSession } from "./pages/SchedulePage";
import { FairnessPage, type FairnessPageSession } from "./pages/FairnessPage";
import { ConflictsPage } from "./pages/ConflictsPage";
import { AttendancePage } from "./pages/AttendancePage";
import { ExportPage } from "./pages/ExportPage";
import { DutyRosterPage } from "./pages/DutyRosterPage";
import { applyThemePreference, readThemePreference, type ThemePreference } from "./theme";
import { PAGE_KEYS, pageDocumentTitle, pageName, WORKSPACES, workspaceForView, type ViewKey, type WorkspaceKey } from "./pageRegistry";

const RetainedPositionCpdPage = memo(PositionCpdPage);
const RetainedEmployeePage = memo(EmployeePage);
const RetainedSettingsPage = memo(SettingsPage);
const RetainedCycleDemandPage = memo(CycleDemandPage);
const RetainedDutyRosterPage = memo(DutyRosterPage);

const RETAINED_VIEW_KEYS = ["positionCpd", "employees", "settings", "cycleDemand", "dutyRoster"] as const;
type RetainedViewKey = typeof RETAINED_VIEW_KEYS[number];

const RETAINED_DRAFT_IDS = [
  POSITION_EDITOR_DIRTY_ID,
  "employee-editor",
  "settings-display",
  "settings-rules",
  "settings-generation",
  "cycle-demand-new-cycle",
  "cycle-demand-demand",
  "duty-roster-rules",
];

const RETAINED_DRAFT_IDS_BY_VIEW: Record<RetainedViewKey, string[]> = {
  positionCpd: [POSITION_EDITOR_DIRTY_ID],
  employees: ["employee-editor"],
  settings: ["settings-display", "settings-rules", "settings-generation"],
  cycleDemand: ["cycle-demand-new-cycle", "cycle-demand-demand"],
  dutyRoster: ["duty-roster-rules"],
};

function isRetainedView(view: ViewKey): view is RetainedViewKey {
  return (RETAINED_VIEW_KEYS as readonly ViewKey[]).includes(view);
}


const PAGE_ICONS: Record<ViewKey, PhosphorIcon> = {
  overview: LayoutDashboard,
  cycleDemand: ListChecks,
  schedule: Table2,
  dutyRoster: LockKeyhole,
  exports: FileOutput,
  conflicts: AlertTriangle,
  fairness: Gauge,
  attendance: ClockCounterClockwise,
  positionCpd: BriefcaseBusiness,
  employees: Users,
  settings: SettingsIcon,
};

const WORKSPACE_ICONS: Record<WorkspaceKey, PhosphorIcon> = {
  overview: LayoutDashboard,
  schedule: Table2,
  dutyRoster: LockKeyhole,
  checks: ShieldCheck,
  baseData: BriefcaseBusiness,
};

const navSections = (() => {
  const groups = new Map<string, Array<{ key: WorkspaceKey; label: string; icon: PhosphorIcon; pages: readonly ViewKey[] }>>();
  WORKSPACES.forEach((workspace) => {
    const item = { key: workspace.key, label: workspace.label, icon: WORKSPACE_ICONS[workspace.key], pages: workspace.pages };
    groups.set(workspace.section, [...(groups.get(workspace.section) || []), item]);
  });
  return [...groups.entries()].map(([title, items]) => ({ title, items }));
})();

const settingsItem = { key: "settings" as const, label: pageName("settings"), icon: PAGE_ICONS.settings };
const PAGE_EXIT_DURATION_MS = 180;

function ownsPageScrollRestoration(view: ViewKey): boolean {
  return view === "overview" || view === "schedule";
}

function EphemeralPageTransition({ view, children }: { view: ViewKey; children: ReactNode }) {
  const [isPresent, safeToRemove] = usePresence();
  useEffect(() => {
    if (isPresent) return undefined;
    const timer = window.setTimeout(safeToRemove, PAGE_EXIT_DURATION_MS);
    return () => window.clearTimeout(timer);
  }, [isPresent, safeToRemove]);
  return (
    <div
      className={isPresent ? "page-transition page-enter" : "page-transition page-exit"}
      data-view={view}
      aria-hidden={!isPresent}
      inert={!isPresent}
    >
      {children}
    </div>
  );
}

type ToastState = {
  id: number;
  message: string;
  tone: ToastTone;
};

function AppShell({
  overview,
  settings,
  theme,
  logoUrl,
  busy,
  toast,
  setSettings,
  onThemeChange,
  setToast,
  clearToast,
  refresh,
  refreshWithToast,
}: {
  overview: Overview;
  settings: UiSettings;
  theme: ThemePreference;
  logoUrl: string;
  busy: boolean;
  toast: ToastState | null;
  setSettings: (settings: UiSettings) => void;
  onThemeChange: (theme: ThemePreference, trigger?: HTMLElement | null) => void;
  setToast: Notify;
  clearToast: (toastId: number) => void;
  refresh: () => Promise<void>;
  refreshWithToast: () => void;
}) {
  const [active, setActive] = useState<ViewKey>("overview");
  const [selectedView, setSelectedView] = useState<ViewKey>("overview");
  const [entryView, setEntryView] = useState<ViewKey | null>("overview");
  const [exitingView, setExitingView] = useState<ViewKey | null>(null);
  const [pageContentReady, setPageContentReady] = useState(true);
  const [pageScrolled, setPageScrolled] = useState(false);
  const pageScrollPositionsRef = useRef(new Map<ViewKey, number>());
  const pageExitTimerRef = useRef<number | null>(null);
  const pageActivationFrameRef = useRef<number | null>(null);
  const pageActivationSettleFrameRef = useRef<number | null>(null);
  const [scheduleSession, setScheduleSession] = useState<SchedulePageSession | null>(null);
  const [overviewSession, setOverviewSession] = useState<OverviewPageSession | null>(null);
  const [scheduleHandoff, setScheduleHandoff] = useState<ScheduleHandoff | null>(null);
  const [scheduleHasOverviewReturn, setScheduleHasOverviewReturn] = useState(false);
  const [fairnessSession, setFairnessSession] = useState<FairnessPageSession | null>(null);
  const [visitedRetainedViews, setVisitedRetainedViews] = useState<Set<RetainedViewKey>>(() => new Set());
  const [positionImportRevision, setPositionImportRevision] = useState(0);
  const handleEmployeeImport = useCallback(() => setPositionImportRevision((revision) => revision + 1), []);
  const sidebarNavRef = useRef<HTMLElement | null>(null);
  const navItemRefs = useRef(new Map<string, HTMLButtonElement>());
  const [navIndicator, setNavIndicator] = useState<{ x: number; y: number; width: number; height: number } | null>(null);
  const { confirmLeave, getDirtyLabels } = useLeaveGuard();
  const { currentCycle, cycles } = useCurrentCycle();
  const cycleDataReady = overview !== emptyOverview;
  const noCycles = cycleDataReady && !cycles.length;
  const needsCycle = cycleDataReady && !currentCycle;
  const cyclePicker = useRef<HTMLDivElement>(null);
  const allItems = useMemo(() => PAGE_KEYS.map((key) => ({ key, label: pageName(key) })), []);
  const selectedNavKey = selectedView === "settings" ? "settings" : workspaceForView(selectedView);
  const currentWorkspace = active === "settings" ? null : WORKSPACES.find((workspace) => workspace.key === workspaceForView(active));
  const hasCycleNavigator = cycleDataReady && cycles.length > 0;
  const showTopBar = hasCycleNavigator || Boolean(currentWorkspace && currentWorkspace.pages.length > 1);

  useEffect(() => {
    document.title = pageDocumentTitle(active);
  }, [active]);

  const deferPageContentActivation = useCallback(() => {
    if (pageActivationFrameRef.current !== null) window.cancelAnimationFrame(pageActivationFrameRef.current);
    if (pageActivationSettleFrameRef.current !== null) window.cancelAnimationFrame(pageActivationSettleFrameRef.current);
    setPageContentReady(false);
    pageActivationFrameRef.current = window.requestAnimationFrame(() => {
      pageActivationFrameRef.current = null;
      pageActivationSettleFrameRef.current = window.requestAnimationFrame(() => {
        pageActivationSettleFrameRef.current = null;
        setPageContentReady(true);
      });
    });
  }, []);

  const navigate = useCallback((next: ViewKey, handoff?: ScheduleHandoff): boolean => {
    if (next === active && !handoff) return true;
    if (pageExitTimerRef.current !== null) {
      window.clearTimeout(pageExitTimerRef.current);
      pageExitTimerRef.current = null;
    }
    const label = allItems.find((item) => item.key === next)?.label || "其他页面";
    if (!confirmLeave(`切换到“${label}”`, RETAINED_DRAFT_IDS)) return false;
    if (toast) clearToast(toast.id);
    flushSync(() => setSelectedView(next));
    const activePage = document.querySelector<HTMLElement>(`[data-view="${active}"] .page`);
    if (activePage && !ownsPageScrollRestoration(active)) pageScrollPositionsRef.current.set(active, activePage.scrollTop);
    if (isRetainedView(active)) {
      const draftLabels = getDirtyLabels(RETAINED_DRAFT_IDS_BY_VIEW[active]);
      if (draftLabels.length) {
        setToast(`${draftLabels.join("、")}有未保存草稿，已保留，可返回继续编辑或还原。`, "info");
      }
    }
    if (isRetainedView(next)) {
      setVisitedRetainedViews((current) => current.has(next) ? current : new Set([...current, next]));
    }
    if (handoff) {
      setScheduleHandoff(handoff);
    }
    if (next === "schedule") setScheduleHasOverviewReturn(active === "overview");
    deferPageContentActivation();
    setEntryView(next);
    setActive(next);
    if (isRetainedView(active)) {
      setExitingView(active);
      pageExitTimerRef.current = window.setTimeout(() => {
        setExitingView(null);
        pageExitTimerRef.current = null;
      }, PAGE_EXIT_DURATION_MS);
    } else {
      setExitingView(null);
    }
    return true;
  }, [active, allItems, clearToast, confirmLeave, deferPageContentActivation, getDirtyLabels, setToast, toast]);
  const goToSchedule = useCallback(() => navigate("schedule"), [navigate]);
  const goToCycles = useCallback(() => navigate("cycleDemand"), [navigate]);
  const openWorkspace = useCallback((key: WorkspaceKey) => {
    if (key === "overview") {
      navigate("overview");
      return;
    }
    if (key === "dutyRoster") {
      navigate("dutyRoster");
      return;
    }
    if (key === "checks") {
      if (workspaceForView(active) !== "checks") navigate("conflicts");
      return;
    }
    if (key === "baseData") {
      if (workspaceForView(active) !== "baseData") navigate("positionCpd");
      return;
    }
    if (workspaceForView(active) !== "schedule") navigate(needsCycle || noCycles ? "cycleDemand" : "schedule");
  }, [active, navigate, needsCycle, noCycles]);
  const selectOrCreateCycle = () => {
    if (noCycles) return goToCycles();
    const trigger = cyclePicker.current?.querySelector<HTMLButtonElement>(".cycle-current");
    trigger?.focus();
    trigger?.click();
  };

  useEffect(() => () => {
    if (pageExitTimerRef.current !== null) window.clearTimeout(pageExitTimerRef.current);
    if (pageActivationFrameRef.current !== null) window.cancelAnimationFrame(pageActivationFrameRef.current);
    if (pageActivationSettleFrameRef.current !== null) window.cancelAnimationFrame(pageActivationSettleFrameRef.current);
  }, []);

  useEffect(() => {
    if (!pageContentReady) return undefined;
    // Content sliding under the top bar earns it a hairline shadow, the way a
    // macOS toolbar separates itself from a scrolled view.
    const scrollSurface = document.querySelector<HTMLElement>(`[data-view="${active}"] .page`);
    let scrollFrame = 0;
    const measureScroll = () => {
      scrollFrame = 0;
      const scrolled = (scrollSurface?.scrollTop ?? 0) > 6;
      setPageScrolled((current) => (current === scrolled ? current : scrolled));
    };
    const scheduleScrollMeasure = () => {
      if (!scrollFrame) scrollFrame = window.requestAnimationFrame(measureScroll);
    };
    scrollSurface?.addEventListener("scroll", scheduleScrollMeasure, { passive: true });
    measureScroll();
    let observer: ResizeObserver | null = null;
    let stopTimer: number | null = null;
    const frame = window.requestAnimationFrame(() => {
      const activePage = document.querySelector<HTMLElement>(`[data-view="${active}"] .page`);
      if (!activePage) return;
      activePage.querySelector<HTMLElement>(".page-title")?.focus({ preventScroll: true });
      if (ownsPageScrollRestoration(active)) return;
      const targetScrollTop = pageScrollPositionsRef.current.get(active) ?? 0;
      const restoreScrollAnchor = () => {
        activePage.scrollTop = targetScrollTop;
        if (Math.abs(activePage.scrollTop - targetScrollTop) <= 1) {
          observer?.disconnect();
          observer = null;
          if (stopTimer !== null) {
            window.clearTimeout(stopTimer);
            stopTimer = null;
          }
        }
      };
      restoreScrollAnchor();
      if (Math.abs(activePage.scrollTop - targetScrollTop) > 1) {
        observer = new ResizeObserver(restoreScrollAnchor);
        observer.observe(activePage);
        stopTimer = window.setTimeout(() => {
          observer?.disconnect();
          observer = null;
          stopTimer = null;
        }, 1200);
      }
    });
    return () => {
      scrollSurface?.removeEventListener("scroll", scheduleScrollMeasure);
      if (scrollFrame) window.cancelAnimationFrame(scrollFrame);
      window.cancelAnimationFrame(frame);
      observer?.disconnect();
      if (stopTimer !== null) window.clearTimeout(stopTimer);
    };
  }, [active, pageContentReady]);

  const updateNavIndicator = useCallback(() => {
    const nav = sidebarNavRef.current;
    const item = navItemRefs.current.get(selectedNavKey);
    if (!nav || !item) return;
    const navBounds = nav.getBoundingClientRect();
    const itemBounds = item.getBoundingClientRect();
    const next = {
      x: itemBounds.left - navBounds.left,
      y: itemBounds.top - navBounds.top,
      width: itemBounds.width,
      height: itemBounds.height,
    };
    setNavIndicator((current) => current && Math.abs(current.x - next.x) < 0.5 && Math.abs(current.y - next.y) < 0.5 && Math.abs(current.width - next.width) < 0.5 && Math.abs(current.height - next.height) < 0.5 ? current : next);
  }, [selectedNavKey]);

  useLayoutEffect(() => {
    updateNavIndicator();
    const nav = sidebarNavRef.current;
    if (!nav) return;
    const observer = new ResizeObserver(updateNavIndicator);
    observer.observe(nav);
    const groups = nav.querySelector<HTMLElement>(".nav-groups");
    groups?.addEventListener("scroll", updateNavIndicator, { passive: true });
    window.addEventListener("resize", updateNavIndicator);
    return () => {
      observer.disconnect();
      groups?.removeEventListener("scroll", updateNavIndicator);
      window.removeEventListener("resize", updateNavIndicator);
    };
  }, [updateNavIndicator]);

  const page = (() => {
    if (!pageContentReady) return null;
    if (isRetainedView(active)) return null;
    if (active === "overview") return <OverviewPage overview={overview} onRefresh={refreshWithToast} onNavigate={navigate} session={overviewSession} onSessionChange={setOverviewSession} />;
    if (needsCycle && active !== "exports") return <CycleRequired page={active} icon={PAGE_ICONS[active]} onStart={selectOrCreateCycle} canSelect={!noCycles} />;
    if (active === "schedule") return <SchedulePage onToast={setToast} onNavigate={(target) => navigate(target)} session={scheduleSession} onSessionChange={setScheduleSession} handoff={scheduleHandoff} onHandoffConsumed={() => setScheduleHandoff(null)} canReturnToOverview={scheduleHasOverviewReturn} onReturnToOverview={() => navigate("overview")} />;
    if (active === "fairness") return <FairnessPage onToast={setToast} session={fairnessSession} onSessionChange={setFairnessSession} />;
    if (active === "conflicts") return <ConflictsPage onToast={setToast} />;
    if (active === "attendance") return <AttendancePage onToast={setToast} />;
    return <ExportPage onToast={setToast} onGoToCycles={selectOrCreateCycle} onGoToSchedule={goToSchedule} />;
  })();

  const renderNavItem = (item: { key: WorkspaceKey; label: string; icon: PhosphorIcon; pages: readonly ViewKey[] }) => {
    const Icon = item.icon;
    const selected = item.key === selectedNavKey;
    return (
      <button
        key={item.key}
        data-nav={item.key}
        className={selected ? "nav-item active" : "nav-item"}
        ref={(node) => {
          if (node) navItemRefs.current.set(item.key, node);
          else navItemRefs.current.delete(item.key);
        }}
        onClick={() => openWorkspace(item.key)}
        aria-label={item.label}
        aria-current={selected ? "page" : undefined}
      >
        <span className="nav-item-content">
          <Icon size={17} />
          <span>{item.label}</span>
        </span>
      </button>
    );
  };

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-logo">{logoUrl ? <img src={logoUrl} alt="织时" /> : <Sparkles size={28} />}</div>
          <div>
            <strong>织时</strong>
            <span>本地排班</span>
          </div>
        </div>
        <nav ref={sidebarNavRef} className="sidebar-nav" aria-label="主导航">
          {navIndicator && (
            <motion.div
              aria-hidden="true"
              className="nav-selection-layer"
              initial={false}
              style={{ width: navIndicator.width, height: navIndicator.height }}
              animate={{ x: navIndicator.x, y: navIndicator.y, opacity: 1 }}
              transition={{ type: "spring", duration: 0.272, bounce: 0.08 }}
            />
          )}
          <div className="nav-groups">
            {navSections.map((section) => (
              <div key={section.title} className="nav-section" role="group" aria-label={section.title}>
                <span className="nav-title">{section.title}</span>
                {section.items.map(renderNavItem)}
              </div>
            ))}
          </div>
          <div className="nav-section nav-settings" role="group" aria-label="工具与设置">
            <WorkspaceHelp active={active} ready={overview !== emptyOverview && !busy && pageContentReady} hasCycles={cycles.length > 0} navigate={navigate} icons={PAGE_ICONS} />
            <button
              type="button"
              data-nav="settings"
              className={active === "settings" ? "nav-item active" : "nav-item"}
              ref={(node) => {
                if (node) navItemRefs.current.set("settings", node);
                else navItemRefs.current.delete("settings");
              }}
              onClick={() => navigate("settings")}
              aria-label={pageName("settings")}
              aria-current={active === "settings" ? "page" : undefined}
            >
              <span className="nav-item-content">
                <SettingsIcon size={17} />
                <span>{settingsItem.label}</span>
              </span>
            </button>
          </div>
        </nav>
      </aside>
      <main className={pageScrolled ? "content-shell is-page-scrolled" : "content-shell"} aria-busy={busy} aria-label={`${pageName(active)}页面`}>
        {showTopBar && (
          <div ref={cyclePicker} className="top-bar">
            <div id="app-page-notice-host" className="app-page-notice-host" aria-live="polite" />
            <WorkspaceTabs active={active} onNavigate={(view) => navigate(view)} />
            {hasCycleNavigator && <CycleNavigator onManage={goToCycles} />}
          </div>
        )}
        <AnimatePresence initial={false}>
          {page && <EphemeralPageTransition key={active} view={active}>{page}</EphemeralPageTransition>}
        </AnimatePresence>
        {visitedRetainedViews.has("positionCpd") && (
          <div className={`page-transition${entryView === "positionCpd" ? " page-enter" : ""}${exitingView === "positionCpd" ? " page-exit" : ""}`} data-view="positionCpd" hidden={(!pageContentReady || active !== "positionCpd") && exitingView !== "positionCpd"} aria-hidden={!pageContentReady || active !== "positionCpd"} inert={!pageContentReady || active !== "positionCpd"}>
            <RetainedPositionCpdPage onToast={setToast} isActive={pageContentReady && active === "positionCpd"} positionImportRevision={positionImportRevision} />
          </div>
        )}
        {visitedRetainedViews.has("employees") && (
          <div className={`page-transition${entryView === "employees" ? " page-enter" : ""}${exitingView === "employees" ? " page-exit" : ""}`} data-view="employees" hidden={(!pageContentReady || active !== "employees") && exitingView !== "employees"} aria-hidden={!pageContentReady || active !== "employees"} inert={!pageContentReady || active !== "employees"}>
            <RetainedEmployeePage onToast={setToast} isActive={pageContentReady && active === "employees"} onEmployeeImported={handleEmployeeImport} />
          </div>
        )}
        {visitedRetainedViews.has("settings") && (
          <div className={`page-transition${entryView === "settings" ? " page-enter" : ""}${exitingView === "settings" ? " page-exit" : ""}`} data-view="settings" hidden={(!pageContentReady || active !== "settings") && exitingView !== "settings"} aria-hidden={!pageContentReady || active !== "settings"} inert={!pageContentReady || active !== "settings"}>
            <RetainedSettingsPage settings={settings} theme={theme} onThemeChange={onThemeChange} onSettingsSaved={setSettings} onToast={setToast} onNavigate={navigate} isActive={pageContentReady && active === "settings"} />
          </div>
        )}
        {visitedRetainedViews.has("cycleDemand") && (
          <div className={`page-transition${entryView === "cycleDemand" ? " page-enter" : ""}${exitingView === "cycleDemand" ? " page-exit" : ""}`} data-view="cycleDemand" hidden={(!pageContentReady || active !== "cycleDemand") && exitingView !== "cycleDemand"} aria-hidden={!pageContentReady || active !== "cycleDemand"} inert={!pageContentReady || active !== "cycleDemand"}>
            <RetainedCycleDemandPage onRefresh={refresh} onToast={setToast} onGoSchedule={goToSchedule} isActive={pageContentReady && active === "cycleDemand"} />
          </div>
        )}
        {visitedRetainedViews.has("dutyRoster") && (
          <div className={`page-transition${entryView === "dutyRoster" ? " page-enter" : ""}${exitingView === "dutyRoster" ? " page-exit" : ""}`} data-view="dutyRoster" hidden={(!pageContentReady || active !== "dutyRoster") && exitingView !== "dutyRoster"} aria-hidden={!pageContentReady || active !== "dutyRoster"} inert={!pageContentReady || active !== "dutyRoster"}>
            {needsCycle
              ? <CycleRequired page="dutyRoster" icon={PAGE_ICONS.dutyRoster} onStart={selectOrCreateCycle} canSelect={!noCycles} />
              : <RetainedDutyRosterPage key={currentCycle?.id} onGoSchedule={goToSchedule} onToast={setToast} isActive={pageContentReady && active === "dutyRoster"} />}
          </div>
        )}
      </main>
      <BusyOverlay show={busy} label="连接本地服务" />
      <AnimatePresence mode="wait">
        {toast && <Toast key={toast.id} toastId={toast.id} message={toast.message} tone={toast.tone} onDone={clearToast} />}
      </AnimatePresence>
    </div>
  );
}

export default function App() {
  const [overview, setOverview] = useState<Overview>(emptyOverview);
  const [cycles, setCycles] = useState<Cycle[]>([]);
  const [settings, setSettings] = useState<UiSettings>(DEFAULT_SETTINGS);
  const [theme, setTheme] = useState<ThemePreference>(() => readThemePreference());
  const [logoUrl, setLogoUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const toastIdRef = useRef(0);
  const [toast, setToastState] = useState<ToastState | null>(null);
  const setToast = useCallback<Notify>((message, tone = "success") => {
    toastIdRef.current += 1;
    setToastState({ id: toastIdRef.current, message, tone });
  }, []);
  const clearToast = useCallback((toastId: number) => {
    setToastState((current) => current?.id === toastId ? null : current);
  }, []);
  const [ready, setReady] = useState(false);
  const changeTheme = useCallback((nextTheme: ThemePreference, trigger?: HTMLElement | null) => {
    applyThemePreference(nextTheme, trigger);
    setTheme(nextTheme);
  }, []);

  const refresh = useCallback(async () => {
    setBusy(true);
    try {
      const [overviewData, cycleData, config, uiSettings] = await Promise.all([
        scheduler.get<Overview>("/overview"),
        scheduler.get<Cycle[]>("/cycles"),
        scheduler.getConfig(),
        scheduler.get<UiSettings>("/settings"),
      ]);
      setOverview(overviewData);
      setCycles(cycleData);
      setSettings(uiSettings);
      setLogoUrl(config.logoUrl);
    } finally {
      setBusy(false);
      setReady(true);
    }
  }, []);

  const refreshWithToast = useCallback(() => {
    void refresh().catch((error) => notifyFailure(setToast, "刷新", error));
  }, [refresh]);

  useEffect(() => {
    refreshWithToast();
  }, [refreshWithToast]);

  return (
    <DateFormatContext.Provider value={settings.date_format}>
      <EmployeeLabelFieldsContext.Provider value={settings.employee_label_fields}>
      <LeaveGuardProvider>
        <CurrentCycleProvider cycles={cycles} overviewCycleId={overview.last_cycle_id} ready={ready} onNotice={setToast}>
          <AppShell
            overview={overview}
            settings={settings}
            theme={theme}
            logoUrl={logoUrl}
            busy={busy}
            toast={toast}
            setSettings={setSettings}
            onThemeChange={changeTheme}
            setToast={setToast}
            clearToast={clearToast}
            refresh={refresh}
            refreshWithToast={refreshWithToast}
          />
        </CurrentCycleProvider>
      </LeaveGuardProvider>
      </EmployeeLabelFieldsContext.Provider>
    </DateFormatContext.Provider>
  );
}
