import { OVERLAY_BACKDROP_TRANSITION, OVERLAY_PANEL_TRANSITION } from "../motion";
import {
  ArrowRight,
  CaretDown,
  CaretUp,
  CheckCircle,
  ClockCounterClockwise,
  DownloadSimple,
  MagnifyingGlass,
  NotePencil,
  Plus,
  SpinnerGap,
  Trash,
  X,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { createPortal } from "react-dom";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { scheduler } from "../api";
import { GlassDatePicker } from "../components/controls/GlassDatePicker";
import { GlassSelect } from "../components/controls/GlassSelect";
import { IconButton } from "../components/controls/IconButton";
import { ImportButton } from "../components/controls/ImportButton";
import { PageHeader } from "../components/layout/PageHeader";
import { EditableGrid } from "../components/tables/EditableGrid";
import { useCurrentCycle } from "../contexts";
import { useDialogFocus } from "../hooks/useDialogFocus";
import type {
  AnyRow,
  AttendanceDifferenceDetail,
  AttendanceDifferenceReport,
  AttendanceDifferenceRow,
  AttendanceOriginalPlan,
  Notify,
  SelectOption,
} from "../types";
import { failureMessage, notifyFailure } from "../utils/errors";
import { rowValue } from "../utils/rows";

type EntryForm = {
  employee_id: string;
  attendance_date: string;
  exception_type: string;
  actual_time: string;
  actual_employee_id: string;
  actual_position_name: string;
  actual_shift_id: string;
  reason: string;
  note: string;
};

type EntryPreview = {
  ready: boolean;
  rows: AnyRow[];
  invalid_cells?: AnyRow[];
  unknown_employees?: AnyRow[];
  unknown_positions?: AnyRow[];
  unknown_shifts?: AnyRow[];
  invalid_dates?: AnyRow[];
  duplicate_records?: AnyRow[];
};

type CorrectionPreview = { ready: boolean; after: AnyRow; write_guard: AnyRow };

const exceptionOptions: SelectOption[] = [
  { value: "late", label: "迟到" },
  { value: "early_leave", label: "早退" },
  { value: "absence", label: "缺勤" },
  { value: "substitution", label: "临时替班" },
  { value: "unplanned_arrival", label: "计划外到岗" },
];

function emptyEntry(dateValue = ""): EntryForm {
  return {
    employee_id: "",
    attendance_date: dateValue,
    exception_type: "",
    actual_time: "",
    actual_employee_id: "",
    actual_position_name: "",
    actual_shift_id: "",
    reason: "",
    note: "",
  };
}

function entryFromRow(row: AttendanceDifferenceRow): EntryForm {
  return {
    employee_id: String(row.employee.employee_id ?? ""),
    attendance_date: row.attendance_date,
    exception_type: row.exception_type,
    actual_time: row.actual.actual_at ? row.actual.actual_at.slice(11, 16) : "",
    actual_employee_id: String(row.actual.employee.employee_id ?? ""),
    actual_position_name: row.actual.position_name,
    actual_shift_id: String(row.actual.shift_id ?? ""),
    reason: row.actual.reason,
    note: row.actual.note,
  };
}

function entryPayload(form: EntryForm): AnyRow {
  return {
    employee_id: Number(form.employee_id),
    attendance_date: form.attendance_date,
    exception_type: form.exception_type,
    actual_time: form.actual_time,
    actual_employee_id: form.actual_employee_id ? Number(form.actual_employee_id) : null,
    actual_position_name: form.actual_position_name,
    actual_shift_id: form.actual_shift_id ? Number(form.actual_shift_id) : null,
    reason: form.reason,
    note: form.note,
  };
}

function displayActual(kind: string, summary: string): string {
  return [...new Set([kind, summary].filter(Boolean))].join(" · ");
}

function displayEmployee(row: AttendanceDifferenceRow): string {
  const { employee_name: name, employee_alias: alias, employee_code: code } = row.employee;
  return `${name || alias || code}${alias && alias !== name ? `（${alias}）` : ""}`;
}

function displayPlan(plan: AttendanceOriginalPlan): string {
  if (!plan.shift_name && !plan.position_name) return "已确认班表中无原计划";
  const crossesMidnight = Boolean(plan.start_time && plan.end_time && plan.end_time <= plan.start_time);
  const time = plan.start_time || plan.end_time
    ? `${plan.start_time.slice(0, 5)}–${crossesMidnight ? "次日" : ""}${plan.end_time.slice(0, 5)}`
    : "";
  return [plan.position_name, plan.shift_name, time].filter(Boolean).join(" · ");
}

function formatDateTime(value: string): string {
  if (!value) return "";
  return value.replace("T", " ").slice(0, 16);
}

function previewPlan(previewRow: AnyRow | null, fallback?: AttendanceDifferenceRow | null): AttendanceOriginalPlan {
  const raw = previewRow?.planned_assignment;
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    const item = raw as AnyRow;
    return {
      shift_code: rowValue(item, "shift_code"),
      shift_name: rowValue(item, "shift_name"),
      start_time: rowValue(item, "start_time"),
      end_time: rowValue(item, "end_time"),
      position_name: rowValue(item, "position_name"),
    };
  }
  return fallback?.original_plan ?? { shift_code: "", shift_name: "", start_time: "", end_time: "", position_name: "" };
}

