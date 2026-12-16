import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { PAGE_KEYS, PAGE_NAMES, WORKSPACES } from "../renderer/pageRegistry.ts";

const repoRoot = resolve(import.meta.dirname, "..");
const read = (path) => readFileSync(resolve(repoRoot, path), "utf8");

const expectedPages = {
  overview: ["首页", "renderer/pages/OverviewPage.tsx"],
  cycleDemand: ["周期与需求", "renderer/pages/CycleDemandPage.tsx"],
  schedule: ["班表", "renderer/pages/SchedulePage.tsx"],
  dutyRoster: ["值班表", "renderer/pages/DutyRosterPage.tsx"],
  exports: ["导出", "renderer/pages/ExportPage.tsx"],
  conflicts: ["冲突", "renderer/pages/ConflictsPage.tsx"],
  fairness: ["公平与欠休", "renderer/pages/FairnessPage.tsx"],
  attendance: ["出勤差异", "renderer/pages/AttendancePage.tsx"],
  positionCpd: ["基础配置", "renderer/pages/PositionCpdPage.tsx"],
  employees: ["人员管理", "renderer/pages/EmployeePage.tsx"],
  settings: ["设置", "renderer/pages/SettingsPage.tsx"],
};

assert.deepEqual([...PAGE_KEYS], Object.keys(expectedPages), "page registry must enumerate every real main route once");
assert.deepEqual(PAGE_NAMES, Object.fromEntries(Object.entries(expectedPages).map(([key, [name]]) => [key, name])), "canonical page names changed without updating the route contract");

for (const [page, [, file]] of Object.entries(expectedPages)) {
  const source = read(file);
  assert.match(source, new RegExp(`<PageHeader[\\s\\S]{0,260}?page="${page}"`), `${file} must identify its canonical PageHeader page`);
  assert.doesNotMatch(source, /<PageHeader\s+icon=\{[^}]+\}\s+title=/, `${file} must not hardcode the main page title`);
}

const app = read("renderer/App.tsx");
assert.deepEqual(WORKSPACES.map((workspace) => workspace.key), ["overview", "schedule", "dutyRoster", "checks", "baseData"], "the sidebar exposes five workspaces");
assert.deepEqual(WORKSPACES.find((workspace) => workspace.key === "schedule")?.pages, ["cycleDemand", "schedule", "exports"], "the schedule workspace keeps prepare, schedule and export together");
assert.deepEqual(WORKSPACES.find((workspace) => workspace.key === "checks")?.pages, ["conflicts", "fairness", "attendance"], "the checks workspace keeps conflicts, fairness and attendance together");
assert.deepEqual(WORKSPACES.find((workspace) => workspace.key === "baseData")?.pages, ["positionCpd", "employees"], "the base-data workspace keeps positions and people together");
assert.match(app, /WORKSPACES\.forEach[\s\S]*workspace\.section/, "main navigation groups come from the workspace registry");
assert.match(app, /<WorkspaceTabs active=\{active\}/, "workspace tabs render inside the shared top bar");
assert.match(app, /<CycleNavigator onManage=\{goToCycles\}/, "the shared top bar uses the cycle navigator instead of a plain dropdown");
assert.match(app, /document\.title = pageDocumentTitle\(active\)/, "document title must come from the active canonical page name");
assert.match(app, /aria-label=\{item\.label\}/, "workspace navigation accessible names must use the visible workspace label");
assert.match(app, /aria-label=\{`\$\{pageName\(active\)\}页面`\}/, "main content accessible name must use the canonical page name");
assert.match(app, /if \(toast\) clearToast\(toast\.id\);/, "transient feedback must be cleared after confirmed navigation");
assert.doesNotMatch(app, /label:\s*"(?:概览|人员|人员管理|导出班表)"/, "main navigation must not restore drifted route labels");
const cycleNavigator = read("renderer/components/layout/CycleNavigator.tsx");
assert.match(cycleNavigator, /上一期：/, "the cycle navigator exposes a previous-cycle action");
assert.match(cycleNavigator, /下一期：/, "the cycle navigator exposes a next-cycle action");
assert.match(cycleNavigator, /搜索周期名称、年份或日期/, "the cycle navigator offers search for long-running projects");
assert.match(cycleNavigator, /role="option"[\s\S]*当前周期/, "the cycle list marks the active cycle");

const schedule = read("renderer/pages/SchedulePage.tsx");
assert.match(schedule, /returnToPageLabel\("overview", "原位置"\)/, "return target must use the canonical page name");

