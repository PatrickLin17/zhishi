const naturalOrder = new Intl.Collator("zh-CN", { numeric: true, sensitivity: "base" });
import type { AnyRow, CandidateStatus, Cycle, IdentityField, MatrixAxis, MatrixCellClick, MatrixResponse } from "../types";
import { SHIFT_COLOR_PALETTE, SHIFT_DRAFT_KEY, SHIFT_DRAFT_STATE, shiftColumns } from "../constants";
import { employeeLabelFromRow } from "./date";
import { booleanLabel, newRow, rowValue, splitMultiValue, truthyCell } from "./rows";
import { confirmationLanguage } from "./terminology";

export function businessText(value: unknown): string {
  const text = String(value ?? "")
    .replace(/Backup/g, "跨岗支援")
    .replace(/lastday/gi, "最后可工作日")
    .replace(/CP-SAT unified objective solving/g, "正在计算符合规则的安排")
    .replace(/Reading solve result/g, "正在整理计算结果")
    .replace(/force=true/g, "强制应用")
    .replace(/软约束/g, "弱提示")
    .replace(/硬约束/g, "必须满足的规则")
    .replace(/\bOM\b/g, "排班负责人");
  return confirmationLanguage(text);
}

export function versionActionLabel(action: string): string {
  return ({
    baseline: "初始版本",
    auto_run: "自动排班",
    manual_adjust: "人工调整",
    local_reschedule: "局部重排",
    import_adjustment: "导入调整",
    rollback: "版本回滚",
  } as Record<string, string>)[action] || action || "版本";
}


/**
 * Version timelines identify snapshots by action and time. Minutes are not
 * enough because several versions can be created inside the same minute, so
 * the label keeps seconds and only adds the year when it is not the current one.
 */
export function versionMomentLabel(value: string | null | undefined): string {
  if (!value) return "";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  const two = (part: number) => String(part).padStart(2, "0");
  const year = parsed.getFullYear() === new Date().getFullYear() ? "" : `${parsed.getFullYear()}年`;
  return `${year}${parsed.getMonth() + 1}月${parsed.getDate()}日 ${two(parsed.getHours())}:${two(parsed.getMinutes())}:${two(parsed.getSeconds())}`;
}


export function ruleLabel(row: AnyRow): string {
  const raw = rowValue(row, "metadata_json");
  if (raw) {
    try {
      const metadata = JSON.parse(raw) as { rule?: string };
      if (metadata.rule) return metadata.rule;
    } catch {
      // Keep the table usable even when older rows have non-JSON metadata.
    }
  }
  const type = rowValue(row, "conflict_type");
  return /^[HS]\d{2}/.test(type) ? type.slice(0, 3) : "";
}


export function ruleDisplayLabel(rule: string, fallback = ""): string {
  const labels: Record<string, string> = {
    H01: "流入量承接",
    H02: "连续工作上限",
    H03: "班次间隔",
    H04: "休息目标与欠休",
    H05: "请假与不可排保护",
    H06: "人手上下限",
    H07: "岗位资格",
    H08: "每人每天一班",
    H09: "历史专项规则（已停用）",
    H10: "历史专项规则（已停用）",
    S01: "排班需求优先",
    S02: "避免连续工作6天",
    S03: "不拆单休",
    S04: "不晚到早切换",
    S05: "历史备注偏好（已停用）",
    S06: "历史连休保障（已停用）",
    S07: "历史专项规则（已停用）",
    S08: "周末公平",
    S09: "班次尽量均匀",
    S10: "跨岗支援公平",
    S11: "班次时段尽量连贯",
  };
  return labels[rule] || fallback || "排班规则";
}


export function conflictMetadata(row: AnyRow): Record<string, unknown> {
  const direct = row.metadata;
  if (direct && typeof direct === "object" && !Array.isArray(direct)) return direct as Record<string, unknown>;
  const raw = rowValue(row, "metadata_json");
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed as Record<string, unknown> : {};
  } catch {
    return {};
  }
}


export function conflictField<T>(row: AnyRow, key: string, fallback: T): T {
  const direct = row[key];
  if (direct !== undefined && direct !== null && direct !== "") return direct as T;
  const metadata = conflictMetadata(row);
  const value = metadata[key];
  return value !== undefined && value !== null && value !== "" ? value as T : fallback;
}


export function rootCauseLabel(value: string): string {
  const labels: Record<string, string> = {
    staffing_shortage: "人力不足",
    skill_shortage: "技能不足",
    rest_rule: "休息规则",
    request_conflict: "个人需求",
    locked_assignment: "锁定冲突",
    forecast_capacity_gap: "预测产能缺口",
    fairness_tradeoff: "公平性权衡",
    unknown: "待人工判断",
  };
  return labels[value] || (value ? `未识别（原始值：${value}）` : labels.unknown);
}


