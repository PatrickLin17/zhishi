import { CalendarPlus, CheckCircle as CheckCircle2, Eye, SpinnerGap as Loader2, X } from "@phosphor-icons/react";
import { useEffect, useState } from "react";
import { scheduler } from "../../api";
import type { AnyRow, Notify } from "../../types";
import { failureMessage } from "../../utils/errors";
import { rowValue } from "../../utils/rows";
import { GlassSelect } from "../controls/GlassSelect";

type BatchImpact = {
  affected_assignments: AnyRow[];
  locked_conflicts: AnyRow[];
  staffing_gaps: AnyRow[];
  summary: { affected_assignments: number; locked_conflicts: number; staffing_gaps: number };
};

export function BatchScheduleItemsPanel({
  cycleId, positions, shifts, disabled, onFinished, onToast, scope, kind,
}: {
  cycleId: number;
  positions: AnyRow[];
  shifts: AnyRow[];
  disabled: boolean;
  onFinished: () => Promise<void>;
  onToast: Notify;
  scope: { employeeIds: number[]; startDate: string; endDate: string };
  kind: "fixed_shift" | "leave" | "training" | "unavailable" | "no_schedule" | "transfer";
}) {
  const [shiftId, setShiftId] = useState("");
  const [positionName, setPositionName] = useState("");
  const [leaveType, setLeaveType] = useState("年假");
  const [otherLeaveType, setOtherLeaveType] = useState("");
  const [remark, setRemark] = useState("");
  const [impact, setImpact] = useState<BatchImpact | null>(null);
  const [busy, setBusy] = useState<"preview" | "apply" | "">("");
  const scopeKey = `${scope.employeeIds.join(",")}|${scope.startDate}|${scope.endDate}|${kind}`;
  const scopedEmployeeIds = scope.employeeIds;
  const scopedStartDate = scope.startDate;
  const scopedEndDate = scope.endDate;
  const requiresShift = kind === "fixed_shift";
  const requiresPosition = kind === "fixed_shift" || kind === "transfer";
  const canPreview = Boolean(scopedEmployeeIds.length && scopedStartDate && (!requiresShift || shiftId) && (!requiresPosition || positionName) && (kind !== "leave" || leaveType !== "其他假期" || otherLeaveType)) && !disabled && !busy;
  const body = {
    items: [{
      employee_ids: scopedEmployeeIds, kind, start_date: scopedStartDate,
      end_date: kind === "transfer" ? scopedStartDate : scopedEndDate,
      shift_id: shiftId ? Number(shiftId) : undefined, position_name: positionName,
      leave_type: kind === "leave" ? (leaveType === "其他假期" ? otherLeaveType : leaveType) : "", remark,
    }],
    operator_name: "desktop",
    reason: remark || "批量固定事项/人员生效",
  };

  useEffect(() => {
    setImpact(null);
  }, [scopeKey]);

  function change<T>(setter: (value: T) => void, value: T) {
    setter(value);
    setImpact(null);
  }

  async function preview() {
    if (!canPreview) return;
    setBusy("preview");
    try {
      setImpact(await scheduler.post<BatchImpact>(`/schedule/${cycleId}/batch-items/preview`, body));
    } catch (error) {
      onToast(failureMessage("查看影响", error), "error");
    } finally {
      setBusy("");
    }
  }

  async function apply() {
    if (!impact || impact.locked_conflicts.length) return;
    const confirmed = window.confirm(`确认保存本次事项？将保留 ${impact.summary.affected_assignments} 条已确认安排，并把风险写入冲突与版本记录。`);
    if (!confirmed) return;
    setBusy("apply");
    try {
      await scheduler.post(`/schedule/${cycleId}/batch-items/apply`, body);
      await onFinished();
      onToast("已保存固定事项；当前班表未被自动删除，冲突和版本已刷新。", "success");
      setImpact(null);
    } catch (error) {
      onToast(failureMessage("保存固定事项", error), "error");
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="batch-items-panel">
      <div className="batch-items-form">
        {requiresShift && <label><span>固定班次</span><GlassSelect className="batch-items-select" value={shiftId} options={[{ value: "", label: "请选择" }, ...shifts.filter((shift) => rowValue(shift, "is_work_shift") !== "否").map((shift) => ({ value: rowValue(shift, "id"), label: rowValue(shift, "name") }))]} onChange={(value) => change(setShiftId, value)} disabled={disabled || Boolean(busy)} /></label>}
        {requiresPosition && <label><span>{kind === "transfer" ? "转入岗位" : "安排岗位"}</span><GlassSelect className="batch-items-select" value={positionName} options={[{ value: "", label: "请选择" }, ...positions.filter((position) => rowValue(position, "is_active") !== "否").map((position) => ({ value: rowValue(position, "position_name"), label: rowValue(position, "position_name") }))]} onChange={(value) => change(setPositionName, value)} disabled={disabled || Boolean(busy)} /></label>}
        {kind === "leave" && <label><span>请假类型</span><GlassSelect className="batch-items-select" value={leaveType} options={["年假", "其他假期"].map((value) => ({ value, label: value }))} onChange={(value) => { change(setLeaveType, value); if (value !== "其他假期") setOtherLeaveType(""); }} disabled={disabled || Boolean(busy)} allowEmpty={false} /></label>}
        {kind === "leave" && leaveType === "其他假期" && <label><span>具体类型</span><GlassSelect className="batch-items-select" value={otherLeaveType} options={["", "病假", "丧假", "事假", "婚假", "产假", "产检假", "陪产假", "陪护假", "育儿假", "还休"].map((value) => ({ value, label: value || "请选择" }))} onChange={(value) => change(setOtherLeaveType, value)} disabled={disabled || Boolean(busy)} /></label>}
        <label className="batch-items-remark"><span>说明</span><input value={remark} onChange={(event) => change(setRemark, event.target.value)} placeholder="选填，写入变更记录" disabled={disabled || Boolean(busy)} /></label>
      </div>
      <div className="batch-items-actions">
        <button type="button" className="button" onClick={() => void preview()} disabled={!canPreview}><Eye size={16} />{busy === "preview" ? "正在判断影响" : "先看影响"}</button>
        {impact && <button type="button" className="button primary" onClick={() => void apply()} disabled={Boolean(disabled || busy || impact.locked_conflicts.length)} title={impact.locked_conflicts.length ? "先处理锁定冲突；系统不会覆盖锁定班次" : "确认保存本次事项"}>{busy === "apply" ? <Loader2 className="spin" size={16} /> : <CheckCircle2 size={16} />}{busy === "apply" ? "正在保存" : "确认保存"}</button>}
        {impact && <button type="button" className="icon-button" aria-label="清除影响预览" title="清除影响预览" onClick={() => setImpact(null)} disabled={Boolean(busy)}><X size={16} /></button>}
      </div>
      {impact && <div className={`batch-items-impact${impact.locked_conflicts.length ? " has-lock" : ""}`} aria-live="polite">
        <strong>{impact.locked_conflicts.length ? "发现锁定冲突，不能直接保存" : "可以确认保存"}</strong>
        <span>受影响未来安排 {impact.summary.affected_assignments} 条 · 锁定冲突 {impact.summary.locked_conflicts} 条 · 直接缺口 {impact.summary.staffing_gaps} 处</span>
        {impact.affected_assignments.slice(0, 4).map((item, index) => <small key={`${rowValue(item, "employee_id")}-${rowValue(item, "date")}-${index}`}>{rowValue(item, "date")} · {rowValue(item, "employee_name")} · {rowValue(item, "shift_name")}：{rowValue(item, "reason")}</small>)}
        {impact.staffing_gaps.slice(0, 3).map((item, index) => <small key={`${rowValue(item, "date")}-${rowValue(item, "shift_id")}-${index}`}>{rowValue(item, "date")} · {rowValue(item, "position_name")} 缺 {rowValue(item, "gap")} 人</small>)}
      </div>}
      <div className="batch-items-hint"><CalendarPlus size={15} /><span>员工只需填写“其他假期”；具体假期类型在班表现有人员和日期范围内补充。培训按整班不可排。</span></div>
    </div>
  );
}
