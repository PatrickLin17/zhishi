import type { ReactNode } from "react";
import type { AnyRow, DateFormat, IdentityField } from "../types";
import { rowValue } from "./rows";

const WEEKDAY_LABELS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

export function dateParts(value: string): { year: number; month: number; day: number } | null {
  const text = value.trim();
  if (!text) return null;
  const dateText = text.includes("T") ? text.slice(0, 10) : text;
  const match = dateText.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
  return { year, month, day };
}


export function isDateLike(value: string): boolean {
  return Boolean(dateParts(value));
}


export function formatDate(value: string, dateFormat: DateFormat): string {
  const parts = dateParts(value);
  if (!parts) return value;
  if (dateFormat === "yyyy/m/d") return `${parts.year}/${parts.month}/${parts.day}`;
  if (dateFormat === "m月d日") return `${parts.month}月${parts.day}日`;
  return `${parts.year}-${String(parts.month).padStart(2, "0")}-${String(parts.day).padStart(2, "0")}`;
}


export function weekdayLabel(value: string): string {
  const parts = dateParts(value);
  if (!parts) return "";
  return WEEKDAY_LABELS[new Date(Date.UTC(parts.year, parts.month - 1, parts.day)).getUTCDay()];
}


export function dateHeader(value: string, dateFormat: DateFormat): ReactNode {
  if (!isDateLike(value)) return value;
  return (
    <span className="date-header">
      <strong>{formatDate(value, dateFormat)}</strong>
      <small>{weekdayLabel(value)}</small>
    </span>
  );
}


export function sameIdentityFields(left: IdentityField[], right: IdentityField[]): boolean {
  return left.length === right.length && left.every((field, index) => field === right[index]);
}


export function employeeLabelFromRow(row: AnyRow, fields: IdentityField[]): string {
  const values: Record<IdentityField, string> = {
    name: rowValue(row, "employee_name") || rowValue(row, "name"),
    alias: rowValue(row, "alias"),
    employee_code: rowValue(row, "employee_code"),
  };
  if (sameIdentityFields(fields, ["name", "alias"])) {
    if (values.name && values.alias) return `${values.name}(${values.alias})`;
    return values.name || values.alias || values.employee_code || "未匹配员工";
  }
  const parts = fields.map((field) => values[field]).filter(Boolean);
  return parts.join(" / ") || values.name || values.alias || values.employee_code || "未匹配员工";
}
