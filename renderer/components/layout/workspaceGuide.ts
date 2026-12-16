import { pageName, type ViewKey } from "../../pageRegistry";

export const TOUR_KEY = "scheduler:workspace-guide:v2";

export type GuideStep = {
  kind?: "welcome" | "focus";
  targets?: string[];
  title: string;
  detail: string;
  view?: ViewKey;
};

const WELCOME_FULL: GuideStep = {
  kind: "welcome",
  title: "把排班从 Excel 搬进一条清晰的流程",
  detail: "接下来用 8 步看懂：准备需求、生成班表、检查确认，再到值班与导出。教程会打开真实页面并聚焦关键操作，随时可以按 Esc 退出。",
};

const WELCOME_SETUP: GuideStep = {
  kind: "welcome",
  title: "先准备好三件事，再排第一张班表",
  detail: "先维护岗位班次、人员和周期。创建周期后，导入客服填写的需求表与流入量预测，就能去班表生成方案。",
};

/** Full workflow tour for a workspace that already has at least one cycle. */
export const introduction: GuideStep[] = [
  WELCOME_FULL,
  {
    view: "cycleDemand",
    targets: [".cycle-import-requests", ".cycle-import-forecast", ".cycle-create-fields", ".cycle-demand-panels", ".page-header"],
    title: "① 先把需求准备好",
    detail: "在这里创建周期，并导入客服填写的需求表；已有周期时，直接找到「导入需求表」和「导入流入量预测」。",
  },
  {
    view: "cycleDemand",
    targets: [".cycle-request-tabs", ".cycle-request-overview-bar", ".cycle-request-overview", ".cycle-demand-panels", ".page-header"],
    title: "② 对照 Excel 式的需求总览",
    detail: "需求总览按员工 × 日期展示休假、班次意愿与备注。待决定项确认后才会进入排班，逐项处理完就能生成班表。",
  },
  {
    view: "schedule",
    targets: [".schedule-command-generation-actions", ".schedule-command-surface", ".schedule-page-context-actions", ".page-header"],
    title: "③ 生成班表方案",
    detail: "核实岗位范围后点「生成多个方案」比较，或点「直接生成」按「设置 › 排班生成」里保存的偏好在当前范围直接生成。生成结果会自动保存为当前工作版本。",
  },
  {
    view: "schedule",
    targets: [".schedule-matrix-toolbar", ".schedule-matrix-content", ".schedule-command-surface", ".page-header"],
    title: "④ 像看 Excel 一样对照需求查班",
    detail: "矩阵单元格会带出休/请假/班次意愿等需求提示。按周切换、按员工筛选；点单元格会直接弹出「调整班次」，选新班次或休息并先看影响，再确认。找人替换、锁定和补班/换班登记收在「更多信息与操作」。",
  },
  {
    view: "schedule",
    targets: [".schedule-review-actions", ".schedule-review-workspace", ".schedule-command-surface", ".page-header"],
    title: "⑤ 复核改动、看差异与确认",
    detail: "「本版本检查」告诉你还有什么问题；「历史版本」会自动和当前版本比较改动，不用记住版本号。核对后按页头「确认班表」确认；已确认后，页头会改为记录员工通知与回执。",
  },
  {
    view: "conflicts",
    targets: [".conflict-filter-toolbar", ".conflict-workbench", ".conflict-page .page-header", ".page-header"],
    title: "⑥ 需要时再深挖检查",
    detail: "冲突按规则分组，强冲突优先；公平与欠休、出勤差异就在顶部「检查」工作区的其他页签。首页也会先提示真正需要处理的事。",
  },
  {
    view: "dutyRoster",
    targets: [".duty-roster-start .button.primary", ".duty-roster-plan-actions", ".duty-roster-page .page-header", ".page-header"],
    title: "⑦ 安排每天的值班",
    detail: "值班表会从本期人员班表中挑选每天的值班人员，按职能分配并尽量均分次数。选好时段、岗位和人数，生成后核对再确认。",
  },
  {
    view: "exports",
    targets: [".export-center-catalog .export-choice.is-selected", ".export-choice", ".export-field-list", ".export-center", ".page-header"],
    title: "⑧ 导出与交付",
    detail: "在这里导出班表、冲突报告、公平账本和需求模板；也可以随时回到左侧「首页」查看执行与员工回执进度。",
  },
];