export function compactCount(value: unknown): string {
  if (value === undefined || value === null || value === "") return "-";
  const number = Number(value);
  return Number.isFinite(number) && !Number.isInteger(number) ? number.toFixed(1).replace(/\.0$/, "") : String(value);
}


export function nextShiftColor(rows: AnyRow[]): string {
  const used = new Set(rows.map((row) => rowValue(row, "color_hex").toUpperCase()).filter(Boolean));
  return SHIFT_COLOR_PALETTE.find((color) => !used.has(color)) ?? SHIFT_COLOR_PALETTE[rows.length % SHIFT_COLOR_PALETTE.length];
}


export function newShiftRow(rows: AnyRow[]): AnyRow {
  return {
    ...newRow(shiftColumns),
    [SHIFT_DRAFT_KEY]: `shift-draft-${Date.now()}-${rows.length}`,
    [SHIFT_DRAFT_STATE]: "active",
    color_hex: nextShiftColor(rows),
    is_work_shift: "是",
    start_time: "09:00",
    end_time: "18:00",
    paid_hours: 8,
    __start_time_source: "default",
  };
}


export function shiftDisplayName(row: AnyRow): string {
  const name = rowValue(row, "shift_name") || rowValue(row, "name");
  const start = rowValue(row, "start_time");
  return [name, start].filter(Boolean).join(" ");
}


export function shiftIdentity(row: AnyRow): string {
  const id = rowValue(row, "id") || rowValue(row, "shift_id");
  if (id) return `id:${id}`;
  const draftKey = rowValue(row, SHIFT_DRAFT_KEY);
  if (draftKey) return `draft:${draftKey}`;
  return "";
}


export function staffingIdentity(row: AnyRow): string {
  const positionName = rowValue(row, "position_name");
  const shiftId = rowValue(row, "shift_id");
  const draftKey = rowValue(row, SHIFT_DRAFT_KEY);
  const shiftKey = shiftId ? `id:${shiftId}` : draftKey ? `draft:${draftKey}` : "";
  return positionName && shiftKey ? `${positionName}@@${shiftKey}` : "";
}


export function staffingIdentityFromParts(positionName: string, shiftKey: string): string {
  return positionName && shiftKey ? `${positionName}@@${shiftKey}` : "";
}


export function shiftSupportsStaffing(row: AnyRow): boolean {
  return truthyCell(rowValue(row, "is_work_shift") || "是") && splitMultiValue(rowValue(row, "position_name")).length > 0;
}


export function activeStaffingCombos(shifts: AnyRow[]): Map<string, { row: AnyRow; positionName: string; shiftKey: string; order: number }> {
  const combos = new Map<string, { row: AnyRow; positionName: string; shiftKey: string; order: number }>();
  shifts.forEach((shift, shiftIndex) => {
    if (!shiftSupportsStaffing(shift)) return;
    const shiftKey = shiftIdentity(shift);
    if (!shiftKey) return;
    splitMultiValue(rowValue(shift, "position_name")).forEach((positionName, positionIndex) => {
      combos.set(staffingIdentityFromParts(positionName, shiftKey), {
        row: shift,
        positionName,
        shiftKey,
        order: shiftIndex * 1000 + positionIndex,
      });
    });
  });
  return combos;
}


export function shiftDisplayRows(shifts: AnyRow[]): Map<string, AnyRow> {
  const rows = new Map<string, AnyRow>();
  shifts.forEach((shift) => {
    const shiftKey = shiftIdentity(shift);
    if (shiftKey) rows.set(shiftKey, shift);
  });
  return rows;
}


export function staffingRowForCombo(positionName: string, shiftKey: string, shift: AnyRow): AnyRow {
  const shiftId = rowValue(shift, "id");
  return {
    position_name: positionName,
    shift_id: shiftId,
    [SHIFT_DRAFT_KEY]: shiftId ? "" : rowValue(shift, SHIFT_DRAFT_KEY),
    shift_name: rowValue(shift, "name"),
    start_time: rowValue(shift, "start_time"),
    end_time: rowValue(shift, "end_time"),
    color_hex: rowValue(shift, "color_hex"),
    minimum_staff: 1,
    maximum_staff: "",
    is_active: "是",
    __staffing_order: shiftKey,
  };
}


