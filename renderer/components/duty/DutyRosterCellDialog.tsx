import { OVERLAY_BACKDROP_TRANSITION, OVERLAY_PANEL_TRANSITION } from "../../motion";
import { Lock, LockKeyOpen, Minus, Plus, SpinnerGap, X, ArrowsLeftRight as Replace } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useId, useMemo, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { useDialogFocus } from "../../hooks/useDialogFocus";
import type { DutyRosterAssignment, DutyRosterCell, DutyRosterSlot, SelectOption } from "../../types";
import { GlassSelect } from "../controls/GlassSelect";

export type DutyRosterCellEdit = {
  action: "add" | "remove" | "replace";
  employee_id: number;
  replacement_employee_id?: number;
};

type EditMode = DutyRosterCellEdit["action"];

export function DutyRosterCellDialog({
  slot,
  cell,
  dateLabel,
  busy,
  error,
  returnFocusRef,
  onClose,
  onSubmit,
  onToggleLock,
}: {
  slot: DutyRosterSlot | null;
  cell: DutyRosterCell | null;
  dateLabel?: string;
  busy: boolean;
  error: string;
  returnFocusRef: RefObject<HTMLButtonElement | null>;
  onClose: () => void;
  onSubmit: (edit: DutyRosterCellEdit) => Promise<boolean>;
  onToggleLock: (assignment: DutyRosterAssignment) => Promise<void>;
}) {
  const open = Boolean(slot && cell);
  const dialogRef = useRef<HTMLElement | null>(null);
  const headingId = useId();
  const descriptionId = useId();
  const [mode, setMode] = useState<EditMode>("add");
  const [employeeId, setEmployeeId] = useState("");
  const [replacementEmployeeId, setReplacementEmployeeId] = useState("");
  useDialogFocus(dialogRef, { active: open, onDismiss: onClose, dismissible: !busy });

  const editableAssignments = useMemo(() => cell?.assignments.filter((assignment) => !assignment.is_locked) || [], [cell]);
  const assignmentOptions = useMemo<SelectOption[]>(() => editableAssignments.map((assignment) => ({
    value: String(assignment.employee_id),
    label: `${assignment.employee_name} · ${assignment.employee_code}`,
  })), [editableAssignments]);
  const candidateOptions = useMemo<SelectOption[]>(() => (cell?.candidates || []).map((candidate) => ({
    value: String(candidate.employee_id),
    label: `${candidate.employee_name} · ${candidate.employee_code} · ${candidate.duty_count} 次 / ${candidate.duty_hours} 小时`,
  })), [cell]);
  const canAdd = Boolean(cell && cell.gap > 0 && candidateOptions.length);
  const canReplace = Boolean(editableAssignments.length && candidateOptions.length);
  const canRemove = Boolean(editableAssignments.length);

  useEffect(() => {
    if (!open || !cell) return;
    const nextMode: EditMode = cell.gap > 0 && cell.candidates.length ? "add" : editableAssignments.length && cell.candidates.length ? "replace" : "remove";
    setMode(nextMode);
    setEmployeeId(editableAssignments[0] ? String(editableAssignments[0].employee_id) : "");
    setReplacementEmployeeId(cell.candidates[0] ? String(cell.candidates[0].employee_id) : "");
  }, [cell, editableAssignments, open]);

  const ready = mode === "add" ? Boolean(replacementEmployeeId)
    : mode === "remove" ? Boolean(employeeId)
      : Boolean(employeeId && replacementEmployeeId);
  const confirmLabel = mode === "add" ? "确认增加" : mode === "remove" ? "确认移除" : "确认替换";

  async function confirm() {
    if (!cell) return;
    const targetId = Number(replacementEmployeeId);
    const sourceId = Number(employeeId);
    const edit: DutyRosterCellEdit = mode === "add"
      ? { action: "add", employee_id: targetId }
      : mode === "remove"
        ? { action: "remove", employee_id: sourceId }
        : { action: "replace", employee_id: sourceId, replacement_employee_id: targetId };
    if (await onSubmit(edit)) onClose();
  }

  return createPortal(
    <AnimatePresence onExitComplete={() => returnFocusRef.current?.focus({ preventScroll: true })}>
      {open && slot && cell && <motion.div className="dialog-backdrop duty-roster-cell-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={OVERLAY_BACKDROP_TRANSITION}>
        <motion.section
          ref={dialogRef}
          className="duty-roster-cell-dialog"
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
              <h2 id={headingId}>{dateLabel || cell.date} · {slot.task_group_name}</h2>
              <p id={descriptionId}>{slot.window_start}–{slot.window_end} · 每天 {slot.max_people_per_cell} 人{slot.role_name && slot.role_name !== slot.task_group_name ? ` · ${slot.role_name}` : ""}</p>
            </div>
            <button type="button" className="icon-only-button" aria-label="关闭单格编辑" title="关闭单格编辑" data-dialog-initial-focus onClick={onClose} disabled={busy}><X size={18} /></button>
          </div>

          <div className="dialog-scroll-content duty-roster-cell-dialog-content">
            <section className="duty-roster-current-people" aria-label="当前值班人员">
              <div className="duty-roster-cell-dialog-section-heading"><strong>当前人员</strong><span>{cell.assignments.length}/{slot.max_people_per_cell}</span></div>
              {cell.assignments.length ? <div className="duty-roster-current-list">{cell.assignments.map((assignment) => <div key={assignment.employee_id}>
                <span><strong>{assignment.employee_name}</strong><small>{assignment.employee_code} · {assignment.source === "manual" ? "手工安排" : "自动生成"}</small></span>
                <button type="button" className="icon-only-button" aria-label={`${assignment.is_locked ? "解锁" : "锁定"}${assignment.employee_name}`} title={`${assignment.is_locked ? "解锁" : "锁定"}${assignment.employee_name}`} aria-pressed={assignment.is_locked} onClick={() => void onToggleLock(assignment)} disabled={busy}>{assignment.is_locked ? <Lock size={16} /> : <LockKeyOpen size={16} />}</button>
              </div>)}</div> : <div className="duty-roster-cell-dialog-empty">当前没有安排人员</div>}
            </section>

            <section className="duty-roster-cell-operation" aria-label="单格编辑方式">
              <div className="duty-roster-edit-modes" role="group" aria-label="选择编辑方式">
                <button type="button" className={mode === "add" ? "active" : ""} aria-pressed={mode === "add"} onClick={() => setMode("add")} disabled={!canAdd || busy}><Plus size={15} />增加</button>
                <button type="button" className={mode === "replace" ? "active" : ""} aria-pressed={mode === "replace"} onClick={() => setMode("replace")} disabled={!canReplace || busy}><Replace size={15} />替换</button>
                <button type="button" className={mode === "remove" ? "active" : ""} aria-pressed={mode === "remove"} onClick={() => setMode("remove")} disabled={!canRemove || busy}><Minus size={15} />移除</button>
              </div>
              <AnimatePresence initial={false} mode="wait">
                <motion.div key={mode} className="duty-roster-edit-fields" initial={{ opacity: 0, x: mode === "remove" ? 6 : -6 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: mode === "remove" ? -6 : 6 }} transition={OVERLAY_BACKDROP_TRANSITION}>
                  {mode !== "add" && <label><span>{mode === "remove" ? "移除人员" : "原值班人员"}</span><GlassSelect value={employeeId} options={assignmentOptions} ariaLabel={mode === "remove" ? "选择要移除的人员" : "选择要替换的人员"} allowEmpty={false} onChange={setEmployeeId} disabled={busy} /></label>}
                  {mode !== "remove" && <label><span>{mode === "add" ? "增加人员" : "替换为"}</span><GlassSelect value={replacementEmployeeId} options={candidateOptions} ariaLabel={mode === "add" ? "选择增加的人员" : "选择替换后的人员"} allowEmpty={false} searchable searchPlaceholder="搜索可值班人员" onChange={setReplacementEmployeeId} disabled={busy} /></label>}
                  {mode !== "remove" && !candidateOptions.length && <div className="duty-roster-cell-dialog-empty">{cell.candidate_note || "当前没有其他符合条件的人员"}</div>}
                </motion.div>
              </AnimatePresence>
            </section>
            {error && <div className="inline-warning duty-roster-cell-dialog-error" role="alert">{error}</div>}
          </div>

          <div className="dialog-actions duty-roster-cell-dialog-actions">
            <button type="button" className="button" onClick={onClose} disabled={busy}>取消</button>
            <button type="button" className={`button ${mode === "remove" ? "danger-button" : "primary"}`} onClick={() => void confirm()} disabled={!ready || busy}>{busy && <SpinnerGap className="spin" size={16} />}{busy ? "正在保存" : confirmLabel}</button>
          </div>
        </motion.section>
      </motion.div>}
    </AnimatePresence>,
    document.body,
  );
}
