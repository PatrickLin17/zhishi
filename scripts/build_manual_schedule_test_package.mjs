import fs from "node:fs/promises";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { FileBlob, SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const MODE = process.argv[2] || "build";
const ROOT = path.resolve(process.argv[4] || path.resolve(import.meta.dirname, ".."));
const SPEC_PATH = path.join(ROOT, "scripts", "manual_schedule_test_package_spec.json");
const OUTPUT_DIR = path.resolve(process.argv[3] || path.join(ROOT, "tmp", "manual_schedule_test_package", "排班算法手动测试数据"));
const REPORT_PATH = process.argv[5] ? path.resolve(process.argv[5]) : path.join(OUTPUT_DIR, "99-自动验证报告.json");

const COLORS = {
  navy: "#003370",
  navy2: "#17365D",
  blue: "#2D6A9F",
  paleBlue: "#DDEBF7",
  teal: "#2A7F78",
  paleTeal: "#E2F0D9",
  amber: "#B7791F",
  paleAmber: "#FFF2CC",
  red: "#C00000",
  paleRed: "#FCE4D6",
  gray: "#666666",
  paleGray: "#E7E6E6",
  white: "#FFFFFF",
  grid: "#B4C6E7",
  weekend: "#FFD966",
  early8: "#70AD47",
  early9: "#5B9BD5",
  mid13: "#F4B183",
  late15: "#00B0F0"
};

function excelDate(value) {
  const [year, month, day] = String(value).split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day));
}

function datesBetween(start, end) {
  const result = [];
  const cursor = excelDate(start);
  const stop = excelDate(end);
  while (cursor <= stop) {
    result.push(cursor.toISOString().slice(0, 10));
    cursor.setUTCDate(cursor.getUTCDate() + 1);
  }
  return result;
}

function columnName(index) {
  let value = index + 1;
  let text = "";
  while (value > 0) {
    const remainder = (value - 1) % 26;
    text = String.fromCharCode(65 + remainder) + text;
    value = Math.floor((value - 1) / 26);
  }
  return text;
}

function rowsForPattern(pattern, cycleMap) {
  if (pattern.dates === "all") return datesBetween(cycleMap[pattern.cycle].start, cycleMap[pattern.cycle].end);
  return pattern.dates || [pattern.date];
}

function scenarioParticipantLabel(spec, scenario) {
  const statusByCode = new Map((scenario.employee_delta || []).map((item) => [item.code, item.status || "在职"]));
  const active = spec.common.employees.filter((employee) => statusByCode.get(employee.code) !== "停用");
  if (active.length === spec.common.employees.length) return "UAT001～UAT007（7人）";
  return `${active.map((employee) => employee.code).join("、")}（${active.length}人在职，另${spec.common.employees.length - active.length}人停用）`;
}

function applyHeader(sheet, columns) {
  const end = columnName(columns - 1);
  const range = sheet.getRange(`A1:${end}1`);
  range.format.fill = COLORS.navy;
  range.format.font = { bold: true, color: COLORS.white };
  range.format.rowHeight = 27;
  range.format.verticalAlignment = "center";
  range.format.horizontalAlignment = "center";
  range.format.wrapText = true;
  sheet.freezePanes.freezeRows(1);
}

function applyHeaderAt(sheet, row, columns, fill = COLORS.blue) {
  const range = sheet.getRangeByIndexes(row - 1, 0, 1, columns);
  range.format.fill = fill;
  range.format.font = { bold: true, color: COLORS.white };
  range.format.rowHeight = 27;
  range.format.horizontalAlignment = "center";
  range.format.verticalAlignment = "center";
  range.format.wrapText = true;
}

function applyBody(sheet, rows, columns, startRow = 2) {
  if (rows <= 0) return;
  const range = sheet.getRangeByIndexes(startRow - 1, 0, rows, columns);
  range.format.borders = { preset: "all", style: "thin", color: COLORS.grid };
  range.format.verticalAlignment = "center";
  range.format.rowHeight = 23;
}

function setWidths(sheet, widths) {
  widths.forEach((width, index) => {
    sheet.getRange(`${columnName(index)}:${columnName(index)}`).format.columnWidth = width;
  });
}

async function saveWorkbook(workbook, target) {
  await fs.mkdir(path.dirname(target), { recursive: true });
  const errors = await workbook.inspect({
    kind: "match",
    searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
    options: { useRegex: true, maxResults: 100 },
    summary: "final formula error scan"
  });
  if (errors.ndjson && /#REF!|#DIV\/0!|#VALUE!|#NAME\?|#N\/A/.test(errors.ndjson)) {
    throw new Error(`Workbook formula error before export: ${target}\n${errors.ndjson}`);
  }
  const output = await SpreadsheetFile.exportXlsx(workbook);
  await output.save(target);
  await fs.rm(`${target}.inspect.ndjson`, { force: true });
}