export function mergeStaffingRowsForShifts(currentRows: AnyRow[], shifts: AnyRow[]): AnyRow[] {
  const combos = activeStaffingCombos(shifts);
  let changed = false;
  const next = currentRows.map((row) => ({ ...row }));
  const existing = new Map(next.map((row) => [staffingIdentity(row), row]).filter(([key]) => Boolean(key)) as Array<[string, AnyRow]>);
  combos.forEach((combo, key) => {
    const current = existing.get(key);
    if (!current) {
      next.push(staffingRowForCombo(combo.positionName, combo.shiftKey, combo.row));
      changed = true;
      return;
    }
    const shiftId = rowValue(combo.row, "id");
    const updates: AnyRow = {
      shift_id: shiftId,
      [SHIFT_DRAFT_KEY]: shiftId ? "" : rowValue(combo.row, SHIFT_DRAFT_KEY),
      shift_name: rowValue(combo.row, "name"),
      start_time: rowValue(combo.row, "start_time"),
      end_time: rowValue(combo.row, "end_time"),
      color_hex: rowValue(combo.row, "color_hex"),
    };
    for (const [updateKey, updateValue] of Object.entries(updates)) {
      if (rowValue(current, updateKey) !== String(updateValue ?? "")) {
        current[updateKey] = updateValue;
        changed = true;
      }
    }
  });
  return changed ? next : currentRows;
}


export function derivedStaffingRows(staffingRows: AnyRow[], shifts: AnyRow[]): AnyRow[] {
  const combos = activeStaffingCombos(shifts);
  const displays = shiftDisplayRows(shifts);
  return staffingRows
    .map((row, index) => {
      const key = staffingIdentity(row);
      const combo = combos.get(key);
      const displayShift = combo?.row ?? displays.get(key.split("@@")[1] || "") ?? row;
      return {
        ...row,
        position_name: combo?.positionName ?? rowValue(row, "position_name"),
        shift_id: rowValue(displayShift, "id") || rowValue(row, "shift_id"),
        [SHIFT_DRAFT_KEY]: rowValue(displayShift, "id") ? "" : rowValue(displayShift, SHIFT_DRAFT_KEY) || rowValue(row, SHIFT_DRAFT_KEY),
        shift_name: rowValue(displayShift, "name") || rowValue(displayShift, "shift_name") || rowValue(row, "shift_name"),
        start_time: rowValue(displayShift, "start_time") || rowValue(row, "start_time"),
        end_time: rowValue(displayShift, "end_time") || rowValue(row, "end_time"),
        color_hex: rowValue(displayShift, "color_hex") || rowValue(row, "color_hex"),
        is_active: rowValue(row, "is_active") ? booleanLabel(rowValue(row, "is_active")) : "是",
        __staffing_order: combo?.order ?? 100000 + index,
      };
    })
    .sort((left, right) => {
      const leftActive = truthyCell(rowValue(left, "is_active"));
      const rightActive = truthyCell(rowValue(right, "is_active"));
      if (leftActive !== rightActive) return leftActive ? -1 : 1;
      const orderDelta = Number(left.__staffing_order ?? 0) - Number(right.__staffing_order ?? 0);
      if (orderDelta) return orderDelta;
      return naturalOrder.compare(`${shiftDisplayName(left)}-${rowValue(left, "position_name")}`, `${shiftDisplayName(right)}-${rowValue(right, "position_name")}`);
    });
}


export function mergeStaffingEdits(currentRows: AnyRow[], editedRows: AnyRow[]): AnyRow[] {
  const next = [...currentRows];
  const indexes = new Map(next.map((row, index) => [staffingIdentity(row), index]).filter(([key]) => Boolean(key)) as Array<[string, number]>);
  editedRows.forEach((row) => {
    const key = staffingIdentity(row);
    if (!key) return;
    const existingIndex = indexes.get(key);
    if (existingIndex === undefined) {
      indexes.set(key, next.length);
      next.push(row);
      return;
    }
    next[existingIndex] = { ...next[existingIndex], ...row };
  });
  return next;
}


export function shiftLooseFingerprint(row: AnyRow): string {
  return [
    rowValue(row, "name") || rowValue(row, "shift_name"),
    rowValue(row, "start_time"),
    rowValue(row, "end_time"),
    rowValue(row, "position_name"),
    rowValue(row, "color_hex").toUpperCase(),
  ].join("|").toLowerCase();
}


