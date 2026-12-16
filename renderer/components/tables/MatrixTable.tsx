import { rowValue } from "../../utils/rows";
import { dateHeader, formatDate, isDateLike, weekdayLabel } from "../../utils/date";
import { DateFormatContext } from "../../contexts";
import { Prohibit as Ban, WarningCircle as CircleAlert, LockKey as LockKeyhole, type Icon as PhosphorIcon } from "@phosphor-icons/react";
import { type KeyboardEvent, type PointerEvent as ReactPointerEvent, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { MatrixCellClick, MatrixResponse } from "../../types";
import { useScheduleMatrixWidths } from "../../hooks/useScheduleMatrixWidths";
import { EditableGrid } from "./EditableGrid";

export type MatrixCellMeta = {
  conflictSeverity?: "error" | "warning" | "";
  conflictCount?: number;
  blocked?: boolean;
  requestLabel?: string;
  demandHints?: MatrixDemandHint[];
  selected?: boolean;
  rangeSelected?: boolean;
};

export type MatrixDemandHint = {
  label: string;
  tone: "adopted" | "pending" | "rejected" | "blocked" | "neutral";
  blocking?: boolean;
  title?: string;
};

export type MatrixCellRangeSelection = {
  start: MatrixCellClick;
  end: MatrixCellClick;
};

export type MatrixShiftDrop = {
  source: MatrixCellClick;
  target: MatrixCellClick;
};

export type MatrixRowDensity = "compact" | "standard" | "comfortable";

type MatrixFocus = { rowIndex: number; columnIndex: number };
type MatrixDragRange = { startRowIndex: number; startColumnIndex: number; endRowIndex: number; endColumnIndex: number };
type MatrixGestureMode = "pending" | "range" | "shift";
type MatrixGesture = {
  pointerId: number;
  captureObserved: boolean;
  mode: MatrixGestureMode;
  source: MatrixCellClick;
  sourceElement: HTMLButtonElement;
  sourceRect: DOMRect;
  startClientX: number;
  startClientY: number;
  grabOffsetX: number;
  grabOffsetY: number;
  startRowIndex: number;
  startColumnIndex: number;
  end: MatrixCellClick;
  endElement: HTMLButtonElement | null;
  endRowIndex: number;
  endColumnIndex: number;
  rangeValid: boolean;
  shiftMoving: boolean;
  shiftValid: boolean;
  shiftReason: string;
};
type ShiftDragView = {
  label: string;
  width: number;
  height: number;
  moving: boolean;
  targetRowIndex: number | null;
  targetColumnIndex: number | null;
  valid: boolean;
  tone: "neutral" | "warning" | "danger";
  reason: string;
};

const MATRIX_DRAG_THRESHOLD = 10;
const MATRIX_SETTLE_DURATION_MS = 280;

function cleanMatrixValue(value: string): { label: string; locked: boolean } {
  const locked = /\[锁\]\s*$/.test(value);
  return { label: value.replace(/\[锁\]\s*$/, "").trim(), locked };
}

function metaClass(meta?: MatrixCellMeta): string {
  return [
    meta?.selected ? "matrix-cell-selected" : "",
    meta?.conflictSeverity === "error" ? "matrix-cell-conflict-error" : "",
    meta?.conflictSeverity === "warning" ? "matrix-cell-conflict-warning" : "",
    meta?.blocked ? "matrix-cell-blocked" : "",
    meta?.rangeSelected ? "matrix-cell-range-selected" : "",
  ].filter(Boolean).join(" ");
}

function isWeekendDate(value: string): boolean {
  const weekday = weekdayLabel(value);
  return weekday === "周六" || weekday === "周日";
}

export function MatrixTable({
  matrix,
  tableId = "schedule-matrix",
  compact = false,
  emptyLabel = "暂无班表数据",
  loading = false,
  loadingLabel,
  errorMessage,
  onRetry,
  getCellMeta,
  onCellClick,
  onCellRangeSelect,
  onCellShiftDrop,
  shiftDragDisabledReason = "",
  rowDensity = "standard",
}: {
  matrix: MatrixResponse;
  tableId?: string;
  compact?: boolean;
  emptyLabel?: string;
  loading?: boolean;
  loadingLabel?: string;
  errorMessage?: string;
  onRetry?: () => void;
  getCellMeta?: (cell: MatrixCellClick) => MatrixCellMeta | undefined;
  onCellClick?: (cell: MatrixCellClick) => void;
  onCellRangeSelect?: (selection: MatrixCellRangeSelection) => void;
  onCellShiftDrop?: (selection: MatrixShiftDrop) => void;
  shiftDragDisabledReason?: string;
  rowDensity?: MatrixRowDensity;
}) {
  const dateFormat = useContext(DateFormatContext);
  const isScheduleMatrix = !compact && (tableId === "schedule-matrix" || tableId === "candidate-plan-matrix");
  const isRequestMatrix = tableId === "cycle-requests-matrix";
  const gridRef = useRef<HTMLDivElement>(null);
  const [activeCell, setActiveCell] = useState<MatrixFocus | null>(null);
  const [hoveredCell, setHoveredCell] = useState<MatrixFocus | null>(null);
  const [dragRange, setDragRange] = useState<MatrixDragRange | null>(null);
  const [dragGuide, setDragGuide] = useState<MatrixFocus | null>(null);
  const [shiftDragView, setShiftDragView] = useState<ShiftDragView | null>(null);
  const gestureRef = useRef<MatrixGesture | null>(null);
  const gestureCleanupRef = useRef<(() => void) | null>(null);
  const shiftOverlayRef = useRef<HTMLDivElement | null>(null);
  const shiftOverlayAnimationRef = useRef<Animation | null>(null);
  const overlayPositionRef = useRef({ x: 0, y: 0 });
  const suppressNextCellClickRef = useRef(false);
  const suppressClickTimerRef = useRef<number | null>(null);
  const suppressPointerUpCleanupRef = useRef<(() => void) | null>(null);
  const valueColumns = useMemo(() => matrix.columns.filter(([key]) => key !== "row_label"), [matrix.columns]);
  const scheduleMatrixWidths = useScheduleMatrixWidths({
    enabled: isScheduleMatrix,
    tableId,
    containerRef: gridRef,
    valueColumnCount: valueColumns.length,
    valueKind: matrix.row_axis === "employee" ? "date" : "employee",
  });
  const canSelectScheduleRange = isScheduleMatrix && Boolean(onCellRangeSelect) && (matrix.row_axis === "date" || matrix.row_axis === "employee");
  const canDragScheduleShift = isScheduleMatrix && Boolean(onCellShiftDrop) && (matrix.row_axis === "date" || matrix.row_axis === "employee");
  const isSameEmployeePath = (startRowIndex: number, startColumnIndex: number, endRowIndex: number, endColumnIndex: number) => (
    matrix.row_axis === "date"
      ? startColumnIndex === endColumnIndex
      : matrix.row_axis === "employee"
        ? startRowIndex === endRowIndex
        : false
  );
  const cellAt = (rowIndex: number, columnIndex: number): MatrixCellClick | null => {
    const row = matrix.rows[rowIndex];
    const columnPair = valueColumns[columnIndex];
    if (!row || !columnPair) return null;
    const [key, label] = columnPair;
    return {
      row,
      column: { key, label, readOnly: true },
      value: rowValue(row, key),
      rowIndex,
    };
  };
  const cellAtCoordinates = (clientX: number, clientY: number) => {
    const target = document.elementFromPoint(clientX, clientY)?.closest<HTMLButtonElement>("[data-matrix-cell]");
    const parts = target?.dataset.matrixCell?.split(":");
    if (!target || !gridRef.current?.contains(target) || !parts || parts.length !== 2) return null;
    const rowIndex = Number(parts[0]);
    const columnIndex = Number(parts[1]);
    if (!Number.isInteger(rowIndex) || !Number.isInteger(columnIndex)) return null;
    const cell = cellAt(rowIndex, columnIndex);
    return cell ? { cell, element: target, rowIndex, columnIndex } : null;
  };
  const cellIdentity = (cell: MatrixCellClick) => {
    const date = matrix.row_axis === "date"
      ? rowValue(cell.row, "_row_date") || rowValue(cell.row, "row_label")
      : cell.column.key.startsWith("date:") ? cell.column.key.slice("date:".length) : cell.column.label;
    const employeeId = matrix.row_axis === "employee"
      ? Number(rowValue(cell.row, "_row_employee_id") || 0)
      : cell.column.key.startsWith("employee:") ? Number(cell.column.key.slice("employee:".length)) : 0;
    return { date, employeeId };
  };
  const clearGestureRange = () => {
    setDragRange(null);
    setDragGuide(null);
  };
  const removeGestureListeners = () => {
    const cleanup = gestureCleanupRef.current;
    gestureCleanupRef.current = null;
    cleanup?.();
  };
  const cancelShiftOverlayAnimation = () => {
    const animation = shiftOverlayAnimationRef.current;
    shiftOverlayAnimationRef.current = null;
    animation?.cancel();
  };
  const moveShiftOverlay = (x: number, y: number) => {
    overlayPositionRef.current = { x, y };
    if (shiftOverlayRef.current) {
      shiftOverlayRef.current.style.transform = `translate3d(${x}px, ${y}px, 0)`;
    }
  };
  const assignShiftOverlayRef = useCallback((node: HTMLDivElement | null) => {
    shiftOverlayRef.current = node;
    if (node) {
      const { x, y } = overlayPositionRef.current;
      node.style.transform = `translate3d(${x}px, ${y}px, 0)`;
    }
  }, []);
  const settleShiftOverlay = (targetRect: DOMRect) => {
    const overlay = shiftOverlayRef.current;
    const current = overlayPositionRef.current;
    if (!overlay) {
      setShiftDragView(null);
      return;
    }
    cancelShiftOverlayAnimation();
    const animation = overlay.animate(
      [
        { transform: `translate3d(${current.x}px, ${current.y}px, 0)` },
        { transform: `translate3d(${targetRect.left}px, ${targetRect.top}px, 0)` },
      ],
      { duration: MATRIX_SETTLE_DURATION_MS, easing: "cubic-bezier(0.16, 1, 0.3, 1)", fill: "forwards" },
    );
    shiftOverlayAnimationRef.current = animation;
    void animation.finished.catch(() => undefined).finally(() => {
      if (shiftOverlayAnimationRef.current !== animation) return;
      shiftOverlayAnimationRef.current = null;
      setShiftDragView(null);
    });
  };
  const releaseGestureCapture = (gesture: MatrixGesture) => {
    try {
      if (gesture.sourceElement.hasPointerCapture(gesture.pointerId)) {
        gesture.sourceElement.releasePointerCapture(gesture.pointerId);
      }
    } catch {
      // Capture may already be gone after blur, cancellation, or native release.
    }
  };
  const clearGestureClickSuppression = () => {
    if (suppressClickTimerRef.current !== null) window.clearTimeout(suppressClickTimerRef.current);
    suppressClickTimerRef.current = null;
    suppressPointerUpCleanupRef.current?.();
    suppressPointerUpCleanupRef.current = null;
    suppressNextCellClickRef.current = false;
  };
  const suppressGestureClick = (waitForPointerUp = false) => {
    clearGestureClickSuppression();
    suppressNextCellClickRef.current = true;
    const clearAfterClickDispatch = () => {
      if (suppressClickTimerRef.current !== null) window.clearTimeout(suppressClickTimerRef.current);
      suppressPointerUpCleanupRef.current?.();
      suppressPointerUpCleanupRef.current = null;
      suppressClickTimerRef.current = window.setTimeout(() => {
        clearGestureClickSuppression();
      }, 0);
    };
    if (!waitForPointerUp) {
      clearAfterClickDispatch();
      return;
    }
    const handleSuppressedPointerUp = () => clearAfterClickDispatch();
    window.addEventListener("pointerup", handleSuppressedPointerUp, { capture: true, once: true });
    suppressPointerUpCleanupRef.current = () => window.removeEventListener("pointerup", handleSuppressedPointerUp, true);
    suppressClickTimerRef.current = window.setTimeout(() => {
      suppressNextCellClickRef.current = false;
      suppressClickTimerRef.current = null;
      suppressPointerUpCleanupRef.current?.();
      suppressPointerUpCleanupRef.current = null;
    }, 1200);
  };
  const sourceShiftBlockReason = (source: MatrixCellClick) => {
    if (shiftDragDisabledReason) return shiftDragDisabledReason;
    const parsed = cleanMatrixValue(source.value);
    if (!parsed.label) return "休息格没有可拖动班次";
    if (parsed.locked) return "该班次已锁定，不能通过拖动改派";
    const identity = cellIdentity(source);
    if (!identity.date || !identity.employeeId) return "当前单元格缺少日期或员工信息";
    return "";
  };
  const shiftTargetState = (source: MatrixCellClick, target: MatrixCellClick | null) => {
    const sourceBlock = sourceShiftBlockReason(source);
    if (sourceBlock) return { valid: false, tone: "danger" as const, reason: sourceBlock };
    if (!target) return { valid: false, tone: "neutral" as const, reason: "移到同一天的另一位员工" };
    const sourceIdentity = cellIdentity(source);
    const targetIdentity = cellIdentity(target);
    if (!targetIdentity.date || !targetIdentity.employeeId) return { valid: false, tone: "danger" as const, reason: "目标缺少日期或员工信息" };
    if (sourceIdentity.date !== targetIdentity.date) return { valid: false, tone: "danger" as const, reason: "拖动调班只能移到同一天" };
    if (sourceIdentity.employeeId === targetIdentity.employeeId) return { valid: false, tone: "neutral" as const, reason: "仍在原员工；跨日期请使用范围框选" };
    const parsedTarget = cleanMatrixValue(target.value);
    if (parsedTarget.locked) return { valid: false, tone: "danger" as const, reason: "目标班次已锁定，不能覆盖" };
    const targetMeta = getCellMeta?.(target);
    if (targetMeta?.blocked) return { valid: false, tone: "danger" as const, reason: targetMeta.requestLabel || "目标员工当天不可排" };
    if (parsedTarget.label) return { valid: true, tone: "warning" as const, reason: "目标已有班次；放下后先预览替换影响" };
    return { valid: true, tone: "neutral" as const, reason: "放下后查看影响预览" };
  };
  useEffect(() => () => {
    gestureRef.current = null;
    removeGestureListeners();
    cancelShiftOverlayAnimation();
    clearGestureClickSuppression();
  }, []);
  const updateRangeGesture = (gesture: MatrixGesture, clientX: number, clientY: number) => {
    const next = cellAtCoordinates(clientX, clientY);
    // Cell borders and gutters should not terminate an otherwise valid range.
    if (!next) return;
    gesture.end = next.cell;
    gesture.endElement = next.element;
    gesture.endRowIndex = next.rowIndex;
    gesture.endColumnIndex = next.columnIndex;
    gesture.rangeValid = isSameEmployeePath(gesture.startRowIndex, gesture.startColumnIndex, next.rowIndex, next.columnIndex)
      && (gesture.startRowIndex !== next.rowIndex || gesture.startColumnIndex !== next.columnIndex);
    if (!gesture.rangeValid) {
      setDragRange(null);
      return;
    }
    setDragRange((current) => (
      current?.startRowIndex === gesture.startRowIndex
      && current.startColumnIndex === gesture.startColumnIndex
      && current.endRowIndex === next.rowIndex
      && current.endColumnIndex === next.columnIndex
        ? current
        : {
          startRowIndex: gesture.startRowIndex,
          startColumnIndex: gesture.startColumnIndex,
          endRowIndex: next.rowIndex,
          endColumnIndex: next.columnIndex,
        }
    ));
  };
  const dragRangeClass = (rowIndex: number, columnIndex: number) => {
    if (!dragRange) return "";
    if (!isSameEmployeePath(dragRange.startRowIndex, dragRange.startColumnIndex, rowIndex, columnIndex)) return "";
    const position = matrix.row_axis === "date" ? rowIndex : columnIndex;
    const start = matrix.row_axis === "date" ? dragRange.startRowIndex : dragRange.startColumnIndex;
    const end = matrix.row_axis === "date" ? dragRange.endRowIndex : dragRange.endColumnIndex;
    return position >= Math.min(start, end) && position <= Math.max(start, end) ? "matrix-cell-range-dragging" : "";
  };
  const dragGuideClass = (rowIndex: number, columnIndex: number) => {
    if (!dragGuide) return "";
    const samePath = isSameEmployeePath(dragGuide.rowIndex, dragGuide.columnIndex, rowIndex, columnIndex);
    if (!samePath) return "";
    const distance = matrix.row_axis === "date"
      ? Math.abs(rowIndex - dragGuide.rowIndex)
      : Math.abs(columnIndex - dragGuide.columnIndex);
    const axisClass = matrix.row_axis === "date" ? "matrix-cell-drag-guide-vertical" : "matrix-cell-drag-guide-horizontal";
    if (distance === 0) return `matrix-cell-drag-guide-origin ${axisClass}`;
    if (distance <= 2) return `matrix-cell-drag-guide-near ${axisClass}`;
    if (distance <= 4) return `matrix-cell-drag-guide-far ${axisClass}`;
    return "";
  };
  const shiftDragClass = (rowIndex: number, columnIndex: number) => {
    if (!shiftDragView || shiftDragView.targetRowIndex !== rowIndex || shiftDragView.targetColumnIndex !== columnIndex) return "";
    return shiftDragView.valid ? `matrix-cell-shift-target ${shiftDragView.tone === "warning" ? "is-warning" : "is-valid"}` : "matrix-cell-shift-target is-invalid";
  };
  const updateShiftGesture = (gesture: MatrixGesture, clientX: number, clientY: number) => {
    if (gesture.shiftMoving) {
      moveShiftOverlay(clientX - gesture.grabOffsetX, clientY - gesture.grabOffsetY);
    }
    const next = cellAtCoordinates(clientX, clientY);
    const state = shiftTargetState(gesture.source, next?.cell ?? null);
    gesture.shiftValid = state.valid;
    gesture.shiftReason = state.reason;
    if (next) {
      gesture.end = next.cell;
      gesture.endElement = next.element;
      gesture.endRowIndex = next.rowIndex;
      gesture.endColumnIndex = next.columnIndex;
    } else {
      gesture.endElement = null;
    }
    setShiftDragView((current) => {
      if (!current) return current;
      const nextRowIndex = next?.rowIndex ?? null;
      const nextColumnIndex = next?.columnIndex ?? null;
      if (current.targetRowIndex === nextRowIndex
        && current.targetColumnIndex === nextColumnIndex
        && current.valid === state.valid
        && current.reason === state.reason
        && current.tone === state.tone) return current;
      return { ...current, targetRowIndex: nextRowIndex, targetColumnIndex: nextColumnIndex, valid: state.valid, reason: state.reason, tone: state.tone };
    });
  };
  const activateShiftGesture = (gesture: MatrixGesture, clientX: number, clientY: number) => {
    gesture.mode = "shift";
    clearGestureRange();
    cancelShiftOverlayAnimation();
    const blockReason = sourceShiftBlockReason(gesture.source);
    gesture.shiftMoving = !blockReason;
    const parsed = cleanMatrixValue(gesture.source.value);
    overlayPositionRef.current = { x: gesture.sourceRect.left, y: gesture.sourceRect.top };
    setShiftDragView({
      label: parsed.label || "休息",
      width: gesture.sourceRect.width,
      height: gesture.sourceRect.height,
      moving: !blockReason,
      targetRowIndex: null,
      targetColumnIndex: null,
      valid: false,
      tone: blockReason ? "danger" : "neutral",
      reason: blockReason || "移到同一天的另一位员工",
    });
    if (!blockReason) moveShiftOverlay(clientX - gesture.grabOffsetX, clientY - gesture.grabOffsetY);
    updateShiftGesture(gesture, clientX, clientY);
  };
  const gestureIntent = (gesture: MatrixGesture, clientX: number, clientY: number): Exclude<MatrixGestureMode, "pending"> => {
    if (!canSelectScheduleRange) return "shift";
    if (!canDragScheduleShift) return "range";
    const next = cellAtCoordinates(clientX, clientY);
    if (next) {
      const sourceIdentity = cellIdentity(gesture.source);
      const targetIdentity = cellIdentity(next.cell);
      if (sourceIdentity.date === targetIdentity.date && sourceIdentity.employeeId !== targetIdentity.employeeId) return "shift";
      if (sourceIdentity.employeeId === targetIdentity.employeeId && sourceIdentity.date !== targetIdentity.date) return "range";
    }
    const deltaX = Math.abs(clientX - gesture.startClientX);
    const deltaY = Math.abs(clientY - gesture.startClientY);
    const shiftIsHorizontal = matrix.row_axis === "date";
    return shiftIsHorizontal ? (deltaX >= deltaY ? "shift" : "range") : (deltaY >= deltaX ? "shift" : "range");
  };
  const cancelGesture = (animateBack = true, waitForPointerUp = true) => {
    const gesture = gestureRef.current;
    if (!gesture) return;
    gestureRef.current = null;
    removeGestureListeners();
    clearGestureRange();
    releaseGestureCapture(gesture);
    suppressGestureClick(waitForPointerUp);
    if (gesture.mode === "shift") {
      if (animateBack) settleShiftOverlay(gesture.sourceRect);
      else setShiftDragView(null);
    }
  };
  const finishGesture = (clientX: number, clientY: number) => {
    const gesture = gestureRef.current;
    if (!gesture) return;
    if (gesture.mode === "range") updateRangeGesture(gesture, clientX, clientY);
    if (gesture.mode === "shift") updateShiftGesture(gesture, clientX, clientY);
    gestureRef.current = null;
    removeGestureListeners();
    clearGestureRange();
    releaseGestureCapture(gesture);
    if (gesture.mode === "pending") return;
    suppressGestureClick();
    if (gesture.mode === "range") {
      if (gesture.rangeValid && onCellRangeSelect) onCellRangeSelect({ start: gesture.source, end: gesture.end });
      return;
    }
    if (gesture.shiftValid && gesture.endElement && onCellShiftDrop) {
      onCellShiftDrop({ source: gesture.source, target: gesture.end });
      settleShiftOverlay(gesture.endElement.getBoundingClientRect());
      return;
    }
    settleShiftOverlay(gesture.sourceRect);
  };
  const handleCellPointerDown = (event: ReactPointerEvent<HTMLButtonElement>, cell: MatrixCellClick, rowIndex: number, columnIndex: number) => {
    if ((!canSelectScheduleRange && !canDragScheduleShift) || event.button !== 0 || !event.isPrimary) return;
    cancelGesture(false);
    clearGestureClickSuppression();
    cancelShiftOverlayAnimation();
    setShiftDragView(null);
    event.currentTarget.focus({ preventScroll: true });
    const sourceRect = event.currentTarget.getBoundingClientRect();
    const gesture: MatrixGesture = {
      pointerId: event.pointerId,
      captureObserved: false,
      mode: "pending",
      source: cell,
      sourceElement: event.currentTarget,
      sourceRect,
      startClientX: event.clientX,
      startClientY: event.clientY,
      grabOffsetX: event.clientX - sourceRect.left,
      grabOffsetY: event.clientY - sourceRect.top,
      startRowIndex: rowIndex,
      startColumnIndex: columnIndex,
      end: cell,
      endElement: event.currentTarget,
      endRowIndex: rowIndex,
      endColumnIndex: columnIndex,
      rangeValid: false,
      shiftMoving: false,
      shiftValid: false,
      shiftReason: "",
    };
    gestureRef.current = gesture;
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
      gesture.captureObserved = event.currentTarget.hasPointerCapture(event.pointerId);
    } catch { /* Window listeners remain authoritative. */ }
    let captureWatchFrame: number | null = null;
    const cleanup = () => {
      if (captureWatchFrame !== null) window.cancelAnimationFrame(captureWatchFrame);
      captureWatchFrame = null;
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
      window.removeEventListener("pointercancel", handlePointerCancel);
      window.removeEventListener("blur", handlePointerCancel);
      window.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      gesture.sourceElement.removeEventListener("lostpointercapture", handleLostPointerCapture);
    };
    const handlePointerMove = (moveEvent: PointerEvent) => {
      const active = gestureRef.current;
      if (!active || moveEvent.pointerId !== active.pointerId) return;
      if ((moveEvent.buttons & 1) !== 1) {
        cancelGesture();
        return;
      }
      const distance = Math.hypot(moveEvent.clientX - active.startClientX, moveEvent.clientY - active.startClientY);
      if (active.mode === "pending" && distance < MATRIX_DRAG_THRESHOLD) return;
      moveEvent.preventDefault();
      if (active.mode === "pending") {
        const intent = gestureIntent(active, moveEvent.clientX, moveEvent.clientY);
        if (intent === "shift") activateShiftGesture(active, moveEvent.clientX, moveEvent.clientY);
        else {
          active.mode = "range";
          setDragGuide({ rowIndex: active.startRowIndex, columnIndex: active.startColumnIndex });
          updateRangeGesture(active, moveEvent.clientX, moveEvent.clientY);
        }
        return;
      }
      if (active.mode === "range") updateRangeGesture(active, moveEvent.clientX, moveEvent.clientY);
      else updateShiftGesture(active, moveEvent.clientX, moveEvent.clientY);
    };
    const handlePointerUp = (upEvent: PointerEvent) => {
      if (upEvent.pointerId !== gestureRef.current?.pointerId) return;
      finishGesture(upEvent.clientX, upEvent.clientY);
    };
    const handlePointerCancel = (cancelEvent?: PointerEvent | Event) => {
      if (cancelEvent instanceof PointerEvent && cancelEvent.pointerId !== gestureRef.current?.pointerId) return;
      cancelGesture(true, cancelEvent?.type !== "pointercancel");
    };
    const handleKeyDown = (keyEvent: globalThis.KeyboardEvent) => {
      if (keyEvent.key !== "Escape") return;
      keyEvent.preventDefault();
      cancelGesture();
    };
    const handleVisibilityChange = () => {
      if (document.visibilityState !== "visible") cancelGesture();
    };
    const handleLostPointerCapture = (lostEvent: PointerEvent) => {
      if (lostEvent.pointerId === gestureRef.current?.pointerId) cancelGesture();
    };
    const watchPointerCapture = () => {
      const active = gestureRef.current;
      if (active !== gesture) return;
      let hasCapture = false;
      try { hasCapture = gesture.sourceElement.hasPointerCapture(gesture.pointerId); } catch { /* Treat an observed capture becoming unreadable as lost. */ }
      if (hasCapture) gesture.captureObserved = true;
      else if (gesture.captureObserved) {
        cancelGesture();
        return;
      }
      captureWatchFrame = window.requestAnimationFrame(watchPointerCapture);
    };
    gestureCleanupRef.current = cleanup;
    window.addEventListener("pointermove", handlePointerMove, { passive: false });
    window.addEventListener("pointerup", handlePointerUp);
    window.addEventListener("pointercancel", handlePointerCancel);
    window.addEventListener("blur", handlePointerCancel);
    window.addEventListener("keydown", handleKeyDown);
    document.addEventListener("visibilitychange", handleVisibilityChange);
    gesture.sourceElement.addEventListener("lostpointercapture", handleLostPointerCapture);
    captureWatchFrame = window.requestAnimationFrame(watchPointerCapture);
  };
  const focusMatrixCell = (rowIndex: number, columnIndex: number) => {
    const nextRowIndex = Math.max(0, Math.min(matrix.rows.length - 1, rowIndex));
    const nextColumnIndex = Math.max(0, Math.min(valueColumns.length - 1, columnIndex));
    if (!valueColumns[nextColumnIndex]) return;
    setActiveCell({ rowIndex: nextRowIndex, columnIndex: nextColumnIndex });
    requestAnimationFrame(() => {
      gridRef.current?.querySelector<HTMLButtonElement>(`[data-matrix-cell="${nextRowIndex}:${nextColumnIndex}"]`)?.focus();
    });
  };
  // Track the crosshair from one bubbling pointerover on the grid instead of
  // per-cell enter/leave pairs. Crossing a row then moves the highlight in a
  // single commit; the column band is never removed on the way, so dense
  // vertical hover cannot strobe the table.
  const handleMatrixPointerOver = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (gestureRef.current || gridRef.current?.dataset.matrixResizing === "true") return;
    const target = event.target as HTMLElement | null;
    const cellElement = target?.closest<HTMLElement>("[data-matrix-cell]");
    if (cellElement && gridRef.current?.contains(cellElement)) {
      const coordinates = cellElement.dataset.matrixCell?.split(":");
      if (!coordinates || coordinates.length !== 2) return;
      const rowIndex = Number(coordinates[0]);
      const columnIndex = Number(coordinates[1]);
      if (!Number.isInteger(rowIndex) || !Number.isInteger(columnIndex)) return;
      setHoveredCell((current) => (
        current && current.rowIndex === rowIndex && current.columnIndex === columnIndex
          ? current
          : { rowIndex, columnIndex }
      ));
      return;
    }
    // A cell's own padding and borders sit outside the button. Holding the
    // last cell there keeps one continuous band while the pointer travels
    // between rows, instead of blinking it off in every gutter.
    if (target?.closest("tbody tr") && !target.closest(".sticky-label-column")) return;
    setHoveredCell((current) => (current ? null : current));
  };
  const handleMatrixCellKeyDown = (event: KeyboardEvent<HTMLButtonElement>, cell: MatrixCellClick, rowIndex: number, columnIndex: number) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onCellClick?.(cell);
      return;
    }
    let nextRowIndex = rowIndex;
    let nextColumnIndex = columnIndex;
    if (event.key === "ArrowUp") nextRowIndex -= 1;
    else if (event.key === "ArrowDown") nextRowIndex += 1;
    else if (event.key === "ArrowLeft") nextColumnIndex -= 1;
    else if (event.key === "ArrowRight") nextColumnIndex += 1;
    else if (event.key === "Home") {
      nextRowIndex = event.ctrlKey ? 0 : rowIndex;
      nextColumnIndex = 0;
    }
    else if (event.key === "End") {
      nextRowIndex = event.ctrlKey ? matrix.rows.length - 1 : rowIndex;
      nextColumnIndex = valueColumns.length - 1;
    }
    else return;
    event.preventDefault();
    focusMatrixCell(nextRowIndex, nextColumnIndex);
  };
  const displayStyle = scheduleMatrixWidths.style;
  return (
    <div className={isScheduleMatrix ? `matrix-table-interaction matrix-density-${rowDensity}` : "matrix-table-interaction"} data-matrix-table={tableId} ref={gridRef} style={displayStyle} onPointerOver={handleMatrixPointerOver} onPointerLeave={() => {
      if (gridRef.current?.dataset.matrixResizing !== "true") setHoveredCell(null);
    }}>
      <EditableGrid
        tableId={tableId}
        shellClassName={isScheduleMatrix ? "matrix schedule-matrix-table" : isRequestMatrix ? "matrix request-matrix-table" : ""}
        compact={compact}
        disableColumnResize={isScheduleMatrix}
        renderColumnResizeHandle={isScheduleMatrix ? (column, index) => {
          const isLabel = column.key === "row_label";
          const rowNoun = matrix.row_axis === "employee" ? "员工姓名" : "日期";
          const valueNoun = matrix.row_axis === "employee" ? "日期" : "员工";
          return (
            <button
              type="button"
              className="column-resize-handle"
              aria-label={isLabel ? `调整${rowNoun}列宽` : `调整所有${valueNoun}列宽`}
              title={isLabel ? `拖动调整${rowNoun}列宽；双击恢复默认` : `拖动调整所有${valueNoun}列宽；双击恢复自适应`}
              onPointerDown={(event) => scheduleMatrixWidths.beginResize(event, isLabel, index)}
              onDoubleClick={() => scheduleMatrixWidths.resetWidth(isLabel)}
            />
          );
        } : undefined}
        sortable={false}
        columns={matrix.columns.map(([key, label]) => ({ key, label, readOnly: true }))}
        rows={matrix.rows}
        emptyLabel={emptyLabel}
        loading={loading}
        loadingLabel={loadingLabel}
        errorMessage={errorMessage}
        onRetry={onRetry}
        onCellClick={onCellClick ? (row, column, value, rowIndex) => {
          if (suppressNextCellClickRef.current) {
            suppressNextCellClickRef.current = false;
            return;
          }
          onCellClick({ row, column, value, rowIndex });
        } : undefined}
        getColumnClassName={(column) => column.key === "row_label" ? "sticky-label-column" : "matrix-value-column"}
        getCellClassName={(row, column, value, rowIndex) => {
          const rowHovered = hoveredCell?.rowIndex === rowIndex;
          if (column.key === "row_label") {
            return [
              "sticky-label-column",
              isDateLike(value) && isWeekendDate(value) ? "matrix-weekend-label" : "",
              rowHovered ? "matrix-row-hover" : "",
            ].filter(Boolean).join(" ");
          }
          const columnIndex = valueColumns.findIndex((candidate) => candidate[0] === column.key);
          const cell = { row, column, value, rowIndex };
          return [
            metaClass(getCellMeta?.(cell)),
            dragRangeClass(rowIndex, columnIndex),
            dragGuideClass(rowIndex, columnIndex),
            shiftDragClass(rowIndex, columnIndex),
            rowHovered ? "matrix-row-hover" : "",
            hoveredCell?.columnIndex === columnIndex ? "matrix-column-hover" : "",
          ].filter(Boolean).join(" ");
        }}
        renderHeader={(column) => {
          const dateValue = column.key.startsWith("date:") ? column.key.slice("date:".length) : column.label;
          if (!isDateLike(dateValue)) return undefined;
          return <span className={isWeekendDate(dateValue) ? "matrix-date-header weekend" : "matrix-date-header"}>{dateHeader(dateValue, dateFormat)}</span>;
        }}
        renderCell={(row, column, value, rowIndex) => {
          if (column.key === "row_label" && isDateLike(value)) {
            return (
              <span className={isWeekendDate(value) ? "row-label date-row-label matrix-weekend-label" : "row-label date-row-label"}>
                <strong>{formatDate(value, dateFormat)}</strong>
                <small>{weekdayLabel(value)}</small>
              </span>
            );
          }
          if (column.key === "row_label") return <span className="row-label" title={value}>{value}</span>;
          if (!isScheduleMatrix) return <span className={rowValue(row, column.key) ? "shift-pill" : ""}>{value}</span>;
          const columnIndex = valueColumns.findIndex((candidate) => candidate[0] === column.key);
          const cell = { row, column, value, rowIndex };
          const meta = getCellMeta?.(cell);
          const parsed = cleanMatrixValue(value);
          const demandHints = meta?.demandHints ?? [];
          const visibleDemandHints = demandHints.slice(0, 1);
          const visibleBlockingHint = visibleDemandHints.some((hint) => hint.blocking);
          const tags = [
            parsed.locked ? { label: "锁定", tone: "locked", Icon: LockKeyhole } : null,
            meta?.conflictSeverity === "error" ? { label: `强冲突${meta.conflictCount && meta.conflictCount > 1 ? ` ${meta.conflictCount}` : ""}`, tone: "error", Icon: CircleAlert } : null,
            meta?.conflictSeverity === "warning" ? { label: `弱提示${meta.conflictCount && meta.conflictCount > 1 ? ` ${meta.conflictCount}` : ""}`, tone: "warning", Icon: CircleAlert } : null,
            meta?.blocked && !visibleBlockingHint ? { label: meta.requestLabel || "不可排", tone: "blocked", Icon: Ban } : null,
          ].filter((tag): tag is { label: string; tone: string; Icon: PhosphorIcon } => Boolean(tag));
          const shiftLabel = parsed.label || "休息";
          const content = (
            <span className={parsed.label ? "matrix-cell-content has-shift" : "matrix-cell-content rest-cell"}>
              <strong title={shiftLabel}>{parsed.label || "休"}</strong>
              {tags.length > 0 && (
                <span className="matrix-cell-tags" title={tags.map((tag) => tag.label).join("，")}>
                  {tags.map(({ Icon, label, tone }) => (
                    <span className={`matrix-state-${tone}`} key={`${tone}-${label}`}>
                      <Icon size={11} aria-hidden="true" />
                      <span>{label}</span>
                    </span>
                  ))}
                </span>
              )}
              {demandHints.length > 0 && (
                <span
                  className="matrix-cell-demand"
                  title={demandHints.map((hint) => hint.title || hint.label).join("；")}
                >
                  {visibleDemandHints.map((hint, index) => (
                    <span className={`matrix-demand-item tone-${hint.tone}`} key={`${hint.tone}-${hint.label}-${index}`}>
                      {hint.blocking && <Ban size={11} aria-hidden="true" />}
                      <span>{hint.label}</span>
                    </span>
                  ))}
                  {demandHints.length > visibleDemandHints.length && (
                    <span className="matrix-demand-more">+{demandHints.length - visibleDemandHints.length}</span>
                  )}
                </span>
              )}
            </span>
          );
          if (!onCellClick && !onCellRangeSelect && !onCellShiftDrop) return content;
          const isActive = activeCell ? activeCell.rowIndex === rowIndex && activeCell.columnIndex === columnIndex : rowIndex === 0 && columnIndex === 0;
          const accessibleLabel = [
            rowValue(row, "row_label"),
            column.label,
            shiftLabel,
            ...demandHints.map((hint) => hint.title || hint.label),
            ...tags.map((tag) => tag.label),
          ].filter(Boolean).join("，");
          return (
            <button
              type="button"
              className={`${parsed.label ? "matrix-cell-button has-shift" : "matrix-cell-button rest-cell"}${onCellShiftDrop && parsed.label && !parsed.locked ? " is-shift-draggable" : ""}`}
              data-matrix-cell={`${rowIndex}:${columnIndex}`}
              tabIndex={isActive ? 0 : -1}
              aria-label={accessibleLabel}
              aria-roledescription={onCellShiftDrop && parsed.label && !parsed.locked ? "可拖动班次" : undefined}
              aria-pressed={meta?.selected || undefined}
              title={accessibleLabel}
              onFocus={() => setActiveCell({ rowIndex, columnIndex })}
              onKeyDown={(event) => handleMatrixCellKeyDown(event, cell, rowIndex, columnIndex)}
              onPointerDown={(event) => handleCellPointerDown(event, cell, rowIndex, columnIndex)}
            >
              {content}
            </button>
          );
        }}
      />
      {shiftDragView && (
        <div
          ref={assignShiftOverlayRef}
          className={`matrix-shift-drag-overlay ${shiftDragView.moving ? "is-moving" : "is-blocked"} tone-${shiftDragView.tone}`}
          style={{ width: shiftDragView.width, minHeight: shiftDragView.height }}
          role="status"
          aria-live="polite"
        >
          {shiftDragView.moving && <strong>{shiftDragView.label}</strong>}
          <span>{shiftDragView.reason}</span>
        </div>
      )}
    </div>
  );
}
