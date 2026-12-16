import { Gauge } from "@phosphor-icons/react";
import type { ScheduleScorecard } from "../../types";
import { scoreComponentLabel, scoreTone } from "../../utils/schedule";
import { displayDateTime } from "../../utils/schedulePage";

/**
 * Score breakdown for the on-demand "本版本检查" panel. The score is never shown
 * in the command bar or history timeline; it stays inside this disclosure so a
 * version snapshot and its scorecard are not mistaken for one another.
 */
export function ScorecardPanel({ scorecard, loading = false }: { scorecard: ScheduleScorecard; loading?: boolean }) {
  const template = scorecard.rule_template;
  const hasScorecard = Boolean(scorecard.cycle_id || scorecard.generated_at);
  if (!hasScorecard) {
    return (
      <div className="quiet-empty compact">
        {loading ? "正在读取本周期评分…" : "尚未生成本周期评分。运行自动排班或完成一次调整后会在这里显示评分依据。"}
      </div>
    );
  }
  return (
    <div className="schedule-scorecard" aria-label="本周期评分依据">
      <div className="schedule-scorecard-summary">
        <div>
          <span>本周期评分</span>
          <strong className={`score-${scoreTone(scorecard.overall_score)}`}>{scorecard.overall_score}</strong>
        </div>
        <div>
          <span>覆盖分</span>
          <strong>{scorecard.coverage_score}</strong>
        </div>
        <div>
          <span>扣分项目</span>
          <strong>{scorecard.score_breakdown.length}</strong>
        </div>
        <Gauge size={18} aria-hidden="true" />
      </div>
      {template?.risk_note && <div className="scorecard-template-note">{template.risk_note}</div>}
      {scorecard.score_breakdown.length > 0 ? (
        <div className="schedule-scorecard-breakdown">
          {scorecard.score_breakdown.map((item) => (
            <div className="schedule-scorecard-breakdown-row" key={item.component}>
              <strong>{scoreComponentLabel(item.component)}</strong>
              <span>扣 {item.deduction} 分</span>
              <small>当前值 {String(item.value)}</small>
            </div>
          ))}
        </div>
      ) : (
        <div className="schedule-scorecard-empty">本版本没有扣分项目。</div>
      )}
      <small className="schedule-scorecard-footnote">
        {scorecard.generated_at ? `服务端生成于 ${displayDateTime(scorecard.generated_at)} · ` : ""}
        评分只反映当前版本的检查结果，不改变班表、冲突或确认状态。
      </small>
    </div>
  );
}
