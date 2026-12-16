import { CaretDown, CheckCircle, Wrench } from "@phosphor-icons/react";
import type { AnyRow } from "../../types";
import { rowValue } from "../../utils/rows";
import { compactCount, conflictField, isResolvedConflict, rootCauseLabel, ruleDisplayLabel, ruleLabel, severityLabel } from "../../utils/schedule";
import { Panel } from "../layout/Panel";

function employeeLabel(row: AnyRow): string {
  const snapshotName = rowValue(row, "employee_name");
  const currentName = rowValue(row, "current_employee_name");
  if (snapshotName && currentName && snapshotName !== currentName) return `${snapshotName}（现名：${currentName}）`;
  return snapshotName || currentName;
}

function readableText(value: unknown): string {
  return String(value ?? "").replace(/Backup/gi, "跨岗支援").replace(/lastday/gi, "最后可工作日");
}

function evidenceLabel(value: unknown, labels: Record<string, string>, missing: string): string {
  const key = String(value ?? "").trim();
  return labels[key] || (key ? `未识别（原始值：${key}）` : missing);
}

function conflictContextDate(row: AnyRow): string {
  const rule = ruleLabel(row);
  if (["S08", "S09", "S10"].includes(rule)) return "全周期";
  return rowValue(row, "conflict_date");
}

