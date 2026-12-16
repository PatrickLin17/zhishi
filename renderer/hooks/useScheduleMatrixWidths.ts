import { type CSSProperties, type PointerEvent as ReactPointerEvent, type RefObject, useEffect, useLayoutEffect, useRef, useState } from "react";

const LABEL_DEFAULT_WIDTH = 148;
const LABEL_MIN_WIDTH = 148;
const LABEL_MAX_WIDTH = 360;
const VALUE_MIN_WIDTH = 112;
const VALUE_MAX_WIDTH = 520;
const WIDTH_STORAGE_PREFIX = "scheduler:matrix-widths:";

type ScheduleMatrixWidths = {
  label: number;
  date: number | null;
  employee: number | null;
};

export type ScheduleMatrixValueKind = "date" | "employee";

const DEFAULT_WIDTHS: ScheduleMatrixWidths = {
  label: LABEL_DEFAULT_WIDTH,
  date: null,
  employee: null,
};

function clampWidth(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, Math.round(value)));
}

function storedWidths(tableId: string): ScheduleMatrixWidths {
  if (typeof window === "undefined") return DEFAULT_WIDTHS;
  try {
    const stored = JSON.parse(window.localStorage.getItem(`${WIDTH_STORAGE_PREFIX}${tableId}`) || "null") as Partial<ScheduleMatrixWidths> | null;
    const readValue = (raw: unknown) => typeof raw === "number" && Number.isFinite(raw)
      ? clampWidth(raw, VALUE_MIN_WIDTH, VALUE_MAX_WIDTH)
      : null;
    return {
      label: typeof stored?.label === "number" && Number.isFinite(stored.label)
        ? clampWidth(stored.label, LABEL_MIN_WIDTH, LABEL_MAX_WIDTH)
        : LABEL_DEFAULT_WIDTH,
      date: readValue(stored?.date),
      employee: readValue(stored?.employee),
    };
  } catch {
    return DEFAULT_WIDTHS;
  }
}

/**
 * Keeps the schedule matrix's first column and all of its value columns on
 * shared widths. Dragging a date boundary therefore resizes every date column,
 * and the divider under the pointer keeps following the pointer.
 */
export function useScheduleMatrixWidths({
  enabled,
  tableId,
  containerRef,
  valueColumnCount,
  valueKind,
}: {
  enabled: boolean;
  tableId: string;
  containerRef: RefObject<HTMLElement | null>;
  valueColumnCount: number;
  valueKind: ScheduleMatrixValueKind;
}) {
  const [widths, setWidths] = useState<ScheduleMatrixWidths>(() => enabled ? storedWidths(tableId) : DEFAULT_WIDTHS);
  const [availableWidth, setAvailableWidth] = useState(0);
  const resizeCleanupRef = useRef<(() => void) | null>(null);
  const labelWidth = widths.label;
  const fillValueWidth = (label: number) => {
    const columnCount = Math.max(1, valueColumnCount);
    if (availableWidth <= 0) return VALUE_MIN_WIDTH;
    return Math.max(VALUE_MIN_WIDTH, Math.floor((availableWidth - label) / columnCount));
  };
  const valueWidth = widths[valueKind] ?? fillValueWidth(labelWidth);
  const tableWidth = labelWidth + valueColumnCount * valueWidth;

  useLayoutEffect(() => {
    if (!enabled) return;
    const shell = containerRef.current?.querySelector<HTMLElement>(".table-shell");
    if (!shell) return;
    const measure = () => {
      const next = shell.clientWidth;
      setAvailableWidth((current) => Math.abs(current - next) > 1 ? next : current);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(shell);
    return () => observer.disconnect();
  }, [containerRef, enabled, tableId]);

  useEffect(() => {
    if (!enabled) return;
    try {
      window.localStorage.setItem(`${WIDTH_STORAGE_PREFIX}${tableId}`, JSON.stringify(widths));
    } catch {
      // Column widths are a local convenience and must never block the matrix.
    }
  }, [enabled, tableId, widths]);

  useEffect(() => () => resizeCleanupRef.current?.(), []);

  const applyWidths = (nextLabel: number, nextValue: number) => {
    const style = containerRef.current?.style;
    if (!style) return;
    style.setProperty("--matrix-label-width", `${nextLabel}px`);
    style.setProperty("--matrix-value-width", `${nextValue}px`);
    style.setProperty("--matrix-table-width", `${nextLabel + valueColumnCount * nextValue}px`);
  };

  const beginResize = (event: ReactPointerEvent<HTMLButtonElement>, isLabel: boolean, columnIndex: number) => {
    if (!enabled) return;
    event.preventDefault();
    event.stopPropagation();
    resizeCleanupRef.current?.();
    containerRef.current?.setAttribute("data-matrix-resizing", "true");
    const startLabel = labelWidth;
    const startValue = valueWidth;
    const customValue = widths[valueKind];
    const startX = event.clientX;
    const valueIndex = Math.max(0, columnIndex - 1);
    const headerLeft = event.currentTarget.parentElement?.getBoundingClientRect().left ?? 0;
    const firstValueLeft = headerLeft - valueIndex * startValue;
    const grabOffset = event.clientX - (headerLeft + startValue);
    let finalLabel = startLabel;
    let finalValue = startValue;
    let moved = false;
    const apply = (nextLabel: number, nextValue: number) => {
      finalLabel = nextLabel;
      finalValue = nextValue;
      applyWidths(nextLabel, nextValue);
    };
    const handleMove = (moveEvent: PointerEvent) => {
      moved = true;
      if (isLabel) {
        const nextLabel = clampWidth(startLabel + moveEvent.clientX - startX, LABEL_MIN_WIDTH, LABEL_MAX_WIDTH);
        apply(nextLabel, customValue ?? fillValueWidth(nextLabel));
        return;
      }
      const nextValue = clampWidth(
        (moveEvent.clientX - grabOffset - firstValueLeft) / (valueIndex + 1),
        VALUE_MIN_WIDTH,
        VALUE_MAX_WIDTH,
      );
      apply(startLabel, nextValue);
    };
    function cleanup() {
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", handleUp);
      window.removeEventListener("pointercancel", handleUp);
      window.removeEventListener("blur", handleUp);
      containerRef.current?.removeAttribute("data-matrix-resizing");
      if (resizeCleanupRef.current === cleanup) resizeCleanupRef.current = null;
    }
    function handleUp() {
      cleanup();
      if (!moved) return;
      setWidths((current) => isLabel
        ? { ...current, label: finalLabel }
        : { ...current, [valueKind]: finalValue });
    }
    resizeCleanupRef.current = cleanup;
    window.addEventListener("pointermove", handleMove);
    window.addEventListener("pointerup", handleUp);
    window.addEventListener("pointercancel", handleUp);
    window.addEventListener("blur", handleUp);
  };

  const resetWidth = (isLabel: boolean) => {
    if (!enabled) return;
    setWidths((current) => isLabel
      ? { ...current, label: LABEL_DEFAULT_WIDTH }
      : { ...current, [valueKind]: null });
  };

  const style = enabled ? {
    "--matrix-label-width": `${labelWidth}px`,
    "--matrix-value-width": `${valueWidth}px`,
    "--matrix-table-width": `${tableWidth}px`,
  } as CSSProperties : undefined;

  return { labelWidth, valueWidth, tableWidth, style, beginResize, resetWidth };
}