const importButton = read("renderer/components/controls/ImportButton.tsx");
assert.match(importButton, /ImportLifecycleStatus = "idle" \| "dismissed"/, "passive import dismissal needs a distinct lifecycle status");
assert.doesNotMatch(importButton, /"cancelled"|已取消|已关闭预检|import-inline-result/, "passive import actions must not create cancellation result copy");
assert.match(importButton, /onStatusChange\?\.\("dismissed"\)/, "file-picker and preflight dismissal must map to dismissed");
assert.match(importButton, /if \(!onStatusChange\) \(onError \?\? onImported\)/, "a parent lifecycle owner must receive one failure surface only");
assert.match(importButton, /restoreFocus=\{restoreDialogFocus\}/, "preflight dismissal must explicitly control focus restoration");

const forecastImport = read("renderer/components/controls/ForecastImportDialog.tsx");
assert.match(forecastImport, /ForecastImportLifecycleStatus = "idle" \| "dismissed"/, "forecast dismissal needs a distinct lifecycle status");
assert.doesNotMatch(forecastImport, /"cancelled"|已取消预测导入|已取消：未选择文件/, "forecast file-picker dismissal must not create cancellation result copy");
assert.match(forecastImport, /<AnimatePresence onExitComplete=\{onClose\}>[\s\S]*exit=\{\{ opacity: 0, y: 8, scale: 0\.985 \}\}/, "forecast dialog must finish its paired exit before unmounting");
assert.match(forecastImport, /setRestoreFocus\(false\);[\s\S]*setVisible\(false\);/, "navigation dismissal must not restore focus into the hidden page");

const cycleDemand = read("renderer/pages/CycleDemandPage.tsx");
assert.match(cycleDemand, /if \(status === "dismissed"\)[\s\S]*delete next\[key\]/, "passive dismissal must remove temporary import state");
assert.match(cycleDemand, /if \(status !== "failed"\) return;[\s\S]*tone: "error"/, "only unresolved import failures may become persistent operation feedback");
assert.doesNotMatch(cycleDemand, /tone: "success",\s*title: "(?:旧周期人数已停用|预测修正已保存|标准模板已生成)"/, "successful operations must use the shared auto-dismiss feedback");
assert.match(cycleDemand, /aria-label="关闭操作错误"/, "persistent operation errors need a close action");

const exportPage = read("renderer/pages/ExportPage.tsx");
assert.doesNotMatch(exportPage, /lastResult|setLastResult|notifyFailure\(onToast/, "export must not duplicate success or failure feedback");
assert.match(exportPage, /if \(!path\) return;/, "canceling the save picker must remain silent");
assert.match(exportPage, /onToast\(message\)/, "successful export must use shared auto-dismiss feedback");
assert.match(exportPage, /setLastError\(failureMessage\(action, error\)\)/, "blocking export failure must remain beside the retry action");

const fairnessPage = read("renderer/pages/FairnessPage.tsx");
assert.match(fairnessPage, /if \(!path\) return;/, "canceling the fairness export picker must remain silent");
assert.doesNotMatch(fairnessPage, /已取消导出|setLastResult/, "fairness export success and dismissal must not leave persistent result copy");
assert.match(fairnessPage, /setActionError\(failureMessage\("导出公平账本"/, "fairness export failure must remain inline beside its retry action");

const settings = read("renderer/pages/SettingsPage.tsx");
assert.match(settings, /if \(!path\) return;/, "canceling settings-backup selection must remain silent");
assert.match(settings, /setSettingsBackupRestoreFocus\(false\);[\s\S]*setSettingsBackupDialogOpen\(false\);/, "settings preview must retract on navigation without restoring stale focus");

const candidateBatch = read("renderer/components/schedule/CandidateBatchPanel.tsx");
const staffingComparison = read("renderer/components/cycle/StaffingComparisonOverlay.tsx");
const scheduleUtils = read("renderer/utils/schedulePage.ts");
assert.match(candidateBatch, /候选生成已取消/, "real candidate-task cancellation must remain visible");
assert.match(staffingComparison, /task\.status === "cancelled"/, "real staffing-task cancellation must remain visible");
assert.match(scheduleUtils, /job\.status === "cancelled"/, "real schedule-task cancellation must remain visible");

console.log(`navigation and feedback contract passed (${PAGE_KEYS.length} main routes)`);