function entryActualSummary(form: EntryForm, employees: AnyRow[], positions: AnyRow[], shifts: AnyRow[]): string {
  if (form.exception_type === "late") return `${form.actual_time} 实际到岗`;
  if (form.exception_type === "early_leave") return `${form.actual_time} 实际离岗`;
  if (form.exception_type === "absence") return "缺勤";
  if (form.exception_type === "substitution") {
    const employee = employees.find((item) => String(item.id) === form.actual_employee_id);
    return `${rowValue(employee || {}, "name") || "其他员工"}临时到岗`;
  }
  if (form.exception_type === "unplanned_arrival") {
    const position = positions.find((item) => rowValue(item, "position_name") === form.actual_position_name);
    const shift = shifts.find((item) => String(item.id) === form.actual_shift_id);
    return [rowValue(position || {}, "position_name"), rowValue(shift || {}, "name"), "计划外到岗"].filter(Boolean).join(" · ");
  }
  return "尚未选择实际情况";
}

function previewIssues(report: EntryPreview | null): string[] {
  if (!report) return [];
  return [
    ...(report.invalid_cells || []),
    ...(report.unknown_employees || []),
    ...(report.unknown_positions || []),
    ...(report.unknown_shifts || []),
    ...(report.invalid_dates || []),
    ...(report.duplicate_records || []),
  ].map((item) => rowValue(item, "message")).filter(Boolean);
}

