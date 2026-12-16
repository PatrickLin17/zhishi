import { ArrowLeft, ShieldWarning as ShieldAlert } from "@phosphor-icons/react";
import { formatDate } from "../../utils/date";
import { DateFormatContext } from "../../contexts";
import { useContext } from "react";
import { AnimatePresence, motion } from "motion/react";
import type { AssignmentCandidate, AssignmentCandidateResponse, CandidateTarget, AdjustPreviewDiff } from "../../types";
import { candidateStatusLabel } from "../../utils/schedule";
import { AdjustPreviewPanel } from "./AdjustPreviewPanel";
import { CandidateTextBlock } from "./CandidateTextBlock";

export function CandidateRecommendationPanel({
  target, response, preview, adjustPreview, loading, adjustLoading, applyLoading, error, adjustError, force, allowForce,
  onForceChange, onPreview, onApply, onBack, onReturnToCell, onRetry, result, unavailableReason, previewExpired,
}: {
  target: CandidateTarget | null;
  response: AssignmentCandidateResponse | null;
  preview: AssignmentCandidate | null;
  adjustPreview: AdjustPreviewDiff | null;
  loading: boolean;
  adjustLoading: boolean;
  applyLoading: boolean;
  error: string;
  adjustError: string;
  force: boolean;
  allowForce: boolean;
  onForceChange: (force: boolean) => void;
  onPreview: (candidate: AssignmentCandidate) => void;
  onApply: () => void;
  onBack: () => void;
  onReturnToCell: () => void;
  onRetry: () => void;
  result: string;
  unavailableReason: string;
  previewExpired: boolean;
}) {
  const dateFormat = useContext(DateFormatContext);
  const candidates = response?.candidates ?? [];
  const availableCount = candidates.filter((candidate) => candidate.candidate_status !== "unavailable").length;
  const actionDisabled = Boolean(unavailableReason);
  return (
    <div className="candidate-panel">
      <div className="drawer-flow-heading">
        <div><span>替换人员</span><strong>{response ? `${formatDate(response.date, dateFormat)} ${response.shift_name}` : target?.date ? formatDate(target.date, dateFormat) : "未选择班次"}</strong></div>
        <button type="button" className="button quiet" onClick={onReturnToCell} disabled={applyLoading} title={applyLoading ? "正在应用调班" : "返回当前单元格"}><ArrowLeft size={16} />返回单元格</button>
      </div>
      {unavailableReason && <div className="workflow-disabled-reason">当前不能继续替换人员：{unavailableReason}</div>}
      {previewExpired && <div className="workflow-risk-notice warning" role="alert"><ShieldAlert size={17} /><div><strong>已保留候选，但预览过期</strong><span>班表版本已经变化。请重新生成影响预览后再确认应用。</span></div></div>}
      <AnimatePresence initial={false}>
        {result && <motion.div key="candidate-result" className="workflow-result" role="status" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>{result}</motion.div>}
      </AnimatePresence>
      {response?.position_name || target?.position_name ? <div className="candidate-target"><span>岗位</span><strong>{response?.position_name || target?.position_name}</strong></div> : null}
      <AnimatePresence initial={false} mode="sync">
        {loading ? <motion.div key="candidate-loading" className="quiet-empty compact" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>正在评估候选人</motion.div>
          : error ? <motion.div key="candidate-error" className="workflow-error-action" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}><div className="inline-warning" role="alert">{error}</div>{target && <button type="button" className="button" onClick={onRetry} disabled={actionDisabled} title={unavailableReason || undefined}>重新获取候选</button>}</motion.div>
            : !response ? <motion.div key="candidate-empty" className="quiet-empty compact" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>选择一个日期、岗位和班次后显示推荐结果。</motion.div> : null}
      </AnimatePresence>
      {response && <>
        <div className={force ? "workflow-risk-notice danger" : "workflow-risk-notice"}>
          <ShieldAlert size={17} /><div><strong>{!allowForce ? "拖动调班保持锁定保护" : force ? "高风险覆盖已开启" : "默认尊重锁定项"}</strong><span>{!allowForce ? "本次拖动不能覆盖源班次或目标班次的锁定；只能返回矩阵另选目标。" : force ? "应用阶段将允许覆盖锁定项；请只在确认业务需要时继续。" : "候选查找与调班预览保持尊重锁定项。"}</span></div>
        </div>
        {allowForce && <label className={force ? "candidate-force-toggle is-danger" : "candidate-force-toggle"} title={unavailableReason || undefined}><input type="checkbox" checked={force} onChange={(event) => onForceChange(event.target.checked)} disabled={actionDisabled} /><span>允许覆盖锁定项</span></label>}
        <div className="candidate-summary"><div><span>可用 / 全部候选</span><strong>{availableCount} / {candidates.length}</strong></div></div>
        <div className="candidate-list">
          {candidates.slice(0, 12).map((candidate) => <button type="button" className={`candidate-option ${candidate.candidate_status}${preview?.employee_id === candidate.employee_id ? " selected" : ""}`} key={candidate.employee_id} onClick={() => onPreview(candidate)} disabled={actionDisabled} title={unavailableReason || `选择 ${candidate.employee_name} 并生成影响预览`}><span className={`candidate-status ${candidate.candidate_status}`}>{candidateStatusLabel(candidate.candidate_status)}</span><strong>{candidate.employee_name}</strong><small>{candidate.score} 分{candidate.backup_required ? `；跨岗支援 -${candidate.backup_penalty}` : ""}</small></button>)}
        </div>
      </>}
      <AnimatePresence initial={false}>
        {preview && <motion.div key={`candidate-preview-${preview.employee_id}`} className="candidate-preview" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}><div className="candidate-preview-title"><div><span>已选候选</span><strong>{preview.employee_name}</strong></div><span className={`candidate-status ${preview.candidate_status}`}>{candidateStatusLabel(preview.candidate_status)}</span></div><CandidateTextBlock title="推荐原因" items={preview.reasons} empty="暂无明显推荐原因" /><CandidateTextBlock title="风险" items={preview.risks} empty="暂无明显风险" /><CandidateTextBlock title="可解决" items={preview.would_resolve_conflicts} empty="暂无直接可解决冲突" />{preview.would_create_conflicts.some((item) => !preview.risks.includes(item)) && <CandidateTextBlock title="会新增" items={preview.would_create_conflicts.filter((item) => !preview.risks.includes(item))} empty="" />}<div className="candidate-fairness">{preview.fairness_impact.night_delta !== 0 && <span>晚班 {preview.fairness_impact.night_delta > 0 ? "+" : ""}{preview.fairness_impact.night_delta}</span>}{preview.fairness_impact.weekend_delta !== 0 && <span>周末 {preview.fairness_impact.weekend_delta > 0 ? "+" : ""}{preview.fairness_impact.weekend_delta}</span>}{preview.fairness_impact.backup_delta !== 0 && <span>跨岗支援 {preview.fairness_impact.backup_delta > 0 ? "+" : ""}{preview.fairness_impact.backup_delta}</span>}</div>{preview.fairness_impact.notes.length > 0 && <CandidateTextBlock title="公平性影响" items={preview.fairness_impact.notes} empty="" />}</motion.div>}
      </AnimatePresence>
      <AnimatePresence initial={false} mode="sync">
        {adjustLoading ? <motion.div key="adjust-loading" className="quiet-empty compact" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>正在计算调班影响预览</motion.div>
          : adjustError ? <motion.div key="adjust-error" className="workflow-error-action" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}><div className="inline-warning" role="alert">{adjustError}</div>{preview && preview.candidate_status !== "unavailable" && <button type="button" className="button" onClick={() => onPreview(preview)} disabled={actionDisabled} title={unavailableReason || undefined}>重新生成预览</button>}</motion.div>
            : preview && adjustPreview ? <motion.div key="adjust-preview" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}><AdjustPreviewPanel preview={adjustPreview} applying={applyLoading} force={force} unavailableReason={unavailableReason} applyBlockedReason={previewExpired ? "班表版本已变化；请重新生成预览后再确认应用。" : ""} onBack={onBack} onRepeat={() => onPreview(preview)} onApply={onApply} /></motion.div>
              : preview ? <motion.div key="adjust-waiting" className="quiet-empty compact" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>正在等待调班影响预览。</motion.div> : null}
      </AnimatePresence>
    </div>
  );
}
