import { ArrowCounterClockwise as RotateCcw, Check, CheckCircle as CheckCircle2, CheckSquare, CaretDown as ChevronDown, CaretUp as ChevronUp, WarningCircle as CircleAlert, FileArrowUp as FileOutput, Gauge, FloppyDisk as Save, PencilSimple, MagnifyingGlass as Search, Sparkle as Sparkles, Trash as Trash2, Users, X } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useId, useMemo, useReducer, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";
import { scheduler } from "../api";
import { commitViewData, useActiveRequestGate } from "../navigationLifecycle";
import { DRAFT_ENTRY_MOTION, EMPLOYEE_DRAFT_KEYS, employeeColumns } from "../constants";
import { useCurrentCycle, useDirtyRegistration, useLeaveGuard } from "../contexts";
import type { AnyRow, ColumnDef, Notify, ProductivityResponse, SortState } from "../types";
import { GlassDatePicker } from "../components/controls/GlassDatePicker";
import { GlassSelect } from "../components/controls/GlassSelect";
import { InfoTip } from "../components/controls/InfoTip";
import { ImportButton, type ImportLifecycleStatus } from "../components/controls/ImportButton";
import { IconButton } from "../components/controls/IconButton";
import { NumericInput } from "../components/controls/NumericInput";
import { BusyOverlay } from "../components/feedback/BusyOverlay";
import { UndoDeletionToasts } from "../components/feedback/UndoDeletionToasts";
import { Panel } from "../components/layout/Panel";
import { PageHeader } from "../components/layout/PageHeader";
import { useDraftFocus } from "../hooks/useDraftFocus";
import { EditableGrid, type EditableGridEditorContext } from "../components/tables/EditableGrid";
import { useDeferredDeletions } from "../hooks/useDeferredDeletions";
import { failureMessage, notifyFailure } from "../utils/errors";
import { createPersonalCpdSelectionState, personalCpdSelectionReducer, personalCpdStableKey } from "../utils/personalCpdSelection";
import { activePositionOptions, appendDraftRow, copyRows, newRow, pruneBlankDraftRows, restoreRows, rowValue, separateRows, updateCell, withPositionOptions } from "../utils/rows";

type EmployeeBaseline = {
  rows: AnyRow[];
  personalCpdRows: AnyRow[];
  snapshot: string;
};

type PersonalCpdGroup = {
  key: string;
  employeeCode: string;
  employeeName: string;
  alias: string;
  entries: Array<{ row: AnyRow; index: number }>;
};

type EmployeeWorkbenchView = "roster" | "cpd";

const EMPLOYEE_WORKBENCH_ORDER: EmployeeWorkbenchView[] = ["roster", "cpd"];
const employeeSurfaceVariants = {
  enter: (direction: number) => ({ opacity: 0, x: direction * 22 }),
  active: { opacity: 1, x: 0 },
  exit: (direction: number) => ({ opacity: 0, x: direction * -22 }),
};
const employeeSurfaceTransition = { duration: 0.18, ease: [0.16, 1, 0.3, 1] } as const;
const employeeTabIndicatorTransition = { type: "spring", duration: 0.24, bounce: 0 } as const;
const personalCpdControlVariants = {
  initial: (direction: number) => ({ opacity: 0, x: direction * 14 }),
  animate: { opacity: 1, x: 0 },
  exit: (direction: number) => ({ opacity: 0, x: direction * 14 }),
};

type EmployeeOperationFeedback = {
  tone: "success" | "error";
  title: string;
  detail: string;
  actionLabel?: string;
  onAction?: () => void;
};

type EmployeeDeletionPreview = {
  employee_count: number;
  employee_names: string[];
  can_delete: boolean;
  removable_references: Array<{ label: string; count: number }>;
  blocking_references: Array<{ label: string; count: number }>;
  next_step: string;
};

function persistedEmployeeRows(rows: AnyRow[]): AnyRow[] {
  return pruneBlankDraftRows(rows, EMPLOYEE_DRAFT_KEYS).map((row) => Object.fromEntries(
    Object.entries(row)
      .filter(([key]) => !key.startsWith("__"))
      .map(([key, value]) => [key, value === undefined || value === null ? "" : String(value)]),
  ));
}

function employeeSnapshot(rows: AnyRow[], personalCpdRows: AnyRow[]): string {
  return JSON.stringify({
    employees: persistedEmployeeRows(rows),
    personalCpd: personalCpdRows.map((row) => ({
      employee_code: rowValue(row, "employee_code"),
      position_name: rowValue(row, "position_name"),
      cpd_mode: rowValue(row, "cpd_mode") || "fixed",
      cpd: rowValue(row, "cpd_mode") === "percent" ? "" : rowValue(row, "cpd"),
      cpd_percent: rowValue(row, "cpd_mode") === "percent" ? rowValue(row, "cpd_percent") : "",
      notes: rowValue(row, "notes"),
    })),
  });
}

function matchesEmployeeSearch(row: AnyRow, query: string): boolean {
  if (!query) return true;
  return ["employee_code", "name", "employee_name", "alias"]
    .some((key) => rowValue(row, key).trim().toLocaleLowerCase("zh-CN").includes(query));
}

function groupPersonalCpdRows(rows: AnyRow[]): PersonalCpdGroup[] {
  const groups = new Map<string, PersonalCpdGroup>();
  rows.forEach((row, index) => {
    const employeeCode = rowValue(row, "employee_code").trim();
    const key = employeeCode ? `employee:${employeeCode}` : `unmatched:${index}`;
    const current = groups.get(key);
    if (current) {
      current.entries.push({ row, index });
      return;
    }
    groups.set(key, {
      key,
      employeeCode,
      employeeName: rowValue(row, "employee_name").trim(),
      alias: rowValue(row, "alias").trim(),
      entries: [{ row, index }],
    });
  });
  return [...groups.values()];
}

function boundedCpdPercent(value: string | number): number {
  const numeric = Number(value);
  return Math.min(200, Math.max(10, Number.isFinite(numeric) ? numeric : 100));
}

function interpolateCpdColor(start: string, end: string, progress: number): string {
  const amount = Math.min(1, Math.max(0, progress));
  const from = start.match(/[a-f\d]{2}/gi)?.map((part) => Number.parseInt(part, 16)) ?? [0, 0, 0];
  const to = end.match(/[a-f\d]{2}/gi)?.map((part) => Number.parseInt(part, 16)) ?? [0, 0, 0];
  return `#${from.map((channel, index) => Math.round(channel + (to[index] - channel) * amount).toString(16).padStart(2, "0")).join("")}`;
}

function cpdSliderTone(percent: number): { color: string; label: string } {
  const color = percent <= 55
    ? interpolateCpdColor("#c84b4b", "#d98b45", (percent - 10) / 45)
    : percent <= 100
      ? interpolateCpdColor("#d98b45", "#6543c3", (percent - 55) / 45)
      : percent <= 150
        ? interpolateCpdColor("#6543c3", "#8b3fc6", (percent - 100) / 50)
        : interpolateCpdColor("#8b3fc6", "#b42376", (percent - 150) / 50);
  return { color, label: percent < 100 ? "低于岗位基准" : percent > 100 ? "高于岗位基准" : "岗位基准" };
}

function displayCpd(value: number): string {
  return Number.isFinite(value) ? String(Math.round(value)) : "--";
}

function changedRowCount(
  rows: AnyRow[],
  baselineRows: AnyRow[],
  getKey: (row: AnyRow, index: number) => string,
  comparedKeys: readonly string[],
): number {
  const baselineByKey = new Map(baselineRows.map((row, index) => [getKey(row, index), row]));
  return rows.reduce((count, row, index) => {
    const baseline = baselineByKey.get(getKey(row, index));
    return !baseline || comparedKeys.some((key) => rowValue(row, key) !== rowValue(baseline, key)) ? count + 1 : count;
  }, 0);
}