function AttendanceEntryDialog({
  open,
  cycleId,
  defaultDate,
  editingRow,
  employees,
  positions,
  shifts,
  onClose,
  onSaved,
}: {
  open: boolean;
  cycleId: number;
  defaultDate: string;
  editingRow: AttendanceDifferenceRow | null;
  employees: AnyRow[];
  positions: AnyRow[];
  shifts: AnyRow[];
  onClose: () => void;
  onSaved: (message: string) => void;
}) {
  const [form, setForm] = useState<EntryForm>(() => emptyEntry(defaultDate));
  const [preview, setPreview] = useState<EntryPreview | CorrectionPreview | null>(null);
  const [stage, setStage] = useState<"edit" | "preview">("edit");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const dialogRef = useRef<HTMLElement | null>(null);
  const headingId = useId();
  const descriptionId = useId();
  useDialogFocus(dialogRef, { onDismiss: onClose, dismissible: !busy, active: open });

  useEffect(() => {
    if (!open) return;
    setForm(editingRow ? entryFromRow(editingRow) : emptyEntry(defaultDate));
    setPreview(null);
    setStage("edit");
    setError("");
  }, [defaultDate, editingRow, open]);

  useEffect(() => {
    if (!open || stage !== "preview") return;
    const frame = window.requestAnimationFrame(() => dialogRef.current?.querySelector<HTMLButtonElement>(".dialog-actions > button")?.focus({ preventScroll: true }));
    return () => window.cancelAnimationFrame(frame);
  }, [open, stage]);

  const employeeOptions = useMemo<SelectOption[]>(() => employees
    .filter((item) => !rowValue(item, "status") || rowValue(item, "status") === "active")
    .map((item) => ({
      value: String(item.id),
      label: `${rowValue(item, "name") || rowValue(item, "alias") || rowValue(item, "employee_code")} · ${rowValue(item, "employee_code")}`,
    })), [employees]);
  const positionOptions = useMemo<SelectOption[]>(() => positions
    .filter((item) => item.is_active === undefined || Boolean(item.is_active))
    .map((item) => ({ value: rowValue(item, "position_name"), label: rowValue(item, "position_name") })), [positions]);
  const shiftOptions = useMemo<SelectOption[]>(() => shifts
    .filter((item) => item.is_work_shift === undefined || Boolean(item.is_work_shift))
    .filter((item) => {
      if (!form.actual_position_name) return true;
      const applicable = rowValue(item, "position_name").split("、").map((value) => value.trim()).filter(Boolean);
      return !applicable.length || applicable.includes(form.actual_position_name);
    })
    .map((item) => ({ value: String(item.id), label: `${rowValue(item, "name")} · ${rowValue(item, "shift_code")}` })), [form.actual_position_name, shifts]);
  const readyForCheck = Boolean(form.employee_id && form.attendance_date && form.exception_type)
    && (!['late', 'early_leave'].includes(form.exception_type) || Boolean(form.actual_time))
    && (form.exception_type !== "substitution" || Boolean(form.actual_employee_id))
    && (form.exception_type !== "unplanned_arrival" || Boolean(form.actual_position_name && form.actual_shift_id));
  const correction = Boolean(editingRow);
  const previewRow = preview && "rows" in preview ? preview.rows[0] ?? null : preview && "after" in preview ? preview.after : null;
  const originalPlan = previewPlan(previewRow, editingRow);
  const issues = preview && "rows" in preview ? previewIssues(preview) : [];

  function update<K extends keyof EntryForm>(key: K, value: EntryForm[K]) {
    setForm((current) => ({ ...current, [key]: value }));
    setError("");
  }

  async function runPreview() {
    setBusy(true);
    setError("");
    try {
      if (editingRow) {
        const result = await scheduler.post<CorrectionPreview>(
          `/attendance-exceptions/${cycleId}/${editingRow.exception_id}/correction-preview`,
          entryPayload(form),
        );
        setPreview(result);
        setStage("preview");
        return;
      }
      const result = await scheduler.post<EntryPreview>(`/attendance-exceptions/${cycleId}/preview`, entryPayload(form));
      setPreview(result);
      if (result.ready && result.rows.length) setStage("preview");
      else setError(previewIssues(result)[0] || "还需补充必要信息，请按提示检查。")
    } catch (reason) {
      setError(failureMessage("检查实际出勤", reason));
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    if (!preview) return;
    setBusy(true);
    setError("");
    try {
      if (editingRow && "write_guard" in preview) {
        await scheduler.post(`/attendance-exceptions/${cycleId}/${editingRow.exception_id}/correct`, {
          changes: entryPayload(form),
          write_guard: preview.write_guard,
        });
        onSaved("出勤差异已改正");
        return;
      }
      if ("rows" in preview && preview.rows[0]) {
        await scheduler.post(`/attendance-exceptions/${cycleId}`, { row: preview.rows[0] });
        onSaved("实际出勤异常已登记");
      }
    } catch (reason) {
      setError(failureMessage(correction ? "保存改正" : "确认登记", reason));
    } finally {
      setBusy(false);
    }
  }

  return createPortal(
    <AnimatePresence>
      {open && (
        <motion.div className="dialog-backdrop attendance-dialog-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={OVERLAY_BACKDROP_TRANSITION}>
          <motion.section
            ref={dialogRef}
            className={`attendance-entry-dialog is-${stage}`}
            role="dialog"
            aria-modal="true"
            aria-labelledby={headingId}
            aria-describedby={descriptionId}
            aria-busy={busy}
            tabIndex={-1}
            initial={{ opacity: 0, y: 10, scale: 0.985 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 10, scale: 0.985 }}
            transition={OVERLAY_PANEL_TRANSITION}
          >
            <div className="dialog-heading">
              <div>
                <h2 id={headingId}>{correction ? "改正出勤差异" : "登记异常"}</h2>
                <p id={descriptionId}>{stage === "edit" ? "只登记与已确认班表不同的实际情况。" : "先核对原计划和实际情况，再确认保存。"}</p>
              </div>
              <button type="button" className="icon-only-button" aria-label={correction ? "关闭出勤改正" : "关闭登记异常"} title={correction ? "关闭出勤改正" : "关闭登记异常"} data-dialog-initial-focus onClick={onClose} disabled={busy}><X size={18} /></button>
            </div>

            <div className="dialog-scroll-content attendance-entry-scroll">
              <AnimatePresence initial={false} mode="wait">
                {stage === "edit" ? (
                  <motion.div key="attendance-edit" className="attendance-entry-form" initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: 8 }} transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}>
                    <div className="attendance-form-grid">
                      <label className="attendance-form-field"><span>员工</span><GlassSelect value={form.employee_id} options={employeeOptions} ariaLabel="选择员工" placeholder="选择员工" searchable onChange={(value) => update("employee_id", value)} disabled={busy || correction} /></label>
                      <label className="attendance-form-field"><span>日期</span><GlassDatePicker value={form.attendance_date} ariaLabel="实际出勤日期" onChange={(value) => update("attendance_date", value)} disabled={busy} /></label>
                      <label className="attendance-form-field"><span>实际情况</span><GlassSelect value={form.exception_type} options={exceptionOptions} ariaLabel="选择实际情况" placeholder="选择实际情况" allowEmpty={false} onChange={(value) => update("exception_type", value)} disabled={busy} /></label>
                      {['late', 'early_leave'].includes(form.exception_type) && <label className="attendance-form-field"><span>实际时间</span><input type="time" value={form.actual_time} onChange={(event) => update("actual_time", event.target.value)} disabled={busy} /></label>}
                      {form.exception_type === "substitution" && <label className="attendance-form-field"><span>实际到岗员工</span><GlassSelect value={form.actual_employee_id} options={employeeOptions.filter((option) => option.value !== form.employee_id)} ariaLabel="选择实际到岗员工" placeholder="选择实际到岗员工" searchable onChange={(value) => update("actual_employee_id", value)} disabled={busy} /></label>}
                      {form.exception_type === "unplanned_arrival" && <>
                        <label className="attendance-form-field"><span>实际岗位</span><GlassSelect value={form.actual_position_name} options={positionOptions} ariaLabel="选择实际岗位" placeholder="选择岗位" onChange={(value) => { update("actual_position_name", value); update("actual_shift_id", ""); }} disabled={busy} /></label>
                        <label className="attendance-form-field"><span>实际班次</span><GlassSelect value={form.actual_shift_id} options={shiftOptions} ariaLabel="选择实际班次" placeholder="选择班次" onChange={(value) => update("actual_shift_id", value)} disabled={busy || !form.actual_position_name} /></label>
                      </>}
                      {form.exception_type === "absence" && <label className="attendance-form-field attendance-form-wide"><span>缺勤原因（可选）</span><input value={form.reason} onChange={(event) => update("reason", event.target.value)} placeholder="例如：临时请假" disabled={busy} /></label>}
                      <label className="attendance-form-field attendance-form-wide"><span>备注（可选）</span><textarea value={form.note} onChange={(event) => update("note", event.target.value)} placeholder="只填写有助于日后核对的事实" disabled={busy} /></label>
                    </div>
                    {error && <div className="inline-warning attendance-entry-error" role="alert">{error}</div>}
                    {issues.length > 1 && <div className="attendance-entry-issues">{issues.slice(1, 5).map((issue) => <span key={issue}>{issue}</span>)}</div>}
                  </motion.div>
                ) : (
                  <motion.div key="attendance-preview" className="attendance-entry-preview" initial={{ opacity: 0, x: 8 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -8 }} transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}>
                    <div className="attendance-preview-row"><span>员工与日期</span><strong>{employeeOptions.find((option) => option.value === form.employee_id)?.label || "未识别员工"} · {form.attendance_date}</strong></div>
                    <div className="attendance-preview-comparison">
                      <div><span>原计划</span><strong>{displayPlan(originalPlan)}</strong></div>
                      <ArrowRight size={18} aria-hidden="true" />
                      <div><span>实际情况</span><strong>{entryActualSummary(form, employees, positions, shifts)}</strong></div>
                    </div>
                    {(form.reason || form.note) && <div className="attendance-preview-notes">{form.reason && <span>缺勤原因：{form.reason}</span>}{form.note && <span>备注：{form.note}</span>}</div>}
                    {error && <div className="inline-warning attendance-entry-error" role="alert">{error}</div>}
                  </motion.div>
                )}
              </AnimatePresence>
            </div>

            <div className="dialog-actions">
              <button type="button" className="button" onClick={stage === "preview" ? () => { setStage("edit"); setError(""); } : onClose} disabled={busy}>{stage === "preview" ? "返回修改" : "取消"}</button>
              {stage === "edit" ? <button type="button" className="button primary" onClick={() => void runPreview()} disabled={!readyForCheck || busy}>{busy ? <SpinnerGap className="spin" size={16} /> : <MagnifyingGlass size={16} />}{busy ? "检查中" : "检查登记内容"}</button>
                : <button type="button" className="button primary" onClick={() => void confirm()} disabled={busy}>{busy ? <SpinnerGap className="spin" size={16} /> : <NotePencil size={16} />}{busy ? "保存中" : correction ? "确认改正" : "确认登记"}</button>}
            </div>
          </motion.section>
        </motion.div>
      )}
    </AnimatePresence>,
    document.body,
  );
}