async function createDataWorkbook(target, headers, rows, options = {}) {
  const workbook = Workbook.create();
  const sheet = workbook.worksheets.add("Sheet1");
  sheet.showGridLines = false;
  sheet.getRangeByIndexes(0, 0, 1, headers.length).values = [headers];
  if (rows.length) sheet.getRangeByIndexes(1, 0, rows.length, headers.length).values = rows;
  applyHeader(sheet, headers.length);
  applyBody(sheet, rows.length, headers.length);
  setWidths(sheet, options.widths || headers.map(() => 16));
  for (const index of options.dateColumns || []) {
    if (rows.length) sheet.getRange(`${columnName(index)}2:${columnName(index)}${rows.length + 1}`).setNumberFormat("yyyy-mm-dd");
  }
  for (const validation of options.validations || []) {
    if (rows.length) {
      sheet.getRange(`${columnName(validation.column)}2:${columnName(validation.column)}${rows.length + 1}`).dataValidation = validation.rule;
    }
  }
  await saveWorkbook(workbook, target);
}

function employeeRows(employees) {
  return employees.map((employee) => [
    employee.code,
    employee.name,
    employee.alias || "",
    employee.position,
    employee.status || "在职",
    employee.hire_date ? excelDate(employee.hire_date) : null,
    employee.leave_date ? excelDate(employee.leave_date) : null,
    employee.backup1 || "",
    employee.backup2 || "",
    employee.backup3 || "",
    "完全虚构，仅用于排班手动验收"
  ]);
}

function employeeFile(name, employees) {
  return {
    name,
    headers: ["工号", "姓名", "花名", "主岗位", "状态", "入职日期", "离职日期", "Backup岗位1", "Backup岗位2", "Backup岗位3", "备注"],
    rows: employeeRows(employees),
    options: {
      widths: [14, 13, 11, 18, 10, 13, 13, 18, 18, 18, 28],
      dateColumns: [5, 6],
      validations: [{ column: 4, rule: { rule: { type: "list", values: ["在职", "停用"] } } }]
    }
  };
}

function commonFiles(spec) {
  const common = spec.common;
  const shiftRows = common.shifts.map((shift) => [
    shift.code,
    shift.name,
    shift.start,
    shift.end,
    shift.night ? "是" : "否",
    shift.position,
    8,
    "是",
    shift.color,
    "班次间隔统一在规则设置中维护"
  ]);
  const productivityRows = common.positions.map((position) => [
    "",
    "",
    position.name,
    position.default_cpd,
    "固定值",
    "",
    excelDate(common.productivity_effective_from),
    null,
    "通用岗位默认CPD；非个人数据"
  ]);
  return [
    employeeFile("01-通用人员名单.xlsx", common.employees),
    {
      name: "02-通用班次.xlsx",
      headers: ["班次编号", "班次名称", "开始时间", "结束时间", "是否晚班", "适用岗位", "工作小时", "是否工作班", "颜色", "备注"],
      rows: shiftRows,
      options: {
        widths: [14, 12, 11, 11, 12, 18, 12, 14, 13, 32],
        validations: [
          { column: 4, rule: { rule: { type: "list", values: ["是", "否"] } } },
          { column: 7, rule: { rule: { type: "list", values: ["是", "否"] } } }
        ]
      }
    },
    {
      name: "03-通用岗位产能.xlsx",
      headers: ["工号", "姓名", "岗位", "CPD", "CPD设置方式", "CPD百分比", "生效开始", "生效结束", "备注"],
      rows: productivityRows,
      options: {
        widths: [13, 13, 18, 11, 16, 14, 13, 13, 32],
        dateColumns: [6, 7],
        validations: [{ column: 4, rule: { rule: { type: "list", values: ["固定值", "岗位默认百分比"] } } }]
      }
    }
  ];
}

