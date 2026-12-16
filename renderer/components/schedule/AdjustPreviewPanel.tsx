import { ArrowLeft, Check, ArrowsClockwise as RefreshCw, ShieldWarning as ShieldAlert } from "@phosphor-icons/react";
import type { AdjustPreviewDiff } from "../../types";
import { rowValue } from "../../utils/rows";
import { adjustCellText, businessText } from "../../utils/schedule";
import { CandidateTextBlock } from "./CandidateTextBlock";

export function AdjustPreviewPanel({ preview, applying, force, unavailableReason, applyBlockedReason, onBack, onRepeat, onApply }: {
  preview: AdjustPreviewDiff;
  applying: boolean;
  force: boolean;
  unavailableReason: string;
  applyBlockedReason: string;
  onBack: () => void;
  onRepeat: () => void;
  onApply: () => void;
}) {
  const actionDisabled = applying || Boolean(unavailableReason);
  const actionDisabledReason = applying ? "正在应用人工调班" : unavailableReason;
  const applyDisabled = applying || Boolean(unavailableReason) || Boolean(applyBlockedReason);
  const applyDisabledReason = applying ? "正在应用人工调班" : unavailableReason || applyBlockedReason;
  const metrics = [
    { label: "需求满足", value: preview.request_satisfaction_delta, unit: "%" },
    { label: "欠休", value: rowValue(preview.rest_debt_delta, "owed_rest_days") || 0, unit: " 天" },
    { label: "周末公平", value: rowValue(preview.fairness_delta, "weekend_fairness_gap") || 0, unit: "" },
    { label: "晚班公平", value: rowValue(preview.fairness_delta, "night_shift_fairness_gap") || 0, unit: "" },
    { label: "跨岗支援", value: rowValue(preview.fairness_delta, "backup_usage_count") || 0, unit: "" },
  ];
  const changedMetrics = metrics.filter((metric) => Number(metric.value) !== 0);
  const unchangedMetrics = metrics.filter((metric) => Number(metric.value) === 0);
  const warning = (preview.warning_text || "")
    .replace(`预计新增 ${preview.new_conflicts.length} 条冲突。`, "")
    .replace(`预计减少 ${preview.resolved_conflicts.length} 条冲突。`, "")
    .replace(/评分(?:下降|上升|提升)\s*\d+\s*分。?/g, "")
    .trim();

  return (
    <div className="adjust-preview-panel">
      <div className="workflow-preview-heading">
        <div>
          <span className="workflow-step-label">第 3 步：影响预览</span>
          <strong>调班影响预览</strong>
        </div>
        <span className="workflow-preview-status">仅预览，尚未写入</span>
      </div>
      <div className="adjust-result-summary">
        <div>
          <span>变化单元格</span>
          <strong>{preview.changed_cells.length}</strong>
        </div>
        <div className={preview.new_conflicts.length ? "warning" : ""}>
          <span>新增冲突</span>
          <strong>{preview.new_conflicts.length}</strong>
        </div>
        <div className={preview.resolved_conflicts.length ? "positive" : ""}>
          <span>减少冲突</span>
          <strong>{preview.resolved_conflicts.length}</strong>
        </div>
      </div>

      {warning && <p>{businessText(warning)}</p>}

      {changedMetrics.length > 0 && <div className="adjust-metrics">
        {changedMetrics.map((metric) => <span key={metric.label}>{metric.label} {Number(metric.value) >= 0 ? "+" : ""}{metric.value}{metric.unit}</span>)}
      </div>}
      {unchangedMetrics.length > 0 && <details className="adjust-metric-details">
        <summary>{changedMetrics.length ? "其余" : "全部"} {unchangedMetrics.length} 项指标未变化</summary>
        <div className="adjust-metrics">{unchangedMetrics.map((metric) => <span key={metric.label}>{metric.label} {metric.value}{metric.unit}</span>)}</div>
      </details>}

      <CandidateTextBlock title={`变化单元格（${preview.changed_cells.length} 项）`} items={preview.changed_cells.map(adjustCellText)} empty="无变化单元格" />
      <CandidateTextBlock title="新增冲突" items={preview.new_conflicts.map((row) => rowValue(row, "message"))} empty="无新增冲突" />
      <CandidateTextBlock title="减少冲突" items={preview.resolved_conflicts.map((row) => rowValue(row, "message"))} empty="无减少冲突" />
      <div className={force ? "workflow-risk-notice danger" : "workflow-risk-notice"}>
        <ShieldAlert size={17} />
        <div>
          <strong>{force ? "高风险：允许覆盖锁定项" : "下一步：由你明确确认应用"}</strong>
          <span>{force ? "本次应用会允许覆盖锁定项；确认框仍会再次说明此风险。" : "请核对冲突、变化单元格和岗位变化；确认应用后才会写入班表。"}</span>
        </div>
      </div>
      {applyBlockedReason && <div className="workflow-risk-notice warning" role="alert"><ShieldAlert size={17} /><div><strong>旧影响预览已过期</strong><span>{applyBlockedReason}</span></div></div>}
      <div className="adjust-preview-actions">
        <button type="button" className="button" onClick={onBack} disabled={applying} title={applying ? "正在应用人工调班" : "返回候选列表"}><ArrowLeft size={16} />返回候选</button>
        <button type="button" className="button" onClick={onRepeat} disabled={actionDisabled} title={actionDisabledReason || "重新生成调班影响预览"}><RefreshCw size={16} />重新预览</button>
        <button type="button" className="button primary adjust-apply-button" onClick={onApply} disabled={applyDisabled} title={applyDisabledReason || "确认应用调班"}>
          <Check size={16} />
          <span>{applying ? "应用中" : "确认应用"}</span>
        </button>
      </div>
    </div>
  );
}
