import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { readExpandedRendererStyles } from "./renderer-style-source.mjs";

const repoRoot = resolve(import.meta.dirname, "..");
const styles = readExpandedRendererStyles(repoRoot).css;
const schedule = readFileSync(resolve(repoRoot, "renderer/pages/SchedulePage.tsx"), "utf8");
const attendance = readFileSync(resolve(repoRoot, "renderer/pages/AttendancePage.tsx"), "utf8");
const positionManagement = readFileSync(resolve(repoRoot, "renderer/pages/PositionCpdPage.tsx"), "utf8");
const timeSelect = readFileSync(resolve(repoRoot, "renderer/components/controls/TimeSelect.tsx"), "utf8");
const dutyRoster = readFileSync(resolve(repoRoot, "renderer/pages/DutyRosterPage.tsx"), "utf8");
const dutyRosterCellDialog = readFileSync(resolve(repoRoot, "renderer/components/duty/DutyRosterCellDialog.tsx"), "utf8");
const staffingComparison = readFileSync(resolve(repoRoot, "renderer/components/cycle/StaffingComparisonOverlay.tsx"), "utf8");
const scrollbar = readFileSync(resolve(repoRoot, "renderer/scrollbarOverlay.ts"), "utf8");
const architecture = readFileSync(resolve(repoRoot, "docs/ARCHITECTURE.md"), "utf8");
const electronMain = readFileSync(resolve(repoRoot, "electron/main.cjs"), "utf8");
const windowSize = readFileSync(resolve(repoRoot, "renderer/windowSize.ts"), "utf8");
const settingsPage = readFileSync(resolve(repoRoot, "renderer/pages/SettingsPage.tsx"), "utf8");
const rulesWorkbench = readFileSync(resolve(repoRoot, "renderer/components/settings/RuleControls.tsx"), "utf8");
const failures = [];

function requireMatch(name, source, pattern) {
  if (!pattern.test(source)) failures.push(`${name}: expected pattern ${pattern}`);
}

function forbidMatch(name, source, pattern) {
  if (pattern.test(source)) failures.push(`${name}: forbidden pattern ${pattern}`);
}

