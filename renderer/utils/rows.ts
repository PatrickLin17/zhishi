import type { AnyRow, ColumnDef, RemovedRow, SelectOption } from "../types";

const naturalOrder = new Intl.Collator("zh-CN", { numeric: true, sensitivity: "base" });

export function rowValue(row: AnyRow, key: string): string {
  const value = row[key];
  return value === undefined || value === null ? "" : String(value);
}


export function copyRows(rows: AnyRow[]): AnyRow[] {
  return rows.map((row) => ({ ...row }));
}


export function sortCellValue(row: AnyRow, column: ColumnDef): unknown {
  return column.sortValue ? column.sortValue(row) : row[column.key];
}


export function compareCellValues(left: unknown, right: unknown, column: ColumnDef): number {
  const leftEmpty = left === undefined || left === null || left === "";
  const rightEmpty = right === undefined || right === null || right === "";
  if (leftEmpty && rightEmpty) return 0;
  if (leftEmpty) return 1;
  if (rightEmpty) return -1;
  if (column.type === "number") {
    const leftNumber = Number(left);
    const rightNumber = Number(right);
    if (Number.isFinite(leftNumber) && Number.isFinite(rightNumber)) return leftNumber - rightNumber;
  }
  if (column.type === "date") {
    const leftTime = Date.parse(String(left));
    const rightTime = Date.parse(String(right));
    if (!Number.isNaN(leftTime) && !Number.isNaN(rightTime)) return leftTime - rightTime;
  }
  if (column.type === "boolean") return Number(truthyCell(String(left))) - Number(truthyCell(String(right)));
  return naturalOrder.compare(String(left), String(right));
}


export function updateCell(rows: AnyRow[], rowIndex: number, key: string, value: string): AnyRow[] {
  return rows.map((row, index) => (index === rowIndex ? { ...row, [key]: value } : row));
}


export function separateRows(rows: AnyRow[], selected: AnyRow[]): { remaining: AnyRow[]; removed: RemovedRow[] } {
  const selectedRows = new Set(selected);
  const removed: RemovedRow[] = [];
  const remaining = rows.filter((row, index) => {
    if (!selectedRows.has(row)) return true;
    removed.push({ row, index });
    return false;
  });
  return { remaining, removed };
}


export function restoreRows(rows: AnyRow[], removed: RemovedRow[]): AnyRow[] {
  const next = [...rows];
  for (const item of [...removed].sort((left, right) => left.index - right.index)) {
    next.splice(Math.min(item.index, next.length), 0, item.row);
  }
  return next;
}


export function newRow(columns: ColumnDef[]): AnyRow {
  return Object.fromEntries(columns.map((column) => [column.key, column.type === "number" ? 0 : column.type === "boolean" ? "是" : ""]));
}


export function hasMeaningfulDraftValue(row: AnyRow, key: string): boolean {
  const value = rowValue(row, key).trim();
  return Boolean(value && value !== "0");
}


export function isBlankDraftRow(row: AnyRow, meaningfulKeys: string[]): boolean {
  return !rowValue(row, "id") && meaningfulKeys.every((key) => !hasMeaningfulDraftValue(row, key));
}


export function pruneBlankDraftRows(rows: AnyRow[], meaningfulKeys: string[]): AnyRow[] {
  return rows.filter((row) => !isBlankDraftRow(row, meaningfulKeys));
}


export function appendDraftRow(rows: AnyRow[], draft: AnyRow, meaningfulKeys: string[]): AnyRow[] {
  return [...pruneBlankDraftRows(rows, meaningfulKeys), draft];
}


export function truthyCell(value: string): boolean {
  return ["1", "true", "True", "yes", "Yes", "Y", "y", "是", "启用", "active"].includes(value);
}


export function booleanLabel(value: string): string {
  return truthyCell(value) ? "是" : "否";
}


export function activePositionOptions(rows: AnyRow[]): Array<{ label: string; value: string }> {
  return rows
    .filter((row) => booleanLabel(rowValue(row, "is_active")) === "是")
    .map((row) => rowValue(row, "position_name").trim())
    .filter(Boolean)
    .map((position) => ({ label: position, value: position }));
}


export function withPositionOptions(columns: ColumnDef[], options: Array<{ label: string; value: string }>, keys: string[], type: ColumnDef["type"] = "select"): ColumnDef[] {
  return columns.map((column) => (keys.includes(column.key) ? { ...column, type, options, placeholder: "未选择" } : column));
}


export function splitMultiValue(value: string): string[] {
  return value
    .replace(/\r?\n/g, "、")
    .split(/[、,，;；]/)
    .map((item) => item.trim())
    .filter(Boolean)
    .filter((item, index, items) => items.indexOf(item) === index);
}


export function joinMultiValue(values: string[]): string {
  return values.map((item) => item.trim()).filter(Boolean).join("、");
}


export function optionsWithValues(options: SelectOption[], values: string[]): SelectOption[] {
  const result = [...options];
  for (const value of values) {
    if (value && !result.some((option) => option.value === value)) {
      result.push({ label: value, value });
    }
  }
  return result;
}
