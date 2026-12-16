import { CheckCircle, LockKey as LockKeyhole, SpinnerGap as Loader2, Warning as AlertTriangle } from "@phosphor-icons/react";
import { useEffect, useRef } from "react";
import type { AdjustPreviewDiff, AnyRow } from "../../types";
import { rowValue, truthyCell } from "../../utils/rows";
import { severityLabel } from "../../utils/schedule";
import type { ScheduleRequestHint, SelectedScheduleCell } from "../../utils/schedulePage";

export type ShiftChangeTarget = number | null | undefined;

type ShiftOption = {
  id: number | null;
  name: string;
  time: string;
  color: string;
  current: boolean;
};

function shiftTime(shift: AnyRow): string {
  const start = String(rowValue(shift, "start_time") || "").slice(0, 5);
  const end = String(rowValue(shift, "end_time") || "").slice(0, 5);
  return start && end ? `${start}–${end}` : "";
}

function shiftColor(shift: AnyRow): string {
  const color = String(rowValue(shift, "color_hex") || "");
  return /^#[0-9a-f]{3,8}$/i.test(color) ? color : "var(--color-primary)";
}

function conflictNote(preview: AdjustPreviewDiff): string {
  return String(preview.warning_text || "")
    .replace(/预计新增\s*\d+\s*条冲突。?/g, "")
    .replace(/预计减少\s*\d+\s*条冲突。?/g, "")
    .replace(/评分(?:下降|上升|提升)\s*\d+\s*分。?/g, "")
    .trim();
}