function scenarioFiles(scenario) {
  const cycleMap = Object.fromEntries(scenario.cycles.map((cycle) => [cycle.key, cycle]));
  const files = [];
  if ((scenario.employee_delta || []).length) files.push(employeeFile("01-人员状态差量.xlsx", scenario.employee_delta));

  const staffingOverrides = new Map((scenario.staffing || []).map((row) => [`${row.position}\u0000${row.shift}`, row]));
  const staffingRows = spec.common.staffing.map((row) => {
    const merged = { ...row, ...(staffingOverrides.get(`${row.position}\u0000${row.shift}`) || {}) };
    return [merged.position, merged.shift, merged.minimum, merged.maximum ?? null, "是"];
  });
  files.push({
    name: "02-岗位人数上下限.xlsx",
    headers: ["岗位", "班次", "最低人数", "最高人数", "启用"],
    rows: staffingRows,
    options: { widths: [18, 13, 13, 13, 10], validations: [{ column: 4, rule: { rule: { type: "list", values: ["是", "否"] } } }] }
  });

  if ((scenario.forecasts || []).length) {
    const forecastRows = [];
    for (const forecast of scenario.forecasts) {
      for (const day of rowsForPattern(forecast, cycleMap)) {
        forecastRows.push([excelDate(day), forecast.hour, forecast.shift, forecast.position, forecast.volume]);
      }
    }
    files.push({
      name: "03-流入量预测.xlsx",
      headers: ["日期", "小时", "班次", "岗位", "流入量"],
      rows: forecastRows,
      options: { widths: [14, 18, 13, 18, 13], dateColumns: [0] }
    });
  }

  const locksByCycle = new Map();
  for (const row of scenario.locks || []) {
    if (!locksByCycle.has(row.cycle)) locksByCycle.set(row.cycle, []);
    locksByCycle.get(row.cycle).push([excelDate(row.date), row.employee, row.shift, "是", row.reason]);
  }
  for (const [cycleKey, lockRows] of locksByCycle.entries()) {
    const label = scenario.cycles.length > 1 ? (cycleKey === "previous" ? "上期" : "本期") : "本期";
    files.push({
      name: `04-${label}锁定班表.xlsx`,
      headers: ["日期", "员工", "班次", "锁定", "原因"],
      rows: lockRows,
      options: {
        widths: [14, 14, 13, 10, 34],
        dateColumns: [0],
        validations: [{ column: 3, rule: { rule: { type: "list", values: ["是", "否"] } } }]
      }
    });
  }
  return files;
}

function effectivePositions(spec, scenario) {
  const overrides = new Map((scenario.position_overrides || []).map((item) => [item.name, item]));
  return spec.common.positions.map((item) => ({ ...item, ...(overrides.get(item.name) || {}) }));
}

async function createCommonSettings(spec) {
  const workbook = Workbook.create();
  const guide = workbook.worksheets.add("通用设置");
  guide.showGridLines = false;
  guide.mergeCells("A1:D1");
  guide.getRange("A1").values = [["只设置一次的通用基础｜不是导入模板"]];
  guide.getRange("A1:D1").format.fill = COLORS.navy;
  guide.getRange("A1:D1").format.font = { bold: true, color: COLORS.white, size: 15 };
  guide.getRange("A1:D1").format.rowHeight = 32;
  const rows = [
    ["项目", "值", "页面", "说明"],
    ...spec.common.rules.map((item) => [item.label, item.value, "规则设置", "所有场景的共同确定性条件"]),
    ["岗位", "在线、跨境-热线", "人员与岗位", "两组岗位都启用"],
    ["岗位班次人数", "由每个场景的岗位上下限表设置", "人员与岗位", "岗位页是长期人数上下限的唯一维护位置；周期页不再录入每日人数"]
  ];
  guide.getRangeByIndexes(2, 0, rows.length, 4).values = rows;
  applyHeaderAt(guide, 3, 4);
  applyBody(guide, rows.length - 1, 4, 4);
  setWidths(guide, [24, 44, 22, 54]);
  guide.getRange(`A4:D${rows.length + 2}`).format.wrapText = true;
  guide.freezePanes.freezeRows(3);

  const positions = workbook.worksheets.add("岗位设置");
  const positionHeaders = ["岗位名称", "默认CPD", "默认最低人数", "使用预测产能", "启用"];
  const positionRows = spec.common.positions.map((p) => [p.name, p.default_cpd, p.default_minimum_staff, p.use_forecast_capacity ? "是" : "否", "是"]);
  positions.getRangeByIndexes(0, 0, 1, positionHeaders.length).values = [positionHeaders];
  positions.getRangeByIndexes(1, 0, positionRows.length, positionHeaders.length).values = positionRows;
  applyHeader(positions, positionHeaders.length);
  applyBody(positions, positionRows.length, positionHeaders.length);
  setWidths(positions, [20, 14, 18, 18, 10]);

  const staffing = workbook.worksheets.add("岗位班次默认人手");
  const staffingHeaders = ["岗位", "班次", "默认最低人数", "默认最高人数", "启用"];
  const staffingRows = spec.common.staffing.map((row) => [row.position, row.shift, row.minimum, row.maximum, "是"]);
  staffing.getRangeByIndexes(0, 0, 1, staffingHeaders.length).values = [staffingHeaders];
  staffing.getRangeByIndexes(1, 0, staffingRows.length, staffingHeaders.length).values = staffingRows;
  applyHeader(staffing, staffingHeaders.length);
  applyBody(staffing, staffingRows.length, staffingHeaders.length);
  setWidths(staffing, [20, 13, 18, 18, 10]);

  await saveWorkbook(workbook, path.join(OUTPUT_DIR, "01-通用基础数据", "00-通用设置.xlsx"));
}

function importOrderText(scenario) {
  const items = ["01-通用人员名单.xlsx", "02-通用班次.xlsx", "03-通用岗位产能.xlsx"];
  if ((scenario.employee_delta || []).length) items.push("01-人员状态差量.xlsx");
  items.push("岗位页设置 02-岗位人数上下限.xlsx");
  if ((scenario.forecasts || []).length) items.push("03-流入量预测.xlsx");
  if ((scenario.requests || []).length) items.push(`个人需求-场景${scenario.id}专用.xlsx`);
  if ((scenario.locks || []).length) items.push("锁定班表.xlsx");
  return items.join(" → ");
}