function AttendanceRevokeDialog({
  row,
  guard,
  busy,
  error,
  onClose,
  onConfirm,
  onAfterClose,
}: {
  row: AttendanceDifferenceRow | null;
  guard: AnyRow | null;
  busy: boolean;
  error: string;
  onClose: () => void;
  onConfirm: () => void;
  onAfterClose: () => void;
}) {
  const dialogRef = useRef<HTMLElement | null>(null);
  const headingId = useId();
  useDialogFocus(dialogRef, { onDismiss: onClose, dismissible: !busy, active: Boolean(row) });
  return createPortal(
    <AnimatePresence onExitComplete={onAfterClose}>
      {row && <motion.div className="dialog-backdrop attendance-dialog-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={OVERLAY_BACKDROP_TRANSITION}>
        <motion.section ref={dialogRef} className="attendance-revoke-dialog" role="dialog" aria-modal="true" aria-labelledby={headingId} tabIndex={-1} initial={{ opacity: 0, y: 8, scale: 0.985 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 8, scale: 0.985 }} transition={OVERLAY_PANEL_TRANSITION}>
          <div className="dialog-heading"><div><h2 id={headingId}>撤销这条出勤差异？</h2><p>撤销后不再出现在差异列表中，原班表不会改变。</p></div><button type="button" className="icon-only-button" aria-label="关闭撤销确认" title="关闭撤销确认" data-dialog-initial-focus onClick={onClose} disabled={busy}><X size={18} /></button></div>
          <div className="attendance-revoke-fact"><strong>{displayEmployee(row)} · {row.attendance_date}</strong><span>{displayActual(row.exception_type_label, row.actual.summary)}</span></div>
          {!guard && !error && <div className="attendance-revoke-loading"><SpinnerGap className="spin" size={17} />正在检查这条记录</div>}
          {error && <div className="inline-warning" role="alert">{error}</div>}
          <div className="dialog-actions"><button type="button" className="button" onClick={onClose} disabled={busy}>保留记录</button><button type="button" className="button danger-button" onClick={onConfirm} disabled={!guard || busy}>{busy ? <SpinnerGap className="spin" size={16} /> : <Trash size={16} />}{busy ? "撤销中" : "确认撤销"}</button></div>
        </motion.section>
      </motion.div>}
    </AnimatePresence>,
    document.body,
  );
}