export function resolveSavedShiftId(sourceShift: AnyRow | undefined, savedShifts: AnyRow[]): string {
  if (!sourceShift) return "";
  const existingId = rowValue(sourceShift, "id") || rowValue(sourceShift, "shift_id");
  if (existingId && savedShifts.some((shift) => rowValue(shift, "id") === existingId)) return existingId;
  const shiftCode = rowValue(sourceShift, "shift_code");
  if (shiftCode) {
    const byCode = savedShifts.find((shift) => rowValue(shift, "shift_code") === shiftCode);
    if (byCode) return rowValue(byCode, "id");
  }
  const fingerprint = shiftLooseFingerprint(sourceShift);
  const looseMatches = savedShifts.filter((shift) => shiftLooseFingerprint(shift) === fingerprint);
  return looseMatches.length === 1 ? rowValue(looseMatches[0], "id") : "";
}


export function staffingRowsForSave(rows: AnyRow[], sourceShifts: AnyRow[], savedShifts: AnyRow[]): AnyRow[] {
  const shiftByDraftKey = new Map(sourceShifts.map((shift) => [rowValue(shift, SHIFT_DRAFT_KEY), shift]).filter(([key]) => Boolean(key)) as Array<[string, AnyRow]>);
  return rows
    .map((row) => {
      const shiftId = rowValue(row, "shift_id") || resolveSavedShiftId(shiftByDraftKey.get(rowValue(row, SHIFT_DRAFT_KEY)), savedShifts);
      return {
        ...row,
        shift_id: shiftId,
        maximum_staff: rowValue(row, "maximum_staff"),
      };
    })
    .filter((row) => rowValue(row, "position_name") && rowValue(row, "shift_id"));
}