async function createInstructions(spec) {
  const workbook = Workbook.create();
  const start = workbook.worksheets.add("先读这里");
  start.showGridLines = false;
  start.mergeCells("A1:F1");
  start.getRange("A1").values = [["排班算法手动测试数据｜通用基础 + 场景差量"]];
  start.getRange("A1:F1").format.fill = COLORS.navy;
  start.getRange("A1:F1").format.font = { bold: true, color: COLORS.white, size: 16 };
  start.getRange("A1:F1").format.rowHeight = 34;
  start.mergeCells("A2:F2");
  start.getRange("A2").values = [["7 名员工、工号、岗位和日期均为完全虚构数据；“排班示例”只作为视觉参考，本包不复制真实人员资料。"]];
  start.getRange("A2:F2").format.fill = COLORS.paleRed;
  start.getRange("A2:F2").format.font = { bold: true, color: COLORS.red };
  start.getRange("A2:F2").format.rowHeight = 30;
  const intro = [
    ["步骤", "要做什么", "用户实际会得到什么"],
    [1, "在测试专用数据库中，先按“01-通用基础数据”完成通用设置，并依次导入人员、班次、岗位产能。", "10组只用这一套主数据，不再复制10套人员和班次。"],
    [2, "把此时数据库保留为“通用空白基线”。每组开始前恢复此基线；若不会复制数据库，就新建测试库并重新导入3个通用文件。", "每组互不污染，同时仍复用同一套Excel。"],
    [3, "进入场景目录，只导入该组存在的差量文件；个人需求必须使用软件在该周期生成的场景专用模板。", "没有变化的文件不会重复出现。"],
    [4, "按“场景总览”录入该组唯一设置并运行自动排班；再对照90号参考班表和冲突说明。", "接口成功或评分变化不算通过，必须核对真实班表事实。"],
    [5, "保存班表导出、冲突、版本编号和截图；出现“绝不能出现”任一项立即判为缺陷。", "合理空白允许存在，但丢人、丢日期、重复班、周期外班或无资格安排不允许。"]
  ];
  start.getRangeByIndexes(3, 0, intro.length, 3).values = intro;
  applyHeaderAt(start, 4, 3);
  applyBody(start, intro.length - 1, 3, 5);
  setWidths(start, [10, 72, 66, 14, 14, 14]);
  start.getRange(`A5:C${intro.length + 3}`).format.wrapText = true;
  start.getRange(`A5:C${intro.length + 3}`).format.rowHeight = 62;
  start.freezePanes.freezeRows(4);

  const common = workbook.worksheets.add("通用基础");
  const commonRows = [
    ["类别", "内容", "数量/范围", "为什么可共用"],
    ["人员", "UAT001～UAT007，全部为虚构姓名；主岗位在线，其中2人有跨境-热线Backup资格", 7, "正常、缺人、富余、资格、休息、锁定等都在同一人员池验证"],
    ["班次", "早8、早9、中13、晚15", 4, "场景只改变需求、请求、锁定或设置，不重复造班次"],
    ["岗位", "在线、跨境-热线", 2, "多岗位场景直接复用；其余场景限制运行岗位范围"],
    ["周期", "每个验收周期均为21天", "21天", "外观与桌面“排班示例”的21天矩阵一致"],
    ["需求模板", "由软件按场景周期生成", "仅需求场景", "模板含隐藏周期/员工/岗位身份，不能做成通用文件"]
  ];
  common.getRangeByIndexes(0, 0, commonRows.length, 4).values = commonRows;
  applyHeader(common, 4);
  applyBody(common, commonRows.length - 1, 4);
  setWidths(common, [18, 76, 18, 70]);
  common.getRange(`B2:D${commonRows.length}`).format.wrapText = true;
  common.getRange(`A2:D${commonRows.length}`).format.rowHeight = 54;

  const overview = workbook.worksheets.add("场景总览");
  const overviewHeaders = ["编号", "场景", "周期", "实际参与人员池", "该组唯一设置/差量", "预期班表", "允许空白", "应有冲突", "绝不能出现"];
  const overviewRows = spec.scenarios.map((s) => {
    const deltas = [];
    if ((s.employee_delta || []).length) deltas.push("人员状态差量");
    if ((s.requests || []).length) deltas.push("场景专用需求");
    if ((s.forecasts || []).length) deltas.push("预测启用与流入量");
    if ((s.locks || []).length) deltas.push("锁定班");
    for (const item of s.settings || []) deltas.push(`${item.label}=${item.value}`);
    return [
      s.id,
      s.title,
      s.cycles.map((c) => `${c.start}～${c.end}`).join("；"),
      scenarioParticipantLabel(spec, s),
      [`岗位人数上下限=${(s.staffing || []).map((row) => `${row.position}/${row.shift} ${row.minimum}-${row.maximum ?? "不限"}`).join("、")}`, ...deltas].join("；"),
      s.expected,
      s.allowed_blank,
      s.expected_conflict,
      s.forbidden
    ];
  });
  overview.getRangeByIndexes(0, 0, 1, overviewHeaders.length).values = [overviewHeaders];
  overview.getRangeByIndexes(1, 0, overviewRows.length, overviewHeaders.length).values = overviewRows;
  applyHeader(overview, overviewHeaders.length);
  applyBody(overview, overviewRows.length, overviewHeaders.length);
  setWidths(overview, [8, 30, 25, 24, 42, 58, 42, 44, 62]);
  overview.getRange(`B2:I${overviewRows.length + 1}`).format.wrapText = true;
  overview.getRange(`A2:I${overviewRows.length + 1}`).format.rowHeight = 84;

  const steps = workbook.worksheets.add("逐组导入顺序");
  const stepHeaders = ["编号", "导入/录入顺序", "需求模板身份", "运行设置", "恢复初始状态"];
  const strategyLabel = { cost_control: "成本控制", balanced: "平衡", service_guarantee: "服务保障" };
  const stepRows = spec.scenarios.map((s) => [
    s.id,
    importOrderText(s),
    (s.requests || []).length
      ? `软件生成“场景${s.id}专用”模板；只允许用于${s.cycles.find((c) => c.key === "current").name}，不得跨库、跨周期或改人员行。`
      : "本组无需个人需求文件。",
    `岗位范围=${s.run.position_scope.join("、")}；预测=${s.run.use_forecast_capacity ? "开" : "关"}；人手策略=${strategyLabel[s.run.staffing_strategy]}`,
    "关闭测试实例并恢复“通用空白基线”；确认班表、冲突和版本为空，再开始下一组。"
  ]);
  steps.getRangeByIndexes(0, 0, 1, stepHeaders.length).values = [stepHeaders];
  steps.getRangeByIndexes(1, 0, stepRows.length, stepHeaders.length).values = stepRows;
  applyHeader(steps, stepHeaders.length);
  applyBody(steps, stepRows.length, stepHeaders.length);
  setWidths(steps, [8, 76, 68, 48, 56]);
  steps.getRange(`B2:E${stepRows.length + 1}`).format.wrapText = true;
  steps.getRange(`A2:E${stepRows.length + 1}`).format.rowHeight = 76;

  const result = workbook.worksheets.add("结果记录");
  const resultHeaders = ["编号", "场景", "执行日期", "结果", "实际班表摘要", "实际冲突", "禁果检查", "证据文件/截图", "备注"];
  const resultRows = spec.scenarios.map((s) => [s.id, s.title, null, "未执行", "", "", "", "", ""]);
  result.getRangeByIndexes(0, 0, 1, resultHeaders.length).values = [resultHeaders];
  result.getRangeByIndexes(1, 0, resultRows.length, resultHeaders.length).values = resultRows;
  applyHeader(result, resultHeaders.length);
  applyBody(result, resultRows.length, resultHeaders.length);
  setWidths(result, [8, 30, 14, 12, 48, 40, 40, 36, 36]);
  result.getRange(`C2:C${resultRows.length + 1}`).setNumberFormat("yyyy-mm-dd");
  result.getRange(`D2:D${resultRows.length + 1}`).dataValidation = { rule: { type: "list", values: ["未执行", "通过", "不通过", "阻塞"] } };
  result.getRange(`E2:I${resultRows.length + 1}`).format.wrapText = true;
  result.getRange(`A2:I${resultRows.length + 1}`).format.rowHeight = 56;

  const auto = workbook.worksheets.add("自动验证结果");
  const autoHeaders = ["编号", "结论", "求解状态", "周期天数", "人员池", "实际有班员工", "班表行数", "强冲突", "软解释", "版本数", "关键实际差异"];
  const autoRows = spec.scenarios.map((s) => [s.id, "待自动验证", "", 21, 7, "", "", "", "", "", "运行真实服务端链路后自动写入"]);
  auto.getRangeByIndexes(0, 0, 1, autoHeaders.length).values = [autoHeaders];
  auto.getRangeByIndexes(1, 0, autoRows.length, autoHeaders.length).values = autoRows;
  applyHeader(auto, autoHeaders.length);
  applyBody(auto, autoRows.length, autoHeaders.length);
  setWidths(auto, [8, 14, 14, 12, 12, 16, 14, 12, 12, 12, 72]);
  auto.getRange(`K2:K${autoRows.length + 1}`).format.wrapText = true;
  auto.getRange(`A2:K${autoRows.length + 1}`).format.rowHeight = 48;

  const safety = workbook.worksheets.add("恢复与安全");
  const safetyRows = [
    ["主题", "要求"],
    ["数据隔离", "只在测试实例或测试专用数据库运行。所有姓名和工号均为合成数据，但导入会真实改写所选数据库。"],
    ["通用基线", "先完成通用设置和3个通用导入，再保存为通用空白基线；每组从同一基线开始。"],
    ["版本化需求模板", "模板含隐藏员工ID、周期ID、原生日期、岗位范围和下拉选项。只填写日期格与备注；不要新增人员、改表头或跨周期复用。"],
    ["合理空白", "未排班不等于缺陷。应排却漏排且无解释、重复班次、周期外班次、无资格安排或硬保护被突破才算缺陷。"],
    ["预检", "每个Excel都先预检再确认。存在未知表头、日期越界、身份不符或未知选项时不要继续。"],
    ["参考班表", "90号工作簿是经真实服务端链路验证的参考事实，不是导入文件；确定性条件相同时应一致。"],
    ["评分", "评分卡只作可选解释，不决定是否产出，不得作为唯一通过证据。"]
  ];
  safety.getRangeByIndexes(0, 0, safetyRows.length, 2).values = safetyRows;
  applyHeader(safety, 2);
  applyBody(safety, safetyRows.length - 1, 2);
  setWidths(safety, [22, 116]);
  safety.getRange(`B2:B${safetyRows.length}`).format.wrapText = true;
  safety.getRange(`A2:B${safetyRows.length}`).format.rowHeight = 54;

  await saveWorkbook(workbook, path.join(OUTPUT_DIR, "00-手动测试说明.xlsx"));
}