export function CellShiftEditor({
  cell,
  shifts,
  currentShiftId,
  hints,
  conflictCount,
  hardConflict,
  blockerCount,
  targetShiftId,
  preview,
  loading,
  applying,
  error,
  locked,
  lockLoading,
  editDisabledReason,
  onChoose,
  onApply,
  onReset,
  onUnlock,
  onOpenDemand,
}: {
  cell: SelectedScheduleCell;
  shifts: AnyRow[];
  currentShiftId: number | null;
  hints: ScheduleRequestHint[];
  conflictCount: number;
  hardConflict: boolean;
  blockerCount: number;
  targetShiftId: ShiftChangeTarget;
  preview: AdjustPreviewDiff | null;
  loading: boolean;
  applying: boolean;
  error: string;
  locked: boolean;
  lockLoading: boolean;
  editDisabledReason: string;
  onChoose: (target: number | null) => void;
  onApply: () => void;
  onReset: () => void;
  onUnlock: () => void;
  onOpenDemand?: () => void;
}) {
  const workShifts = shifts
    .filter((shift) => truthyCell(rowValue(shift, "is_work_shift") || "是"))
    .map((shift) => ({
      id: Number(rowValue(shift, "id") || rowValue(shift, "shift_id") || 0) || null,
      name: String(rowValue(shift, "name") || "班次"),
      time: shiftTime(shift),
      color: shiftColor(shift),
    }))
    .filter((shift) => shift.id !== null);
  const currentName = cell.shiftLabel || "休息";
  const currentTime = workShifts.find((shift) => shift.id === currentShiftId)?.time || "";
  const options: ShiftOption[] = [
    {
      id: null,
      name: "休息",
      time: "当天不排班",
      color: "var(--color-text-muted)",
      current: currentShiftId === null,
    },
    ...workShifts.map((shift) => ({
      ...shift,
      current: shift.id === currentShiftId,
    })),
  ];
  const targetOption = targetShiftId === undefined
    ? null
    : targetShiftId === null
      ? options[0]
      : options.find((option) => option.id === targetShiftId) || null;
  const targetName = targetOption?.name || "新班次";
  const disabled = locked || Boolean(editDisabledReason) || applying;
  const pendingHints = hints.some((hint) => hint.tone === "pending");
  const note = preview ? conflictNote(preview) : "";
  const previewRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!preview || loading || targetShiftId === undefined) return;
    previewRef.current?.scrollIntoView({ block: "nearest" });
  }, [loading, preview, targetShiftId]);

  return (
    <section className="cell-shift-editor" aria-label="切换班次">
      <div className="cell-shift-current">
        <div className="cell-shift-current-copy">
          <span>当前班次</span>
          <strong>{currentName}</strong>
          {currentTime && <small>{currentTime}</small>}
        </div>
      </div>

      {hints.length > 0 && (
        <div className="cell-shift-hints" aria-label="相关需求提示">
          <span className="cell-shift-hints-label">需求提示</span>
          {hints.slice(0, 3).map((hint, index) => (
            <span key={`${hint.tone}-${hint.fullLabel}-${index}`} className={`selected-cell-request tone-${hint.tone}`} title={hint.title}>
              {hint.fullLabel || hint.label}
            </span>
          ))}
          {hints.length > 3 && <small>+{hints.length - 3}</small>}
          {pendingHints && onOpenDemand && (
            <button type="button" className="mini-link-button" onClick={onOpenDemand}>去处理待决定</button>
          )}
        </div>
      )}

      {(conflictCount > 0 || blockerCount > 0) && (
        <div className="cell-shift-context" aria-label="当前单元格风险">
          {conflictCount > 0 && (
            <span className={hardConflict ? "cell-state danger" : "cell-state warning"}>当前冲突 {conflictCount}</span>
          )}
          {blockerCount > 0 && <span className="cell-state warning">不可排 / 休息 {blockerCount}</span>}
          <small>原因在下方「更多信息与操作」</small>
        </div>
      )}

      {locked && (
        <div className="cell-shift-locked" role="status">
          <LockKeyhole size={15} aria-hidden="true" />
          <span>当前班次已锁定，解锁后才能改班。</span>
          <button type="button" className="button" onClick={onUnlock} disabled={lockLoading}>
            {lockLoading ? "解锁中…" : "解除锁定"}
          </button>
        </div>
      )}

      {!locked && <div className="cell-shift-options-heading">
        <span>改成</span>
        <small>{editDisabledReason || "点选后先核对影响，再确认"}</small>
      </div>}
      {!locked && <div className="cell-shift-options" role="group" aria-label="选择新班次">
        {options.map((option) => {
          const chosen = targetShiftId !== undefined && targetShiftId === option.id;
          return (
            <button
              key={option.id === null ? "rest" : String(option.id)}
              type="button"
              className={`cell-shift-option${chosen ? " is-chosen" : ""}${option.current ? " is-current" : ""}`}
              aria-pressed={chosen}
              aria-current={option.current ? "true" : undefined}
              disabled={disabled || option.current || loading}
              onClick={() => onChoose(option.id)}
              title={option.current ? `当前班次：${option.name}` : `改为${option.name}`}
            >
              <span className="cell-shift-option-dot" style={{ background: option.color }} aria-hidden="true" />
              <span className="cell-shift-option-copy">
                <strong>{option.name}</strong>
                <small>{option.time}</small>
              </span>
              {chosen && !option.current && <CheckCircle size={15} weight="fill" className="cell-shift-option-check" aria-hidden="true" />}
            </button>
          );
        })}
      </div>}

      {!locked && error && (
        <div className="cell-shift-error" role="alert">
          <AlertTriangle size={15} aria-hidden="true" />
          <span>{error}</span>
          {targetShiftId !== undefined && !applying && (
            <button type="button" className="mini-link-button" onClick={() => onChoose(targetShiftId)}>重试</button>
          )}
        </div>
      )}

      {!locked && targetShiftId !== undefined && !error && (
        <div ref={previewRef} className="cell-shift-preview" aria-live="polite">
          {loading || !preview ? (
            <div className="cell-shift-preview-loading"><Loader2 className="spin" size={16} aria-hidden="true" />正在核对这次调整的影响…</div>
          ) : (
            <>
              <div className="cell-shift-preview-head">
                <span>将改为</span>
                <strong>{targetShiftId === null ? "休息" : targetName}</strong>
                {targetShiftId === null
                  ? <small>当天不再排班</small>
                  : String(rowValue(preview.changed_cells[0], "new_position_name") || "") && (
                    <small>岗位：{String(rowValue(preview.changed_cells[0], "new_position_name"))}</small>
                  )}
              </div>
              <div className="cell-shift-preview-stats">
                {preview.new_conflicts.length > 0 ? (
                  <span className="is-warning">新增冲突 {preview.new_conflicts.length}</span>
                ) : (
                  <span className="is-ok"><CheckCircle size={14} weight="fill" aria-hidden="true" />不新增冲突</span>
                )}
                {preview.resolved_conflicts.length > 0 && <span className="is-ok">消除冲突 {preview.resolved_conflicts.length}</span>}
                {preview.new_conflicts.length === 0 && preview.resolved_conflicts.length === 0 && <span>冲突无变化</span>}
              </div>
              {preview.new_conflicts.length > 0 && (
                <ul className="cell-shift-new-conflicts">
                  {preview.new_conflicts.slice(0, 3).map((row, index) => (
                    <li key={`${rowValue(row, "conflict_type")}-${index}`}>
                      <strong>{severityLabel(rowValue(row, "severity"))}</strong>
                      <span>{rowValue(row, "message")}</span>
                    </li>
                  ))}
                  {preview.new_conflicts.length > 3 && <li className="is-more">另有 {preview.new_conflicts.length - 3} 条，确认后可在复核区查看。</li>}
                </ul>
              )}
              {note && <p className="cell-shift-preview-note">{note}</p>}
              <div className="cell-shift-preview-actions">
                <button type="button" className="button primary" onClick={onApply} disabled={applying || Boolean(editDisabledReason)}>
                  {applying ? <Loader2 className="spin" size={15} aria-hidden="true" /> : <CheckCircle size={15} aria-hidden="true" />}
                  <span>{applying ? "正在保存…" : targetShiftId === null ? "确认改为休息" : `确认改为${targetName}`}</span>
                </button>
                <button type="button" className="button quiet" onClick={onReset} disabled={applying}>不调整</button>
              </div>
            </>
          )}
        </div>
      )}
    </section>
  );
}
