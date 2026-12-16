import assert from "node:assert/strict";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const server = await createServer({
  configFile: false,
  esbuild: { jsx: "automatic" },
  server: { middlewareMode: true, watch: null, hmr: false },
  optimizeDeps: { noDiscovery: true },
});
try {
  const { PAGE_KEYS, pageName, WORKSPACES } = await server.ssrLoadModule("/renderer/pageRegistry.ts");
  const { introduction, setupIntroduction, tourFor, matchesTask, tasks, pageSteps } = await server.ssrLoadModule("/renderer/components/layout/workspaceGuide.ts");

  assert.deepEqual(WORKSPACES.map((workspace) => workspace.key), ["overview", "schedule", "dutyRoster", "checks", "baseData"]);
  assert.deepEqual(WORKSPACES.find((workspace) => workspace.key === "schedule").pages, ["cycleDemand", "schedule", "exports"]);
  assert.deepEqual(WORKSPACES.find((workspace) => workspace.key === "checks").pages, ["conflicts", "fairness", "attendance"]);
  assert.deepEqual(WORKSPACES.find((workspace) => workspace.key === "baseData").pages, ["positionCpd", "employees"]);

  for (const key of PAGE_KEYS) {
    assert.ok(tasks[key], key);
    assert.ok(matchesTask(key, pageName(key)), key);
  }

  const fullTour = tourFor(true);
  const setupTour = tourFor(false);
  assert.equal(fullTour, introduction);
  assert.equal(setupTour, setupIntroduction);
  assert.ok(setupTour.length < fullTour.length, "a fresh workspace uses the shorter setup tour");
  for (const [label, steps] of [["full", fullTour], ["setup", setupTour]]) {
    assert.equal(steps[0].kind, "welcome", `${label} tour opens with a welcome card`);
    assert.ok(steps[0].title && steps[0].detail);
    for (const step of steps) {
      assert.ok(step.title && step.detail, `${label} step copy`);
      if (step.view) assert.ok(PAGE_KEYS.includes(step.view), `${label} step view ${step.view}`);
      if (step.kind !== "welcome") assert.ok(step.targets?.length, `${label} focus step has a target list`);
    }
  }
  assert.ok(fullTour.some((step) => step.view === "cycleDemand" && step.targets.includes(".cycle-import-requests")), "the tour points at the demand import entry");
  assert.ok(fullTour.some((step) => step.view === "schedule" && step.targets.includes(".schedule-matrix-toolbar")), "the tour explains the schedule matrix");
  assert.ok(fullTour.some((step) => step.view === "dutyRoster"), "the tour covers duty roster");
  assert.ok(setupTour.some((step) => step.view === "positionCpd"), "the setup tour starts from positions");
  const tourCopy = fullTour.map((step) => `${step.title} ${step.detail}`).join("\n");
  assert.ok(tourCopy.includes("调整班次") && tourCopy.includes("确认班表"), "the tour uses the direct shift editor and confirmation language");
  assert.ok(!tourCopy.includes("发布") && !tourCopy.includes("生成设置"), "the tour no longer speaks of publication or an in-page generation-settings panel");

  for (const [term, page] of [
    ["补休", "fairness"],
    [" 人员  cPd ", "employees"],
    ["专注看表", "schedule"],
    ["缺口", "dutyRoster"],
    ["导入需求", "cycleDemand"],
    ["版本", "schedule"],
    ["值班", "dutyRoster"],
    ["导出", "exports"],
    ["改班", "schedule"],
    ["确认班表", "schedule"],
    ["排班生成", "settings"],
    ["回执", "overview"],
  ]) {
    assert.ok(matchesTask(page, term), term);
  }
  assert.ok(PAGE_KEYS.every((key) => !matchesTask(key, "不存在的页面")));

  const { DutyTimeRange } = await server.ssrLoadModule("/renderer/components/duty/DutyTimeRange.tsx");
  for (const [start, end, duration, overnight] of [
    ["09:00", "12:00", "3 小时", false],
    ["11:45", "13:00", "1 小时 15 分钟", false],
    ["23:45", "00:15", "30 分钟", true],
    ["22:00", "00:00", "2 小时", true],
    ["08:00", "08:00", "24 小时", true],
  ]) {
    const html = renderToStaticMarkup(createElement(DutyTimeRange, { start, end, onStart() {}, onEnd() {} }));
    assert.ok(html.includes(duration), start + " - " + end);
    assert.equal(html.includes("次日"), overnight);
    assert.equal(html.match(/type="range"/g)?.length, 2);
    assert.equal(html.match(/type="time"/g)?.length, 2);
  }
  const { DutyRosterSlots } = await server.ssrLoadModule("/renderer/components/duty/DutyRosterSlots.tsx");
  const slot = { window_start: "09:00", window_end: "12:00", role_name: "接待", max_people_per_cell: 1,
    max_consecutive_days: 0, name_separator: " / ", eligible_positions: [], task_group_name: "上午接待" };
  const fields = renderToStaticMarkup(createElement(DutyRosterSlots, {
    index: 0, setIndex() {}, slots: [slot, { ...slot, task_group_name: "午间巡检" }], positions: [{ position_name: "客服" }], onChange() {},
  }));
  assert.ok(fields.includes("午间巡检") && fields.includes("上午接待"));
  assert.equal(fields.match(/class="duty-slot-form"/g)?.length, 1);
  assert.match(fields, /aria-pressed="true"[^>]*>[^]*全部岗位/);
  const other = renderToStaticMarkup(createElement(DutyRosterSlots, {
    index: 1, setIndex() {}, onChange() {}, positions: [{ position_name: "后勤" }],
    slots: [slot, { ...slot, task_group_name: "夜间交接", eligible_positions: ["客服"], window_start: "23:00", window_end: "02:00" }],
  }));
  assert.match(other, /aria-label="编辑值班职能 2"/);
  assert.ok(other.includes("次日") && other.includes("客服") && other.includes("后勤"));

  const { CellShiftEditor } = await server.ssrLoadModule("/renderer/components/schedule/CellShiftEditor.tsx");
  const shiftRows = [
    { id: 1, name: "早班", start_time: "08:00", end_time: "16:00", is_work_shift: "是", color_hex: "#73D13D" },
    { id: 2, name: "中班", start_time: "12:00", end_time: "20:00", is_work_shift: "是", color_hex: "#FFC53D" },
  ];
  const cell = { date: "2026-07-06", employeeId: 1, employeeLabel: "张晓 / E001", rawValue: "早班", shiftLabel: "早班",
    locked: false, relatedConflicts: [], requestBlockers: [], requestHints: [] };
  const editorProps = {
    cell, shifts: shiftRows, currentShiftId: 1, hints: [], conflictCount: 0, hardConflict: false, blockerCount: 0,
    targetShiftId: undefined, preview: null, loading: false, applying: false, error: "", locked: false, lockLoading: false,
    editDisabledReason: "", onChoose() {}, onApply() {}, onReset() {}, onUnlock() {},
  };
  const editor = renderToStaticMarkup(createElement(CellShiftEditor, editorProps));
  assert.ok(editor.includes("当前班次") && editor.includes("早班") && editor.includes("休息"), "the cell editor opens with the current shift and a rest option");
  assert.ok(!editor.includes("补班 / 换班登记"), "secondary adjustment requests are not mixed into the direct shift editor");
  const preview = { changed_cells: [{ new_position_name: "客服-在线" }], new_conflicts: [{ conflict_type: "S03", severity: "warning", message: "连续工作超限" }],
    resolved_conflicts: [], unchanged_conflicts: [], score_before: 70, score_after: 68, score_delta: -2, conflict_delta: {},
    fairness_delta: {}, request_satisfaction_delta: 0, rest_debt_delta: {}, warning_text: "评分下降 2 分。", write_guard: {} };
  const previewHtml = renderToStaticMarkup(createElement(CellShiftEditor, { ...editorProps, targetShiftId: 2, preview }));
  assert.ok(previewHtml.includes("将改为") && previewHtml.includes("中班") && previewHtml.includes("新增冲突 1"), "choosing a shift shows a concrete impact preview");
  assert.ok(previewHtml.includes("确认改为中班") && previewHtml.includes("岗位：客服-在线"), "the preview names the target shift and position before applying");

  // Exercise page guide resolution against visible anchors without a browser.
  class FakeElement {
    closest() { return null; }
    getClientRects() { return [{}]; }
    getAttribute() { return null; }
  }
  const previousDocument = globalThis.document;
  const previousWindow = globalThis.window;
  const previousHTMLElement = globalThis.HTMLElement;
  globalThis.HTMLElement = FakeElement;
  globalThis.window = { getComputedStyle: () => ({ visibility: "visible" }) };
  try {
    const dutyAnchors = new Set([".duty-roster-config-toggle", ".duty-rule-switch", ".duty-time-range"]);
    const wrapper = {
      querySelector: () => null,
      querySelectorAll: (selector) => dutyAnchors.has(selector) ? [new FakeElement()] : [],
    };
    globalThis.document = { querySelector: (selector) => selector === '[data-view="dutyRoster"]:not([inert])' ? wrapper : null };
    const dutySteps = pageSteps("dutyRoster");
    assert.equal(dutySteps.length, dutyAnchors.size);
    assert.ok(dutySteps.some((step) => step.detail.includes("15 分钟") && step.targets[0].endsWith(".duty-time-range")));
    assert.ok(dutySteps.every((step) => step.title && step.detail && step.targets.length === 1));

    const scheduleAnchors = new Set([".schedule-matrix-toolbar", ".cell-shift-editor"]);
    const scheduleWrapper = {
      querySelector: () => null,
      querySelectorAll: (selector) => scheduleAnchors.has(selector) ? [new FakeElement()] : [],
    };
    globalThis.document = { querySelector: (selector) => selector === '[data-view="schedule"]:not([inert])' ? scheduleWrapper : null };
    const scheduleSteps = pageSteps("schedule");
    assert.equal(scheduleSteps.length, scheduleAnchors.size);
    assert.ok(scheduleSteps.some((step) => step.targets[0] === ".cell-shift-editor" && step.detail.includes("更多信息与操作")), "the schedule page guide explains the direct shift editor when it is open");
  } finally {
    globalThis.document = previousDocument;
    globalThis.window = previousWindow;
    globalThis.HTMLElement = previousHTMLElement;
  }
  console.log(`Passed workspace registry, ${fullTour.length}-step full tour, ${setupTour.length}-step setup tour, task search, five time ranges, duty row selection and contextual guide targets.`);
} finally {
  await server.close();
}
