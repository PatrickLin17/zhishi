import { ArrowLeft, CheckCircle, SpinnerGap, Warning, XCircle } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useContext } from "react";
import { DateFormatContext } from "../../contexts";
import type { AnyRow, ScheduleAdjustmentRequest, ScheduleAdjustmentRequestPreview } from "../../types";
import { formatDate } from "../../utils/date";
import { businessText } from "../../utils/schedule";

function rowText(row: AnyRow, key: string): string {
  const value = row[key];
  return value === null || value === undefined ? "" : String(value);
}

function deltaText(value: unknown): string {
  const numeric = Number(value || 0);
  if (!numeric) return "不变";
  return numeric > 0 ? `+${numeric}` : String(numeric);
}

/**
 * Adjustment previews and apply results come from the backend with the
 * historical publication wording. Keep the manager's "确认" and the employee's
 * "回执" distinct when that copy reaches the panel.
 */
function adjustmentText(value: unknown): string {
  return businessText(value).replace(/相关员工需要再次确认/g, "相关员工需要重新通知并回执");
}

export function adjustmentRequestSentence(request: ScheduleAdjustmentRequest): string {
  const employeeA = request.employee_a_name || request.employee_a_code || "这位员工";
  if (request.request_kind === "fill") {
    return `${employeeA}愿意补 ${request.target_shift_name || request.target_shift_code || "这个班"}`;
  }
  const employeeB = request.employee_b_name || request.employee_b_code || "另一位员工";
  return `${employeeA}希望与${employeeB}换班`;
}