export function paramsFromRow(row: AnyRow): Record<string, unknown> {
  const raw = rowValue(row, "params_json") || "{}";
  try {
    const parsed = JSON.parse(raw) as unknown;
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}


export function updateRuleParam(rows: AnyRow[], rowIndex: number, key: string, value: unknown): AnyRow[] {
  return rows.map((row, index) => {
    if (index !== rowIndex) return row;
    return { ...row, params_json: JSON.stringify({ ...paramsFromRow(row), [key]: value }) };
  });
}


export function ruleTypeLabel(category: string): string {
  if (category === "hard") return "强规则";
  if (category === "soft") return "偏好规则";
  return "规则";
}


export function severityLabel(value: string): string {
  if (value === "error") return "强冲突";
  if (value === "warning") return "弱提示";
  return value || "提示";
}


export function isResolvedConflict(row: AnyRow): boolean {
  const status = rowValue(row, "resolution_status");
  return status === "offline_resolved" || status === "closed";
}


export function candidateStatusLabel(value: CandidateStatus | string): string {
  if (value === "recommended") return "推荐";
  if (value === "possible") return "可用";
  if (value === "risky") return "有风险";
  if (value === "unavailable") return "不可用";
  return value || "候选";
}


export function cleanShiftCellValue(value: string): string {
  return value.replace(/\[锁\]\s*$/, "").trim();
}


export function orderedDateRange(left: string, right: string): { start: string; end: string } {
  if (!left) return { start: right, end: right };
  if (!right) return { start: left, end: left };
  return left <= right ? { start: left, end: right } : { start: right, end: left };
}


export function employeeIdFromMatrixCell(cell: MatrixCellClick): number | null {
  const raw = cell.column.key.startsWith("employee:")
    ? cell.column.key.slice("employee:".length)
    : rowValue(cell.row, "_row_employee_id");
  const parsed = Number(raw || 0);
  return parsed ? parsed : null;
}


export function dateFromMatrixCell(cell: MatrixCellClick): string {
  return cell.column.key.startsWith("date:") ? cell.column.key.slice("date:".length) : rowValue(cell.row, "_row_date");
}


export function localCellText(row: AnyRow): string {
  const oldShift = rowValue(row, "old_shift_name") || "休息";
  const newShift = rowValue(row, "new_shift_name") || "休息";
  const oldPosition = rowValue(row, "old_position_name");
  const newPosition = rowValue(row, "new_position_name");
  const positionText = oldPosition || newPosition ? `；${oldPosition || "未指定"} -> ${newPosition || "未指定"}` : "";
  return `${rowValue(row, "date")} ${rowValue(row, "employee_name") || rowValue(row, "employee_id")}：${oldShift} -> ${newShift}${positionText}`;
}


export function unchangedReasonLabel(value: string): string {
  if (value === "locked") return "锁定";
  if (value === "manual_preserved") return "人工保留";
  if (value === "out_of_position_scope") return "不在所选岗位内";
  return "未变化";
}


export function scoreTone(score: number): string {
  if (score >= 90) return "ok";
  if (score >= 75) return "good";
  if (score >= 60) return "warning";
  return "blocked";
}


export function scoreComponentLabel(value: string): string {
  const labels: Record<string, string> = {
    coverage: "覆盖",
    hard_conflicts: "强冲突",
    soft_conflicts: "弱提示",
    staffing_gaps: "人力缺口",
    requests: "个人需求",
    rest_target: "休息目标",
    weekend_fairness: "周末公平",
    night_shift_fairness: "晚班公平",
    backup_usage: "跨岗支援",
    rest_debt: "欠休",
    shift_continuity: "班次时段连贯",
  };
  return labels[value] || value;
}


export function adjustCellText(row: AnyRow): string {
  const oldShift = rowValue(row, "old_shift_name") || "空";
  const newShift = rowValue(row, "new_shift_name") || "空";
  const locked = rowValue(row, "new_locked") === "true" ? "；新单元格锁定" : "";
  return `${rowValue(row, "employee_name") || rowValue(row, "employee_id")}：${oldShift} -> ${newShift}${locked}`;
}


export function cycleDates(cycle: Cycle | undefined, requestRows: AnyRow[]): string[] {
  if (!cycle) return [...new Set(requestRows.map((row) => rowValue(row, "request_date")).filter(Boolean))].sort();
  const dates: string[] = [];
  const current = new Date(`${cycle.start_date}T00:00:00Z`);
  const end = new Date(`${cycle.end_date}T00:00:00Z`);
  while (current <= end) {
    dates.push(current.toISOString().slice(0, 10));
    current.setUTCDate(current.getUTCDate() + 1);
  }
  return dates;
}


export function requestCellLabel(row: AnyRow): string {
  const workflowContent = rowValue(row, "request_content");
  const workflowStatus = rowValue(row, "decision_status_label");
  if (workflowContent) return workflowStatus ? `${workflowContent}（${workflowStatus}）` : workflowContent;
  const rawValue = rowValue(row, "raw_value");
  if (rawValue) return rawValue;
  const requestType = rowValue(row, "request_type");
  const targetShift = rowValue(row, "target_shift_name");
  const leaveType = rowValue(row, "leave_type");
  const remarks = rowValue(row, "remarks");
  const labels: Record<string, string> = {
    avoid: "避免",
    lastday: "最后一天",
    leave: leaveType || "请假",
    training: "培训（整班不可排）",
    must_work: "上班",
    note: remarks || "备注",
    prefer: "偏好",
    rest_prefer: "休息",
    unavailable: "不可排",
  };
  const label = labels[requestType] || requestType;
  if (label && targetShift) return `${label}:${targetShift}`;
  return label || targetShift || remarks;
}


export function buildRequestMatrix(
  requestRows: AnyRow[],
  rowAxis: MatrixAxis,
  cycle: Cycle | undefined,
  employeeLabelFields: IdentityField[],
): MatrixResponse {
  const people = new Map<string, string>();
  const values = new Map<string, string[]>();
  for (const row of requestRows) {
    if (rowValue(row, "source") === "existing_request_template_remark") continue;
    const employeeKey = rowValue(row, "employee_id") || rowValue(row, "employee_name") || "unassigned";
    const employeeLabel = employeeLabelFromRow(row, employeeLabelFields);
    const requestDate = rowValue(row, "request_date");
    if (!requestDate) continue;
    people.set(employeeKey, employeeLabel);
    const cellKey = `${requestDate}|${employeeKey}`;
    const label = requestCellLabel(row);
    const existing = values.get(cellKey) ?? [];
    if (label && !existing.includes(label)) values.set(cellKey, [...existing, label]);
  }
  const dates = cycleDates(cycle, requestRows);
  const personEntries = [...people.entries()];
  if (rowAxis === "date") {
    const columns: [string, string][] = [["row_label", "日期"], ...personEntries.map(([key, label]): [string, string] => [`employee:${key}`, label])];
    const rows = dates.map((date) => Object.fromEntries([
      ["row_label", date],
      ["_row_date", date],
      ...personEntries.map(([key]) => [`employee:${key}`, (values.get(`${date}|${key}`) ?? []).join("；")]),
    ]));
    return { row_axis: "date", column_axis: "employee", columns, rows };
  }
  const columns: [string, string][] = [["row_label", "员工"], ...dates.map((date): [string, string] => [`date:${date}`, date])];
  const rows = personEntries.map(([key, label]) => Object.fromEntries([
    ["row_label", label],
    ["_row_employee_id", key],
    ...dates.map((date) => [`date:${date}`, (values.get(`${date}|${key}`) ?? []).join("；")]),
  ]));
  return { row_axis: "employee", column_axis: "date", columns, rows };
}