/** Shorter tour for a fresh workspace without any cycle yet. */
export const setupIntroduction: GuideStep[] = [
  WELCOME_SETUP,
  {
    view: "positionCpd",
    targets: [".position-cpd-section-positions .panel-title", ".position-cpd-section-positions", ".position-cpd-workbench", ".page-header"],
    title: "① 配置岗位与班次",
    detail: "先建岗位和班次，再核对每个岗位班次的最低/最高人数。已有岗位和班次时，可以跳到下一步。",
  },
  {
    view: "employees",
    targets: [".employee-view-tabs", ".employee-roster-toolbar", ".page-header"],
    title: "② 准备人员名册",
    detail: "新增或导入员工，指定主岗位和可支援岗位。已有名册时，直接在「人员管理」导入 Excel。",
  },
  {
    view: "cycleDemand",
    targets: [".cycle-create-fields", ".cycle-demand-panels", ".page-header"],
    title: "③ 创建周期并导入需求",
    detail: "选好起止日期创建周期，再导入客服填写的需求表和流入量预测。完成后点「前往班表」，就能生成第一张班表。",
  },
];

export function tourFor(hasCycles: boolean): GuideStep[] {
  return hasCycles ? introduction : setupIntroduction;
}

type PageGuideEntry = { selectors: string[]; title: string; detail: string };

