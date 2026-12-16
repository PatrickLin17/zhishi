import { OVERLAY_BACKDROP_TRANSITION, OVERLAY_PANEL_TRANSITION } from "../../motion";
import { failureMessage } from "../../utils/errors";
import { GlassSelect } from "./GlassSelect";
import { NumericInput } from "./NumericInput";
import { DownloadSimple as ArrowDownToLine, ArrowsClockwise as RefreshCw, FloppyDisk as Save, X } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { scheduler } from "../../api";
import type { ForecastPreview } from "../../types";
import { EditableGrid } from "../tables/EditableGrid";
import { useDialogFocus } from "../../hooks/useDialogFocus";

export type ForecastImportLifecycleStatus = "idle" | "dismissed" | "choosing" | "previewing" | "preview-ready" | "preview-blocked" | "confirming" | "confirmed" | "failed";

export function ForecastImportDialog({
  cycleId,
  onClose,
  onImported,
  onError,
  onStatusChange,
  active = true,
}: {
  cycleId: number;
  onClose: () => void;
  onImported: (message: string) => void;
  onError: (message: string) => void;
  onStatusChange?: (status: ForecastImportLifecycleStatus, detail?: string) => void;
  active?: boolean;
}) {
  const [path, setPath] = useState("");
  const [sheetName, setSheetName] = useState("0");
  const [sheets, setSheets] = useState<string[]>([]);
  const [headerRow, setHeaderRow] = useState(1);
  const [preview, setPreview] = useState<ForecastPreview | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [correctionMode, setCorrectionMode] = useState<"preserve" | "reset">("preserve");
  const [busy, setBusy] = useState(false);
  const [visible, setVisible] = useState(true);
  const [restoreFocus, setRestoreFocus] = useState(true);
  const dialogRef = useRef<HTMLElement | null>(null);
  const headingId = useId();
  const descriptionId = useId();
  const dismiss = () => {
    onStatusChange?.("dismissed");
    setRestoreFocus(true);
    setVisible(false);
  };
  useDialogFocus(dialogRef, { onDismiss: dismiss, dismissible: !busy, active: visible, restoreFocus });
  useEffect(() => {
    if (active || !visible) return;
    onStatusChange?.("dismissed");
    setRestoreFocus(false);
    setVisible(false);
  }, [active, onStatusChange, visible]);
  const mappedSheetName = (value = sheetName) => (/^\d+$/.test(value.trim()) ? Number(value) : value.trim());
  async function loadPreview(nextPath = path, nextMapping = mapping, nextSheetName = sheetName) {
    if (!nextPath) return;
    setBusy(true);
    try {
      onStatusChange?.("previewing", "正在读取并预览流入量预测");
      const result = await scheduler.post<ForecastPreview>("/imports/forecast/preview", {
        cycle_id: cycleId,
        path: nextPath,
        sheet_name: mappedSheetName(nextSheetName),
        header_row: headerRow,
        mapping: Object.keys(nextMapping).length ? nextMapping : undefined,
        correction_mode: correctionMode,
      });
      setPreview(result);
      setMapping(result.mapping);
      onStatusChange?.(result.ready ? "preview-ready" : "preview-blocked", result.ready ? `预览可确认，${result.rows.length} 条有效时段` : "预览未通过，请检查字段映射和警告");
    } catch (error) {
      const detail = failureMessage("读取流入量预测", error);
      onStatusChange?.("failed", detail);
      if (!onStatusChange) onError(detail);
    } finally {
      setBusy(false);
    }
  }
  async function chooseFile() {
    try {
      onStatusChange?.("choosing", "正在选择流入量预测文件");
      const selected = await scheduler.pickFile();
      if (!selected) {
        onStatusChange?.("dismissed");
        return;
      }
      const source = await scheduler.post<{ sheets: string[] }>("/import-sheets", { path: selected });
      const initialSheet = source.sheets[0] ?? "0";
      setPath(selected);
      setSheets(source.sheets);
      setSheetName(initialSheet);
      setPreview(null);
      setMapping({});
      await loadPreview(selected, {}, initialSheet);
    } catch (error) {
      const detail = failureMessage("选择流入量预测文件", error);
      onStatusChange?.("failed", detail);
      if (!onStatusChange) onError(detail);
    }
  }
  async function confirm() {
    if (!preview?.ready) return;
    setBusy(true);
    try {
      onStatusChange?.("confirming", "正在确认写入流入量预测");
      const result = await scheduler.post<{ imported: number }>("/imports/forecast/confirm", {
        cycle_id: cycleId,
        rows: preview.rows,
        mapping,
        sheet_name: mappedSheetName(),
        correction_mode: correctionMode,
      });
      onStatusChange?.("confirmed", `已确认 ${result.imported} 条流入量预测`);
      onImported(`已确认 ${result.imported} 条流入量预测`);
      setRestoreFocus(true);
      setVisible(false);
    } catch (error) {
      const detail = failureMessage("确认流入量预测", error);
      onStatusChange?.("failed", detail);
      if (!onStatusChange) onError(detail);
    } finally {
      setBusy(false);
    }
  }
  const mappingOptions = [
    ["", "不导入"],
    ["forecast_date", "日期"],
    ["forecast_hour", "时段 / 开始时间"],
    ["shift_name", "班次（可选）"],
    ["position_name", "岗位（可选）"],
    ["forecast_volume", "流入量"],
  ] as const;
  return createPortal(
    <AnimatePresence onExitComplete={onClose}>
      {visible && (
    <motion.div className="dialog-backdrop import-dialog-backdrop" role="presentation" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={OVERLAY_BACKDROP_TRANSITION}>
      <motion.section ref={dialogRef} className="forecast-dialog" role="dialog" aria-modal="true" aria-labelledby={headingId} aria-describedby={descriptionId} aria-busy={busy} tabIndex={-1} initial={{ opacity: 0, y: 8, scale: 0.985 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 8, scale: 0.985 }} transition={OVERLAY_PANEL_TRANSITION}>
        <div className="dialog-heading">
          <div>
            <h2 id={headingId}>导入流入量预测</h2>
            <p id={descriptionId}>选择文件、核对列名对应的字段，再确认预览。</p>
          </div>
          <button type="button" className="icon-only-button" aria-label="关闭流入量预测导入" title="关闭流入量预测导入" data-dialog-initial-focus onClick={dismiss} disabled={busy}><X size={18} /></button>
        </div>
        <div className="dialog-scroll-content forecast-import-scroll">
          <div className="forecast-source-row">
            <button type="button" className="button" onClick={() => void chooseFile()} disabled={busy}><ArrowDownToLine size={16} />选择 Excel</button>
            <span className="selected-file" title={path}>{path ? path.split(/[\\/]/).pop() : "尚未选择文件"}</span>
            <label>工作表
              {sheets.length > 0 ? (
                <GlassSelect
                  value={sheetName}
                  options={sheets.map((sheet) => ({ label: sheet, value: sheet }))}
                  placeholder="选择工作表"
                  ariaLabel="工作表"
                  allowEmpty={false}
                  onChange={setSheetName}
                />
              ) : <input value={sheetName} onChange={(event) => setSheetName(event.target.value)} />}
            </label>
            <label>表头行<NumericInput min={1} value={headerRow} aria-label="表头行" onValueChange={(value) => setHeaderRow(Number(value || 1))} /></label>
            <button type="button" className="button" onClick={() => void loadPreview()} disabled={!path || busy}><RefreshCw size={16} />更新预览</button>
          </div>
          {preview && (
            <>
              <div className="mapping-grid">
                {preview.columns.map((column) => (
                  <label key={column}>
                    <span>{column}</span>
                    <GlassSelect
                      value={mapping[column] ?? ""}
                      options={mappingOptions.map(([value, label]) => ({ label, value }))}
                      placeholder="不导入"
                      ariaLabel={`${column} 的导入字段`}
                      onChange={(nextValue) => setMapping({ ...mapping, [column]: nextValue })}
                    />
                  </label>
                ))}
              </div>
              <div className="dialog-note">映射调整后点击“更新预览”。日期、流入量及“时段 / 开始时间”或班次为必填。</div>
              <div className="forecast-correction-choice" role="group" aria-label="再次导入时如何处理已有预测修正">
                <span>已有修正</span>
                <div className="forecast-correction-mode">
                  <button type="button" className={correctionMode === "preserve" ? "is-selected" : ""} aria-pressed={correctionMode === "preserve"} onClick={() => setCorrectionMode("preserve")} disabled={busy}>保留相同记录</button>
                  <button type="button" className={correctionMode === "reset" ? "is-selected" : ""} aria-pressed={correctionMode === "reset"} onClick={() => setCorrectionMode("reset")} disabled={busy}>重置为 0%</button>
                </div>
                <small>切换后请更新预览。</small>
              </div>
              {preview.warnings.length > 0 && <div className="forecast-warnings">{preview.warnings.map((warning) => <p key={warning}>{warning}</p>)}</div>}
              <div className="forecast-preview-heading"><strong>确认预览</strong><span>{preview.rows.length} 条有效时段</span></div>
              <EditableGrid
                tableId="forecast-import-preview"
                compact
                rows={preview.rows}
                columns={[
                  { key: "forecast_date", label: "日期", type: "date", readOnly: true },
                  { key: "time_range", label: "时段", readOnly: true },
                  { key: "position_name", label: "岗位", readOnly: true },
                  { key: "raw_forecast_volume", label: "原始预测", readOnly: true },
                  { key: "correction_percent", label: "修正", readOnly: true },
                  { key: "effective_forecast_volume", label: "有效预测", readOnly: true },
                  { key: "required_staff", label: "应配人数", readOnly: true },
                  { key: "covered_shifts", label: "覆盖班次", readOnly: true },
                  { key: "minimum_staff", label: "现有最低人数", readOnly: true },
                ]}
                emptyLabel="请完成字段映射以生成预览"
              />
            </>
          )}
        </div>
        <div className="dialog-actions">
          <span className="import-confirm-note">确认后替换本周期预测；取消保留现有输入。</span>
          <button type="button" className="button" onClick={dismiss}>取消</button>
          <button type="button" className="button primary" onClick={() => void confirm()} disabled={!preview?.ready || busy}><Save size={16} />确认导入</button>
        </div>
      </motion.section>
    </motion.div>
      )}
    </AnimatePresence>,
    document.body,
  );
}
