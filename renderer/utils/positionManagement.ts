import type { AnyRow } from "../types";
import { rowValue } from "./rows";

export type PositionManagementIssue = {
  scope: "position" | "shift" | "staffing";
  rowIndex: number;
  field: string;
  message: string;
};

function decimalIssue(value: string, label: string, positive: boolean): string {
  const text = value.trim();
  if (!text) return `${label}不能为空`;
  if (!/^(?:\d+(?:\.\d+)?|\.\d+)$/.test(text)) return `${label}只能填写数字`;
  const number = Number(text);
  if (!Number.isFinite(number)) return `${label}不是有效数字`;
  if (positive && number <= 0) return `${label}必须大于 0`;
  return "";
}

function integerIssue(value: string, label: string, allowEmpty = false): string {
  const text = value.trim();
  if (allowEmpty && !text) return "";
  if (!/^\d+$/.test(text)) return `${label}必须是非负整数`;
  return "";
}

export function isValidPositiveDecimalInput(value: string): boolean {
  return /^(?:\d+(?:\.\d+)?|\.\d+)$/.test(value.trim()) && Number(value) > 0;
}

export function isValidNonNegativeIntegerInput(value: string): boolean {
  return /^\d+$/.test(value.trim());
}

export function positionManagementIssues(
  positions: AnyRow[],
  shifts: AnyRow[],
  staffingRows: AnyRow[],
): PositionManagementIssue[] {
  const issues: PositionManagementIssue[] = [];
  positions.forEach((row, rowIndex) => {
    if (!rowValue(row, "position_name").trim()) return;
    const message = decimalIssue(rowValue(row, "default_cpd"), "默认 CPD", true);
    if (message) issues.push({ scope: "position", rowIndex, field: "default_cpd", message });
  });
  shifts.forEach((row, rowIndex) => {
    if (!rowValue(row, "name").trim()) return;
    const message = decimalIssue(rowValue(row, "paid_hours"), "工时", true);
    if (message) issues.push({ scope: "shift", rowIndex, field: "paid_hours", message });
  });
  staffingRows.forEach((row, rowIndex) => {
    const minimum = rowValue(row, "minimum_staff");
    const maximum = rowValue(row, "maximum_staff");
    const minimumMessage = integerIssue(minimum, "最低人数");
    const maximumMessage = integerIssue(maximum, "最高人数", true);
    if (minimumMessage) issues.push({ scope: "staffing", rowIndex, field: "minimum_staff", message: minimumMessage });
    if (maximumMessage) issues.push({ scope: "staffing", rowIndex, field: "maximum_staff", message: maximumMessage });
    if (!minimumMessage && !maximumMessage && maximum.trim() && Number(maximum) < Number(minimum)) {
      issues.push({ scope: "staffing", rowIndex, field: "maximum_staff", message: "最高人数不能小于最低人数" });
    }
  });
  return issues;
}

export function issuesForRow(
  issues: PositionManagementIssue[],
  scope: PositionManagementIssue["scope"],
  rowIndex: number,
): PositionManagementIssue[] {
  return issues.filter((issue) => issue.scope === scope && issue.rowIndex === rowIndex);
}