export function AttendancePage({ onToast }: { onToast: Notify }) {
  const { currentCycle, currentCycleId: cycleId } = useCurrentCycle();
  const [report, setReport] = useState<AttendanceDifferenceReport | null>(null);
  const [employees, setEmployees] = useState<AnyRow[]>([]);
  const [positions, setPositions] = useState<AnyRow[]>([]);
  const [shifts, setShifts] = useState<AnyRow[]>([]);
  const [employeeId, setEmployeeId] = useState("");
  const [positionName, setPositionName] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [filterCycleId, setFilterCycleId] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [exporting, setExporting] = useState(false);
  const [entryOpen, setEntryOpen] = useState(false);
  const [editingRow, setEditingRow] = useState<AttendanceDifferenceRow | null>(null);
  const [detail, setDetail] = useState<AttendanceDifferenceDetail | null>(null);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [revokeRow, setRevokeRow] = useState<AttendanceDifferenceRow | null>(null);
  const [revokeGuard, setRevokeGuard] = useState<AnyRow | null>(null);
  const [revokeError, setRevokeError] = useState("");
  const [revokeBusy, setRevokeBusy] = useState(false);
  const requestIdRef = useRef(0);
  const detailRequestRef = useRef(0);
  const detailButtonRefs = useRef(new Map<number, HTMLButtonElement>());
  const pageRef = useRef<HTMLElement | null>(null);
  const focusAfterRevokeRef = useRef(false);

  const load = useCallback(async () => {
    if (!cycleId || filterCycleId !== cycleId) return;
    const requestId = ++requestIdRef.current;
    setLoading(true);
    try {
      const query = new URLSearchParams();
      if (employeeId) query.set("employee_id", employeeId);
      if (positionName) query.set("position_name", positionName);
      if (dateFrom) query.set("date_from", dateFrom);
      if (dateTo) query.set("date_to", dateTo);
      const result = await scheduler.get<AttendanceDifferenceReport>(`/attendance-differences/${cycleId}?${query.toString()}`);
      if (requestId !== requestIdRef.current) return;
      setReport(result);
      setError("");
    } catch (reason) {
      if (requestId !== requestIdRef.current) return;
      setReport(null);
      setError(failureMessage("读取出勤差异", reason));
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  }, [cycleId, dateFrom, dateTo, employeeId, filterCycleId, positionName]);

  useEffect(() => {
    requestIdRef.current += 1;
    detailRequestRef.current += 1;
    setReport(null);
    setError("");
    setDetail(null);
    setDetailId(null);
    setEmployeeId("");
    setPositionName("");
    setDateFrom(currentCycle?.start_date || "");
    setDateTo(currentCycle?.end_date || "");
    setFilterCycleId(cycleId);
  }, [currentCycle?.end_date, currentCycle?.start_date, cycleId]);

  useEffect(() => () => {
    requestIdRef.current += 1;
    detailRequestRef.current += 1;
  }, []);

  useEffect(() => {
    if (!cycleId || filterCycleId !== cycleId) return;
    void Promise.all([
      scheduler.get<AnyRow[]>("/employees"),
      scheduler.get<AnyRow[]>("/positions"),
      scheduler.get<AnyRow[]>("/shifts"),
    ]).then(([employeeRows, positionRows, shiftRows]) => {
      setEmployees(employeeRows);
      setPositions(positionRows);
      setShifts(shiftRows);
    }).catch((reason) => notifyFailure(onToast, "读取登记选项", reason));
  }, [cycleId, filterCycleId, onToast]);

  useEffect(() => {
    void load();
  }, [load]);

  const employeeOptions = useMemo<SelectOption[]>(() => (report?.filter_options.employees || []).map((employee) => ({
    value: String(employee.employee_id),
    label: `${employee.employee_name || employee.employee_alias || employee.employee_code} · ${employee.employee_code}`,
  })), [report?.filter_options.employees]);
  const positionOptions = useMemo<SelectOption[]>(() => (report?.filter_options.positions || []).map((position) => ({ value: position, label: position })), [report?.filter_options.positions]);
  const hasFilters = Boolean(employeeId || positionName || (currentCycle && (dateFrom !== currentCycle.start_date || dateTo !== currentCycle.end_date)));
  const rows = report?.rows || [];
  const conclusion = !cycleId
    ? "请选择周期"
    : loading ? "正在读取出勤差异" : error ? "暂时无法读取出勤差异"
      : hasFilters && !rows.length ? "当前筛选没有匹配记录" : report?.conclusion.text || "目前没有出勤差异";
  const gridLoading = loading || (Boolean(cycleId) && !report && !error);
  const showTable = gridLoading || Boolean(error) || rows.length > 0;
  const concentration = report?.conclusion.concentrated_dates.length || report?.conclusion.concentrated_positions.length
    ? [
        report.conclusion.concentrated_dates.map((item) => `${item.date} 有 ${item.count} 项`).join("、"),
        report.conclusion.concentrated_positions.map((item) => `${item.position_name}有 ${item.count} 项`).join("、"),
      ].filter(Boolean).join("；")
    : "";

  function clearFilters() {
    setEmployeeId("");
    setPositionName("");
    setDateFrom(currentCycle?.start_date || "");
    setDateTo(currentCycle?.end_date || "");
  }

  async function loadDetail(exceptionId: number) {
    const requestId = ++detailRequestRef.current;
    setDetail(null);
    setDetailLoading(true);
    setDetailError("");
    try {
      const result = await scheduler.get<AttendanceDifferenceDetail>(`/attendance-differences/${cycleId}/${exceptionId}`);
      if (requestId === detailRequestRef.current) setDetail(result);
    } catch (reason) {
      if (requestId === detailRequestRef.current) setDetailError(failureMessage("读取差异详情", reason));
    } finally {
      if (requestId === detailRequestRef.current) setDetailLoading(false);
    }
  }

  async function openDetail(row: AttendanceDifferenceRow) {
    if (detailId === row.exception_id) {
      detailRequestRef.current += 1;
      setDetailId(null);
      setHistoryOpen(false);
      window.requestAnimationFrame(() => detailButtonRefs.current.get(row.exception_id)?.focus({ preventScroll: true }));
      return;
    }
    setDetailId(row.exception_id);
    setHistoryOpen(false);
    await loadDetail(row.exception_id);
  }

  function openEntry(row: AttendanceDifferenceRow | null = null) {
    setEditingRow(row);
    setEntryOpen(true);
  }

  async function openRevoke(row: AttendanceDifferenceRow) {
    setRevokeRow(row);
    setRevokeGuard(null);
    setRevokeError("");
    try {
      const result = await scheduler.post<{ write_guard: AnyRow }>(`/attendance-exceptions/${cycleId}/${row.exception_id}/revoke-preview`);
      setRevokeGuard(result.write_guard);
    } catch (reason) {
      setRevokeError(failureMessage("检查撤销", reason));
    }
  }

  async function confirmRevoke() {
    if (!cycleId || !revokeRow || !revokeGuard) return;
    setRevokeBusy(true);
    try {
      await scheduler.post(`/attendance-exceptions/${cycleId}/${revokeRow.exception_id}/revoke`, { write_guard: revokeGuard });
      focusAfterRevokeRef.current = true;
      setRevokeRow(null);
      setRevokeGuard(null);
      if (detailId === revokeRow.exception_id) {
        detailRequestRef.current += 1;
        setDetailId(null);
        setDetail(null);
      }
      onToast("出勤差异已撤销");
      await load();
    } catch (reason) {
      setRevokeError(failureMessage("撤销出勤差异", reason));
    } finally {
      setRevokeBusy(false);
    }
  }

  async function exportRows() {
    if (!cycleId) return;
    setExporting(true);
    try {
      const path = await scheduler.chooseExportPath(`出勤差异_${cycleId}.xlsx`);
      if (!path) return;
      const result = await scheduler.post<{ path: string; exported_rows: number }>("/exports/attendance_differences", {
        cycle_id: cycleId,
        path,
        employee_id: employeeId || undefined,
        position_name: positionName,
        date_from: dateFrom,
        date_to: dateTo,
      });
      onToast(`已导出 ${result.exported_rows} 项出勤差异`);
    } catch (reason) {
      notifyFailure(onToast, "导出出勤差异", reason);
    } finally {
      setExporting(false);
    }
  }

  const renderDetailAfterRow = (rawRow: AnyRow, _index: number, columnSpan: number) => {
    const row = rawRow as AttendanceDifferenceRow;
    return (
      <AnimatePresence initial={false}>
        {detailId === row.exception_id && (
          <motion.tr
            className="attendance-detail-row"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
          >
            <td colSpan={columnSpan}>
              <motion.section
                className="attendance-detail"
                initial={{ opacity: 0, height: 0, y: -8 }}
                animate={{ opacity: 1, height: "auto", y: 0 }}
                exit={{ opacity: 0, height: 0, y: -8 }}
                transition={{ type: "spring", bounce: 0, duration: 0.34 }}
                aria-label="出勤差异详情"
              >
                {detailLoading ? <div className="attendance-detail-loading"><SpinnerGap className="spin" size={18} />正在读取详情</div> : detailError ? <div className="inline-warning" role="alert">{detailError}</div> : detail && <>
                  <div className="attendance-detail-heading"><div><span>差异详情</span><strong>{displayEmployee(detail.record)} · {detail.record.attendance_date}</strong></div><button type="button" className="icon-only-button" aria-label="收起差异详情" title="收起差异详情" onClick={() => void openDetail(detail.record)}><X size={17} /></button></div>
                  <div className="attendance-detail-comparison">
                    <div><span>原计划</span><strong>{displayPlan(detail.record.original_plan)}</strong></div>
                    <ArrowRight size={18} aria-hidden="true" />
                    <div><span>实际情况</span><strong>{displayActual(detail.record.exception_type_label, detail.record.actual.summary)}</strong></div>
                  </div>
                  {(detail.record.actual.reason || detail.record.actual.note) && <div className="attendance-detail-notes">{detail.record.actual.reason && <div><span>缺勤原因</span><strong>{detail.record.actual.reason}</strong></div>}{detail.record.actual.note && <div><span>备注</span><strong>{detail.record.actual.note}</strong></div>}</div>}
                  <div className="attendance-detail-meta"><span>{detail.record.source_label}</span><span>登记 {formatDateTime(detail.record.recorded_at)}</span><span>最近修改 {formatDateTime(detail.record.last_modified_at)}</span></div>
                  <button type="button" className="attendance-history-toggle" aria-expanded={historyOpen} onClick={() => setHistoryOpen((current) => !current)}><span>修改记录 {detail.change_history.length} 项</span>{historyOpen ? <CaretUp size={15} /> : <CaretDown size={15} />}</button>
                  <AnimatePresence initial={false}>
                    {historyOpen && <motion.div className="attendance-history" initial={{ opacity: 0, height: 0, y: -5 }} animate={{ opacity: 1, height: "auto", y: 0 }} exit={{ opacity: 0, height: 0, y: -5 }} transition={{ type: "spring", bounce: 0, duration: 0.32 }}>
                      {detail.change_history.map((event, index) => <div key={`${event.changed_at}-${index}`}><span>{event.action_label}</span><strong>{formatDateTime(event.changed_at)}</strong>{event.after && <small>{displayActual(event.after.exception_type_label, event.after.actual.summary)}</small>}</div>)}
                    </motion.div>}
                  </AnimatePresence>
                </>}
              </motion.section>
            </td>
          </motion.tr>
        )}
      </AnimatePresence>
    );
  };
  return (
    <section ref={pageRef} className="page attendance-page">
      <PageHeader
        icon={ClockCounterClockwise}
        page="attendance"
        subtitle="核对实际出勤与已确认班表的差异，可按员工、岗位和日期查找。"
        secondaryActions={<>
          <ImportButton importType="attendance" cycleId={cycleId} label="导入 Excel" onImported={(message, tone) => { onToast(message, tone); void load(); }} onError={onToast} />
          <IconButton icon={exporting ? SpinnerGap : DownloadSimple} label={exporting ? "导出中" : "导出"} spinning={exporting} disabled={!cycleId || exporting} disabledReason={!cycleId ? "请先选择周期" : "正在导出"} onClick={() => void exportRows()} />
        </>}
        primaryAction={<IconButton icon={Plus} label="登记异常" primary disabled={!cycleId} disabledReason="请先选择周期" onClick={() => openEntry()} />}
      />

      <section className="attendance-workbench" aria-label="出勤差异列表">
        <section className="attendance-overview" aria-label="当前出勤差异结论">
          <div className="attendance-overview-main">
            <span className="attendance-overview-label"><ClockCounterClockwise size={15} aria-hidden="true" />当前结论</span>
            <strong>{conclusion}</strong>
            {!loading && !error && (concentration ? <small>{concentration}</small> : rows.length > 0 ? <small>按员工、岗位或日期查找，点详情对比原计划与实际出勤。</small> : null)}
          </div>
        </section>
        <div className="attendance-filter-toolbar">
          <div className="attendance-filter-title"><MagnifyingGlass size={15} aria-hidden="true" /><strong>查找</strong></div>
          <GlassSelect value={employeeId} options={[{ value: "", label: "全部员工" }, ...employeeOptions]} ariaLabel="按员工查找出勤差异" placeholder="全部员工" searchable onChange={setEmployeeId} disabled={!cycleId} />
          <GlassSelect value={positionName} options={[{ value: "", label: "全部岗位" }, ...positionOptions]} ariaLabel="按岗位查找出勤差异" placeholder="全部岗位" onChange={setPositionName} disabled={!cycleId} />
          <label className="attendance-date-filter"><span>从</span><GlassDatePicker value={dateFrom} ariaLabel="出勤差异开始日期" onChange={setDateFrom} disabled={!cycleId} /></label>
          <label className="attendance-date-filter"><span>到</span><GlassDatePicker value={dateTo} ariaLabel="出勤差异结束日期" onChange={setDateTo} disabled={!cycleId} /></label>
          {hasFilters && <button type="button" className="button attendance-clear-filter" onClick={clearFilters}>清空查找</button>}
        </div>

        {showTable ? (
          <>
            <div className="attendance-table-heading">
              <strong>出勤异常记录</strong>
              <small>{!cycleId ? "请选择周期" : gridLoading ? "正在读取" : error ? "读取失败" : `${hasFilters ? "筛选结果" : "本周期"} · ${rows.length} 项`}</small>
            </div>
            <EditableGrid
              tableId="attendance-differences"
              rows={rows}
              columns={[
                { key: "employee", label: "员工", readOnly: true, sortable: false },
                { key: "attendance_date", label: "日期", type: "date", readOnly: true },
                { key: "original_plan", label: "原计划", readOnly: true, sortable: false },
                { key: "actual", label: "实际出勤", readOnly: true, sortable: false },
                { key: "actions", label: "下一步", readOnly: true, sortable: false },
              ]}
              loading={gridLoading}
              loadingLabel="正在读取出勤差异"
              errorMessage={error}
              onRetry={() => void load()}
              emptyLabel={!cycleId ? "请选择周期后查看出勤差异" : hasFilters ? "没有匹配记录，清空查找可查看整个周期。" : "目前没有出勤差异，按计划出勤无需登记。"}
              getRowKey={(row) => String(row.exception_id)}
              getRowClassName={(row) => Number(row.exception_id) === detailId ? "selected-row" : ""}
              renderAfterRow={renderDetailAfterRow}
              onRowClick={(row) => void openDetail(row as AttendanceDifferenceRow)}
              shellClassName="attendance-grid"
              renderCell={(rawRow, column) => {
                const row = rawRow as AttendanceDifferenceRow;
                if (column.key === "employee") return <div className="attendance-employee-cell"><strong>{displayEmployee(row)}</strong><small>{row.employee.employee_code}</small></div>;
                if (column.key === "original_plan") return <div className="attendance-fact-cell"><strong>{displayPlan(row.original_plan)}</strong></div>;
                if (column.key === "actual") return <div className="attendance-fact-cell"><span className={`attendance-kind kind-${row.exception_type}`}>{row.exception_type_label}</span>{row.actual.summary !== row.exception_type_label && <strong>{row.actual.summary}</strong>}</div>;
                if (column.key === "actions") return <div className="attendance-row-actions">
                  <button ref={(node) => { if (node) detailButtonRefs.current.set(row.exception_id, node); else detailButtonRefs.current.delete(row.exception_id); }} type="button" className="mini-button" onClick={(event) => { event.stopPropagation(); void openDetail(row); }}>{detailId === row.exception_id ? "收起" : "详情"}</button>
                  <button type="button" className="mini-button" onClick={(event) => { event.stopPropagation(); openEntry(row); }}>改正</button>
                  <button type="button" className="mini-button subtle-danger" onClick={(event) => { event.stopPropagation(); void openRevoke(row); }}>撤销</button>
                </div>;
                return undefined;
              }}
            />
          </>
        ) : (
          <div className={hasFilters ? "attendance-empty is-filtered" : "attendance-empty"} role="status">
            <span className="attendance-empty-icon" aria-hidden="true">{hasFilters ? <MagnifyingGlass size={22} /> : <CheckCircle size={22} />}</span>
            <div className="attendance-empty-copy">
              <strong>{!cycleId ? "请选择周期后查看出勤差异" : hasFilters ? "调整查找条件再试" : "按计划出勤无需登记"}</strong>
              <span>{!cycleId ? "选择周期后，这里会列出实际出勤与已确认班表的差异。" : hasFilters ? "可以放宽员工、岗位或日期范围，或清空查找查看整个周期。" : "本期记录与已确认班表一致。出现迟到、早退、缺勤、临时替班或计划外到岗时，再登记或导入。"}</span>
            </div>
            {hasFilters && <button type="button" className="button" onClick={clearFilters}>清空查找</button>}
          </div>
        )}
      </section>

      <AttendanceEntryDialog open={entryOpen} cycleId={cycleId || 0} defaultDate={dateFrom || currentCycle?.start_date || ""} editingRow={editingRow} employees={employees} positions={positions} shifts={shifts} onClose={() => { setEntryOpen(false); setEditingRow(null); }} onSaved={(message) => { setEntryOpen(false); setEditingRow(null); onToast(message); void load(); if (detailId !== null) void loadDetail(detailId); }} />
      <AttendanceRevokeDialog row={revokeRow} guard={revokeGuard} busy={revokeBusy} error={revokeError} onClose={() => { if (revokeBusy) return; setRevokeRow(null); setRevokeGuard(null); setRevokeError(""); }} onConfirm={() => void confirmRevoke()} onAfterClose={() => { if (!focusAfterRevokeRef.current) return; focusAfterRevokeRef.current = false; pageRef.current?.querySelector<HTMLButtonElement>('[aria-label="登记异常"]')?.focus({ preventScroll: true }); }} />
    </section>
  );
}