function PersonalCpdPercentSlider({
  value,
  tone,
  ariaLabel,
  onValueChange,
}: {
  value: number;
  tone: { color: string; label: string };
  ariaLabel: string;
  onValueChange: (value: string) => void;
}) {
  const [visualValue, setVisualValue] = useState(value);
  const [dragging, setDragging] = useState(false);
  const pointerStartRef = useRef<{ x: number } | null>(null);
  const draggingRef = useRef(false);
  const progress = ((visualValue - 10) / 190) * 100;

  useEffect(() => {
    if (!pointerStartRef.current || draggingRef.current) setVisualValue(value);
  }, [value]);

  return (
    <div className="personal-cpd-slider" style={{ "--cpd-slider-color": tone.color } as CSSProperties}>
      <span className="personal-cpd-slider-visual" aria-hidden="true">
        <motion.span
          className="personal-cpd-slider-fill"
          initial={false}
          animate={{ width: `${progress}%`, backgroundColor: tone.color }}
          transition={dragging
            ? { width: { duration: 0 }, backgroundColor: { duration: 0.14, ease: [0.16, 1, 0.3, 1] } }
            : { type: "spring", bounce: 0, duration: 0.16 }}
        />
        <motion.span
          className="personal-cpd-slider-thumb"
          initial={false}
          animate={{ left: `${progress}%`, backgroundColor: tone.color }}
          transition={dragging
            ? { left: { duration: 0 }, backgroundColor: { duration: 0.14, ease: [0.16, 1, 0.3, 1] } }
            : { type: "spring", bounce: 0, duration: 0.16 }}
        />
      </span>
      <input
        type="range"
        min={10}
        max={200}
        step={1}
        value={value}
        aria-label={ariaLabel}
        aria-valuetext={`${value}%：${tone.label}`}
        title={tone.label}
        onPointerDown={(event) => {
          pointerStartRef.current = { x: event.clientX };
          draggingRef.current = false;
          setDragging(false);
        }}
        onPointerMove={(event) => {
          const start = pointerStartRef.current;
          if (!start || Math.abs(event.clientX - start.x) < 6) return;
          draggingRef.current = true;
          setDragging(true);
          setVisualValue(boundedCpdPercent(event.currentTarget.value));
        }}
        onPointerUp={(event) => {
          const nextValue = boundedCpdPercent(event.currentTarget.value);
          if (!draggingRef.current) setVisualValue(nextValue);
          pointerStartRef.current = null;
          draggingRef.current = false;
          setDragging(false);
        }}
        onPointerCancel={(event) => {
          setVisualValue(boundedCpdPercent(event.currentTarget.value));
          pointerStartRef.current = null;
          draggingRef.current = false;
          setDragging(false);
        }}
        onChange={(event) => {
          const nextValue = boundedCpdPercent(event.target.value);
          onValueChange(String(nextValue));
          if (!pointerStartRef.current || draggingRef.current) setVisualValue(nextValue);
        }}
      />
    </div>
  );
}

function employeeRowKey(row: AnyRow): string {
  const id = rowValue(row, "id").trim();
  if (id) return `id:${id}`;
  const code = rowValue(row, "employee_code").trim();
  return code ? `code:${code}` : "";
}

