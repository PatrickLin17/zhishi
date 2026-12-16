import { OVERLAY_BACKDROP_TRANSITION, OVERLAY_PANEL_TRANSITION } from "../../motion";
import { SpinnerGap as Loader2, FloppyDisk as Save, X } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { ImportPreflightReport } from "../../types";
import { rowValue } from "../../utils/rows";
import { useDialogFocus } from "../../hooks/useDialogFocus";
import { ImportIssueTable } from "./ImportIssueTable";

export function ImportPreflightDialog({
  open,
  report,
  path,
  busy,
  restoreFocus,
  returnFocusTo,
  onConfirm,
  onClose,
  onExitComplete,
}: {
  open: boolean;
  report: ImportPreflightReport;
  path: string;
  busy: boolean;
  restoreFocus: boolean;
  returnFocusTo?: HTMLElement | null;
  onConfirm: () => void;
  onClose: () => void;
  onExitComplete: () => void;
}) {
  const mappedFields = Object.entries(report.field_mapping_used).filter(([, target]) => target);
  const requestCollection = report.import_type === "request_collection";
  const attendanceImport = report.import_type === "attendance_exception";
  const impact = report.impact_summary;
  const requestStatus = impact?.request_status_summary;
  const requestStatusRows = impact?.request_status_rows || [];
  const dialogRef = useRef<HTMLElement | null>(null);
  const headingId = useId();
  const descriptionId = useId();
  const [initialHeight, setInitialHeight] = useState<number>();
  useLayoutEffect(() => {
    // Keep category changes stable without stretching a short report to the viewport.
    if (open && dialogRef.current?.querySelector(".import-issue-table")) {
      setInitialHeight(dialogRef.current.offsetHeight);
    }
  }, [open, report]);
  useDialogFocus(dialogRef, { onDismiss: onClose, dismissible: !busy, restoreFocus, returnFocusTo });

  return createPortal(
    <AnimatePresence onExitComplete={onExitComplete}>
      {open && (
      <motion.div
        className="dialog-backdrop import-dialog-backdrop"
        role="presentation"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        transition={OVERLAY_BACKDROP_TRANSITION}
      >
      <motion.section
        ref={dialogRef}
        className="import-preflight-dialog"
        style={initialHeight ? { height: initialHeight } : undefined}
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
        aria-describedby={descriptionId}
        aria-busy={busy}
        tabIndex={-1}
        initial={{ opacity: 0, y: 8, scale: 0.985 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: 8, scale: 0.985 }}
        transition={OVERLAY_PANEL_TRANSITION}
      >
        <div className="dialog-heading">
          <div>
            <h2 id={headingId}>导入预检报告</h2>
            <p id={descriptionId} title={path}>{path.split(/[\\/]/).pop()}</p>
          </div>
          <button type="button" className="icon-only-button" aria-label="关闭导入预检报告" title="关闭导入预检报告" data-dialog-initial-focus onClick={onClose} disabled={busy}>
            <X size={18} />
          </button>
        </div>

        <div className="dialog-scroll-content import-preflight-scroll">
          <div className={report.ready ? "import-readiness ready" : "import-readiness blocked"}>
            <div><span>可导入 / 总行数</span><strong>{report.valid_rows} / {report.total_rows}</strong></div>
            {report.error_rows > 0 && <div><span>需要处理</span><strong>{report.error_rows}</strong></div>}
            {report.warning_rows > 0 && <div><span>提醒行</span><strong>{report.warning_rows}</strong></div>}
          </div>

          <div className={report.ready ? "import-flow-state ready" : "import-flow-state blocked"}>
            <strong>{report.ready ? "预检通过，可以提交导入" : report.total_rows === 0 && report.error_rows === 0 && report.warning_rows === 0 ? "未读取到可导入的数据，请检查源文件" : "预检未通过，请先修复错误"}</strong>
            {attendanceImport && <span>不完整的项目不会进入出勤差异。</span>}
          </div>

          {requestCollection && requestStatus && (
            <motion.section
              key={`${requestStatus.has_request}-${requestStatus.no_request}-${requestStatus.unrecognized}`}
              className="request-import-preview"
              initial={{ opacity: 0, y: 5 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -5 }}
              transition={OVERLAY_BACKDROP_TRANSITION}
              aria-label="个人需求导入预览"
            >
              <div className="request-import-scope">
                <span>本次回收岗位</span>
                <strong>{impact?.position_scope?.join("、") || "未提供"}</strong>
              </div>
              <div className="request-status-summary" aria-label="个人需求人员统计">
                <div><span>有需求</span><strong>{requestStatus.has_request}</strong></div>
                <div><span>无特殊需求</span><strong>{requestStatus.no_request}</strong></div>
                {requestStatus.unrecognized > 0 && <div className="needs-attention"><span>需要处理</span><strong>{requestStatus.unrecognized}</strong></div>}
              </div>
              <div className="request-action-summary" aria-label="本次导入变化">
                {(impact?.added || 0) > 0 && <span>将新增 <strong>{impact?.added}</strong></span>}
                {(impact?.modified || 0) > 0 && <span>将修改 <strong>{impact?.modified}</strong></span>}
                {(impact?.withdrawn || 0) > 0 && <span>将撤回 <strong>{impact?.withdrawn}</strong></span>}
                {(impact?.unchanged || 0) > 0 && <span>保持不变 <strong>{impact?.unchanged}</strong></span>}
              </div>
              {report.rows.length > 0 && (
                <details className="request-import-changes">
                  <summary><span>查看逐项变化</span><strong>{report.rows.length} 项</strong></summary>
                  <div className="request-import-change-list">
                    {report.rows.slice(0, 24).map((row, index) => (
                      <div className={`request-import-change action-${rowValue(row, "action")}`} key={`${rowValue(row, "employee_id")}-${rowValue(row, "request_date")}-${rowValue(row, "cell_kind")}-${index}`}>
                        <strong>{rowValue(row, "action_label") || "待确认"}</strong>
                        <span>{rowValue(row, "employee_name") || rowValue(row, "employee_code") || "未知员工"} · {rowValue(row, "request_date") || "备注"}</span>
                        <small>{rowValue(row, "raw_value") || "撤回已提交需求"}</small>
                      </div>
                    ))}
                    {report.rows.length > 24 && <small className="import-issue-more">还有 {report.rows.length - 24} 项未显示，统计已包含全部变化。</small>}
                  </div>
                </details>
              )}
              {requestStatusRows.length > 0 && (
                <details className="request-import-people">
                  <summary><span>查看人员状态</span><strong>{requestStatus.total} 人</strong></summary>
                  <div className="request-import-people-list">
                    {requestStatusRows.map((row) => (
                      <div key={row.employee_id}>
                        <span>{row.employee_name}{row.alias ? `（${row.alias}）` : ""}</span>
                        <small>{row.primary_positions.join("、") || "未维护岗位"}</small>
                        <strong className={`status-${row.status}`}>{row.status_label}</strong>
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </motion.section>
          )}

          {!requestCollection && report.unmapped_columns.length > 0 && (
            <div className="forecast-warnings"><p>以下列未识别，不会导入：{report.unmapped_columns.slice(0, 8).join("、")}</p></div>
          )}

          {!requestCollection && (report.recommended_fixes.length > 0 || (impact?.affected_assignments || 0) > 0) && <div className="import-preflight-grid">
            {report.recommended_fixes.length > 0 && <div className="import-preflight-card">
              <h4>推荐修复</h4>
              <ol>{report.recommended_fixes.slice(0, 6).map((fix) => <li key={fix}>{fix}</li>)}</ol>
            </div>}
            {report.impact_summary && (report.impact_summary.affected_assignments || 0) > 0 && (
              <div className="import-preflight-card">
                <h4>未来班表影响</h4>
                <span>受影响安排 {report.impact_summary.affected_assignments} 条</span>
                <span>锁定冲突 {report.impact_summary.locked_conflicts} 条 · 直接缺口 {report.impact_summary.staffing_gaps} 处</span>
                <small>确认导入不会删除已确认安排；冲突会保留供后续调整。</small>
              </div>
            )}
          </div>}

          <ImportIssueTable report={report} />

          {report.warnings.length > 0 && (
            <div className="forecast-warnings">
              {report.warnings.slice(0, 6).map((warning) => <p key={warning}>{warning}</p>)}
            </div>
          )}

          {!requestCollection && (
            <details className="import-field-mapping">
              <summary>查看字段对应关系</summary>
              <div className="import-preflight-card">
                {mappedFields.length ? (
                  mappedFields.slice(0, 10).map(([source, target]) => <span key={source}>{source} -&gt; {target}</span>)
                ) : (
                  <span>未识别到可导入字段</span>
                )}
              </div>
            </details>
          )}
        </div>

        <div className="dialog-actions">
          <span className="import-confirm-note">{requestCollection ? "确认后更新个人需求；取消保留现有需求。" : "确认后才会写入数据；取消不提交本次导入。"}</span>
          <button type="button" className="button" onClick={onClose} disabled={busy}>取消</button>
          <button type="button" className="button primary" onClick={onConfirm} disabled={!report.ready || busy}>
            {busy ? <Loader2 className="spin" size={16} /> : <Save size={16} />}
            {busy ? "提交中" : `确认导入 ${report.valid_rows} 条`}
          </button>
        </div>
      </motion.section>
      </motion.div>
      )}
    </AnimatePresence>,
    document.body,
  );
}