const pageGuides: Record<ViewKey, PageGuideEntry[]> = {
  overview: [
    { selectors: [".overview-next"], title: "先看本期下一步", detail: "顶部主按钮永远指向当前最需要做的事；四个步骤卡片展示需求、班表、检查和确认的状态，点击任意步骤可以回到对应页面。" },
    { selectors: [".overview-step"], title: "四个步骤都可以点", detail: "点击任意步骤回到对应页面。有阻塞项或待决定需求时，步骤上会直接标出。" },
    { selectors: [".overview-quick-card"], title: "值班与导出", detail: "需要安排值班或导出交付时，从这里直接进入，不用在导航里来回找。" },
    { selectors: [".overview-execution-context", ".overview-execution-pending"], title: "确认与执行区", detail: "确认班表后，这里查看员工回执、执行中的问题与最近确认记录。" },
    { selectors: [".first-schedule"], title: "第一次使用", detail: "按三步准备基础资料；已经有岗位和人员时，直接进入「周期与需求」创建周期。" },
  ],
  cycleDemand: [
    { selectors: [".cycle-import-requests"], title: "导入需求表", detail: "客服把需求表发回来后，在这里检查并导入；也可以先下载标准模板发给客服填写。" },
    { selectors: [".cycle-request-tabs", ".cycle-request-overview"], title: "对照需求总览", detail: "按员工 × 日期查看休假、班次意愿和备注。只有「已纳入排班」的普通希望才进入排班；待决定项要先处理。" },
    { selectors: [".cycle-request-tabs"], title: "处理待决定的需求", detail: "在「待决定」和「全部事项」之间切换；确认或暂不采用后，数量会同步更新。" },
    { selectors: [".cycle-import-forecast"], title: "导入流入量预测", detail: "预测用于计算每个时段的应配人数；已导入后按需修正，原始预测始终保留。" },
    { selectors: [".cycle-forecast-summary"], title: "预测摘要", detail: "正常预测收在摘要里，展开后可批量修正并保存；超过岗位上限的时段会被单独提示。" },
    { selectors: [".cycle-next-schedule"], title: "下一步：去班表", detail: "需求与预测准备好后，从这里进入班表生成方案。" },
    { selectors: [".cycle-create-fields"], title: "创建排班周期", detail: "选择开始和结束日期，核对自动生成的名称，点「创建并切换」。" },
  ],
  schedule: [
    { selectors: [".schedule-command-generation-actions"], title: "按当前范围生成", detail: "选好岗位范围，点「生成多个方案」比较；也可以点「直接生成」，按「设置 › 排班生成」里保存的偏好在当前范围直接生成。" },
    { selectors: [".schedule-command-surface"], title: "当前班表上下文", detail: "确认当前工作版本、岗位范围和跨岗支援；历史版本与对比已移到下方「复核与版本」。" },
    { selectors: [".schedule-review-actions"], title: "复核与版本", detail: "本版本检查、候选方案、历史版本都在这里。历史版本会自动与当前版本对比，不需要记住版本号；恢复会生成新的可追溯版本。" },
    { selectors: [".schedule-matrix-toolbar"], title: "按周和员工查班", detail: "跨周时直接选日期范围；按姓名或工号找人；清除筛选就回到全表。单元格会带出需求提示；点单元格弹出「调整班次」，选新班次或休息并先看影响再确认。" },
    { selectors: [".cell-shift-editor"], title: "点单元格直接改班次", detail: "先选新班次或休息，核对新增/减少的冲突和岗位变化，再点确认。找人替换、补班/换班登记、锁定与冲突详情收在下方「更多信息与操作」。" },
    { selectors: [".schedule-focus-toggle"], title: "专注看表", detail: "收起生成与范围工具，把空间留给班表；需要切换版本或岗位时再展开。" },
    { selectors: [".schedule-publish-trigger", ".schedule-page-context-actions"], title: "检查后确认", detail: "确认前先看本版本检查；确认后进入执行，改动后需要重新确认。员工通知与回执在确认面板里按员工记录。" },
  ],
  dutyRoster: [
    { selectors: [".duty-roster-start .button.primary", ".page-header .button", ".duty-roster-plan-actions"], title: "新建或查看值班方案", detail: "值班人员来自本期人员班表；工作班次需要完整覆盖值班时段。已有方案时，页头「新建值班方案」可沿用当前值班职能继续新建。" },
    { selectors: [".duty-roster-config-toggle"], title: "展开值班规则", detail: "值班职能、时段、每天人数、参与岗位和排除人员都收在这里，按需展开。" },
    { selectors: [".duty-rule-switch"], title: "选择要调整的规则", detail: "先设置值班职能，再按需添加排除人员或调整日期显示。" },
    { selectors: [".duty-slot-rail"], title: "值班职能", detail: "每个职能可以有不同的时段、人数和参与岗位；选中一行后修改。" },
    { selectors: [".duty-time-range"], title: "拖动时间轴或精确输入", detail: "拖动两端每次调整 15 分钟，也可以直接输入小时和分钟；跨过午夜会标出「次日」。" },
    { selectors: [".duty-job-group"], title: "限定参与岗位", detail: "不选就是全部岗位；只有班次完整覆盖值班时段的人员才会入选。" },
    { selectors: [".duty-exclusion-heading"], title: "排除暂时不能值班的人", detail: "按人员和日期区间排除，只影响当前值班方案。" },
    { selectors: [".duty-roster-plan-actions"], title: "生成、核对、再确认", detail: "先生成值班表，核对每人值班次数和缺口，再确认或导出；值班安排不会改动人员班表。" },
    { selectors: [".duty-roster-panel-heading"], title: "核对每天的值班人选", detail: "缺口会用醒目标记标出；点单元格可以替换、增删或锁定人员。" },
  ],
  exports: [
    { selectors: [".export-center-catalog .export-choice.is-selected", ".export-center-catalog", ".export-center"], title: "选择导出内容", detail: "按用途选择文件；班表和报表可以核对当前工作版本或历史版本。" },
    { selectors: [".export-field-list"], title: "核对来源与包含内容", detail: "确认当前周期、来源版本和文件包含的内容；生成班表前，依赖班表的导出会明确提示先生成班表。" },
    { selectors: [".export-action-row"], title: "选择保存位置", detail: "确认后立即生成文件；取消不会创建文件。设置备份不包含人员和班表。" },
  ],
  conflicts: [
    { selectors: [".conflict-results-queue-head", ".conflict-group-list", ".conflict-workbench"], title: "先看强冲突，再看弱提示", detail: "结论会先说明有没有强冲突；弱提示按规则分组，展开后逐条查看，右侧给出原因、影响和线下处理入口。" },
    { selectors: [".conflict-filter-toolbar"], title: "筛选问题", detail: "按级别、规则、日期或员工缩小范围；没有强冲突时页面会明确提示。" },
  ],
  fairness: [
    { selectors: [".fairness-review-summary"], title: "先看是否需要补休", detail: "先确认有没有欠休；没有欠休时会明确写“本期无需补休”，分配差异提示只作参考，不会制造额外待办。" },
    { selectors: [".fairness-review-filter"], title: "按员工查看依据", detail: "可筛选需要补休、待复核（含差异提示）或全部员工；选中后查看原因和逐日记录。" },
  ],
  attendance: [
    { selectors: [".attendance-filter-toolbar"], title: "查找出勤差异", detail: "按员工、岗位或日期筛选；正常出勤无需登记。" },
    { selectors: [".attendance-overview"], title: "当前结论", detail: "先看是否有差异，再决定是否登记或导出；筛选结果为空时可清空查找回到整个周期。" },
  ],
  positionCpd: [
    { selectors: [".position-cpd-section-positions .panel-title"], title: "先维护岗位", detail: "点「新增岗位」，填写岗位名称和默认 CPD，也就是每人每天能处理的工作量。" },
    { selectors: [".position-cpd-section-shifts .panel-title"], title: "班次要关联岗位", detail: "新增班次后填写起止时间，勾选适用的岗位；下方会列出对应的岗位班次组合。" },
    { selectors: [".staffing-filter-toolbar"], title: "核对每班需要几人", detail: "按岗位筛选，逐行填写最低和最高人数；最高人数可以留空，但填写时不能低于最低人数。" },
    { selectors: [".page-actions"], title: "保存整页修改", detail: "点「编辑」可以修改已有内容。核对岗位、班次、人力和节假日后统一保存。" },
  ],
  employees: [
    { selectors: [".employee-view-tabs"], title: "先建名册，再调个人产能", detail: "在人员名册中维护主岗位和支援岗位。个人工作量与岗位默认值不同时，再切到「个人 CPD」修改。" },
    { selectors: [".employee-search-control"], title: "快速找到员工", detail: "输入姓名、花名或工号查找。搜索结果为空时，清空搜索并核对人员范围。" },
    { selectors: [".page-actions"], title: "两处修改一起保存", detail: "名册和个人 CPD 共用一次保存。「还原草稿」会放弃本页尚未保存的修改。" },
  ],
  settings: [
    { selectors: [".settings-navigation"], title: "显示、规则与生成偏好", detail: "显示偏好调整主题、窗口和日期；排班规则决定自动排班先照顾谁；「排班生成」设置默认电脑资源和人员安排，保存后用于之后的生成，不改已有班表。" },
    { selectors: ["#settings-generation-panel .settings-generation-options"], title: "设置默认生成偏好", detail: "在「排班生成」里选电脑资源和人员安排，再点「保存生成偏好」。班表页的「生成多个方案」「直接生成」会按这里保存的偏好运行。" },
    { selectors: [".settings-page-utilities"], title: "从备份恢复设置", detail: "先处理未保存的修改，再选择设置备份。核对变化后再确认应用。" },
  ],
};

