import { CheckCircle as CheckCircle2, WarningCircle as CircleAlert, SpinnerGap as Loader2, ArrowsClockwise as RefreshCw, FloppyDisk as Save, Sparkle as Sparkles, StopCircle } from "@phosphor-icons/react";
import type { CandidateBatch, CandidateBatchStatus, CandidatePlan, CandidatePlanProfile, CandidatePlanStatus, MatrixResponse } from "../../types";
import { confirmationLanguage } from "../../utils/terminology";
import { Panel } from "../layout/Panel";
import { MatrixTable } from "../tables/MatrixTable";
import { GlassSelect } from "../controls/GlassSelect";

const profileLabels: Record<CandidatePlanProfile, string> = {
  coverage: "覆盖优先",
  cost: "精简用工",
  fairness: "公平优先",
  preference: "偏好优先",
};

export const candidateBatchStatusLabels: Record<CandidateBatchStatus, string> = {
  queued: "等待开始",
  running: "顺序生成中",
  cancelling: "正在取消",
  partial: "部分完成",
  succeeded: "四份均已完成",
  applied: "已应用一份",
  failed: "未完成",
  cancelled: "候选生成已取消",
  interrupted: "候选生成被服务中断",
  stale: "候选依据已变化",
};

const planStatusLabels: Record<CandidatePlanStatus, string> = {
  pending: "等待",
  running: "计算中",
  succeeded: "可比较",
  applied: "已应用",
  failed: "未完成",
};

function metricText(value: number | null | undefined, suffix = ""): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return value.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) + suffix;
}

function deltaText(value: number): string {
  return (value > 0 ? "+" : "") + value;
}

function candidateBatchIdLabel(batch: CandidateBatch): string {
  const suffix = batch.batch_id.length > 10 ? batch.batch_id.slice(-8) : batch.batch_id;
  return "候选批次 " + suffix + " · " + candidateBatchStatusLabels[batch.status];
}

function planSelectionReason(batch: CandidateBatch, plan: CandidatePlan): string {
  if (plan.status !== "succeeded" && plan.status !== "applied") return confirmationLanguage(plan.error_message) || "这份方案仍在生成，完成后可查看只读班表。";
  if (plan.status === "applied") return "这份候选已应用；可继续查看它的只读班表和员工负担变化。";
  if (batch.status === "stale") return "候选所依据的班表或上期已确认班表已经变化；此候选只能查看，不能应用。";
  return "查看此方案的只读候选班表和员工负担变化";
}

