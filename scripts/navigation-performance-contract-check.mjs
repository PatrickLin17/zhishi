import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { readExpandedRendererStyles } from "./renderer-style-source.mjs";
import "./navigation-feedback-contract-check.mjs";

const repoRoot = resolve(import.meta.dirname, "..");
const read = (path) => readFileSync(resolve(repoRoot, path), "utf8");
const schedulePage = read("renderer/pages/SchedulePage.tsx");
const scheduleData = read("renderer/hooks/useSchedulePrimaryData.ts");
const cycleDemandPage = read("renderer/pages/CycleDemandPage.tsx");
const cycleDemandData = read("renderer/hooks/useCycleDemandData.ts");
const importButton = read("renderer/components/controls/ImportButton.tsx");
const cycleDemandWorkbench = cycleDemandPage.slice(cycleDemandPage.indexOf("export function CycleDemandPage"));
const sources = {
  app: read("renderer/App.tsx"),
  api: read("renderer/api.ts"),
  lifecycle: read("renderer/navigationLifecycle.ts"),
  schedule: [schedulePage, scheduleData].join("\n"),
  cycleDemand: [cycleDemandPage, cycleDemandData].join("\n"),
  positionCpd: read("renderer/pages/PositionCpdPage.tsx"),
  employees: read("renderer/pages/EmployeePage.tsx"),
  settings: read("renderer/pages/SettingsPage.tsx"),
  dutyRoster: read("renderer/pages/DutyRosterPage.tsx"),
  fairness: read("renderer/pages/FairnessPage.tsx"),
  matrixDisplayControl: read("renderer/components/controls/MatrixDisplayControl.tsx"),
  styles: readExpandedRendererStyles(repoRoot).css,
};

const checks = [];
function check(name, pass, detail) {
  checks.push({ name, pass: Boolean(pass), detail });
}

