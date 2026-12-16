import { IconButton } from "./IconButton";
import { DownloadSimple as ArrowDownToLine, SpinnerGap as Loader2 } from "@phosphor-icons/react";
import { Suspense, lazy, useEffect, useRef, useState } from "react";
import { scheduler } from "../../api";
import type { ImportCommitResult, ImportPreflightReport, Notify } from "../../types";
import { failureMessage } from "../../utils/errors";

const loadImportPreflightDialog = () => import("../feedback/ImportPreflightDialog");
const ImportPreflightDialog = lazy(() => (
  loadImportPreflightDialog().then((module) => ({ default: module.ImportPreflightDialog }))
));

export type ImportLifecycleStatus = "idle" | "dismissed" | "validating" | "preflight-ready" | "preflight-blocked" | "committing" | "committed" | "failed";

export function ImportButton({
  importType,
  cycleId,
  onImported,
  onError,
  label = "导入 Excel",
  beforeImport,
  onStatusChange,
  requestPayload,
  onPreview,
  onCommitted,
  active = true,
}: {
  importType: string;
  cycleId?: number | null;
  onImported: Notify;
  onError?: Notify;
  label?: string;
  beforeImport?: () => boolean | Promise<boolean>;
  onStatusChange?: (status: ImportLifecycleStatus, detail?: string) => void;
  requestPayload?: Record<string, unknown>;
  onPreview?: (report: ImportPreflightReport) => void;
  onCommitted?: (result: ImportCommitResult) => void;
  active?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<ImportPreflightReport | null>(null);
  const [selectedPath, setSelectedPath] = useState("");
  const [selectedPayload, setSelectedPayload] = useState<Record<string, unknown>>({});
  const [dialogOpen, setDialogOpen] = useState(false);
  const [restoreDialogFocus, setRestoreDialogFocus] = useState(true);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const requiresCycle = !["employee", "shift", "productivity"].includes(importType);
  const missingCycle = requiresCycle && !cycleId;

  function dismissPreflight(restoreFocus = true) {
    setRestoreDialogFocus(restoreFocus);
    setDialogOpen(false);
    onStatusChange?.("dismissed");
  }

  useEffect(() => {
    if (active || !dialogOpen) return;
    dismissPreflight(false);
  }, [active, dialogOpen]);

  async function runImport() {
    if (beforeImport && !(await beforeImport())) {
      onStatusChange?.("dismissed");
      return;
    }
    if (missingCycle) {
      onStatusChange?.("failed", "请先选择周期");
      (onError ?? onImported)("请先选择周期");
      return;
    }
    try {
      const path = await scheduler.pickFile();
      if (!path) {
        onStatusChange?.("dismissed");
        return;
      }
      // The dialog owns the antd table chunk; start loading it while the backend validates.
      void loadImportPreflightDialog().catch(() => undefined);
      setBusy(true);
      onStatusChange?.("validating", "正在执行导入预检");
      const payloadSnapshot = { ...(requestPayload || {}) };
      const result = await scheduler.post<ImportPreflightReport>(`/imports/${importType}/validate`, {
        path,
        cycle_id: cycleId,
        ...payloadSnapshot,
      });
      setSelectedPath(path);
      setSelectedPayload(payloadSnapshot);
      setReport(result);
      setRestoreDialogFocus(true);
      setDialogOpen(true);
      onPreview?.(result);
      onStatusChange?.(result.ready ? "preflight-ready" : "preflight-blocked", result.ready ? `预检通过，待确认导入 ${result.valid_rows} 条` : `预检未通过，${result.error_rows} 行错误`);
    } catch (error) {
      const detail = failureMessage(label, error);
      onStatusChange?.("failed", detail);
      if (!onStatusChange) (onError ?? onImported)(detail, "error");
    } finally {
      setBusy(false);
    }
  }
  async function confirmImport() {
    if (!report) return;
    setBusy(true);
    try {
      onStatusChange?.("committing", "正在提交导入结果");
      const result = await scheduler.post<ImportCommitResult>(`/imports/${importType}/commit`, {
        cycle_id: cycleId,
        rows: report.rows,
        mapping: report.field_mapping_used,
        ...selectedPayload,
      });
      setDialogOpen(false);
      onStatusChange?.("committed", `已导入 ${result.imported} 条${result.warnings.length ? `，${result.warnings.length} 条提醒` : ""}`);
      onCommitted?.(result);
      onImported(`已导入 ${result.imported} 条${result.warnings.length ? `，${result.warnings.length} 条提醒` : ""}`);
    } catch (error) {
      const detail = failureMessage("确认导入", error);
      onStatusChange?.("failed", detail);
      if (!onStatusChange) (onError ?? onImported)(detail, "error");
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <IconButton
        buttonRef={triggerRef}
        icon={busy ? Loader2 : ArrowDownToLine}
        label={label}
        onClick={runImport}
        spinning={busy}
        disabled={busy || missingCycle}
        disabledReason={missingCycle ? "请先选择周期" : "正在导入"}
      />
      {report && (
        <Suspense fallback={null}>
          <ImportPreflightDialog
            open={dialogOpen}
            report={report}
            path={selectedPath}
            busy={busy}
            restoreFocus={restoreDialogFocus}
            returnFocusTo={triggerRef.current}
            onConfirm={() => void confirmImport()}
            onClose={() => dismissPreflight(true)}
            onExitComplete={() => {
              setReport(null);
              setSelectedPayload({});
            }}
          />
        </Suspense>
      )}
    </>
  );
}