forbidMatch("scroll axes must be explicit", styles, /\boverflow\s*:\s*auto\s*;/);
requireMatch("page exposes horizontal regressions", styles, /\.page\s*\{[^}]*overflow-x:\s*auto;[^}]*overflow-y:\s*auto;/s);
requireMatch("matrix declares both scroll axes", styles, /\.table-shell\.matrix\s*\{[^}]*overflow-x:\s*auto;[^}]*overflow-y:\s*auto;/s);
requireMatch("menus declare vertical scrolling", styles, /\.glass-select-menu\s*\{[^}]*overflow-x:\s*hidden;[^}]*overflow-y:\s*auto;/s);
requireMatch("schedule workbench is a size container", styles, /\.schedule-workbench\s*\{[^}]*container-name:\s*schedule-workbench;[^}]*container-type:\s*inline-size;/s);
requireMatch("employee detail participates in layout", styles, /\.schedule-side-stack\.schedule-employee-detail\s*\{[^}]*position:\s*static;/s);
requireMatch("attendance table owns horizontal scrolling only", styles, /\.attendance-grid\s*\{[^}]*overflow-x:\s*auto;[^}]*\}/s);
forbidMatch("attendance table must not become a second vertical scroller", styles, /\.attendance-grid\s*\{[^}]*overflow-y:\s*(?:auto|scroll);/s);
requireMatch("staffing comparison owns one vertical scroller", styles, /\.staffing-comparison-scroll\s*\{[^}]*overflow-x:\s*hidden;[^}]*overflow-y:\s*auto;/s);
requireMatch("staffing results own horizontal scrolling only", styles, /\.staffing-results-horizontal\s*\{[^}]*overflow-x:\s*auto;[^}]*overflow-y:\s*hidden;/s);
requireMatch("staffing comparison shows the server conclusion", staffingComparison, /task\?\.overall_summary/);
requireMatch("staffing comparison stops polling in the background", staffingComparison, /document\.visibilityState !== "visible" \|\| !document\.hasFocus\(\)/);
requireMatch("staffing comparison has paired surface motion", staffingComparison, /className="staffing-comparison-surface"[\s\S]*initial=\{\{[^}]*opacity:[^}]*y:[^}]*\}\}[\s\S]*animate=\{\{[^}]*opacity:[^}]*y:[^}]*\}\}[\s\S]*exit=\{\{[^}]*opacity:[^}]*y:/);
requireMatch("attendance conclusion comes from the server contract", attendance, /report\?\.conclusion\.text/);
requireMatch("attendance uses one primary registration action", attendance, /primaryAction=\{<IconButton icon=\{Plus\} label="登记异常" primary/);
requireMatch("attendance details have paired enter and exit", attendance, /className="attendance-detail"[^>]*initial=\{\{[^}]*opacity:[^}]*y:[^}]*\}\}[^>]*animate=\{\{[^}]*opacity:[^}]*y:[^}]*\}\}[^>]*exit=\{\{[^}]*opacity:[^}]*y:/s);
requireMatch("duty roster exposes one generate action", dutyRoster, /plan\.base_version_id \? "重新生成值班表" : "生成值班表"/);
requireMatch("duty roster matrix owns both scroll axes", styles, /\.duty-roster-matrix-scroll\s*\{[^}]*overflow-x:\s*auto;[^}]*overflow-y:\s*auto;/s);
requireMatch("duty roster cells open the protected editor", dutyRoster, /className="duty-roster-cell-trigger"[\s\S]*setEditingCell/);
requireMatch("duty roster cell editor is modal", dutyRosterCellDialog, /role="dialog"[\s\S]*aria-modal="true"/);
requireMatch("duty roster cell editor has paired surface motion", dutyRosterCellDialog, /className="duty-roster-cell-dialog"[\s\S]*initial=\{\{[^}]*opacity:[^}]*y:[^}]*scale:[^}]*\}\}[\s\S]*animate=\{\{[^}]*opacity:[^}]*y:[^}]*scale:[^}]*\}\}[\s\S]*exit=\{\{[^}]*opacity:[^}]*y:[^}]*scale:/);
forbidMatch("duty roster matrix rows stay native", dutyRoster, /<motion\.tr/);
forbidMatch("employee clear is not a separate toolbar action", schedule, /label="清除员工筛选"/);
requireMatch("employee selector exposes the clear state", schedule, /placeholder=\{busy \? "正在读取员工" : "全部员工"\}/);
requireMatch("overlay checks computed overflow", scrollbar, /function scrollingAllowed[\s\S]*getComputedStyle/);
requireMatch("overlay reacts to size changes", scrollbar, /new ResizeObserver/);
requireMatch("overlay reacts to content replacement", scrollbar, /new MutationObserver/);
requireMatch("overlay stays inside the application layer", scrollbar, /closest<HTMLElement>\("\.content-shell, \.sidebar"\)/);
requireMatch("architecture records the scroll owner contract", architecture, /滚动责任与稳定几何/);
requireMatch("page header actions stay beside the title", styles, /\.page-actions\s*\{[^}]*flex-wrap:\s*nowrap;[^}]*white-space:\s*nowrap;/s);
forbidMatch("page header actions do not retain a stacked variant", styles, /\.page-header-stacked/);
requireMatch("dark button labels inherit their action foreground", styles, /:root\[data-theme="dark"\]\s+\.button\s*>\s*span\s*\{[^}]*color:\s*inherit;/s);
requireMatch("export helper copy does not recolor its button label", styles, /\.export-action-row\s*>\s*div\s*>\s*span\s*\{/);
requireMatch("Electron minimum width is the new desktop baseline", electronMain, /WINDOW_MIN_WIDTH = 1440/);
requireMatch("Electron minimum height is the new desktop baseline", electronMain, /WINDOW_MIN_HEIGHT = 900/);
requireMatch("standard window preset stays explicit", windowSize, /value: "1440x900", label: "1440 × 900", description: "标准窗口"/);
requireMatch("wide window preset stays explicit", windowSize, /value: "1920x1080", label: "1920 × 1080", description: "宽屏窗口"/);
requireMatch("invalid legacy window preferences fall back safely", windowSize, /setItem\(WINDOW_SIZE_STORAGE_KEY, WINDOW_SIZE_FALLBACK\)/);
requireMatch("architecture names the minimum supported desktop", architecture, /1440×900 是当前最小支持桌面规格/);
requireMatch("position management is one workbench with a configuration lane", styles, /\.position-cpd-workbench\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*780px\)\s*minmax\(0,\s*1fr\)/s);
requireMatch("position management keeps the holiday rules in their own rail", styles, /\.position-cpd-workbench > \.position-cpd-section-holidays\s*\{[^}]*border-left:\s*1px solid/s);
requireMatch("position management separates the stacked configuration bands", styles, /\.position-cpd-configuration-lane > \.position-cpd-section \+ \.position-cpd-section\s*\{[^}]*border-top:\s*1px solid/s);
requireMatch("shift table is trimmed so the lane can hold it", styles, /\.position-cpd-page \.master-data-shift-grid table\s*\{[^}]*min-width:\s*720px/s);
forbidMatch("position management no longer splits into two card columns", styles, /\.position-cpd-sections/);
forbidMatch("position management no longer caps the position band", styles, /min\(100%,\s*620px\)/);
requireMatch("shift start uses the shared hour and minute selector", positionManagement, /column\.key === "start_time"[\s\S]*<TimeSelect/);
requireMatch("shift end is a server preview rather than an editable authority", positionManagement, /column\.key === "end_time"[\s\S]*<TimeSelect[^>]*readOnly/);
requireMatch("time selector reuses GlassSelect for both parts", timeSelect, /<GlassSelect[\s\S]*<GlassSelect/);
forbidMatch("position management does not use free-form time inputs", positionManagement, /type="time"|type="text"[^>]*start_time/);

requireMatch("settings page keeps one readable content column", styles, /\.page\.settings-page > :where\([^)]*\.settings-workbench[^)]*\)\s*\{[^}]*max-width:\s*var\(--settings-content-width\)/s);
requireMatch("settings content column is capped for wide windows", styles, /--settings-content-width:\s*1180px/);
requireMatch("rule template options share one three-column row", styles, /\.rule-template-list\s*\{[^}]*grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\)/s);
requireMatch("rule cards separate copy from controls", styles, /\.rule-card\.has-controls\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)\s+minmax\(250px,\s*330px\)/s);
requireMatch("priority layers expose their rule names before expanding", rulesWorkbench, /rule-priority-chips[\s\S]*rule-chip/);
requireMatch("settings rules point to scheduling inputs kept elsewhere", settingsPage, /前往基础配置/);
forbidMatch("retired rule template cards stay deleted", styles, /\.rule-template-card/);
forbidMatch("retired rule group cards stay deleted", styles, /\.rule-group-card/);
forbidMatch("retired rule explainer stays deleted", styles, /\.rule-explainer/);

if (failures.length) {
  console.error("renderer layout contract failed:\n" + failures.map((failure) => `- ${failure}`).join("\n"));
  process.exit(1);
}

console.log("renderer layout contract passed");
