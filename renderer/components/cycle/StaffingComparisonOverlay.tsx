import { OVERLAY_BACKDROP_TRANSITION, OVERLAY_COVER_TRANSITION } from "../../motion";
import {
  ArrowsLeftRight,
  ChartLineUp,
  CheckCircle,
  Plus,
  Scales,
  SpinnerGap,
  Stop,
  UserMinus,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { createPortal } from "react-dom";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { scheduler, withPositionScope } from "../../api";
import type { AnyRow, Cycle, IdentityField, SelectOption } from "../../types";
import { employeeLabelFromRow } from "../../utils/date";
import { failureMessage } from "../../utils/errors";
import { rowValue } from "../../utils/rows";
import { businessText } from "../../utils/schedule";
import { useDialogFocus } from "../../hooks/useDialogFocus";
import { GlassDatePicker } from "../controls/GlassDatePicker";
import { GlassSelect } from "../controls/GlassSelect";
import { NumericInput } from "../controls/NumericInput";

type ComparisonStatus = "queued" | "running" | "cancelling" | "succeeded" | "partial" | "incomplete" | "no_result" | "failed" | "cancelled" | "stale";
type ComparisonFactStatus = "succeeded" | "incomplete" | "no_feasible_result" | "failed";

type ComparisonFact = {
  comparison_key: string;
  status: ComparisonFactStatus;
  summary: string;
  remaining_gap: number | null;
  shortage_locations: Array<{ date: string | null; shift_id: number | null; shift_name: string; position_name: string; missing: number }>;
  changed_employee_count: number | null;
  new_required_issue_count: number | null;
  details_available: boolean;
};

type ComparisonTask = {
  task_id: string;
  cycle_id: number;
  status: ComparisonStatus;
  progress_percent: number;
  phase: string;
  message: string;
  overall_summary?: string;
  comparisons: ComparisonFact[];
};

type PlanDraft = {
  forecastEnabled: boolean;
  forecastStart: string;
  forecastEnd: string;
  forecastPercent: string;
  forecastPosition: string;
  unavailableEnabled: boolean;
  employeeId: string;
  unavailableStart: string;
  unavailableEnd: string;
  stopCrossPositionSupport: boolean;
};

type Props = {
  open: boolean;
  isActive: boolean;
  cycle: Cycle;
  positionOptions: SelectOption[];
  positionScope: string[];
  identityFields: IdentityField[];
  inputsDirty: boolean;
  onClose: () => void;
};

const ACTIVE_STATUSES = new Set<ComparisonStatus>(["queued", "running", "cancelling"]);
const READY_STATUSES = new Set<ComparisonStatus>(["succeeded", "partial"]);

function planDraft(cycle: Cycle, percent = "10"): PlanDraft {
  return {
    forecastEnabled: true,
    forecastStart: cycle.start_date,
    forecastEnd: cycle.start_date,
    forecastPercent: percent,
    forecastPosition: "",
    unavailableEnabled: false,
    employeeId: "",
    unavailableStart: cycle.start_date,
    unavailableEnd: cycle.start_date,
    stopCrossPositionSupport: false,
  };
}

function factLabel(key: string): string {
  if (key === "current") return "当前情况";
  return key === "scenario_2" ? "方案二" : "方案一";
}

function factValue(value: number | null, suffix = ""): string {
  return value === null ? "无结果" : `${value}${suffix}`;
}

function shortageText(locations: ComparisonFact["shortage_locations"]): string {
  if (!locations.length) return "没有缺人位置";
  const visible = locations
    .slice(0, 3)
    .map((item) => `${item.date || "日期未提供"} · ${item.shift_name || (item.shift_id === null ? "班次未提供" : `班次 ${item.shift_id}`)} · ${item.position_name} 缺 ${item.missing}`)
    .join("；");
  return locations.length > 3 ? `${visible}；另有 ${locations.length - 3} 处` : visible;
}

function statusText(status: ComparisonFactStatus): string {
  if (status === "incomplete") return "计算未完成";
  if (status === "no_feasible_result") return "没有可比较安排";
  if (status === "failed") return "计算失败";
  return "已有结果";
}

export function StaffingComparisonOverlay({
  open,
  isActive,
  cycle,
  positionOptions,
  positionScope,
  identityFields,
  inputsDirty,
  onClose,
}: Props) {
  const [portalHost, setPortalHost] = useState<HTMLElement | null>(null);
  const [plans, setPlans] = useState<PlanDraft[]>(() => [planDraft(cycle)]);
  const [employees, setEmployees] = useState<AnyRow[]>([]);
  const [employeeLoadError, setEmployeeLoadError] = useState("");
  const [task, setTask] = useState<ComparisonTask | null>(null);
  const [starting, setStarting] = useState(false);
  const [formError, setFormError] = useState("");
  const surfaceRef = useRef<HTMLElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const taskIdRef = useRef("");
  const runVersionRef = useRef(0);
  const openedCycleRef = useRef<number | null>(null);

  useEffect(() => {
    setPortalHost(document.querySelector<HTMLElement>(".content-shell"));
  }, []);

  const discardTask = useCallback((taskId = taskIdRef.current) => {
    if (!taskId) return;
    taskIdRef.current = "";
    void scheduler.post(`/schedule/${cycle.id}/staffing-comparisons/${taskId}/cancel`).catch(() => undefined)
      .then(() => scheduler.delete(`/schedule/${cycle.id}/staffing-comparisons/${taskId}`).catch(() => undefined));
  }, [cycle.id]);

  const close = useCallback(() => {
    runVersionRef.current += 1;
    discardTask();
    setPlans([planDraft(cycle)]);
    setTask(null);
    setStarting(false);
    setFormError("");
    onClose();
  }, [cycle, discardTask, onClose]);

  useDialogFocus(surfaceRef, { active: open && isActive, onDismiss: close, restoreFocus: isActive });

  useEffect(() => {
    if (!open || !isActive) return;
    const page = document.querySelector<HTMLElement>('.page-transition[data-view="cycleDemand"] .page');
    if (!page) return;
    const savedScrollTop = page.scrollTop;
    const previousOverflowY = page.style.overflowY;
    page.style.overflowY = "hidden";
    return () => {
      page.style.overflowY = previousOverflowY;
      page.scrollTop = savedScrollTop;
    };
  }, [isActive, open]);

  useEffect(() => {
    if (isActive || !open) return;
    close();
  }, [close, isActive, open]);

  useEffect(() => {
    if (!open) return;
    if (openedCycleRef.current !== cycle.id) {
      openedCycleRef.current = cycle.id;
      setPlans([planDraft(cycle)]);
    }
    let cancelled = false;
    setEmployeeLoadError("");
    void scheduler.get<AnyRow[]>("/employees").then((rows) => {
      if (!cancelled) setEmployees(rows);
    }).catch((error) => {
      if (!cancelled) setEmployeeLoadError(failureMessage("读取员工", error));
    });
    return () => { cancelled = true; };
  }, [cycle, open]);

  const employeeOptions = useMemo(() => employees
    .filter((row) => rowValue(row, "id"))
    .map((row) => ({ value: rowValue(row, "id"), label: employeeLabelFromRow(row, identityFields) })), [employees, identityFields]);
  const abandonVisibleResult = useCallback(() => {
    if (!taskIdRef.current && !task) return;
    runVersionRef.current += 1;
    discardTask();
    setTask(null);
    setStarting(false);
  }, [discardTask, task]);

  const updatePlan = useCallback((index: number, patch: Partial<PlanDraft>) => {
    abandonVisibleResult();
    setFormError("");
    setPlans((current) => current.map((plan, planIndex) => planIndex === index ? { ...plan, ...patch } : plan));
  }, [abandonVisibleResult]);

  const addSecondPlan = useCallback(() => {
    abandonVisibleResult();
    setPlans((current) => current.length === 1 ? [...current, planDraft(cycle, "20")] : current);
  }, [abandonVisibleResult, cycle]);

  const removeSecondPlan = useCallback(() => {
    abandonVisibleResult();
    setPlans((current) => current.slice(0, 1));
  }, [abandonVisibleResult]);

  const validate = useCallback((): string => {
    if (inputsDirty) return "请先保存当前预测修改，再开始比较。";
    for (let index = 0; index < plans.length; index += 1) {
      const plan = plans[index];
      const label = `临时方案${index === 0 ? "一" : "二"}`;
      if (!plan.forecastEnabled && !plan.unavailableEnabled && !plan.stopCrossPositionSupport) return `${label}还没有选择变化。`;
      if (plan.forecastEnabled) {
        const percent = Number(plan.forecastPercent);
        if (!Number.isFinite(percent) || percent === 0 || percent < -100) return `${label}的预测流入量调整须为非零数字，且不能低于 -100%。`;
        if (!plan.forecastStart || !plan.forecastEnd || plan.forecastEnd < plan.forecastStart) return `${label}的预测日期范围不完整。`;
      }
      if (plan.unavailableEnabled) {
        if (!plan.employeeId) return `${label}请选择不能上班的员工。`;
        if (!plan.unavailableStart || !plan.unavailableEnd || plan.unavailableEnd < plan.unavailableStart) return `${label}的员工不可用日期范围不完整。`;
      }
    }
    return "";
  }, [inputsDirty, plans]);

  const requestScenarios = useCallback(() => plans.map((plan) => {
    const changes: AnyRow[] = [];
    if (plan.forecastEnabled) {
      changes.push({
        type: "forecast_volume_percent",
        start_date: plan.forecastStart,
        end_date: plan.forecastEnd,
        percent: Number(plan.forecastPercent),
        ...(plan.forecastPosition ? { position_name: plan.forecastPosition } : {}),
      });
    }
    if (plan.unavailableEnabled) {
      changes.push({
        type: "employee_unavailable",
        employee_id: Number(plan.employeeId),
        start_date: plan.unavailableStart,
        end_date: plan.unavailableEnd,
      });
    }
    if (plan.stopCrossPositionSupport) changes.push({ type: "cross_position_support", enabled: false });
    return { changes };
  }), [plans]);

  const pollTask = useCallback(async (taskId: string, version: number, initial?: ComparisonTask) => {
    let next = initial;
    while (runVersionRef.current === version && (!next || ACTIVE_STATUSES.has(next.status))) {
      if (!next) {
        await new Promise((resolve) => window.setTimeout(resolve, 700));
        if (runVersionRef.current !== version) return;
        if (document.visibilityState !== "visible" || !document.hasFocus()) continue;
        next = await scheduler.get<ComparisonTask>(withPositionScope(`/schedule/${cycle.id}/staffing-comparisons/${taskId}`, positionScope));
      }
      if (runVersionRef.current !== version) return;
      setTask(next);
      if (!ACTIVE_STATUSES.has(next.status)) return;
      next = undefined;
    }
  }, [cycle.id, positionScope]);

  const startComparison = useCallback(async () => {
    const validationMessage = validate();
    if (validationMessage) {
      setFormError(validationMessage);
      scrollRef.current?.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    const version = runVersionRef.current + 1;
    runVersionRef.current = version;
    discardTask();
    setTask(null);
    setFormError("");
    setStarting(true);
    try {
      const started = await scheduler.post<ComparisonTask>(`/schedule/${cycle.id}/staffing-comparisons`, {
        scenarios: requestScenarios(),
        position_scope: positionScope,
      });
      if (runVersionRef.current !== version) {
        discardTask(started.task_id);
        return;
      }
      taskIdRef.current = started.task_id;
      setTask(started);
      setStarting(false);
      await pollTask(started.task_id, version, started);
    } catch (error) {
      if (runVersionRef.current !== version) return;
      setStarting(false);
      setFormError(failureMessage("比较人力方案", error));
    }
  }, [cycle.id, discardTask, pollTask, positionScope, requestScenarios, validate]);

  const cancelCalculation = useCallback(async () => {
    const taskId = taskIdRef.current;
    if (!taskId) return;
    const version = runVersionRef.current + 1;
    runVersionRef.current = version;
    try {
      const cancelled = await scheduler.post<ComparisonTask>(`/schedule/${cycle.id}/staffing-comparisons/${taskId}/cancel`);
      if (runVersionRef.current !== version) return;
      setTask(cancelled);
      await pollTask(taskId, version, cancelled);
    } catch (error) {
      if (runVersionRef.current === version) setFormError(failureMessage("取消比较", error));
    }
  }, [cycle.id, pollTask]);

  if (!portalHost) return null;
  const running = starting || Boolean(task && ACTIVE_STATUSES.has(task.status));
  const ready = Boolean(task && READY_STATUSES.has(task.status));
  const resultFacts = task?.comparisons ?? [];

  return createPortal(
    <AnimatePresence initial={false}>
      {open && isActive && (
        <motion.div
          className="staffing-comparison-layer"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={OVERLAY_BACKDROP_TRANSITION}
        >
          <motion.section
            ref={surfaceRef}
            className="staffing-comparison-surface"
            role="dialog"
            aria-modal="true"
            aria-labelledby="staffing-comparison-title"
            tabIndex={-1}
            initial={{ opacity: 0, y: 22, scale: 0.985 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 22, scale: 0.985 }}
            transition={OVERLAY_COVER_TRANSITION}
          >
            <header className="staffing-comparison-heading">
              <div>
                <span className="staffing-comparison-eyebrow"><Scales size={15} /> 流入量预测</span>
                <h2 id="staffing-comparison-title">比较人力方案</h2>
              </div>
              <div className="staffing-comparison-heading-actions">
                {running && (
                  <button type="button" className="button" onClick={cancelCalculation}>
                    <Stop size={16} /> 取消计算
                  </button>
                )}
                <button type="button" className="button ghost staffing-comparison-close" aria-label="关闭比较人力方案" onClick={close}>
                  <X size={18} /> <span>关闭</span>
                </button>
              </div>
            </header>

            <div ref={scrollRef} className="staffing-comparison-scroll">
              {formError && <div className="staffing-comparison-message error" role="alert"><WarningCircle size={18} /><span>{formError}</span></div>}
              {employeeLoadError && <div className="staffing-comparison-message warning"><WarningCircle size={18} /><span>{employeeLoadError}；“员工不能上班”暂不可选。</span></div>}
              <section className="staffing-comparison-step" aria-labelledby="staffing-change-title">
                <div className="staffing-comparison-step-heading">
                  <span>1</span>
                  <div><h3 id="staffing-change-title">选择变化</h3><p>每个方案可组合多项变化，结果与当前情况并列查看。</p></div>
                </div>
                <div className="staffing-plan-list">
                  {plans.map((plan, index) => (
                    <article className="staffing-plan-card" key={index}>
                      <div className="staffing-plan-card-heading">
                        <div><strong>方案{index === 0 ? "一" : "二"}</strong></div>
                        {index === 1 && <button type="button" className="mini-link-button" onClick={removeSecondPlan}>只比较一个方案</button>}
                      </div>
                      <div className="staffing-change-list">
                        <div className={`staffing-change-block${plan.forecastEnabled ? " selected" : ""}`}>
                          <button type="button" className="staffing-change-toggle" aria-pressed={plan.forecastEnabled} onClick={() => updatePlan(index, { forecastEnabled: !plan.forecastEnabled })}>
                            <ChartLineUp size={18} /><span><strong>调整预测流入量</strong><small>例如某几天增加 10%</small></span><CheckCircle size={18} weight={plan.forecastEnabled ? "fill" : "regular"} />
                          </button>
                          <AnimatePresence initial={false}>
                            {plan.forecastEnabled && (
                              <motion.div className="staffing-change-fields demand" initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}>
                                <label><span>开始日期</span><GlassDatePicker value={plan.forecastStart} ariaLabel={`临时方案${index + 1}预测开始日期`} onChange={(value) => updatePlan(index, { forecastStart: value })} /></label>
                                <label><span>结束日期</span><GlassDatePicker value={plan.forecastEnd} ariaLabel={`临时方案${index + 1}预测结束日期`} onChange={(value) => updatePlan(index, { forecastEnd: value })} /></label>
                                <label><span>调整百分比</span><div className="staffing-percent-field"><NumericInput value={plan.forecastPercent} min={-100} max={1000} aria-label={`临时方案${index + 1}预测流入量调整百分比`} onValueChange={(value) => updatePlan(index, { forecastPercent: value })} /><span>%</span></div></label>
                                <label><span>岗位</span><GlassSelect value={plan.forecastPosition} options={[{ value: "", label: "全部岗位" }, ...positionOptions]} ariaLabel={`临时方案${index + 1}预测岗位`} searchable onChange={(value) => updatePlan(index, { forecastPosition: value })} /></label>
                              </motion.div>
                            )}
                          </AnimatePresence>
                        </div>
                        <div className={`staffing-change-block${plan.unavailableEnabled ? " selected" : ""}`}>
                          <button type="button" className="staffing-change-toggle" aria-pressed={plan.unavailableEnabled} disabled={Boolean(employeeLoadError)} onClick={() => updatePlan(index, { unavailableEnabled: !plan.unavailableEnabled })}>
                            <UserMinus size={18} /><span><strong>员工不能上班</strong><small>选择员工和连续日期</small></span><CheckCircle size={18} weight={plan.unavailableEnabled ? "fill" : "regular"} />
                          </button>
                          <AnimatePresence initial={false}>
                            {plan.unavailableEnabled && (
                              <motion.div className="staffing-change-fields unavailable" initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}>
                                <label><span>员工</span><GlassSelect value={plan.employeeId} options={employeeOptions} placeholder="选择员工" ariaLabel={`临时方案${index + 1}不能上班的员工`} searchable searchPlaceholder="搜索员工" onChange={(value) => updatePlan(index, { employeeId: value })} /></label>
                                <label><span>开始日期</span><GlassDatePicker value={plan.unavailableStart} ariaLabel={`临时方案${index + 1}员工不可用开始日期`} onChange={(value) => updatePlan(index, { unavailableStart: value })} /></label>
                                <label><span>结束日期</span><GlassDatePicker value={plan.unavailableEnd} ariaLabel={`临时方案${index + 1}员工不可用结束日期`} onChange={(value) => updatePlan(index, { unavailableEnd: value })} /></label>
                              </motion.div>
                            )}
                          </AnimatePresence>
                        </div>
                        <button type="button" className={`staffing-change-toggle standalone${plan.stopCrossPositionSupport ? " selected" : ""}`} aria-pressed={plan.stopCrossPositionSupport} disabled={positionScope.length < 2} title={positionScope.length < 2 ? "当前只有一个岗位，无需关闭跨岗支援" : undefined} onClick={() => updatePlan(index, { stopCrossPositionSupport: !plan.stopCrossPositionSupport })}>
                          <ArrowsLeftRight size={18} /><span><strong>暂不跨岗支援</strong><small>{positionScope.length < 2 ? "当前只有一个岗位" : "本次只使用员工原岗位"}</small></span><CheckCircle size={18} weight={plan.stopCrossPositionSupport ? "fill" : "regular"} />
                        </button>
                      </div>
                    </article>
                  ))}
                </div>
                {plans.length < 2 && <button type="button" className="button staffing-add-plan" onClick={addSecondPlan}><Plus size={16} /> 添加方案二</button>}
              </section>

              <AnimatePresence initial={false}>
                {(starting || task) && (
                  <motion.section
                    className="staffing-comparison-step staffing-comparison-result-step"
                    aria-labelledby="staffing-result-title"
                    initial={{ height: 0, opacity: 0, y: 8 }}
                    animate={{ height: "auto", opacity: 1, y: 0 }}
                    exit={{ height: 0, opacity: 0, y: 8 }}
                    transition={{ duration: 0.34, ease: [0.16, 1, 0.3, 1] }}
                  >
                    <div className="staffing-comparison-step-heading">
                      <span>2</span>
                      <div><h3 id="staffing-result-title">查看结论</h3><p>只显示当前结论、缺人位置、安排变化和新增问题。</p></div>
                    </div>
                    {running && (
                      <div className="staffing-comparison-progress" aria-live="polite">
                        <div><SpinnerGap className="spin" size={20} /><strong>{starting ? "正在开始比较" : task?.phase}</strong><span>{starting ? "正在提交临时变化。" : businessText(task?.message)}</span></div>
                        <div className="staffing-progress-track"><motion.i initial={false} animate={{ width: `${task?.progress_percent ?? 3}%` }} transition={{ duration: 0.28, ease: [0.16, 1, 0.3, 1] }} /></div>
                      </div>
                    )}
                    {task && !running && !ready && (
                      <div className={`staffing-comparison-message ${task.status === "cancelled" ? "warning" : "error"}`} role="status">
                        <WarningCircle size={18} /><div><strong>{task.phase}</strong><span>{task.status === "stale" ? "数据已变化，请重新比较。" : businessText(task.message)}</span></div>
                      </div>
                    )}
                    {ready && (
                      <motion.div className="staffing-results" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ type: "spring", bounce: 0, duration: 0.42 }}>
                    <div className="staffing-overall-summary"><CheckCircle size={22} weight="fill" /><div><strong>{task?.overall_summary || "比较已完成。"}</strong></div></div>
                    <div className="staffing-results-horizontal" tabIndex={0} aria-label="人力方案比较结果，可横向滚动">
                      <table style={{ minWidth: resultFacts.length > 2 ? 920 : 680 }}>
                        <thead><tr><th scope="col">比较事实</th>{resultFacts.map((fact) => <th key={fact.comparison_key} scope="col"><span>{factLabel(fact.comparison_key)}</span><small>{statusText(fact.status)}</small></th>)}</tr></thead>
                        <tbody>
                          <tr><th scope="row">一句结论</th>{resultFacts.map((fact) => <td key={fact.comparison_key}>{fact.summary}</td>)}</tr>
                          <tr><th scope="row">剩余缺口</th>{resultFacts.map((fact) => <td key={fact.comparison_key}><strong className="staffing-fact-number">{factValue(fact.remaining_gap, " 人次")}</strong></td>)}</tr>
                          <tr><th scope="row">缺人位置</th>{resultFacts.map((fact) => <td key={fact.comparison_key}>{fact.status === "succeeded" ? shortageText(fact.shortage_locations) : "无可比较结果"}</td>)}</tr>
                          <tr><th scope="row">安排变化</th>{resultFacts.map((fact) => <td key={fact.comparison_key}>{fact.comparison_key === "current" ? "0 人" : factValue(fact.changed_employee_count, " 人")}</td>)}</tr>
                          <tr><th scope="row">新增必须处理问题</th>{resultFacts.map((fact) => <td key={fact.comparison_key}>{fact.comparison_key === "current" ? "不适用" : factValue(fact.new_required_issue_count, " 个")}</td>)}</tr>
                        </tbody>
                      </table>
                    </div>
                      </motion.div>
                    )}
                  </motion.section>
                )}
              </AnimatePresence>
            </div>

            <footer className="staffing-comparison-footer">
              <span>{inputsDirty ? "请先保存预测修正，再开始比较。" : "仅作临时比较；关闭后丢弃结果，不会应用到输入或班表。"}</span>
              <button type="button" className="button primary" data-dialog-initial-focus onClick={startComparison} disabled={running} title={running ? "正在计算，可先取消" : undefined}>
                {running ? <SpinnerGap className="spin" size={16} /> : <Scales size={16} />} 开始比较
              </button>
            </footer>
          </motion.section>
        </motion.div>
      )}
    </AnimatePresence>,
    portalHost,
  );
}