function cellMarker(spec, scenario, employee, day) {
  const request = (scenario.requests || []).find((item) => item.employee === employee.code && item.date === day);
  if (request && ["年假", "不可排", "培训", "请假"].includes(request.value)) return request.value;
  const delta = (scenario.employee_delta || []).find((item) => item.code === employee.code) || {};
  if (delta.status === "停用") return "停用";
  const hireDate = delta.hire_date || employee.hire_date;
  const leaveDate = delta.leave_date || employee.leave_date;
  if (hireDate && day < hireDate) return "未入职";
  if (leaveDate && day >= leaveDate) return "离职";
  return "";
}

function scheduleFill(value) {
  if (value.startsWith("早8")) return COLORS.early8;
  if (value.startsWith("早9")) return COLORS.early9;
  if (value.startsWith("中13")) return COLORS.mid13;
  if (value.startsWith("晚15")) return COLORS.late15;
  if (["年假", "不可排", "培训", "请假"].includes(value)) return COLORS.paleRed;
  if (["未入职", "离职", "停用"].includes(value)) return COLORS.paleGray;
  return COLORS.white;
}

async function createValidatedSchedule(spec, scenario, reportItem) {
  const current = scenario.cycles.find((item) => item.key === "current");
  const days = datesBetween(current.start, current.end);
  const firstDayColumn = columnName(3);
  const lastDayColumn = columnName(3 + days.length - 1);
  const restColumn = columnName(3 + days.length);
  const notesColumn = columnName(4 + days.length);
  const totalColumns = days.length + 5;
  const assignments = new Map();
  for (const row of reportItem.schedule_rows || []) {
    const suffix = row.position_name === "跨境-热线" ? "(热线)" : "";
    const lock = row.is_locked ? "(锁)" : "";
    assignments.set(`${row.employee_code}|${row.schedule_date}`, `${row.shift_name}${suffix}${lock}`);
  }

  const workbook = Workbook.create();
  const sheet = workbook.worksheets.add("经验证参考班表");
  sheet.showGridLines = false;
  sheet.getRange("A1:A2").merge();
  sheet.getRange("B1:B2").merge();
  sheet.getRange("C1:C2").merge();
  sheet.getRange(`${restColumn}1:${restColumn}2`).merge();
  sheet.getRange(`${notesColumn}1:${notesColumn}2`).merge();
  sheet.getRange("A1:C2").values = [["姓名", "花名", "岗位"], [null, null, null]];
  sheet.getRange(`${restColumn}1:${notesColumn}2`).values = [["休息天数", "备注"], [null, null]];
  sheet.getRange(`${firstDayColumn}1:${lastDayColumn}1`).values = [days.map(excelDate)];
  const weekdays = ["日", "一", "二", "三", "四", "五", "六"];
  sheet.getRange(`${firstDayColumn}2:${lastDayColumn}2`).values = [days.map((day) => `周${weekdays[excelDate(day).getUTCDay()]}`)];
  sheet.getRange(`${firstDayColumn}1:${lastDayColumn}1`).setNumberFormat("m/d");

  const rows = spec.common.employees.map((employee) => {
    const cells = days.map((day) => assignments.get(`${employee.code}|${day}`) || cellMarker(spec, scenario, employee, day));
    return [employee.name, employee.alias, employee.position, ...cells, null, `${employee.code}｜${reportItem.conclusion === "passed" ? "真实服务端验证通过" : "待复核"}`];
  });
  sheet.getRangeByIndexes(2, 0, rows.length, totalColumns).values = rows;
  for (let row = 3; row <= 9; row += 1) {
    const dayRange = `${firstDayColumn}${row}:${lastDayColumn}${row}`;
    sheet.getRange(`${restColumn}${row}`).formulas = [[`=COUNTBLANK(${dayRange})+COUNTIF(${dayRange},"年假")+COUNTIF(${dayRange},"不可排")+COUNTIF(${dayRange},"未入职")+COUNTIF(${dayRange},"离职")`]];
  }

  sheet.getRange(`A1:${notesColumn}2`).format.fill = COLORS.navy;
  sheet.getRange(`A1:${notesColumn}2`).format.font = { bold: true, color: COLORS.white };
  sheet.getRange(`A1:${notesColumn}2`).format.horizontalAlignment = "center";
  sheet.getRange(`A1:${notesColumn}2`).format.verticalAlignment = "center";
  sheet.getRange(`A1:${notesColumn}2`).format.borders = { preset: "all", style: "thin", color: COLORS.white };
  for (let index = 0; index < days.length; index += 1) {
    const day = excelDate(days[index]);
    if ([0, 6].includes(day.getUTCDay())) {
      const col = columnName(index + 3);
      sheet.getRange(`${col}1:${col}2`).format.fill = COLORS.weekend;
      sheet.getRange(`${col}1:${col}2`).format.font = { bold: true, color: COLORS.navy2 };
    }
  }
  sheet.getRange(`A3:${notesColumn}9`).format.borders = { preset: "all", style: "thin", color: COLORS.grid };
  sheet.getRange(`A3:${notesColumn}9`).format.verticalAlignment = "center";
  sheet.getRange("A3:C9").format.horizontalAlignment = "left";
  sheet.getRange(`${firstDayColumn}3:${restColumn}9`).format.horizontalAlignment = "center";
  sheet.getRange(`${notesColumn}3:${notesColumn}9`).format.fill = COLORS.paleAmber;
  sheet.getRange(`${restColumn}3:${restColumn}9`).format.fill = COLORS.paleBlue;
  for (let rowIndex = 0; rowIndex < rows.length; rowIndex += 1) {
    for (let dayIndex = 0; dayIndex < days.length; dayIndex += 1) {
      const value = rows[rowIndex][dayIndex + 3] || "";
      const cell = sheet.getCell(rowIndex + 2, dayIndex + 3);
      cell.format.fill = scheduleFill(value);
      if (["年假", "不可排", "培训", "请假"].includes(value)) cell.format.font = { bold: true, color: COLORS.red };
      if (["未入职", "离职"].includes(value)) cell.format.font = { color: COLORS.gray };
    }
  }
  setWidths(sheet, [12, 10, 14, ...days.map(() => 7.2), 10, 28]);
  sheet.getRange("1:2").format.rowHeight = 24;
  sheet.getRange("3:9").format.rowHeight = 28;
  sheet.freezePanes.freezeRows(2);
  sheet.freezePanes.freezeColumns(3);

  const facts = workbook.worksheets.add("核对说明");
  const factRows = [
    ["项目", "内容"],
    ["周期", `${current.start} 至 ${current.end}（${days.length}天）`],
    ["人员池", "UAT001～UAT007，共7人"],
    ["输入", reportItem.input.join(" → ")],
    ["预期", scenario.expected],
    ["实际", reportItem.actual_summary],
    ["冲突", `强冲突${reportItem.actual.hard_conflicts}；软解释${reportItem.actual.soft_conflicts}`],
    ["结论", reportItem.conclusion],
    ["允许空白", scenario.allowed_blank],
    ["绝不能出现", scenario.forbidden],
    ["用途", "只供人工核对，不可导入；班表事实来自隔离临时数据库真实服务端链路。"]
  ];
  facts.getRangeByIndexes(0, 0, factRows.length, 2).values = factRows;
  applyHeader(facts, 2);
  applyBody(facts, factRows.length - 1, 2);
  setWidths(facts, [22, 112]);
  facts.getRange(`B2:B${factRows.length}`).format.wrapText = true;
  facts.getRange(`A2:B${factRows.length}`).format.rowHeight = 48;

  await saveWorkbook(workbook, path.join(OUTPUT_DIR, scenario.folder, "90-经验证参考班表-不可导入.xlsx"));
}