function localDateKey(): string {
  const date = new Date();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function isDueToLeave(row: AnyRow, today: string): boolean {
  const leaveDate = rowValue(row, "leave_date").trim();
  return /^\d{4}-\d{2}-\d{2}$/.test(leaveDate) && leaveDate <= today;
}

function isMarkedForDeparture(row: AnyRow): boolean {
  const status = rowValue(row, "status").trim();
  return Boolean(rowValue(row, "leave_date").trim()) || Boolean(status && status !== "active");
}

function moveDepartingEmployeesToEnd(rows: AnyRow[], employeeKeys: ReadonlySet<string>) {
  if (!employeeKeys.size) return { rows, movedKeys: new Set<string>() };
  const remaining: AnyRow[] = [];
  const departing: AnyRow[] = [];
  rows.forEach((row) => {
    if (employeeKeys.has(employeeRowKey(row))) departing.push(row);
    else remaining.push(row);
  });
  const reorderedRows = [...remaining, ...departing];
  const orderChanged = reorderedRows.some((row, index) => row !== rows[index]);
  return {
    rows: orderChanged ? reorderedRows : rows,
    movedKeys: orderChanged ? new Set(departing.map(employeeRowKey).filter(Boolean)) : new Set<string>(),
  };
}


export function EmployeePage({ onToast, isActive = true, onEmployeeImported }: { onToast: Notify; isActive?: boolean; onEmployeeImported?: () => void }) {
  const { currentCycleId } = useCurrentCycle();
  const [rows, setRows] = useState<AnyRow[]>([]);
  const [positions, setPositions] = useState<AnyRow[]>([]);
  const [personalCpdRows, setPersonalCpdRows] = useState<AnyRow[]>([]);
  const [rowsLoaded, setRowsLoaded] = useState(false);
  const [editMode, setEditMode] = useState(false);
  const { requestDraftFocus, draftField } = useDraftFocus();
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [employeeSearch, setEmployeeSearch] = useState("");
  const [employeeStatusFilter, setEmployeeStatusFilter] = useState("all");
  const [employeeView, setEmployeeView] = useState<EmployeeWorkbenchView>("roster");
  const [employeeViewDirection, setEmployeeViewDirection] = useState(1);
  const [operationFeedback, setOperationFeedback] = useState<EmployeeOperationFeedback | null>(null);
  const [employeeSortState, setEmployeeSortState] = useState<SortState | null>(null);
  const [selectedEmployeeRows, setSelectedEmployeeRows] = useState<AnyRow[]>([]);
  const [personalCpdSelectionMode, setPersonalCpdSelectionMode] = useState(false);
  const [personalCpdSelection, dispatchPersonalCpdSelection] = useReducer(
    personalCpdSelectionReducer,
    undefined,
    () => createPersonalCpdSelectionState(),
  );
  const selectedPersonalCpdKeys = personalCpdSelection.selectedKeys;
  const [departingEmployeeKeys, setDepartingEmployeeKeys] = useState<Set<string>>(() => new Set());
  const [expandedCpdNotes, setExpandedCpdNotes] = useState<Set<string>>(() => new Set());
  const [importStatus, setImportStatus] = useState<ImportLifecycleStatus>("idle");
  const deletions = useDeferredDeletions(onToast, isActive);
  const { confirmLeave } = useLeaveGuard();
  const searchResultId = useId();
  const baselineRef = useRef<EmployeeBaseline>({ rows: [], personalCpdRows: [], snapshot: employeeSnapshot([], []) });
  const initialLoadStartedRef = useRef(false);
  const { begin: beginDataRequest, isCurrent: isDataRequestCurrent } = useActiveRequestGate(isActive);
  const departureEmphasisTimerRef = useRef<number | null>(null);
  const employeeTabRefs = useRef<Record<EmployeeWorkbenchView, HTMLButtonElement | null>>({ roster: null, cpd: null });
  const personalCpdExitResetTimerRef = useRef<number | null>(null);
  const personalCpdCaptureRef = useRef<{
    pointerId: number;
    captureTarget: HTMLInputElement;
    lastX: number;
    lastY: number;
  } | null>(null);
  useEffect(() => {
    if (personalCpdExitResetTimerRef.current !== null) {
      window.clearTimeout(personalCpdExitResetTimerRef.current);
      personalCpdExitResetTimerRef.current = null;
    }
    if (isActive) return undefined;
    personalCpdExitResetTimerRef.current = window.setTimeout(() => {
      personalCpdExitResetTimerRef.current = null;
      dispatchPersonalCpdSelection({ type: "replace", keys: [] });
      setPersonalCpdSelectionMode(false);
    }, employeeSurfaceTransition.duration * 1000);
    return () => {
      if (personalCpdExitResetTimerRef.current !== null) {
        window.clearTimeout(personalCpdExitResetTimerRef.current);
        personalCpdExitResetTimerRef.current = null;
      }
    };
  }, [isActive]);
  const employeeEditSnapshot = useMemo(() => employeeSnapshot(rows, personalCpdRows), [personalCpdRows, rows]);
  const lastEmployeeEditSnapshotRef = useRef(employeeEditSnapshot);
  const preserveFeedbackForNextSnapshotRef = useRef(false);
  const isDirty = rowsLoaded && employeeSnapshot(rows, personalCpdRows) !== baselineRef.current.snapshot;
  const editingUnavailable = !rowsLoaded && Boolean(loadError);
  const notesTransition = { duration: 0.2, ease: [0.16, 1, 0.3, 1] as [number, number, number, number] };
  const discardChanges = useCallback(() => {
    const baseline = baselineRef.current;
    deletions.cancelAll();
    setSelectedEmployeeRows([]);
    setPersonalCpdSelectionMode(false);
    dispatchPersonalCpdSelection({ type: "replace", keys: [] });
    setRows(copyRows(baseline.rows));
    setPersonalCpdRows(copyRows(baseline.personalCpdRows));
  }, [deletions.cancelAll]);
  useDirtyRegistration("employee-editor", "人员与个人 CPD 编辑", isDirty, discardChanges);
  const positionOptions = useMemo(() => activePositionOptions(positions), [positions]);
  const columns = useMemo(
    () => withPositionOptions(employeeColumns, positionOptions, ["primary_position", "backup_position_1", "backup_position_2", "backup_position_3"]),
    [positionOptions],
  );
  const normalizedSearch = useMemo(() => employeeSearch.trim().toLocaleLowerCase("zh-CN"), [employeeSearch]);
  const employeeSearchFilter = useCallback(
    (row: AnyRow) => {
      if (!matchesEmployeeSearch(row, normalizedSearch)) return false;
      if (employeeStatusFilter === "working") return !isMarkedForDeparture(row);
      if (employeeStatusFilter === "departed") return isMarkedForDeparture(row);
      return true;
    },
    [employeeStatusFilter, normalizedSearch],
  );
  const personalCpdGroups = useMemo(() => groupPersonalCpdRows(personalCpdRows), [personalCpdRows]);
  const visiblePersonalCpdGroups = useMemo(
    () => personalCpdGroups.filter((group) => matchesEmployeeSearch({
      employee_code: group.employeeCode,
      employee_name: group.employeeName,
      alias: group.alias,
    }, normalizedSearch)),
    [normalizedSearch, personalCpdGroups],
  );
  const visiblePersonalCpdKeys = useMemo(
    () => visiblePersonalCpdGroups.flatMap((group) => group.entries.map(({ row }) => personalCpdStableKey(row))),
    [visiblePersonalCpdGroups],
  );
  const personalCpdDefaultSummary = useMemo(() => {
    const defaults = new Map<string, number>();
    personalCpdRows.forEach((row) => {
      const positionName = rowValue(row, "position_name").trim();
      const defaultCpd = Number(rowValue(row, "position_default_cpd"));
      if (positionName && Number.isFinite(defaultCpd) && defaultCpd > 0 && !defaults.has(positionName)) {
        defaults.set(positionName, defaultCpd);
      }
    });
    return [...defaults.entries()].map(([positionName, defaultCpd]) => ({ positionName, defaultCpd }));
  }, [personalCpdRows]);
  const allVisiblePersonalCpdSelected = visiblePersonalCpdKeys.length > 0
    && visiblePersonalCpdKeys.every((key) => selectedPersonalCpdKeys.has(key));
  const importBusy = importStatus === "validating" || importStatus === "committing";
  const renderEmployeeEditor = useCallback((context: EditableGridEditorContext) => {
    if (context.column.key === "hire_date" || context.column.key === "leave_date") {
      return <GlassDatePicker value={context.value} ariaLabel={context.ariaLabel} onChange={context.onChange} />;
    }
    if (context.column.type) return undefined;
    return <div className="cell-editor"><input ref={context.column.key === "employee_code" ? draftField(context.row) : undefined} type="text" value={context.value} title={context.value || undefined} aria-label={context.ariaLabel} onChange={(event) => context.onChange(event.target.value)} /></div>;
  }, [draftField]);
  const renderEmployeeCell = useCallback((row: AnyRow, column: ColumnDef) => {
    if (column.key !== "departure") return undefined;
    const markedForDeparture = isMarkedForDeparture(row);
    return <span className={markedForDeparture ? "status-chip on" : "status-chip"}>{markedForDeparture ? "是" : "否"}</span>;
  }, []);

  const releasePersonalCpdPointerCapture = useCallback((pointerId?: number) => {
    const capture = personalCpdCaptureRef.current;
    if (!capture || (pointerId !== undefined && capture.pointerId !== pointerId)) return;
    personalCpdCaptureRef.current = null;
    if (capture.captureTarget.hasPointerCapture(capture.pointerId)) {
      capture.captureTarget.releasePointerCapture(capture.pointerId);
    }
  }, []);

  const beginPersonalCpdSelectionGesture = useCallback((event: PointerEvent<HTMLInputElement>, selectionKey: string) => {
    if (event.button !== 0 || personalCpdCaptureRef.current) return;
    event.preventDefault();
    event.currentTarget.focus({ preventScroll: true });
    event.currentTarget.setPointerCapture(event.pointerId);
    personalCpdCaptureRef.current = {
      pointerId: event.pointerId,
      captureTarget: event.currentTarget,
      lastX: event.clientX,
      lastY: event.clientY,
    };
    dispatchPersonalCpdSelection({
      type: "pointer-start",
      pointerId: event.pointerId,
      key: selectionKey,
      clientX: event.clientX,
      clientY: event.clientY,
    });
  }, []);

  useEffect(() => {
    if (!isActive) {
      dispatchPersonalCpdSelection({ type: "cancel-gesture" });
      releasePersonalCpdPointerCapture();
      return;
    }
    const selectionKeyAtPointer = (event: globalThis.PointerEvent) => {
      const element = document.elementFromPoint(event.clientX, event.clientY);
      return element?.closest<HTMLElement>("[data-personal-cpd-selection-key]")?.dataset.personalCpdSelectionKey;
    };
    const selectionKeysAlongPointerPath = (event: globalThis.PointerEvent) => {
      const capture = personalCpdCaptureRef.current;
      if (!capture || capture.pointerId !== event.pointerId) return [];
      const distance = Math.hypot(event.clientX - capture.lastX, event.clientY - capture.lastY);
      const steps = Math.max(1, Math.ceil(distance / 6));
      const keys: string[] = [];
      for (let step = 1; step <= steps; step += 1) {
        const progress = step / steps;
        const element = document.elementFromPoint(
          capture.lastX + (event.clientX - capture.lastX) * progress,
          capture.lastY + (event.clientY - capture.lastY) * progress,
        );
        const key = element?.closest<HTMLElement>("[data-personal-cpd-selection-key]")?.dataset.personalCpdSelectionKey;
        if (key && keys.at(-1) !== key) keys.push(key);
      }
      capture.lastX = event.clientX;
      capture.lastY = event.clientY;
      return keys;
    };
    const continuePersonalCpdSelectionGesture = (event: globalThis.PointerEvent) => {
      const insideWindow = event.clientX >= 0 && event.clientY >= 0 && event.clientX <= window.innerWidth && event.clientY <= window.innerHeight;
      dispatchPersonalCpdSelection({
        type: "pointer-move",
        pointerId: event.pointerId,
        clientX: event.clientX,
        clientY: event.clientY,
        buttons: event.buttons,
        hoveredKeys: insideWindow ? selectionKeysAlongPointerPath(event) : [],
        insideWindow,
      });
      if (!insideWindow || (event.buttons & 1) === 0) releasePersonalCpdPointerCapture(event.pointerId);
    };
    const finishPersonalCpdSelectionGesture = (event: globalThis.PointerEvent) => {
      const releasedOutsideWindow = event.clientX < 0 || event.clientY < 0 || event.clientX > window.innerWidth || event.clientY > window.innerHeight;
      dispatchPersonalCpdSelection({
        type: "pointer-end",
        pointerId: event.pointerId,
        releasedKey: releasedOutsideWindow ? undefined : selectionKeyAtPointer(event),
        insideWindow: !releasedOutsideWindow,
      });
      releasePersonalCpdPointerCapture(event.pointerId);
    };
    const cancelPersonalCpdSelectionGesture = () => {
      dispatchPersonalCpdSelection({ type: "cancel-gesture" });
      releasePersonalCpdPointerCapture();
    };
    window.addEventListener("pointermove", continuePersonalCpdSelectionGesture);
    window.addEventListener("pointerup", finishPersonalCpdSelectionGesture);
    window.addEventListener("pointercancel", cancelPersonalCpdSelectionGesture);
    window.addEventListener("lostpointercapture", cancelPersonalCpdSelectionGesture);
    window.addEventListener("blur", cancelPersonalCpdSelectionGesture);
    return () => {
      window.removeEventListener("pointermove", continuePersonalCpdSelectionGesture);
      window.removeEventListener("pointerup", finishPersonalCpdSelectionGesture);
      window.removeEventListener("pointercancel", cancelPersonalCpdSelectionGesture);
      window.removeEventListener("lostpointercapture", cancelPersonalCpdSelectionGesture);
      window.removeEventListener("blur", cancelPersonalCpdSelectionGesture);
      dispatchPersonalCpdSelection({ type: "cancel-gesture" });
      releasePersonalCpdPointerCapture();
    };
  }, [isActive, releasePersonalCpdPointerCapture]);

  const load = useCallback(async (departureKeys?: ReadonlySet<string>) => {
    if (!isActive) return new Set<string>();
    const generation = beginDataRequest();
    setLoadError("");
    setBusy(true);
    try {
      const [employeeRows, positionRows] = await Promise.all([
        scheduler.get<AnyRow[]>("/employees"),
        scheduler.get<AnyRow[]>("/positions"),
      ]);
      if (!isDataRequestCurrent(generation)) {
        initialLoadStartedRef.current = false;
        return new Set<string>();
      }
      const productivity = await scheduler.get<ProductivityResponse>("/productivity");
      let movedKeys = new Set<string>();
      const committed = await commitViewData("employees", () => isDataRequestCurrent(generation), () => {
        const nextRows = copyRows(employeeRows);
        const nextPersonalCpdRows = copyRows(productivity.personal_rows);
        const departureOrder = moveDepartingEmployeesToEnd(nextRows, departureKeys ?? new Set());
        movedKeys = departureOrder.movedKeys;
        baselineRef.current = {
          rows: copyRows(departureOrder.rows),
          personalCpdRows: copyRows(nextPersonalCpdRows),
          snapshot: employeeSnapshot(departureOrder.rows, nextPersonalCpdRows),
        };
        setRows(departureOrder.rows);
        setSelectedEmployeeRows([]);
        setPositions(positionRows);
        setPersonalCpdRows(nextPersonalCpdRows);
        setRowsLoaded(true);
        setBusy(false);
      });
      if (!committed) initialLoadStartedRef.current = false;
      return movedKeys;
    } catch (error) {
      if (isDataRequestCurrent(generation)) {
        setBusy(false);
        setLoadError(failureMessage("读取人员与个人 CPD", error));
        throw error;
      }
      initialLoadStartedRef.current = false;
      return new Set<string>();
    }
  }, [beginDataRequest, isActive, isDataRequestCurrent]);

  const activateEmployeeView = useCallback((view: EmployeeWorkbenchView, moveFocus = false) => {
    if (employeeView !== view) {
      setEmployeeViewDirection(EMPLOYEE_WORKBENCH_ORDER.indexOf(view) > EMPLOYEE_WORKBENCH_ORDER.indexOf(employeeView) ? 1 : -1);
      if (view === "cpd") setSelectedEmployeeRows([]);
      setEmployeeView(view);
    }
    if (!moveFocus) return;
    window.requestAnimationFrame(() => employeeTabRefs.current[view]?.focus({ preventScroll: true }));
  }, [employeeView]);

  const handleEmployeeTabsKeyDown = useCallback((event: KeyboardEvent<HTMLButtonElement>) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const nextView = event.key === 'ArrowLeft' || event.key === 'Home' ? 'roster' : 'cpd';
    activateEmployeeView(nextView, true);
  }, [activateEmployeeView]);

  useEffect(() => {
    if (lastEmployeeEditSnapshotRef.current === employeeEditSnapshot) return;
    lastEmployeeEditSnapshotRef.current = employeeEditSnapshot;
    if (preserveFeedbackForNextSnapshotRef.current) {
      preserveFeedbackForNextSnapshotRef.current = false;
      return;
    }
    setOperationFeedback(null);
  }, [employeeEditSnapshot]);

  const emphasizeDepartingEmployees = useCallback((employeeKeys: Set<string>) => {
    if (!employeeKeys.size) return;
    if (departureEmphasisTimerRef.current !== null) window.clearTimeout(departureEmphasisTimerRef.current);
    setDepartingEmployeeKeys(employeeKeys);
    departureEmphasisTimerRef.current = window.setTimeout(() => {
      setDepartingEmployeeKeys(new Set());
      departureEmphasisTimerRef.current = null;
    }, 1400);
  }, []);

  const refreshRows = useCallback((action = "刷新", requireGuard = false) => {
    if (requireGuard && !confirmLeave(action)) return;
    deletions.cancelAll();
    void load().catch((error) => notifyFailure(onToast, action, error));
  }, [confirmLeave, deletions.cancelAll, load, onToast]);

  const prepareImport = useCallback(async () => {
    if (!isDirty) return true;
    if (!confirmLeave("导入人员数据")) return false;
    deletions.cancelAll();
    try {
      await load();
      return true;
    } catch (error) {
      notifyFailure(onToast, "放弃修改并重新读取人员", error);
      return false;
    }
  }, [confirmLeave, deletions.cancelAll, isDirty, load, onToast]);

  const handleImportStatus = useCallback((status: ImportLifecycleStatus, detail?: string) => {
    setImportStatus(status);
    if (status === "failed" && detail) onToast(detail, "error");
  }, [onToast]);

  useEffect(() => {
    if (!isActive || initialLoadStartedRef.current) return;
    initialLoadStartedRef.current = true;
    refreshRows("读取人员");
  }, [isActive, refreshRows]);

  useEffect(() => () => {
    if (departureEmphasisTimerRef.current !== null) window.clearTimeout(departureEmphasisTimerRef.current);
  }, []);

  async function save() {
    const prunedRows = pruneBlankDraftRows(rows, EMPLOYEE_DRAFT_KEYS);
    const changedEmployeeCount = changedRowCount(
      prunedRows,
      baselineRef.current.rows,
      (row, index) => employeeRowKey(row) || `draft:${index}`,
      employeeColumns.filter((column) => !column.readOnly).map((column) => column.key),
    );
    const changedPersonalCpdCount = changedRowCount(
      personalCpdRows,
      baselineRef.current.personalCpdRows,
      personalCpdStableKey,
      ["cpd_mode", "cpd", "cpd_percent", "notes"],
    );
    const shouldApplyDepartureOrder = !normalizedSearch && !employeeSortState;
    const departureKeys = new Set(
      prunedRows
        .filter((row) => isDueToLeave(row, localDateKey()))
        .map(employeeRowKey)
        .filter(Boolean),
    );
    setRows(prunedRows);
    setBusy(true);
    try {
      await scheduler.put<{ saved: number }>("/employees", prunedRows);
      const cpdResult = await scheduler.put<{ saved: number; personal_saved: number; warnings: string[] }>("/productivity", {
        position_rows: [],
        personal_rows: personalCpdRows,
      });
      preserveFeedbackForNextSnapshotRef.current = true;
      const movedKeys = await load(shouldApplyDepartureOrder ? departureKeys : undefined);
      emphasizeDepartingEmployees(movedKeys);
      const changedItems = [
        changedEmployeeCount ? `${changedEmployeeCount} 位人员` : "",
        changedPersonalCpdCount ? `${changedPersonalCpdCount} 条个人 CPD` : "",
      ].filter(Boolean);
      const warningText = cpdResult.warnings?.length ? `，${cpdResult.warnings.length} 条提醒` : "";
      const departureText = movedKeys.size ? `；${movedKeys.size} 位离职人员已移至默认顺序末尾` : "";
      const message = changedItems.length ? `已保存本次修改：${changedItems.join("、")}${warningText}${departureText}` : "没有需要保存的修改。";
      setOperationFeedback(null);
      onToast(message);
    } catch (error) {
      preserveFeedbackForNextSnapshotRef.current = false;
      const detail = failureMessage("保存人员", error).replace(/[。.!！?？]$/, "");
      setOperationFeedback({
        tone: "error",
        title: "人员与个人 CPD 未完成保存",
        detail: `${detail}。当前草稿、筛选和选中项仍保留；请恢复连接后再次保存。`,
        actionLabel: "再次保存",
        onAction: save,
      });
      notifyFailure(onToast, "保存人员", error);
    } finally {
      setBusy(false);
    }
  }

  async function downloadTemplate() {
    try {
      const path = await scheduler.chooseExportPath("人员导入模板.xlsx");
      if (!path) return;
      setBusy(true);
      const result = await scheduler.post<{ path: string }>("/exports/employee_template", { path });
      onToast(`已生成模板：${result.path}`);
    } catch (error) {
      notifyFailure(onToast, "下载人员模板", error);
    } finally {
      setBusy(false);
    }
  }

  async function deleteRows(selected: AnyRow[]) {
    const ids = selected
      .map((row) => Number(row.id))
      .filter((id) => Number.isInteger(id) && id > 0);
    if (ids.length) {
      setBusy(true);
      try {
        const preview = await scheduler.post<EmployeeDeletionPreview>("/employees/delete-preview", { ids });
        if (!preview.can_delete) {
          const references = preview.blocking_references.map((item) => `${item.label} ${item.count} 条`).join("、");
          setOperationFeedback({
            tone: "error",
            title: "为保留历史记录，暂不能删除这些人员",
            detail: `${references}仍在引用。${preview.next_step}`,
          });
          onToast("未删除人员：请填写离职日期后保存", "error");
          return;
        }
      } catch (error) {
        const detail = failureMessage("检查人员是否可删除", error).replace(/[。.!！?？]$/, "");
        setOperationFeedback({
          tone: "error",
          title: "暂时无法确认是否可以删除",
          detail: `${detail}。人员未从列表移除，请稍后重试。`,
        });
        notifyFailure(onToast, "检查人员是否可删除", error);
        return;
      } finally {
        setBusy(false);
      }
    }
    const { remaining, removed } = separateRows(rows, selected);
    if (!removed.length) return;
    setSelectedEmployeeRows([]);
    setRows(remaining);
    deletions.queue({
      label: `已移除 ${removed.length} 条人员记录`,
      undo: () => setRows((current) => restoreRows(current, removed)),
      commit: async () => {
        const persistedIds = removed
          .map(({ row }) => Number(row.id))
          .filter((id) => Number.isInteger(id) && id > 0);
        setBusy(true);
        try {
          if (persistedIds.length) {
            const result = await scheduler.delete<{ deleted: number; removed_references?: Array<{ label: string; count: number }> }>("/employees", { ids: persistedIds });
            const cleanup = result.removed_references?.length
              ? `，并清理${result.removed_references.map((item) => `${item.label} ${item.count} 条`).join("、")}`
              : "";
            const message = `已删除 ${result.deleted} 位人员${cleanup}`;
            setOperationFeedback({
              tone: "success",
              title: "人员已删除",
              detail: `${message}；班表、版本、锁定与历史公平记录未被改动。`,
            });
            onToast(message);
          }
          await load();
        } catch (error) {
          await load().catch(() => undefined);
          throw error;
        } finally {
          setBusy(false);
        }
      },
    });
  }

  function updatePersonalCpdRow(index: number, key: string, value: string) {
    setPersonalCpdRows((current) => updateCell(current, index, key, value));
  }

  function updatePersonalCpdMode(index: number, mode: "fixed" | "percent") {
    setPersonalCpdRows((current) => current.map((row, rowIndex) => {
      if (rowIndex !== index) return row;
      const defaultCpd = Number(rowValue(row, "position_default_cpd"));
      const fixedCpd = Number(rowValue(row, "cpd"));
      const currentPercent = Number(rowValue(row, "cpd_percent"));
      if (mode === "percent") {
        if (!Number.isFinite(defaultCpd) || defaultCpd <= 0) return row;
        const percent = boundedCpdPercent(Number.isFinite(currentPercent) && currentPercent > 0
          ? currentPercent
          : Number.isFinite(fixedCpd) && fixedCpd > 0 ? (fixedCpd / defaultCpd) * 100 : 100);
        const effective = defaultCpd * percent / 100;
        return { ...row, cpd_mode: "percent", cpd_percent: String(Math.round(percent)), cpd: displayCpd(effective), effective_cpd: displayCpd(effective) };
      }
      const percent = boundedCpdPercent(currentPercent);
      const effective = Number.isFinite(defaultCpd) && defaultCpd > 0 ? defaultCpd * percent / 100 : fixedCpd;
      return { ...row, cpd_mode: "fixed", cpd: displayCpd(effective), effective_cpd: displayCpd(effective) };
    }));
  }

  function updatePersonalCpdPercent(index: number, value: string) {
    const percent = boundedCpdPercent(value);
    setPersonalCpdRows((current) => current.map((row, rowIndex) => {
      if (rowIndex !== index) return row;
      const defaultCpd = Number(rowValue(row, "position_default_cpd"));
      const effective = Number.isFinite(defaultCpd) && defaultCpd > 0 ? defaultCpd * percent / 100 : Number.NaN;
      return { ...row, cpd_mode: "percent", cpd_percent: String(percent), cpd: displayCpd(effective), effective_cpd: displayCpd(effective) };
    }));
  }

  function restoreSelectedPersonalCpd() {
    const restorableKeys = new Set(personalCpdRows.flatMap((row) => {
      const positionDefaultCpd = Number(rowValue(row, "position_default_cpd"));
      return selectedPersonalCpdKeys.has(personalCpdStableKey(row)) && Number.isFinite(positionDefaultCpd) && positionDefaultCpd > 0
        ? [personalCpdStableKey(row)]
        : [];
    }));
    setPersonalCpdRows((current) => current.map((row) => {
      if (!restorableKeys.has(personalCpdStableKey(row))) return row;
      const positionDefaultCpd = Number(rowValue(row, "position_default_cpd"));
      const defaultValue = displayCpd(positionDefaultCpd);
      return { ...row, cpd_mode: "fixed", cpd: defaultValue, cpd_percent: "", effective_cpd: defaultValue };
    }));
    dispatchPersonalCpdSelection({ type: "replace", keys: [] });
    setPersonalCpdSelectionMode(false);
    onToast(restorableKeys.size ? `已恢复 ${restorableKeys.size} 条个人 CPD；点页面右上角“保存”后生效。` : "没有可恢复的个人 CPD。", restorableKeys.size ? "success" : "info");
  }

  function togglePersonalCpdNotes(entryKey: string) {
    setExpandedCpdNotes((current) => {
      const next = new Set(current);
      if (next.has(entryKey)) next.delete(entryKey);
      else next.add(entryKey);
      return next;
    });
  }

  return (
    <section className="page employee-page">
      <PageHeader
        icon={Users}
        page="employees"
        subtitle="在名册分配主岗位和支援岗位，个人日工作量可在「个人 CPD」调整。"
        secondaryActions={<>
          {(busy || isDirty) && <span className="editor-draft-status" role="status" title="保存范围包含人员名册与个人 CPD">{busy ? "正在同步" : "有未保存修改"}</span>}
          <IconButton
            icon={editMode ? CheckCircle2 : PencilSimple}
            label={editMode ? "完成编辑" : "编辑"}
            primary={!editMode && !isDirty && rows.length > 0}
            onClick={() => {
              if (!editMode) { setEditMode(true); return; }
              if (isDirty) { onToast("有未保存修改，请先保存或还原草稿再退出编辑。", "info"); return; }
              setEditMode(false);
            }}
          />
          <IconButton icon={RotateCcw} label="还原草稿" onClick={discardChanges} disabled={busy || !isDirty} disabledReason={busy ? "正在同步人员" : "没有未保存修改"} />
        </>}
        primaryAction={<IconButton icon={Save} label="保存" onClick={save} disabled={busy || editingUnavailable || !isDirty} disabledReason={editingUnavailable ? "请先重新读取人员与个人 CPD" : busy ? "正在保存人员" : "没有未保存修改"} primary={isDirty} />}
      />
      {operationFeedback && (
        <div className={`operation-feedback employee-operation-feedback ${operationFeedback.tone}`} role={operationFeedback.tone === "error" ? "alert" : "status"} aria-live={operationFeedback.tone === "error" ? "assertive" : "polite"} aria-atomic="true">
          {operationFeedback.tone === "success" ? <CheckCircle2 size={17} /> : <CircleAlert size={17} />}
          <div>
            <strong>{operationFeedback.title}</strong>
            <span>{operationFeedback.detail}</span>
          </div>
          {operationFeedback.tone === "error" && operationFeedback.onAction && <button type="button" className="mini-link-button" onClick={operationFeedback.onAction} disabled={busy}>{operationFeedback.actionLabel || "重试"}</button>}
        </div>
      )}
      <div className="employee-workbench-toolbar">
        <div className="employee-view-tabs" role="tablist" aria-label="人员工作区视图">
          <button ref={(element) => { employeeTabRefs.current.roster = element; }} id="employee-roster-tab" type="button" role="tab" tabIndex={employeeView === "roster" ? 0 : -1} aria-selected={employeeView === "roster"} aria-controls="employee-roster-view" className={employeeView === "roster" ? "active" : ""} onClick={() => activateEmployeeView("roster")} onKeyDown={handleEmployeeTabsKeyDown}>
            {employeeView === "roster" && <motion.span layoutId="employee-view-tab-indicator" className="employee-view-tab-indicator" transition={employeeTabIndicatorTransition} />}
            <span className="employee-view-tab-copy">人员名册</span>
          </button>
          <button ref={(element) => { employeeTabRefs.current.cpd = element; }} id="employee-cpd-tab" type="button" role="tab" tabIndex={employeeView === "cpd" ? 0 : -1} aria-selected={employeeView === "cpd"} aria-controls="employee-cpd-view" className={employeeView === "cpd" ? "active" : ""} onClick={() => activateEmployeeView("cpd")} onKeyDown={handleEmployeeTabsKeyDown}>
            {employeeView === "cpd" && <motion.span layoutId="employee-view-tab-indicator" className="employee-view-tab-indicator" transition={employeeTabIndicatorTransition} />}
            <span className="employee-view-tab-copy">个人 CPD</span>
          </button>
        </div>
        <div className="employee-search-control">
          <Search size={16} aria-hidden="true" />
          <input
            value={employeeSearch}
            onChange={(event) => setEmployeeSearch(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape" && employeeSearch) {
                event.preventDefault();
                setEmployeeSearch("");
              }
            }}
            placeholder="搜索姓名、花名或工号"
            aria-label="筛选人员：姓名、花名或工号"
            aria-describedby={searchResultId}
          />
          {employeeSearch && <button type="button" className="employee-search-clear" aria-label="清空人员搜索" title="清空搜索" onClick={() => setEmployeeSearch("")}><X size={15} /></button>}
        </div>
        {employeeView === "roster" && <label className="employee-status-filter"><span>人员范围</span><GlassSelect className="employee-status-select" value={employeeStatusFilter} options={[{ value: "all", label: "全部人员" }, { value: "working", label: "在职" }, { value: "departed", label: "已标记离职" }]} ariaLabel="按在职或离职筛选人员" onChange={setEmployeeStatusFilter} allowEmpty={false} /></label>}
        {employeeView === "roster" && <span id={searchResultId} className="employee-workbench-count" role="status" aria-live="polite">共 {rows.length} 人</span>}
        <div className="employee-roster-actions">
            <AnimatePresence initial={false}>
              {employeeView === "roster" && selectedEmployeeRows.length > 0 && (
                <motion.div
                  className="employee-selection-actions"
                  initial={{ opacity: 0, x: 6, scale: 0.985 }}
                  animate={{ opacity: 1, x: 0, scale: 1 }}
                  exit={{ opacity: 0, x: 6, scale: 0.985 }}
                  transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
                >
                  <span>已选 <strong>{selectedEmployeeRows.length}</strong> 条</span>
                  <button type="button" onClick={() => void deleteRows(selectedEmployeeRows)} disabled={busy}>
                    <Trash2 size={15} />删除所选
                  </button>
                </motion.div>
              )}
            </AnimatePresence>
        {employeeView === "roster" && (
          <>
            <IconButton icon={FileOutput} label="下载模板" onClick={downloadTemplate} disabled={busy} disabledReason="正在生成模板" />
            <ImportButton
              importType="employee"
              cycleId={currentCycleId}
              beforeImport={prepareImport}
              active={isActive}
              onStatusChange={handleImportStatus}
              onImported={(msg) => {
                setImportStatus("idle");
                onEmployeeImported?.();
                onToast(msg);
                refreshRows("刷新人员");
              }}
              onError={(message, tone) => {
                setImportStatus("idle");
                onToast(message, tone);
              }}
            />
            <IconButton icon={Sparkles} label="新增人员" primary={!rows.length && !isDirty} onClick={() => {
              const draft = { ...newRow(columns), [DRAFT_ENTRY_MOTION]: "enter" };
              requestDraftFocus(draft);
              setEditMode(true);
              setEmployeeView("roster");
              setEmployeeSearch("");
              setEmployeeStatusFilter("all");
              setRows((current) => appendDraftRow(current, draft, EMPLOYEE_DRAFT_KEYS));
            }} disabled={busy || editingUnavailable} disabledReason={busy ? "正在同步人员" : "请先重新读取人员与个人 CPD"} />
          </>
        )}
        </div>
      </div>
      <div className="employee-workbench">
        <AnimatePresence mode="wait" initial={false} custom={employeeViewDirection}>
        {employeeView === "roster" && (
        <motion.div key="roster" id="employee-roster-view" role="tabpanel" aria-labelledby="employee-roster-tab" className="employee-section employee-section-people" custom={employeeViewDirection} variants={employeeSurfaceVariants} initial="enter" animate="active" exit="exit" transition={employeeSurfaceTransition}>
          <div className="employee-table-surface">
          <EditableGrid
            columns={columns}
            shellClassName="people-data-table"
            getColumnClassName={(column) => `employee-column-${column.key}`}
            rows={rows}
            setRows={setRows}
          editingEnabled={editMode}
            filterRows={employeeSearchFilter}
            resultFeedbackKey={`${employeeSearch}-${employeeStatusFilter}`}
            filteredEmptyLabel="没有匹配的人员；清空搜索后可恢复全部人员。"
            animateRowLayout
            getRowKey={(row, index) => employeeRowKey(row) || `employee:${index}`}
            getRowClassName={(row) => [
              rowValue(row, DRAFT_ENTRY_MOTION) === "enter" && "draft-row-enter",
              departingEmployeeKeys.has(employeeRowKey(row)) && "employee-row-departure-reordered",
            ].filter(Boolean).join(" ")}
            onSortStateChange={setEmployeeSortState}
            renderEditor={renderEmployeeEditor}
            renderCell={renderEmployeeCell}
            loading={!rowsLoaded && busy}
            loadingLabel="正在读取人员"
            errorMessage={loadError}
            onRetry={() => refreshRows("重新读取人员")}
            emptyLabel="尚未维护人员，可新增人员或从 Excel 导入。"
            selection={{
              getRowKey: (row, index) => `employee:${rowValue(row, "id") || rowValue(row, "employee_code") || index}`,
              onDeleteSelected: deleteRows,
              onSelectionChange: setSelectedEmployeeRows,
              hideToolbar: true,
              allowContextDelete: false,
            }}
          />
          </div>
        </motion.div>
        )}
        {employeeView === "cpd" && (
        <motion.div key="cpd" id="employee-cpd-view" role="tabpanel" aria-labelledby="employee-cpd-tab" className="employee-section employee-section-personal-cpd" custom={employeeViewDirection} variants={employeeSurfaceVariants} initial="enter" animate="active" exit="exit" transition={employeeSurfaceTransition}>
          <Panel
          title="个人 CPD"
          titleHint={<InfoTip label="岗位默认 CPD">{personalCpdDefaultSummary.length ? (
            <span className="personal-cpd-default-tip">
              岗位默认 CPD：{personalCpdDefaultSummary.map(({ positionName, defaultCpd }, index) => (
                <span className="personal-cpd-default-tip-item" key={positionName}>{index > 0 && "；"}{positionName} <strong>{displayCpd(defaultCpd)}</strong></span>
              ))}。选择百分比时，CPD 会跟着岗位默认值自动换算。
            </span>
          ) : "暂未设置岗位默认 CPD。"}</InfoTip>}
          description="每个人在不同岗位每天能处理的工作量；改完点右上角“保存”。"
          icon={Gauge}
          className="personal-cpd-panel"
          actions={
            <div className="personal-cpd-toolbar">
              <AnimatePresence initial={false} mode="wait">
                {personalCpdSelectionMode ? (
                  <motion.div
                    key="selection-actions"
                    className="personal-cpd-selection-actions"
                    initial={{ opacity: 0, y: -3 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -3 }}
                    transition={notesTransition}
                  >
                    <span>已选 <strong>{selectedPersonalCpdKeys.size}</strong> 条</span>
                    <button type="button" onClick={() => dispatchPersonalCpdSelection({ type: "replace", keys: allVisiblePersonalCpdSelected ? [] : visiblePersonalCpdKeys })}>
                      <CheckSquare size={15} />{allVisiblePersonalCpdSelected ? "取消全选" : "全选当前结果"}
                    </button>
                    <button type="button" className="personal-cpd-restore-button" onClick={restoreSelectedPersonalCpd} disabled={selectedPersonalCpdKeys.size === 0}>
                      <RotateCcw size={15} />恢复默认
                    </button>
                    <button type="button" onClick={() => { dispatchPersonalCpdSelection({ type: "replace", keys: [] }); setPersonalCpdSelectionMode(false); }}>取消</button>
                  </motion.div>
                ) : (
                  <motion.div key="count" className="personal-cpd-toolbar-default" initial={{ opacity: 0, y: 3 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 3 }} transition={notesTransition}>
                    <span className="personal-cpd-count" role="status" aria-live="polite" aria-atomic="true">
                      显示 {visiblePersonalCpdGroups.length} / {personalCpdGroups.length} 位人员
                    </span>
                    <button type="button" className="personal-cpd-selection-trigger" onClick={() => setPersonalCpdSelectionMode(true)}>
                      <CheckSquare size={15} />多选恢复默认
                    </button>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          }
        >
          {loadError && (
            <div className="personal-cpd-load-error" role="alert">
              <span>{loadError}</span>
              <button type="button" onClick={() => refreshRows("重新读取人员")}>重新读取</button>
            </div>
          )}
          {!rowsLoaded && busy ? (
            <div className="quiet-empty" role="status" aria-live="polite">正在读取个人 CPD</div>
          ) : loadError && personalCpdRows.length === 0 ? null : visiblePersonalCpdGroups.length ? (
            <div className={`personal-cpd-groups${personalCpdSelectionMode ? " personal-cpd-selecting" : ""}`}>
              {visiblePersonalCpdGroups.map((group) => {
                const employeeDisplayName = group.employeeName || group.alias || group.employeeCode || "未匹配员工";
                return (
                <section className="personal-cpd-group" key={group.key} aria-label={`${group.employeeCode || "未匹配工号"} 的个人 CPD`}>
                  <div className="personal-cpd-identity">
                    <strong title={employeeDisplayName}>{employeeDisplayName}</strong>
                    <span>{group.employeeCode || "缺少工号，未与其他人员合并"}</span>
                    {group.alias && <small>花名：{group.alias}</small>}
                  </div>
                  <div className="personal-cpd-position-list">
                    {group.entries.map(({ row, index }) => {
                      const entryKey = `${group.key}:${rowValue(row, "position_name")}:${index}`;
                      const notesId = `personal-cpd-notes-${index}`;
                      const notesExpanded = expandedCpdNotes.has(entryKey);
                      const positionName = rowValue(row, "position_name") || "未设置岗位";
                      const cpdMode = rowValue(row, "cpd_mode") === "percent" ? "percent" : "fixed";
                      const positionDefaultCpd = Number(rowValue(row, "position_default_cpd"));
                      const hasPositionDefault = Number.isFinite(positionDefaultCpd) && positionDefaultCpd > 0;
                      const cpdPercent = boundedCpdPercent(rowValue(row, "cpd_percent"));
                      const effectiveCpd = cpdMode === "percent" && hasPositionDefault
                        ? positionDefaultCpd * cpdPercent / 100
                        : Number(rowValue(row, "cpd"));
                      const sliderTone = cpdSliderTone(cpdPercent);
                      const selectionKey = personalCpdStableKey(row);
                      const isSelected = selectedPersonalCpdKeys.has(selectionKey);
                      return (
                        <div className={`personal-cpd-position${isSelected ? " personal-cpd-position-selected" : ""}`} key={entryKey} data-personal-cpd-selection-key={selectionKey}>
                          <div className="personal-cpd-position-main">
                            <div className="personal-cpd-position-label">
                              <AnimatePresence initial={false}>
                                {personalCpdSelectionMode && (
                                  <motion.label
                                    className="personal-cpd-row-selection"
                                    initial={{ opacity: 0, width: 0, marginRight: 0, x: -7, scale: 0.86 }}
                                    animate={{ opacity: 1, width: 18, marginRight: 7, x: 0, scale: 1 }}
                                    exit={{ opacity: 0, width: 0, marginRight: 0, x: -7, scale: 0.86 }}
                                    transition={{ type: "spring", duration: 0.2, bounce: 0 }}
                                  >
                                    <input
                                      type="checkbox"
                                      checked={isSelected}
                                      readOnly
                                      style={{ appearance: "none", WebkitAppearance: "none" }}
                                      aria-label={`选择 ${group.employeeName || group.employeeCode} 的 ${positionName}，恢复为岗位默认 CPD`}
                                      onPointerDown={(event) => beginPersonalCpdSelectionGesture(event, selectionKey)}
                                      onClick={(event) => event.preventDefault()}
                                      onKeyDown={(event) => {
                                        if (event.key !== " ") return;
                                        event.preventDefault();
                                        dispatchPersonalCpdSelection({ type: "keyboard-toggle", key: selectionKey });
                                      }}
                                    />
                                    <span className="personal-cpd-row-selection-box" aria-hidden="true">
                                      <AnimatePresence initial={false}>
                                        {isSelected && <motion.span initial={{ opacity: 0, scale: 0.65 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0, scale: 0.65 }} transition={{ duration: 0.14, ease: [0.16, 1, 0.3, 1] }}><Check size={11} weight="bold" /></motion.span>}
                                      </AnimatePresence>
                                    </span>
                                  </motion.label>
                                )}
                              </AnimatePresence>
                              <strong title={positionName}>{positionName}</strong>
                            </div>
                            <div className="personal-cpd-config">
                              <div className="personal-cpd-mode" role="group" aria-label={`${group.employeeName || group.employeeCode}，${positionName}的个人 CPD 设置方式`}>
                                <button type="button" className={cpdMode === "fixed" ? "active" : ""} aria-pressed={cpdMode === "fixed"} onClick={() => updatePersonalCpdMode(index, "fixed")}>
                                  {cpdMode === "fixed" && <motion.span layoutId={`cpd-mode-${entryKey}`} transition={{ type: "spring", duration: 0.24, bounce: 0 }} />}
                                  <b>固定值</b>
                                </button>
                                <button type="button" className={cpdMode === "percent" ? "active" : ""} aria-pressed={cpdMode === "percent"} disabled={!hasPositionDefault} title={hasPositionDefault ? "按岗位默认 CPD 的百分比设置" : "请先在岗位配置中维护默认 CPD"} onClick={() => updatePersonalCpdMode(index, "percent")}>
                                  {cpdMode === "percent" && <motion.span layoutId={`cpd-mode-${entryKey}`} transition={{ type: "spring", duration: 0.24, bounce: 0 }} />}
                                  <b>岗位默认百分比</b>
                                </button>
                              </div>
                              <div className="personal-cpd-control-stage">
                                <AnimatePresence initial={false} mode="wait" custom={cpdMode === "percent" ? 1 : -1}>
                                  {cpdMode === "fixed" ? (
                                    <motion.label key="fixed" className="personal-cpd-fixed-value" custom={-1} variants={personalCpdControlVariants} initial="initial" animate="animate" exit="exit" transition={notesTransition}>
                                      <span>固定 CPD</span>
                                      <NumericInput
                                        min={1}
                                        step={1}
                                        value={rowValue(row, "cpd") ? displayCpd(Number(rowValue(row, "cpd"))) : ""}
                                        aria-label={`${group.employeeName || group.employeeCode}，${positionName}的固定个人 CPD`}
                                        onValueChange={(value) => {
                                          const numeric = Number(value);
                                          const integerValue = Number.isFinite(numeric) && numeric > 0 ? String(Math.max(1, Math.round(numeric))) : value;
                                          updatePersonalCpdRow(index, "cpd", integerValue);
                                          updatePersonalCpdRow(index, "effective_cpd", integerValue);
                                        }}
                                      />
                                    </motion.label>
                                  ) : (
                                    <motion.div key="percent" className="personal-cpd-percent-value" custom={1} variants={personalCpdControlVariants} initial="initial" animate="animate" exit="exit" transition={notesTransition}>
                                      <div><span>按岗位默认值</span><output>{cpdPercent}%</output></div>
                                      <PersonalCpdPercentSlider value={cpdPercent} tone={sliderTone} ariaLabel={`${group.employeeName || group.employeeCode}，${positionName}的岗位默认 CPD 百分比`} onValueChange={(value) => updatePersonalCpdPercent(index, value)} />
                                      <div className="personal-cpd-effective"><span>现在的 CPD</span><strong>{displayCpd(effectiveCpd)}</strong></div>
                                    </motion.div>
                                  )}
                                </AnimatePresence>
                              </div>
                            </div>
                            <button
                              type="button"
                              className="personal-cpd-notes-toggle"
                              aria-expanded={notesExpanded}
                              aria-controls={notesId}
                              onClick={() => togglePersonalCpdNotes(entryKey)}
                            >
                              {notesExpanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                              {notesExpanded ? "收起备注" : rowValue(row, "notes") ? "查看备注" : "添加备注"}
                            </button>
                          </div>
                          <AnimatePresence initial={false}>
                            {notesExpanded && (
                              <motion.div
                                className="personal-cpd-notes-motion"
                                initial={{ height: 0, opacity: 0, y: 4 }}
                                animate={{ height: "auto", opacity: 1, y: 0 }}
                                exit={{ height: 0, opacity: 0, y: 4 }}
                                transition={notesTransition}
                              >
                                <label id={notesId} className="personal-cpd-notes">
                                  <span>备注</span>
                                  <textarea
                                    value={rowValue(row, "notes")}
                                    aria-label={`${group.employeeName || group.employeeCode}，${positionName}的备注`}
                                    rows={2}
                                    onChange={(event) => updatePersonalCpdRow(index, "notes", event.target.value)}
                                  />
                                </label>
                              </motion.div>
                            )}
                          </AnimatePresence>
                        </div>
                      );
                    })}
                  </div>
                </section>
                );
              })}
            </div>
          ) : (
            <div className="quiet-empty">{personalCpdRows.length ? "没有匹配的个人 CPD；清空搜索后可恢复。" : "尚无个人 CPD；请先维护人员及其岗位。"}</div>
          )}
          </Panel>
        </motion.div>
        )}
        </AnimatePresence>
      </div>
      <BusyOverlay show={busy || importBusy} label={importStatus === "validating" ? "正在预检人员导入" : importStatus === "committing" ? "正在提交人员导入" : "同步人员"} active={isActive} />
      <UndoDeletionToasts pending={deletions.pending} onUndo={deletions.undo} />
    </section>
  );
}
