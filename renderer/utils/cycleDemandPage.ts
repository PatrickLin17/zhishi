import type { ForecastImportLifecycleStatus } from "../components/controls/ForecastImportDialog";
import type { ImportLifecycleStatus } from "../components/controls/ImportButton";
import type { AnyRow, RequestWorkflowHistoryEntry, RequestWorkflowItem, RequestWorkflowSnapshot } from "../types";
import { rowValue } from "./rows";

export type ImportTone = "done" | "active" | "blocked" | "pending";
export type ImportStateStatus = ImportLifecycleStatus | ForecastImportLifecycleStatus;

export const CYCLE_DEMAND_REQUEST_MATRIX_AXIS_STORAGE_KEY = "scheduler:matrix-axis:cycle-demand-requests";
export const REQUEST_TEMPLATE_SCOPE_STORAGE_KEY = "scheduler:request-template-position-scope";
export const EMPTY_REQUEST_WORKFLOW: RequestWorkflowSnapshot = {
  summary: { must_follow: 0, pending_decision: 0, total: 0 },
  items: [],
};

export type ImportState = {
  label: string;
  status: ImportStateStatus;
  detail: string;
};

export type OperationFeedback = {
  source: "save" | "import" | "template";
  tone: "success" | "info" | "error";
  title: string;
  detail: string;
};

export type RequestDecisionFeedback = {
  requestId: number;
  employeeName: string;
  previousStatus: RequestWorkflowItem["decision_status"];
  message: string;
};

export type RequestHistoryState = {
  loading: boolean;
  error: string;
  rows: RequestWorkflowHistoryEntry[];
};

export function storedRequestTemplateScope(): string {
  try {
    return window.localStorage.getItem(REQUEST_TEMPLATE_SCOPE_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

export function validDate(value: string | undefined): boolean {
  return Boolean(value && !Number.isNaN(Date.parse(`${value}T00:00:00`)));
}

export function systemTimeLabel(value: string): string {
  if (!value) return "未记录时间";
  const parsed = new Date(value.includes("T") ? value : value.replace(" ", "T"));
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString("zh-CN", { hour12: false });
}

export function requestSnapshotLabel(snapshot: AnyRow): string {
  const content = rowValue(snapshot, "request_content");
  const status = rowValue(snapshot, "decision_status_label");
  if (!content && !status) return "无";
  return [content, status].filter(Boolean).join(" · ");
}

export function automaticCycleName(startDate: string, endDate: string): string {
  if (!validDate(startDate) || !validDate(endDate)) return "待确定日期的排班周期";
  const start = startDate.replaceAll("-", ".");
  const end = endDate.replaceAll("-", ".");
  return startDate === endDate ? `${start} 排班周期` : `${start} - ${end} 排班周期`;
}

export function previewForecastDraftRows(rows: AnyRow[]): AnyRow[] {
  return rows.map((row) => {
    const raw = Number(rowValue(row, "raw_forecast_volume"));
    const correction = Number(rowValue(row, "correction_percent"));
    const cpd = Number(rowValue(row, "forecast_cpd"));
    const manualMinimum = Number(rowValue(row, "manual_minimum_staff"));
    if (!Number.isFinite(raw) || !Number.isFinite(correction) || !Number.isFinite(cpd) || cpd <= 0 || correction < -100) return row;
    const effective = Math.round(Math.max(0, raw * (1 + correction / 100)) * 10000) / 10000;
    return { ...row, effective_forecast_volume: effective, required_staff: Math.max(manualMinimum || 0, Math.ceil(effective / cpd)) };
  });
}

export function importTone(status: ImportStateStatus): ImportTone {
  if (status === "failed" || status === "preflight-blocked" || status === "preview-blocked") return "blocked";
  if (status === "committed" || status === "confirmed") return "done";
  if (status === "dismissed" || status === "idle") return "pending";
  return "active";
}

export function importStatusLabel(status: ImportStateStatus): string {
  const labels: Record<ImportStateStatus, string> = {
    idle: "未开始",
    dismissed: "已关闭",
    validating: "预检中",
    "preflight-ready": "待确认导入",
    "preflight-blocked": "预检阻塞",
    committing: "提交中",
    committed: "已完成",
    choosing: "选择文件",
    previewing: "预览中",
    "preview-ready": "待确认预测",
    "preview-blocked": "预览阻塞",
    confirming: "确认中",
    confirmed: "已完成",
    failed: "失败",
  };
  return labels[status];
}
