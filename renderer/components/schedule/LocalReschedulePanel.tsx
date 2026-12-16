import { ArrowLeft, SpinnerGap as Loader2, ArrowsClockwise as RefreshCw, FloppyDisk as Save, ShieldWarning as ShieldAlert, MagicWand as WandSparkles } from "@phosphor-icons/react";
import { useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import type { AnyRow, LocalObjectiveMode, LocalReschedulePreview, Notify, SelectOption } from "../../types";
import { GlassDatePicker } from "../controls/GlassDatePicker";
import { GlassMultiSelect } from "../controls/GlassMultiSelect";
import { GlassSelect } from "../controls/GlassSelect";
import { NumericInput } from "../controls/NumericInput";
import { BatchScheduleItemsPanel } from "./BatchScheduleItemsPanel";
import { CandidateTextBlock } from "./CandidateTextBlock";
import { localCellText, unchangedReasonLabel } from "../../utils/schedule";
import { joinMultiValue, rowValue, splitMultiValue } from "../../utils/rows";

type ScheduleOperation = "reschedule" | "fixed_shift" | "leave" | "training" | "unavailable" | "no_schedule" | "transfer";

const operationOptions: SelectOption[] = [
  { value: "reschedule", label: "重新安排这段" },
  { value: "fixed_shift", label: "固定具体班次" },
  { value: "leave", label: "请假" },
  { value: "training", label: "培训（整班不可排）" },
  { value: "unavailable", label: "不可排" },
  { value: "no_schedule", label: "从此日期起不排班" },
  { value: "transfer", label: "转岗生效" },
];

export function LocalReschedulePanel({
  startDate, endDate, positions, positionOptions, employeeIds, includeLocked, preserveManual, objectiveMode,
  preview, loading, applyLoading, error, result, unavailableReason, previewExpired,
  cycleId, employees, positionRows, shifts, onStartDateChange, onEndDateChange, onEmployeeIdsChange,
  onPositionsChange, onIncludeLockedChange, onPreserveManualChange, onObjectiveModeChange, onPreview, onApply,
  onClearPreview, onBatchFinished, onToast,
}: {
  startDate: string;
  endDate: string;
  positions: string;
  positionOptions: SelectOption[];
  employeeIds: number[];
  includeLocked: boolean;
  preserveManual: boolean;
  objectiveMode: LocalObjectiveMode;
  preview: LocalReschedulePreview | null;
  loading: boolean;
  applyLoading: boolean;
  error: string;
  result: string;
  unavailableReason: string;
  previewExpired: boolean;
  cycleId: number;
  employees: AnyRow[];
  positionRows: AnyRow[];
  shifts: AnyRow[];
  onStartDateChange: (value: string) => void;
  onEndDateChange: (value: string) => void;
  onEmployeeIdsChange: (value: number[]) => void;
  onPositionsChange: (value: string) => void;
  onIncludeLockedChange: (value: boolean) => void;
  onPreserveManualChange: (value: boolean) => void;
  onObjectiveModeChange: (value: LocalObjectiveMode) => void;
  onPreview: () => void;
  onApply: () => void;
  onClearPreview: () => void;
  onBatchFinished: () => Promise<void>;
  onToast: Notify;
}) {
  const [operation, setOperation] = useState<ScheduleOperation>("reschedule");
  const [daysAfter, setDaysAfter] = useState("");
  const hardBefore = preview?.conflicts_before.filter((row) => rowValue(row, "severity") === "error").length ?? 0;
  const hardAfter = preview?.conflicts_after.filter((row) => rowValue(row, "severity") === "error").length ?? 0;
  const conflictBefore = preview?.conflicts_before.length ?? 0;
  const conflictAfter = preview?.conflicts_after.length ?? 0;
  const warningText = (preview?.warning_text || "").replace(/评分(?:下降|上升|提升)\s*\d+\s*分。?/g, "").trim();
  const actionDisabled = Boolean(unavailableReason);
  const previewDisabledReason = loading ? "正在生成局部重排预览" : applyLoading ? "正在应用局部重排" : unavailableReason;
  const applyDisabledReason = applyLoading ? "正在应用局部重排" : previewExpired ? "班表版本已变化；请重新预览后再确认应用" : preview?.changed_cells.length === 0 ? "预览没有可应用的变化单元格" : unavailableReason;
  const objectiveOptions: SelectOption[] = [
    { value: "balanced", label: "均衡" },
    { value: "coverage_first", label: "覆盖优先" },
    { value: "fairness_first", label: "公平优先" },
    { value: "preference_first", label: "偏好优先" },
  ];
  const employeeOptions = useMemo<SelectOption[]>(() => employees.map((employee) => ({
    value: rowValue(employee, "id"),
    label: `${rowValue(employee, "name")} · ${rowValue(employee, "employee_code")}`,
  })), [employees]);
  const hasScope = Boolean(employeeIds.length && startDate && endDate);
  const isEffectiveDateOperation = operation === "no_schedule" || operation === "transfer";

  function setEffectiveDaysAfter(value: string) {
    setDaysAfter(value);
    if (value === "") return;
    const offset = Number(value);
    if (!Number.isInteger(offset) || offset < 0) return;
    const target = new Date();
    target.setHours(12, 0, 0, 0);
    target.setDate(target.getDate() + offset);
    const effectiveDate = `${target.getFullYear()}-${String(target.getMonth() + 1).padStart(2, "0")}-${String(target.getDate()).padStart(2, "0")}`;
    onStartDateChange(effectiveDate);
    onEndDateChange(effectiveDate);
  }

  return (
    <div className="local-reschedule-panel">
      <div className="local-reschedule-body">
      {unavailableReason && <div className="workflow-disabled-reason">当前不能继续调整班表：{unavailableReason}</div>}
      <AnimatePresence initial={false}>
        {previewExpired && <motion.div key="local-preview-expired" className="workflow-risk-notice warning" role="alert" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}><ShieldAlert size={17} /><div><strong>已保留范围，但预览过期</strong><span>班表版本已经变化。请重新查看影响后再确认应用。</span></div></motion.div>}
        {result && <motion.div key="local-result" className="workflow-result" role="status" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>{result}</motion.div>}
      </AnimatePresence>
      <motion.div
        key={`${employeeIds.join(",")}|${startDate}|${endDate}`}
        className="local-scope-fields"
        aria-label="调整范围"
        initial={{ opacity: 0, y: 4 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
      >
        <div className="local-scope-field"><span>人员</span><GlassMultiSelect value={joinMultiValue(employeeIds.map(String))} options={employeeOptions} placeholder="选择人员" ariaLabel="调整范围中的人员" onChange={(value) => onEmployeeIdsChange(splitMultiValue(value).map(Number).filter(Number.isFinite))} disabled={actionDisabled} /></div>
        <div className="local-scope-field"><span>开始</span><GlassDatePicker value={startDate} ariaLabel="调整范围开始日期" onChange={onStartDateChange} disabled={actionDisabled} /></div>
        <div className="local-scope-field"><span>结束</span><GlassDatePicker value={endDate} ariaLabel="调整范围结束日期" onChange={onEndDateChange} disabled={actionDisabled} /></div>
        {isEffectiveDateOperation && <label><span>或 X 天后</span><NumericInput min="0" step="1" value={daysAfter} onValueChange={setEffectiveDaysAfter} aria-label="多少天后生效" placeholder="例如 7" disabled={actionDisabled} /></label>}
      </motion.div>
      <div className="local-operation-field"><span>本次操作</span><GlassSelect value={operation} options={operationOptions} ariaLabel="本次要执行的班表操作" onChange={(value) => setOperation((value || "reschedule") as ScheduleOperation)} allowEmpty={false} disabled={actionDisabled} /></div>
      {operation === "reschedule" ? <section className="workflow-form-step" aria-label="重新安排设置">
        <div className="local-control-grid">
          <div className="local-control-field"><span>岗位</span><GlassMultiSelect value={positions} options={positionOptions} placeholder="全部岗位" ariaLabel="局部重排的岗位范围" onChange={onPositionsChange} disabled={actionDisabled} /></div>
          <div className="local-control-field"><span>目标</span><GlassSelect value={objectiveMode} options={objectiveOptions} ariaLabel="局部重排目标" onChange={(value) => onObjectiveModeChange((value || "balanced") as LocalObjectiveMode)} allowEmpty={false} disabled={actionDisabled} /></div>
        </div>
        <div className="local-toggle-row">
          <label><input type="checkbox" checked={preserveManual} onChange={(event) => onPreserveManualChange(event.target.checked)} disabled={actionDisabled} />保留人工调整</label>
          <label><input type="checkbox" checked={includeLocked} onChange={(event) => onIncludeLockedChange(event.target.checked)} disabled={actionDisabled} title="仅显示锁定项，不能覆盖它们" />显示锁定项</label>
        </div>
      </section> : (
        hasScope ? <BatchScheduleItemsPanel cycleId={cycleId} positions={positionRows} shifts={shifts} disabled={actionDisabled} scope={{ employeeIds, startDate, endDate }} kind={operation} onFinished={onBatchFinished} onToast={onToast} /> : <div className="quiet-empty compact">先选择人员和日期范围，再登记本次事项。</div>
      )}
      <AnimatePresence initial={false}>
        {error && <motion.div key="local-error" className="inline-warning" role="alert" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>{error}</motion.div>}
      </AnimatePresence>
      <AnimatePresence initial={false}>
      {operation === "reschedule" && preview && (
        <motion.div key="local-preview" className="local-preview-panel" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}>
          <div className="workflow-preview-heading"><strong>重排影响</strong><span className="workflow-preview-status">仅预览，尚未写入</span></div>
          <div className="adjust-diff-grid">
            <div><span>变化</span><strong>{preview.changed_cells.length}</strong></div>
            <div><span>强冲突</span><strong>{hardBefore}{" -> "}{hardAfter}</strong></div>
            <div><span>冲突变化</span><strong>{conflictBefore}{" -> "}{conflictAfter}</strong></div>
            <div className={preview.recommended_apply ? "positive" : "warning"}><span>建议</span><strong>{preview.recommended_apply ? "可应用" : "先复核"}</strong></div>
          </div>
          {warningText && <p>{warningText}</p>}
          {preview.changed_cells.length > 0 && <CandidateTextBlock title="变化单元格" items={preview.changed_cells.slice(0, 10).map(localCellText)} empty="无变化单元格" />}
          {preview.unchanged_cells.length > 0 && <CandidateTextBlock title="未变化" items={preview.unchanged_cells.slice(0, 8).map((row) => `${rowValue(row, "date")} ${rowValue(row, "employee_name") || rowValue(row, "employee_id")}：${unchangedReasonLabel(rowValue(row, "unchanged_reason"))}`)} empty="无冻结或未变化项" />}
        </motion.div>
      )}
      </AnimatePresence>
      </div>
      {operation === "reschedule" && (
        <footer className="local-reschedule-actions">
          {preview ? (
            <>
              <button type="button" className="button" onClick={onClearPreview} disabled={applyLoading} title={applyLoading ? "正在应用局部重排" : "返回范围选择"}><ArrowLeft size={16} />返回范围</button>
              <button type="button" className="button" onClick={onPreview} disabled={applyLoading || loading || actionDisabled} title={previewDisabledReason || "重新生成局部重排预览"}><RefreshCw size={16} />重新预览</button>
              <button type="button" className="button primary adjust-apply-button" onClick={onApply} disabled={applyLoading || previewExpired || preview.changed_cells.length === 0 || actionDisabled} title={applyDisabledReason || "确认应用局部重排"}>{applyLoading ? <Loader2 className="spin" size={16} /> : <Save size={16} />}<span>{applyLoading ? "正在应用" : "确认应用"}</span></button>
            </>
          ) : (
            <button type="button" className="button primary" onClick={onPreview} disabled={loading || actionDisabled} title={previewDisabledReason || "生成局部重排影响预览"}>{loading ? <Loader2 className="spin" size={16} /> : <WandSparkles size={16} />}<span>{loading ? "正在预览" : "查看重排影响"}</span></button>
          )}
        </footer>
      )}
    </div>
  );
}