export function isVisibleGuideTarget(element: Element | null): element is HTMLElement {
  if (!(element instanceof HTMLElement)) return false;
  if (element.closest("[inert], [hidden]")) return false;
  if (!element.getClientRects().length) return false;
  return window.getComputedStyle(element).visibility !== "hidden";
}

function firstVisibleTarget(scope: ParentNode, selectors: string[]): string | null {
  for (const selector of selectors) {
    const candidates = scope.querySelectorAll<HTMLElement>(selector);
    for (const candidate of candidates) {
      if (isVisibleGuideTarget(candidate)) return selector;
    }
  }
  return null;
}

export function pageSteps(view: ViewKey): GuideStep[] {
  const wrapper = document.querySelector<HTMLElement>(`[data-view="${view}"]:not([inert])`);
  if (!wrapper) return [];
  if (wrapper.querySelector(".cycle-required")) {
    const cycleTrigger = document.querySelector<HTMLElement>(".cycle-current");
    if (isVisibleGuideTarget(cycleTrigger)) {
      return [{ targets: [".cycle-current"], title: "选择要处理的周期", detail: "从这里打开全部周期，选择后当前页面会显示对应数据；也可以去「周期与需求」新建周期。", view: "cycleDemand" }];
    }
    return [{ targets: [".cycle-required .button", ".page-header"], title: `开始使用「${pageName(view)}」`, detail: "在「周期与需求」选定起止日期并创建周期。创建后，所有页面会共用这个周期。", view: "cycleDemand" }];
  }
  const steps: GuideStep[] = [];
  for (const entry of pageGuides[view] || []) {
    const target = firstVisibleTarget(wrapper, entry.selectors);
    if (target) steps.push({ targets: [target], title: entry.title, detail: entry.detail });
  }
  if (!steps.length) {
    const fallback = firstVisibleTarget(wrapper, [".page-header", ".page"]);
    if (fallback) steps.push({ targets: [fallback], title: pageName(view), detail: tasks[view] });
  }
  return steps;
}