export function AdjustmentRequestPanel({
  request,
  preview,
  loading,
  applyLoading,
  decisionLoading,
  error,
  result,
  onBackToCell,
  onRetry,
  onApply,
  onDecision,
  onReturnSchedule,
}: {
  request: ScheduleAdjustmentRequest;
  preview: ScheduleAdjustmentRequestPreview | null;
  loading: boolean;
  applyLoading: boolean;
  decisionLoading: boolean;
  error: string;
  result: string;
  onBackToCell: () => void;
  onRetry: () => void;
  onApply: () => void;
  onDecision: (action: "not_adopted" | "cancelled") => void;
  onReturnSchedule: () => void;
}) {
  const dateFormat = useContext(DateFormatContext);
  const busy = loading || applyLoading || decisionLoading;
  const isActionable = request.status === "recorded";
  const blockedReason = !isActionable
    ? request.is_expired ? "班表已变化，这条登记只能回看。" : `这条登记${adjustmentText(request.status_label)}，不能重复处理。`
    : preview && !preview.can_apply ? adjustmentText(preview.short_conclusion) : "";
  const conclusionClass = preview?.conclusion_tone === "ready"
    ? "is-ready"
    : preview?.conclusion_tone === "warning" ? "is-warning" : "is-blocked";

  return (
    <div className="adjustment-request-panel">
      <div className="drawer-flow-heading">
        <div>
          <span>{request.request_kind === "fill" ? "补班登记" : "换班登记"}</span>
          <strong>{adjustmentRequestSentence(request)}</strong>
        </div>
        <button type="button" className="button quiet" onClick={onBackToCell} disabled={busy} title={busy ? "当前操作完成后可以返回" : "返回当前班次"}>
          <ArrowLeft size={16} />返回当前班次
        </button>
      </div>

      <div className="adjustment-request-facts">
        <span>{formatDate(request.target_date, dateFormat)} · {request.target_shift_name || request.target_shift_code || "班次"}</span>
        {request.target_position_name && <span>{request.target_position_name}</span>}
        {request.note && <small>备注：{request.note}</small>}
      </div>

      <AnimatePresence initial={false} mode="sync">
        {loading ? (
          <motion.div key="request-preview-loading" className="quiet-empty compact adjustment-request-loading" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>
            <SpinnerGap className="spin" size={17} />正在核对班表、资格和休息规则…
          </motion.div>
        ) : error ? (
          <motion.div key="request-preview-error" className="workflow-error-action" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>
            <div className="inline-warning" role="alert">{adjustmentText(error)}</div>
            {isActionable && <button type="button" className="button" onClick={onRetry}>重新查看结果</button>}
          </motion.div>
        ) : preview ? (
          <motion.div key={`request-preview-${preview.preview_fingerprint}`} className="adjustment-request-preview" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>
            <div className={`adjustment-request-conclusion ${conclusionClass}`} role="status">
              {preview.conclusion_tone === "ready" ? <CheckCircle size={19} /> : preview.conclusion_tone === "warning" ? <Warning size={19} /> : <XCircle size={19} />}
              <div><strong>{adjustmentText(preview.short_conclusion)}</strong><span>{preview.can_apply ? "可以继续；应用后仍需检查并重新确认。" : "当前不会改动班表。请先处理提示的问题。"}</span></div>
            </div>
            <div className="adjustment-request-summary" aria-label="调整结果摘要">
              <div><span>会改班次</span><strong>{preview.summary.changed_assignment_count} 处</strong></div>
              <div><span>新增问题</span><strong>{preview.summary.new_problem_count} 项</strong></div>
              <div><span>能否继续</span><strong>{preview.can_apply ? "可以" : "不能"}</strong></div>
            </div>
            <details className="adjustment-request-details">
              <summary>展开覆盖、休息、锁定和工作量明细</summary>
              <div className="adjustment-request-detail-groups">
                <section>
                  <strong>变化班次</strong>
                  {preview.changed_cells.length ? preview.changed_cells.map((cell, index) => (
                    <span key={`${rowText(cell, "employee_id")}-${rowText(cell, "date")}-${index}`}>
                      {formatDate(rowText(cell, "date"), dateFormat)} · {rowText(cell, "employee_name") || "员工"}：{rowText(cell, "old_shift_name") || "休息"} → {rowText(cell, "new_shift_name") || "休息"}
                    </span>
                  )) : <span>没有可应用的班次变化。</span>}
                </section>
                <section>
                  <strong>覆盖与问题</strong>
                  <span>缺口 {preview.summary.staffing_gap_before} → {preview.summary.staffing_gap_after}</span>
                  {preview.blockers.map((item, index) => <span key={`${item.code}-${index}`}>{adjustmentText(item.message)}</span>)}
                  {preview.new_conflicts.map((item, index) => <span key={`conflict-${index}`}>{adjustmentText(rowText(item, "message")) || "调整后出现一项新问题"}</span>)}
                </section>
                <section>
                  <strong>休息与锁定</strong>
                  {preview.risk_messages.length || preview.locked_warnings.length
                    ? [...preview.risk_messages, ...preview.locked_warnings].map((message, index) => <span key={`${message}-${index}`}>{adjustmentText(message)}</span>)
                    : <span>没有额外的休息或锁定提示。</span>}
                </section>
                <section>
                  <strong>工作量与公平</strong>
                  <span>涉及 {preview.summary.affected_employee_count} 位员工 · 总评分 {deltaText(preview.score_delta)}</span>
                  <span>周末差距 {deltaText(rowText(preview.fairness_delta, "weekend_fairness_gap"))} · 夜班差距 {deltaText(rowText(preview.fairness_delta, "night_shift_fairness_gap"))} · 跨岗 {deltaText(rowText(preview.fairness_delta, "backup_usage_count"))}</span>
                  <span>欠休天数 {deltaText(rowText(preview.rest_debt_delta, "owed_rest_days"))} · 涉及人数 {deltaText(rowText(preview.rest_debt_delta, "employee_count"))}</span>
                </section>
              </div>
            </details>
          </motion.div>
        ) : null}
      </AnimatePresence>

      <AnimatePresence initial={false}>
        {result && <motion.div key="request-result" className="workflow-result" role="status" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>{adjustmentText(result)}</motion.div>}
      </AnimatePresence>

      <div className="adjustment-request-actions">
        {preview && isActionable && (
          <button type="button" className="button primary" onClick={onApply} disabled={busy || !preview.can_apply} title={blockedReason || "应用调整并创建一个新工作版本"}>
            {applyLoading && <SpinnerGap className="spin" size={16} />}{applyLoading ? "正在应用" : "应用调整"}
          </button>
        )}
        {isActionable && <button type="button" className="button" onClick={() => onDecision("not_adopted")} disabled={busy}>暂不采用</button>}
        {isActionable && <button type="button" className="button quiet" onClick={() => onDecision("cancelled")} disabled={busy}>取消登记</button>}
        <button type="button" className="button quiet" onClick={onReturnSchedule} disabled={busy}>返回班表</button>
      </div>
      {blockedReason && !error && <small className="selected-cell-action-note">{blockedReason}</small>}
    </div>
  );
}