export function ConflictRootCausePanel({ row, outsideFilter = false, busy = false, onResolve }: { row: AnyRow; outsideFilter?: boolean; busy?: boolean; onResolve?: () => void }) {
  const excluded = conflictField<Array<Record<string, unknown>>>(row, "excluded_candidates", []);
  const options = conflictField<Array<Record<string, unknown>>>(row, "repair_options", []);
  const contentKey = String(row.id ?? [rowValue(row, "conflict_type"), rowValue(row, "conflict_date"), rowValue(row, "employee_id"), rowValue(row, "shift_id")].join("-"));
  const severity = rowValue(row, "severity");
  const severityText = severityLabel(severity);
  const resolved = isResolvedConflict(row);
  const resolvedBy = rowValue(row, "resolved_by");
  const resolutionNote = rowValue(row, "resolution_note");
  const operator = resolvedBy === "desktop" ? "桌面端" : resolvedBy;
  const readableNote = resolutionNote === "React desktop marked offline resolved" ? "" : readableText(resolutionNote);
  const resolveDetail = [operator && `处理人：${operator}`, readableNote && `说明：${readableNote}`].filter(Boolean).join(" · ");
  const countEvidence = [["required_count", "需求值"], ["assigned_count", "当前值"], ["gap_count", "缺口或偏差"]]
    .map(([key, label]) => ({ label, value: conflictField<unknown>(row, key, null) }))
    .filter((item) => item.value !== null && item.value !== "");
  const context = [conflictContextDate(row), employeeLabel(row), rowValue(row, "shift_name")].filter(Boolean);
  return (
    <Panel title="原因、影响和下一步" icon={Wrench} className="conflict-root-cause-panel">
      <div className="root-cause-panel" key={contentKey}>
        <div className="conflict-root-context">
          <strong className={`conflict-severity is-${severity || "warning"}`}>{severityText}</strong>
          {context.map((item, index) => <span key={`${index}-${item}`}>{item}</span>)}
          {resolved && <span className="conflict-resolved-chip"><CheckCircle size={13} aria-hidden="true" />已线下处理</span>}
        </div>
        {outsideFilter && <small className="conflict-context-note">已保留所选问题；它不在当前筛选结果中。</small>}
        <div className="conflict-action-section">
          <span>原因与影响</span>
          <strong>{readableText(conflictField(row, "explain_text", rowValue(row, "message") || "尚未提供详细原因，请人工复核。"))}</strong>
        </div>
        <div className="next-action">
          <strong>下一步</strong>
          <span>{readableText(conflictField(row, "next_best_action", rowValue(row, "suggestion") || "请人工复核当前安排"))}</span>
        </div>
        {resolved ? (
          <div className="conflict-resolve-state" role="status">
            <CheckCircle size={17} aria-hidden="true" />
            <div>
              <strong>已标记为线下处理</strong>
              <small>{resolveDetail || "用于记录处理状态；班表安排保持不变。"}</small>
            </div>
          </div>
        ) : onResolve ? (
          <div className="conflict-resolve-action">
            <button type="button" className="button" disabled={busy} onClick={onResolve}>标记已线下处理</button>
            <small className="long-list-note">仅在线下已处理后标记；不会修改班表安排。</small>
          </div>
        ) : null}
        <details className="conflict-evidence-disclosure">
          <summary>
            <span>查看处理依据与备选方案</span>
            <CaretDown size={14} aria-hidden="true" />
          </summary>
          <div className="conflict-evidence-content">
            <dl className="conflict-rule-evidence">
              <div><dt>规则</dt><dd>{ruleDisplayLabel(ruleLabel(row), rowValue(row, "message") || rowValue(row, "conflict_type"))}</dd></div>
              <div><dt>主要限制</dt><dd>{rootCauseLabel(conflictField(row, "root_cause_category", "unknown"))}</dd></div>
              {countEvidence.map((item) => <div key={item.label}><dt>{item.label}</dt><dd>{compactCount(item.value)}</dd></div>)}
            </dl>
            <div className="root-cause-grid">
              <div>
                <h4>为什么没有选其他人</h4>
                {excluded.length ? excluded.slice(0, 8).map((item, index) => (
                  <div className="candidate-row" key={`${item.employee_id ?? index}-${item.reason_code ?? ""}`}>
                    <strong>{String(item.employee_name || item.employee_id || "员工")}</strong>
                    <span>{item.reason_text ? readableText(item.reason_text) : evidenceLabel(item.reason_code, { employment_unavailable: "不在可工作日期内", leave_or_unavailable: "请假或当天不可排班", lastday: "超过最后可工作日", position_mismatch: "主岗和跨岗支援均不匹配", shift_position_mismatch: "班次不适用该岗位", missing_cpd: "缺少个人生产力设置", locked_other_shift: "当天已有锁定班次", locked_invalid: "锁定安排不符合规则", same_day_assignment_locked: "当天已有锁定安排", already_assigned: "当天已排其他班次", same_day_assignment: "当天已有安排", rest_interval: "班次间休息不足", consecutive_work: "连续工作超过上限", weekly_rest: "每周休息不足", request_preference: "与个人需求冲突" }, "未提供排除原因")}</span>
                  </div>
                )) : <div className="quiet-empty compact">暂无人员排除明细</div>}
                {excluded.length > 8 && <small className="long-list-note">显示前 8 位，共 {excluded.length} 位。</small>}
              </div>
              <div>
                <h4>可选处理方案</h4>
                {options.length ? options.slice(0, 4).map((option, index) => (
                  <div className="repair-option" key={`${option.option_type ?? "option"}-${index}`}>
                    <strong>{option.description ? readableText(option.description) : `处理方案（原始类型：${String(option.option_type || "未提供")}）`}</strong>
                    <span>冲突变化 {compactCount(option.expected_conflict_delta)} · 公平变化 {compactCount(option.fairness_delta)} · 风险：{evidenceLabel(option.risk_level, { low: "低", medium: "中", high: "高" }, "未提供")}</span>
                  </div>
                )) : <div className="quiet-empty compact">暂无可选方案，请按下一步人工复核。</div>}
                {options.length > 0 && <small className="long-list-note">变化值为系统预估，供比较方案的冲突与公平影响；此处只查看，不会应用方案。</small>}
                {options.length > 4 && <small className="long-list-note">显示前 4 项，共 {options.length} 项。</small>}
              </div>
            </div>
          </div>
        </details>
      </div>
    </Panel>
  );
}