export const tasks: Record<ViewKey, string> = {
  overview: "查看本期排班进度、下一步与执行情况",
  positionCpd: "维护岗位、班次、每班人数范围与节假日安排",
  employees: "维护人员名册、跨岗支援与个人 CPD",
  cycleDemand: "创建周期、导入需求表与流入量预测、处理待决定需求",
  schedule: "生成班表、对照需求调整、检查与确认",
  dutyRoster: "按当期班表设置值班职能，生成并确认值班安排",
  exports: "导出班表、报表与设置备份",
  conflicts: "按规则分组查看冲突、原因与处理建议",
  fairness: "复核工作负担、晚班、周末与补休",
  attendance: "登记实际异常，查找出勤差异",
  settings: "主题、窗口大小、日期格式、排班规则、排班生成偏好与设置备份",
};

const aliases: Partial<Record<ViewKey, string>> = {
  overview: "工作台 进度 下一步 执行 确认 员工回执 待办",
  positionCpd: "产能 CPD 假期 最低人数 最高人数 班次 岗位 导入岗位",
  employees: "员工 花名 工号 离职 入职 导入 产能 Excel",
  cycleDemand: "申请 请假 需求表 导入需求 待决定 模板 排班日期 预测 周期 新建周期",
  schedule: "调班 改班 切换班次 排班表 排班结果 人员班表 专注看表 按周查班 替换 锁定 版本 历史 评分 确认 确认班表 通知 回执 检查 需求提示",
  dutyRoster: "轮值 缺口 时段 排除日期 值班规则 定位日期 值班职能 均衡",
  exports: "导出 交付 账本 冲突报告 考勤 模板 备份",
  conflicts: "冲突 强冲突 弱提示 规则 原因 根因 线下处理",
  fairness: "公平 欠休 补休 晚班 周末 单休 账本 排行",
  attendance: "考勤 缺勤 上班 实际到岗 迟到 早退 临时替班",
  settings: "深色 暗色 亮色 备份 规则 显示 字体 字号 主题 生成设置 电脑资源 人员安排 排班生成 生成偏好",
};

export function matchesTask(view: ViewKey, query: string) {
  const text = `${pageName(view)} ${tasks[view]} ${aliases[view] ?? ""}`.toLowerCase();
  return query.trim().toLowerCase().split(/\s+/).every((word) => text.includes(word));
}
