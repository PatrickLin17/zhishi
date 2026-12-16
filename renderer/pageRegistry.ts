export const PAGE_KEYS = [
  "overview",
  "cycleDemand",
  "schedule",
  "dutyRoster",
  "exports",
  "conflicts",
  "fairness",
  "attendance",
  "positionCpd",
  "employees",
  "settings",
] as const;

export type ViewKey = typeof PAGE_KEYS[number];

export const PAGE_NAMES: Record<ViewKey, string> = {
  overview: "首页",
  cycleDemand: "周期与需求",
  schedule: "班表",
  dutyRoster: "值班表",
  exports: "导出",
  conflicts: "冲突",
  fairness: "公平与欠休",
  attendance: "出勤差异",
  positionCpd: "基础配置",
  employees: "人员管理",
  settings: "设置",
};

export type WorkspaceKey = "overview" | "schedule" | "dutyRoster" | "checks" | "baseData";

/**
 * The sidebar exposes five workspaces instead of eleven isolated pages. Pages
 * that belong to one job stay together as tabs so the workflow is readable
 * from left to right: prepare demand -> schedule -> export, and
 * conflicts -> fairness -> attendance. `PAGE_KEYS` above remains the canonical
 * route list for deep links, page headers and the task finder.
 */
export const WORKSPACES: ReadonlyArray<{
  key: WorkspaceKey;
  label: string;
  section: string;
  pages: readonly ViewKey[];
  defaultView: ViewKey;
  flow: boolean;
}> = [
  { key: "overview", label: "首页", section: "工作台", pages: ["overview"], defaultView: "overview", flow: false },
  { key: "schedule", label: "排班", section: "排班与交付", pages: ["cycleDemand", "schedule", "exports"], defaultView: "schedule", flow: true },
  { key: "dutyRoster", label: "值班表", section: "排班与交付", pages: ["dutyRoster"], defaultView: "dutyRoster", flow: false },
  { key: "checks", label: "检查", section: "复核", pages: ["conflicts", "fairness", "attendance"], defaultView: "conflicts", flow: false },
  { key: "baseData", label: "基础数据", section: "配置", pages: ["positionCpd", "employees"], defaultView: "positionCpd", flow: false },
];

export const WORKSPACE_BY_VIEW: Record<ViewKey, WorkspaceKey> = {
  overview: "overview",
  cycleDemand: "schedule",
  schedule: "schedule",
  exports: "schedule",
  dutyRoster: "dutyRoster",
  conflicts: "checks",
  fairness: "checks",
  attendance: "checks",
  positionCpd: "baseData",
  employees: "baseData",
  settings: "overview",
};

export function workspaceForView(view: ViewKey): WorkspaceKey {
  return WORKSPACE_BY_VIEW[view];
}

export function pageName(page: ViewKey): string {
  return PAGE_NAMES[page];
}

export function pageDocumentTitle(page: ViewKey): string {
  return `${pageName(page)} · 织时`;
}

export function returnToPageLabel(page: ViewKey, suffix = ""): string {
  return `返回${pageName(page)}${suffix}`;
}