export function CandidateBatchPanel({
  batch,
  batches,
  selectedPlan,
  candidateMatrix,
  matrixLoading,
  matrixError,
  applyLoading,
  applyError,
  applyResult,
  applyDisabledReason,
  onBatchChange,
  onPlanSelect,
  onRefresh,
  onCancel,
  onApply,
}: {
  batch: CandidateBatch;
  batches: CandidateBatch[];
  selectedPlan: CandidatePlan | null;
  candidateMatrix: MatrixResponse | null;
  matrixLoading: boolean;
  matrixError: string;
  applyLoading: boolean;
  applyError: string;
  applyResult: string;
  applyDisabledReason: string;
  onBatchChange: (batchId: string) => void;
  onPlanSelect: (plan: CandidatePlan) => void;
  onRefresh: () => void;
  onCancel: () => void;
  onApply: () => void;
}) {
  const batchIsActive = batch.status === "queued" || batch.status === "running" || batch.status === "cancelling";
  const selectedPlanApplied = selectedPlan?.status === "applied";
  const batchNeedsAttention = ["stale", "partial", "failed", "cancelled", "interrupted"].includes(batch.status);
  return (
    <Panel
      className="candidate-batch-panel"
      title="比较排班方案"
      description="先选方案查看班表，确认应用后才会更新当前班表。"
      icon={Sparkles}
      actions={
        <div className="candidate-batch-actions">
          {batches.length > 1 && (
            <label>
              <span>查看批次</span>
              <GlassSelect
                className="candidate-batch-select"
                value={batch.batch_id}
                options={batches.map((item) => ({ value: item.batch_id, label: candidateBatchIdLabel(item) }))}
                ariaLabel="选择候选批次"
                onChange={onBatchChange}
                allowEmpty={false}
              />
            </label>
          )}
          <button type="button" className="button" onClick={onRefresh} disabled={matrixLoading || applyLoading} title={matrixLoading ? "正在读取候选矩阵" : applyLoading ? "正在应用候选方案" : "刷新候选批次状态"}>
            <RefreshCw size={16} />
            <span>刷新候选</span>
          </button>
          {batchIsActive && <button type="button" className="button" onClick={onCancel} disabled={batch.status === "cancelling"} title={batch.status === "cancelling" ? "正在停止本机候选求解进程" : "停止未完成的候选求解，已完成候选会保留"}>
            {batch.status === "cancelling" ? <Loader2 className="spin" size={16} /> : <StopCircle size={16} />}
            <span>{batch.status === "cancelling" ? "正在取消" : "取消候选"}</span>
          </button>}
        </div>
      }
    >
      <div className="candidate-batch-content">
        <div className={`candidate-batch-overview${batchNeedsAttention ? " needs-attention" : ""}`} role="status">
          <div className="candidate-batch-overview-heading">
            <strong>{candidateBatchStatusLabels[batch.status]}</strong>
              <small>{batch.base_version_id === null || batch.base_version_id === undefined ? "尚无班表依据" : `基于班表 · 第 ${batch.base_version_id} 版`}</small>
          </div>
          <span>{confirmationLanguage(batch.message) || (batch.status === "stale" ? "候选依据已变化，仅可查看；重新生成后才能应用。" : "四份方案使用同一份排班输入，可按下表比较。")}</span>
          {batchIsActive && <small>{batch.phase || "等待"} · 进度 {Math.max(0, Math.min(100, batch.progress_percent || 0))}% · 已运行 {Math.max(0, batch.elapsed_seconds || 0)} 秒</small>}
          {batch.status === "partial" && <small>已完成方案仍可比较和应用，未完成方案不显示指标。</small>}
          {["failed", "cancelled", "interrupted"].includes(batch.status) && <small>{batch.plans.some((plan) => plan.status === "succeeded") ? "已完成方案仍可比较和应用；当前班表未被本次生成改动。" : "当前班表未被本次生成改动；可从顶部重新生成方案。"}</small>}
        </div>
        <div className="candidate-comparison-scroll">
          <table className="candidate-plan-comparison" aria-label="四份候选方案比较">
            <thead><tr><th scope="col">方案</th><th scope="col">状态</th><th scope="col">人力缺口</th><th scope="col">总工时</th><th scope="col">偏好满足</th><th scope="col">周末 / 晚班差</th></tr></thead>
            <tbody>
          {batch.plans.map((plan, planIndex) => {
            const selected = selectedPlan?.plan_id === plan.plan_id;
            const selectable = plan.status === "succeeded" || plan.status === "applied";
            const metrics = plan.metrics;
            return (
              <tr
                key={plan.plan_id}
                className={selected ? "is-selected" : ""}
              >
                <th scope="row"><button type="button" className="candidate-plan-select" onClick={() => selectable && onPlanSelect(plan)} disabled={!selectable} title={planSelectionReason(batch, plan)} aria-pressed={selected}>
                  <span className="candidate-plan-sequence">{plan.sequence}</span><span>{profileLabels[plan.profile]}</span><small>{selected ? "已选" : selectable ? "查看" : ""}</small>
                </button>{plan.error_message && plan.error_message !== batch.message && batch.plans.findIndex((item) => item.error_message === plan.error_message) === planIndex && <small className="candidate-plan-error">{confirmationLanguage(plan.error_message)}</small>}</th>
                <td><span className="candidate-plan-status">
                  {plan.status === "running" ? <Loader2 className="spin" size={14} /> : plan.status === "succeeded" || plan.status === "applied" ? <CheckCircle2 size={14} /> : <CircleAlert size={14} />}
                  {planStatusLabels[plan.status]}
                </span></td>
                <td>{metricText(metrics?.staffing_gap_count)}</td>
                <td>{metricText(metrics?.scheduled_paid_hours, " 小时")}</td>
                <td>{metricText(metrics?.request_satisfaction_rate, "%")}</td>
                <td>{metrics ? metricText(metrics.weekend_fairness_gap) + " / " + metricText(metrics.night_shift_fairness_gap) : "—"}</td>
              </tr>
            );
          })}
            </tbody>
          </table>
        </div>
        {selectedPlan && (
          <section className="candidate-plan-detail" aria-label={profileLabels[selectedPlan.profile] + "候选详情"}>
            <div className="candidate-plan-detail-heading">
              <div>
              <span className="workflow-step-label">已选方案 · 只读</span>
                <strong>{profileLabels[selectedPlan.profile]}</strong>
                <small>{confirmationLanguage(selectedPlan.summary) || "本方案的指标、矩阵和员工变化均由服务端生成。"}</small>
              </div>
              <span className="candidate-plan-snapshot-chip">{selectedPlanApplied ? "已应用并生成工作版本" : "未写入当前班表"}</span>
            </div>
            <p className="candidate-plan-selection-note">排班人次 {metricText(selectedPlan.metrics?.scheduled_assignment_count)} · 其余指标见上方对照表。</p>
            <div className="candidate-plan-matrix-pane">
              <div className="candidate-plan-subheading">
                <strong>候选班表矩阵</strong>
              <small>{selectedPlanApplied ? "这是应用前保留的候选；当前班表已更新为新的工作版本。" : "只读候选，不是当前班表，也不能直接应用。"}</small>
              </div>
              {matrixLoading && <div className="quiet-empty compact">正在读取候选班表矩阵</div>}
              {matrixError && <div className="inline-warning" role="alert">{matrixError}</div>}
              {!matrixLoading && !matrixError && candidateMatrix && <MatrixTable matrix={candidateMatrix} tableId="candidate-plan-matrix" emptyLabel="候选方案没有可显示的班表" />}
              {!matrixLoading && !matrixError && !candidateMatrix && <div className="quiet-empty compact">选择完成的方案后读取其只读班表。</div>}
            </div>
            <div className="candidate-delta-section">
              <div className="candidate-plan-subheading">
                <strong>员工周末 / 晚班变化</strong>
              <small>相对于本批候选共同依据的班表；正数表示该员工增加。</small>
              </div>
              {selectedPlan.employee_deltas.length ? (
                <div className="candidate-delta-table">
                  <div className="candidate-delta-row candidate-delta-head"><span>员工</span><span>周末</span><span>晚班</span></div>
                  {selectedPlan.employee_deltas.map((row) => (
                    <div className="candidate-delta-row" key={row.employee_id}>
                      <strong>{row.employee_label || "#" + row.employee_id}</strong>
                      <span className={row.weekend_delta > 0 ? "positive" : row.weekend_delta < 0 ? "negative" : ""}>{deltaText(row.weekend_delta)}</span>
                      <span className={row.night_delta > 0 ? "positive" : row.night_delta < 0 ? "negative" : ""}>{deltaText(row.night_delta)}</span>
                    </div>
                  ))}
                </div>
              ) : <div className="quiet-empty compact">服务端未返回员工周末或晚班变化。</div>}
            </div>
            {applyResult && <div className="workflow-result" role="status">{applyResult}</div>}
            {applyError && <div className="inline-warning" role="alert">{applyError}</div>}
            {selectedPlanApplied ? (
            <div className="workflow-result" role="status">这份候选已经应用为新的工作版本；候选保留用于回看，不能再次写入当前班表。</div>
            ) : (
              <>
                <div className="candidate-apply-zone">
                  <div>
                    <strong>确认后才应用到当前班表</strong>
            <span>应用前会再次核对班表是否仍与候选依据一致；成功后生成一个新的工作版本，已有的锁定、排后检查、公平与检查记录继续保留。</span>
                  </div>
                  <button type="button" className="button primary" onClick={onApply} disabled={Boolean(applyDisabledReason) || applyLoading} title={applyDisabledReason || "确认应用这份候选方案"}>
                    {applyLoading ? <Loader2 className="spin" size={16} /> : <Save size={16} />}
                    <span>{applyLoading ? "应用中" : "确认应用候选"}</span>
                  </button>
                </div>
                {applyDisabledReason && <small className="candidate-apply-disabled-reason">{applyDisabledReason}</small>}
              </>
            )}
          </section>
        )}
      </div>
    </Panel>
  );
}