async function updateAutomaticResults(spec, report) {
  const target = path.join(OUTPUT_DIR, "00-手动测试说明.xlsx");
  const blob = await FileBlob.load(target);
  const workbook = await SpreadsheetFile.importXlsx(blob);
  const sheet = workbook.worksheets.getItem("自动验证结果");
  const rows = report.scenarios.map((item) => [
    item.id,
    item.conclusion,
    item.solve_status,
    item.actual.cycle_days,
    item.actual.employee_pool_count,
    item.actual.scheduled_employee_count,
    item.actual.schedule_row_count,
    item.actual.hard_conflicts,
    item.actual.soft_conflicts,
    item.actual.version_count,
    item.actual_summary
  ]);
  sheet.getRange("A2:K11").clear({ applyTo: "contents" });
  sheet.getRangeByIndexes(1, 0, rows.length, 11).values = rows;
  sheet.getRange("B2:B11").format.fill = COLORS.paleTeal;
  sheet.getRange("B2:B11").format.font = { bold: true, color: COLORS.teal };
  await saveWorkbook(workbook, target);
}

async function buildBase(spec) {
  await fs.rm(OUTPUT_DIR, { recursive: true, force: true });
  await fs.mkdir(OUTPUT_DIR, { recursive: true });
  await createInstructions(spec);
  await createCommonSettings(spec);
  for (const file of commonFiles(spec)) {
    await createDataWorkbook(path.join(OUTPUT_DIR, "01-通用基础数据", file.name), file.headers, file.rows, file.options);
  }
  for (const scenario of spec.scenarios) {
    const folder = path.join(OUTPUT_DIR, scenario.folder);
    await fs.mkdir(folder, { recursive: true });
    for (const file of scenarioFiles(scenario)) {
      await createDataWorkbook(path.join(folder, file.name), file.headers, file.rows, file.options);
    }
  }
  const manifest = {
    package_name: spec.package_name,
    package_version: spec.version,
    architecture: "one_shared_base_plus_scenario_deltas",
    common_employee_count: spec.common.employees.length,
    generated_at: new Date().toISOString(),
    scenarios: spec.scenarios.map((scenario) => ({
      id: scenario.id,
      folder: scenario.folder,
      participant_pool: spec.common.employees.map((employee) => employee.code),
      files: scenarioFiles(scenario).map((file) => file.name)
    }))
  };
  await fs.writeFile(path.join(OUTPUT_DIR, "package-manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
  const python = process.platform === "win32" ? path.join(ROOT, ".venv", "Scripts", "python.exe") : path.join(ROOT, ".venv", "bin", "python");
  const templateBuild = spawnSync(python, [path.join(ROOT, "scripts", "build_standard_request_package_templates.py"), "--package", OUTPUT_DIR], { encoding: "utf8" });
  if (templateBuild.status !== 0) {
    throw new Error(`标准员工需求模板生成失败：${templateBuild.stderr || templateBuild.stdout}`);
  }
}

async function addValidatedResults(spec) {
  const report = JSON.parse(await fs.readFile(REPORT_PATH, "utf8"));
  if (report.status !== "passed" || report.scenarios.length !== spec.scenarios.length) {
    throw new Error(`Validation report is not complete: ${REPORT_PATH}`);
  }
  for (const scenario of spec.scenarios) {
    const item = report.scenarios.find((entry) => entry.id === scenario.id);
    if (!item) throw new Error(`Missing report scenario ${scenario.id}`);
    await createValidatedSchedule(spec, scenario, item);
  }
  await updateAutomaticResults(spec, report);
}

async function verifyRenderedWorkbooks() {
  const renderRoot = path.join(path.dirname(OUTPUT_DIR), "artifact-rendered");
  await fs.rm(renderRoot, { recursive: true, force: true });
  const pending = [OUTPUT_DIR];
  const workbooks = [];
  while (pending.length) {
    const current = pending.pop();
    for (const entry of await fs.readdir(current, { withFileTypes: true })) {
      const target = path.join(current, entry.name);
      if (entry.isDirectory()) pending.push(target);
      else if (entry.isFile() && entry.name.toLowerCase().endsWith(".xlsx")) workbooks.push(target);
    }
  }
  const report = [];
  for (const target of workbooks.sort()) {
    const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(target));
    const relative = path.relative(OUTPUT_DIR, target);
    const sheets = [];
    for (const sheet of workbook.worksheets.items) {
      const rendered = await workbook.render({ sheetName: sheet.name, autoCrop: "all", scale: 1, format: "png" });
      const output = path.join(renderRoot, relative.replace(/\.xlsx$/i, ""), `${sheet.name}.png`);
      await fs.mkdir(path.dirname(output), { recursive: true });
      await fs.writeFile(output, new Uint8Array(await rendered.arrayBuffer()));
      sheets.push(sheet.name);
    }
    report.push({ file: relative.replaceAll("\\", "/"), sheets });
  }
  const reportPath = path.join(path.dirname(OUTPUT_DIR), "artifact-render-report.json");
  await fs.writeFile(reportPath, `${JSON.stringify({ workbook_count: report.length, workbooks: report }, null, 2)}\n`, "utf8");
  console.log(reportPath);
}

const spec = JSON.parse(await fs.readFile(SPEC_PATH, "utf8"));
if (MODE === "build") await buildBase(spec);
else if (MODE === "validated") await addValidatedResults(spec);
else if (MODE === "verify") await verifyRenderedWorkbooks();
else throw new Error(`Unknown mode: ${MODE}`);
process.stdout.write(`${OUTPUT_DIR}\n`);