const navigateBody = sources.app.match(/const navigate = useCallback\(\(next: ViewKey[\s\S]*?\n  \}, \[[^\n]+\]\);/)?.[0] || "";
check("navigation-defers-heavy-mounts", navigateBody.includes("deferPageContentActivation();"), "all routes activate content after two animation frames");
check("exiting-page-is-inert", sources.app.includes("inert={!isPresent}"), "ephemeral exit surface cannot receive input or focus");
check("retained-pages-are-inert", (sources.app.match(/inert=\{!pageContentReady \|\| active !==/g) || []).length === 5, "all five retained page surfaces are inert while inactive");
check("retained-pages-skip-unrelated-renders", (sources.app.match(/const Retained\w+Page = memo\(/g) || []).length === 5, "all retained pages preserve state without rerendering when their props are unchanged");
check("retained-cycle-navigation-callback-is-stable", sources.app.includes('const goToSchedule = useCallback(() => navigate("schedule"), [navigate]);') && sources.app.includes("onGoSchedule={goToSchedule}"), "cycle demand memoization is not defeated by a new navigation callback");
check("navigation-selection-commits-before-page-work", sources.app.includes("flushSync(() => setSelectedView(next));") && sources.app.includes("const selected = item.key === selectedNavKey;"), "existing selected-state feedback commits before retained page exit and entry work");
check("workspace-tabs-keep-the-selected-nav-stable", sources.app.includes("const selectedNavKey = selectedView === \"settings\" ? \"settings\" : workspaceForView(selectedView);"), "sub-page tabs keep their parent workspace selected in the sidebar");
check("matrix-display-escape-is-window-scoped", sources.matrixDisplayControl.includes('window.addEventListener("keydown", handleWindowKeyDown, true);'), "Escape closes the portalled display menu even when focus is outside its subtree");
check("matrix-display-escape-listener-is-cleaned-up", sources.matrixDisplayControl.includes('return () => window.removeEventListener("keydown", handleWindowKeyDown, true);'), "the display menu leaves no global keyboard listener after close or unmount");
check("matrix-display-escape-restores-focus", sources.matrixDisplayControl.includes("closeMenu(true);") && sources.matrixDisplayControl.includes("triggerRef.current?.focus({ preventScroll: true })"), "Escape returns keyboard focus to the display-menu trigger");

check("concurrent-get-deduplication", sources.api.includes("const inFlightGets = new Map") && sources.api.includes("inFlightGets.get(route)"), "identical concurrent GET routes share one promise");
check("get-deduplication-expires", sources.api.includes(".finally(() =>") && sources.api.includes("inFlightGets.delete(route)"), "GET entries are removed immediately after settlement");
check("import-preflight-dialog-loads-lazily", importButton.includes('import("../feedback/ImportPreflightDialog")') && !importButton.includes('import { ImportPreflightDialog }'), "the antd-backed import dialog stays out of the initial renderer bundle");

check("entry-motion-aware-commit", sources.lifecycle.includes("waitForViewEntryMotion") && sources.lifecycle.includes("startTransition(apply)"), "heavy state commits wait only for existing page entry motion");
check("no-production-performance-sampler", !/(PerformanceObserver|setInterval|addEventListener|requestIdleCallback)/.test(sources.lifecycle), "lifecycle helper installs no sampler, timer, listener, or polling loop");
check("entry-motion-scope-is-fixed", sources.lifecycle.includes('new Set(["page-header-enter", "page-content-enter"])'), "only the two existing page entry animations delay heavy commits");

check("schedule-primary-data-gate", (sources.schedule.match(/if \(!primaryDataReady\) return;/g) || []).length >= 2, "view summary and preflight wait for primary schedule identity");
check("schedule-initial-load-is-single-owner", !sources.schedule.includes('refreshMatrix("读取班表")'), "initial schedule effect does not also trigger preflight refresh");
check("schedule-heavy-commit-is-deferred", sources.schedule.includes('commitViewData("schedule"'), "schedule bulk state is committed after entry motion");
check("schedule-primary-data-is-delegated", schedulePage.includes("useSchedulePrimaryData({") && !schedulePage.includes('scheduler.get<MatrixResponse>(matrixRoute)'), "schedule page delegates initial request ownership to its domain hook");
check("schedule-session-export-is-stable", schedulePage.includes('export type { SchedulePageSession } from "../utils/schedulePage";'), "existing SchedulePage session type import remains compatible");
check("cycle-initial-load-skips-shell-refresh", sources.cycleDemand.includes('refreshDemand("读取周期与需求", false, false)'), "initial cycle data load does not fan out through App refresh");
check("cycle-demand-data-is-delegated", cycleDemandWorkbench.includes("useCycleDemandData({ cycleId, isActive })") && !cycleDemandWorkbench.includes('scheduler.get<AnyRow[]>(`/demand/${cycleId}`)'), "cycle-demand page delegates initial request ownership to its domain hook");

for (const [name, source, view] of [
  ["cycle-demand", sources.cycleDemand, "cycleDemand"],
  ["position-cpd", sources.positionCpd, "positionCpd"],
  ["employees", sources.employees, "employees"],
  ["settings", sources.settings, "settings"],
  ["duty-roster", sources.dutyRoster, "dutyRoster"],
]) {
  check(`${name}-active-request-gate`, source.includes("useActiveRequestGate(isActive)"), `${name} invalidates late data while inactive`);
  check(`${name}-inactive-request-short-circuit`, /const load = useCallback\(async[^\{]*\{\s*if \(!isActive\) return/.test(source), `${name} does not start a refresh while inactive`);
  check(`${name}-motion-aware-commit`, source.includes(`commitViewData("${view}"`), `${name} commits initial data outside entry motion`);
}

check("position-listener-is-active-only", sources.positionCpd.includes("if (!isActive) return;") && sources.positionCpd.includes("window.addEventListener(\"pointerdown\""), "inactive position page removes its global pointer listener");
check("employee-listeners-are-active-only", sources.employees.includes("if (!isActive) {") && sources.employees.includes("window.addEventListener(\"pointermove\""), "inactive employee page removes its global gesture listeners");
check("settings-observer-is-active-only", sources.settings.includes("if (!isActive) return;") && sources.settings.includes("new ResizeObserver"), "inactive settings page disconnects resize observation");
check("fairness-exit-invalidates-requests", sources.fairness.includes("useIsPresent()") && (sources.fairness.match(/useActiveRequestGate\(isPresent\)/g) || []).length === 2, "fairness overview and employee detail generations expire when page exit begins");
check("fairness-exit-skips-late-detail", sources.fairness.includes("if (!isPresentRef.current) return;") && sources.fairness.includes("if (!isOverviewRequestCurrent(generation)) return;"), "fairness exit cannot start an employee detail request after overview settles");

for (const [name, value] of [
  ["page-header-duration", "--motion-page-header: 263ms;"],
  ["page-content-duration", "--motion-page-content: 250ms;"],
  ["page-exit-duration", "--motion-page-exit: 180ms;"],
  ["page-content-delay", "--motion-page-content-delay: 42ms;"],
  ["page-motion-easing", "--motion-ease: cubic-bezier(0.16, 1, 0.3, 1);"],
  ["page-exit-easing", "--motion-switch-ease: cubic-bezier(0.32, 0.72, 0, 1);"],
]) check(name, sources.styles.includes(value), value);
check("paired-page-exit-motion", sources.styles.includes("@keyframes page-header-exit") && sources.styles.includes("@keyframes page-content-exit"), "header and content retain paired exit motion");

const failures = checks.filter((item) => !item.pass);
const report = {
  schema_version: 1,
  check: "navigation-performance-contract",
  passed: failures.length === 0,
  summary: { total: checks.length, passed: checks.length - failures.length, failed: failures.length },
  checks,
};
console.log(JSON.stringify(report, null, 2));
if (failures.length) process.exitCode = 1;
