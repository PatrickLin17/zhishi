import { Briefcase as BriefcaseBusiness, CalendarBlank as CalendarDays, ListChecks, ArrowCounterClockwise as RotateCcw, FloppyDisk as Save, PencilSimple, CheckCircle as CheckCircle2, Sparkle as Sparkles, Trash as Trash2 } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { scheduler } from "../api";
import { commitViewData, useActiveRequestGate } from "../navigationLifecycle";
import { DRAFT_ENTRY_MOTION, POSITION_DRAFT_KEYS, POSITION_DRAFT_STATE, SHIFT_DRAFT_FADE_MS, SHIFT_DRAFT_KEY, SHIFT_DRAFT_KEYS, SHIFT_DRAFT_STATE, positionColumns, shiftColumns, staffingColumns } from "../constants";
import { useDirtyRegistration, useLeaveGuard } from "../contexts";
import type { AnyRow, ColumnDef, Notify } from "../types";
import { ImportButton } from "../components/controls/ImportButton";
import { IconButton } from "../components/controls/IconButton";
import { BooleanSwitch } from "../components/controls/BooleanSwitch";
import { NumericInput } from "../components/controls/NumericInput";
import { TimeSelect } from "../components/controls/TimeSelect";
import { BusyOverlay } from "../components/feedback/BusyOverlay";
import { UndoDeletionToasts } from "../components/feedback/UndoDeletionToasts";
import { PageHeader } from "../components/layout/PageHeader";
import { useDraftFocus } from "../hooks/useDraftFocus";
import { Panel } from "../components/layout/Panel";
import { HolidayRulesPanel, type HolidayRulesHandle } from "../components/position/HolidayRulesPanel";
import { EditableGrid } from "../components/tables/EditableGrid";
import { useDeferredDeletions } from "../hooks/useDeferredDeletions";
import { failureMessage, notifyFailure } from "../utils/errors";
import { activePositionOptions, appendDraftRow, booleanLabel, copyRows, isBlankDraftRow, newRow, pruneBlankDraftRows, restoreRows, rowValue, separateRows, truthyCell, withPositionOptions } from "../utils/rows";
import { derivedStaffingRows, mergeStaffingEdits, mergeStaffingRowsForShifts, newShiftRow, shiftDisplayName, shiftIdentity, staffingIdentity, staffingRowsForSave } from "../utils/schedule";
import { isValidNonNegativeIntegerInput, isValidPositiveDecimalInput, issuesForRow, positionManagementIssues } from "../utils/positionManagement";

type PositionBaseline = {
  positions: AnyRow[];
  shifts: AnyRow[];
  staffingRows: AnyRow[];
  snapshot: string;
};

export const POSITION_EDITOR_DIRTY_ID = "position-editor";
const DELETE_ROW_EXIT_MS = 140;
const STAFFING_TRANSITION_MS = 700;
const RETURN_DRAFT_PULSE_MS = 1800;

type StaffingTransition = {
  identity: string;
  tone: "enabled" | "disabled";
};

type ShiftTimePreview = {
  start_time: string;
  end_time: string;
  paid_hours: number | string;
  inference: "applied" | "ambiguous" | "unrecognized" | "preserved";
  message: string;
  valid_hours: boolean;
};

function persistedRow(row: AnyRow, booleanKeys: string[] = []): AnyRow {
  return Object.fromEntries(
    Object.entries(row)
      .filter(([key]) => !key.startsWith("__"))
      .map(([key, value]) => [key, booleanKeys.includes(key) ? booleanLabel(rowValue(row, key)) : value === undefined || value === null ? "" : String(value)]),
  );
}

function positionSnapshot(positions: AnyRow[], shifts: AnyRow[], staffingRows: AnyRow[]): string {
  return JSON.stringify({
    positions: pruneBlankDraftRows(positions, POSITION_DRAFT_KEYS).map((row) => persistedRow(row, ["use_forecast_capacity", "is_active"])),
    shifts: pruneBlankDraftRows(shifts, SHIFT_DRAFT_KEYS).map((row) => persistedRow(row, ["is_night", "is_work_shift"])),
    staffing: derivedStaffingRows(staffingRows, shifts)
      .map((row) => ({
        position_name: rowValue(row, "position_name"),
        shift_id: rowValue(row, "shift_id"),
        shift_draft_key: rowValue(row, SHIFT_DRAFT_KEY),
        minimum_staff: rowValue(row, "minimum_staff"),
        maximum_staff: rowValue(row, "maximum_staff"),
        is_active: booleanLabel(rowValue(row, "is_active")),
      }))
      .filter((row) => row.position_name && (row.shift_id || row.shift_draft_key)),
  });
}

type RowIdentity = (row: AnyRow) => string;

function positionIdentity(row: AnyRow): string {
  return rowValue(row, "position_name").trim();
}

function staffingShiftIdentity(row: AnyRow): string {
  const shiftId = rowValue(row, "shift_id");
  if (shiftId) return `id:${shiftId}`;
  const draftKey = rowValue(row, SHIFT_DRAFT_KEY);
  return draftKey ? `draft:${draftKey}` : "";
}

function persistedCellValue(row: AnyRow, column: ColumnDef): string {
  return column.type === "boolean" ? booleanLabel(rowValue(row, column.key)) : rowValue(row, column.key);
}

function hasUnsavedPersistedCell(
  row: AnyRow,
  column: ColumnDef,
  baselineRows: AnyRow[],
  identity: RowIdentity,
  draftKeys?: string[],
): boolean {
  if (column.readOnly || (draftKeys && isBlankDraftRow(row, draftKeys))) return false;
  const rowKey = identity(row);
  if (!rowKey) return false;
  const currentValue = persistedCellValue(row, column);
  const baselineRow = baselineRows.find((candidate) => identity(candidate) === rowKey);
  return baselineRow
    ? currentValue !== persistedCellValue(baselineRow, column)
    : currentValue !== "";
}


export function PositionCpdPage({ onToast, onDraftDirtyChange, isActive = true, positionImportRevision = 0 }: { onToast: Notify; onDraftDirtyChange?: (dirty: boolean) => void; isActive?: boolean; positionImportRevision?: number }) {
  const [positions, setPositions] = useState<AnyRow[]>([]);
  const [shifts, setShifts] = useState<AnyRow[]>([]);
  const [staffingRows, setStaffingRows] = useState<AnyRow[]>([]);
  const [rowsLoaded, setRowsLoaded] = useState(false);
  const [editMode, setEditMode] = useState(false);
  const { requestDraftFocus, draftField } = useDraftFocus();
  const [loadError, setLoadError] = useState("");
  const [staffingPositionFilter, setStaffingPositionFilter] = useState("all");
  const [selectedPositionRows, setSelectedPositionRows] = useState<AnyRow[]>([]);
  const [selectedShiftRows, setSelectedShiftRows] = useState<AnyRow[]>([]);
  const [removingPositionRows, setRemovingPositionRows] = useState<AnyRow[]>([]);
  const [removingShiftRows, setRemovingShiftRows] = useState<AnyRow[]>([]);
  const [staffingTransition, setStaffingTransition] = useState<StaffingTransition | null>(null);
  const [staffingSortResetKey, setStaffingSortResetKey] = useState(0);
  const [returnDraftPulseActive, setReturnDraftPulseActive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [holidayDirty, setHolidayDirty] = useState(false);
  const holidayRef = useRef<HolidayRulesHandle | null>(null);
  const [inputNotices, setInputNotices] = useState<Record<string, string>>({});
  const shiftPreviewGeneration = useRef(new Map<string, number>());
  const positionDraftCleanupTimer = useRef<number | null>(null);
  const shiftDraftCleanupTimer = useRef<number | null>(null);
  const positionDeletionTimer = useRef<number | null>(null);
  const shiftDeletionTimer = useRef<number | null>(null);
  const staffingTransitionTimer = useRef<number | null>(null);
  const returnDraftPulseTimer = useRef<number | null>(null);
  const returnDraftPulseFrame = useRef<number | null>(null);
  const initialLoadStartedRef = useRef(false);
  const requestedImportRevisionRef = useRef(positionImportRevision);
  const { begin: beginDataRequest, isCurrent: isDataRequestCurrent } = useActiveRequestGate(isActive);
  const wasActiveRef = useRef(isActive);
  const positionsRef = useRef(positions);
  const shiftsRef = useRef(shifts);
  const staffingRowsRef = useRef(staffingRows);
  const deletions = useDeferredDeletions(onToast, isActive);
  const { confirmLeave } = useLeaveGuard();
  positionsRef.current = positions;
  shiftsRef.current = shifts;
  staffingRowsRef.current = staffingRows;
  const baselineRef = useRef<PositionBaseline>({ positions: [], shifts: [], staffingRows: [], snapshot: positionSnapshot([], [], []) });
  const isDirty = rowsLoaded && positionSnapshot(positions, shifts, staffingRows) !== baselineRef.current.snapshot;
  const pageDirty = isDirty || holidayDirty;
  const editingUnavailable = !rowsLoaded && Boolean(loadError);
  const draftActionDisabled = busy || editingUnavailable || !pageDirty;
  const saveDisabledReason = editingUnavailable
    ? "请先重新读取岗位配置"
    : busy
      ? "正在保存岗位管理"
      : "暂无未保存修改";
  const restoreDisabledReason = editingUnavailable
    ? "请先重新读取岗位配置"
    : busy
      ? "正在同步岗位管理"
      : "没有可还原的草稿";
  const cancelRowDeletionAnimations = useCallback(() => {
    if (positionDeletionTimer.current !== null) {
      window.clearTimeout(positionDeletionTimer.current);
      positionDeletionTimer.current = null;
    }
    if (shiftDeletionTimer.current !== null) {
      window.clearTimeout(shiftDeletionTimer.current);
      shiftDeletionTimer.current = null;
    }
    setRemovingPositionRows([]);
    setRemovingShiftRows([]);
  }, []);
  const discardChanges = useCallback(() => {
    const baseline = baselineRef.current;
    if (positionDraftCleanupTimer.current) {
      window.clearTimeout(positionDraftCleanupTimer.current);
      positionDraftCleanupTimer.current = null;
    }
    if (shiftDraftCleanupTimer.current) {
      window.clearTimeout(shiftDraftCleanupTimer.current);
      shiftDraftCleanupTimer.current = null;
    }
    cancelRowDeletionAnimations();
    if (staffingTransitionTimer.current !== null) {
      window.clearTimeout(staffingTransitionTimer.current);
      staffingTransitionTimer.current = null;
    }
    setStaffingTransition(null);
    deletions.cancelAll();
    holidayRef.current?.discard();
    setPositions(copyRows(baseline.positions));
    setShifts(copyRows(baseline.shifts));
    setStaffingRows(copyRows(baseline.staffingRows));
    setInputNotices({});
    shiftPreviewGeneration.current.clear();
  }, [cancelRowDeletionAnimations, deletions.cancelAll]);
  useDirtyRegistration(POSITION_EDITOR_DIRTY_ID, "基础配置编辑", pageDirty, discardChanges);
  useEffect(() => {
    onDraftDirtyChange?.(pageDirty);
  }, [pageDirty, onDraftDirtyChange]);
  useEffect(() => {
    const returnedWithDraft = !wasActiveRef.current && isActive && isDirty;
    wasActiveRef.current = isActive;
    if (!returnedWithDraft) return;
    if (returnDraftPulseTimer.current !== null) window.clearTimeout(returnDraftPulseTimer.current);
    if (returnDraftPulseFrame.current !== null) window.cancelAnimationFrame(returnDraftPulseFrame.current);
    setReturnDraftPulseActive(false);
    returnDraftPulseFrame.current = window.requestAnimationFrame(() => {
      setReturnDraftPulseActive(true);
      returnDraftPulseFrame.current = null;
    });
    returnDraftPulseTimer.current = window.setTimeout(() => {
      setReturnDraftPulseActive(false);
      returnDraftPulseTimer.current = null;
    }, RETURN_DRAFT_PULSE_MS);
  }, [isActive, isDirty]);
  useEffect(() => {
    if (isDirty) return;
    if (returnDraftPulseTimer.current !== null) {
      window.clearTimeout(returnDraftPulseTimer.current);
      returnDraftPulseTimer.current = null;
    }
    if (returnDraftPulseFrame.current !== null) {
      window.cancelAnimationFrame(returnDraftPulseFrame.current);
      returnDraftPulseFrame.current = null;
    }
    setReturnDraftPulseActive(false);
  }, [isDirty]);
  const restoreDraft = useCallback(() => {
    discardChanges();
    onToast("已还原未保存的岗位草稿", "info");
  }, [discardChanges, onToast]);
  const positionOptions = useMemo(() => activePositionOptions(positions), [positions]);
  const shiftColumnsWithOptions = useMemo(
    () => withPositionOptions(shiftColumns, positionOptions, ["position_name"], "multi-select"),
    [positionOptions],
  );
  const visibleShiftColumns = useMemo(
    () => shiftColumnsWithOptions.filter((column) => column.key !== "shift_code" && column.key !== "notes"),
    [shiftColumnsWithOptions],
  );
  const syncedStaffingRows = useMemo(() => derivedStaffingRows(staffingRows, shifts), [staffingRows, shifts]);
  const validationIssues = useMemo(
    () => positionManagementIssues(positions, shifts, syncedStaffingRows),
    [positions, shifts, syncedStaffingRows],
  );
  const staffingPositionOptions = useMemo(() => {
    const counts = new Map<string, number>();
    syncedStaffingRows.forEach((row) => {
      const positionName = rowValue(row, "position_name").trim();
      if (positionName) counts.set(positionName, (counts.get(positionName) ?? 0) + 1);
    });
    return [...counts.entries()]
      .sort(([left], [right]) => left.localeCompare(right, "zh-CN", { numeric: true }))
      .map(([value, count]) => ({ value, label: value, count }));
  }, [syncedStaffingRows]);
  const visibleStaffingRows = useMemo(
    () => staffingPositionFilter === "all"
      ? syncedStaffingRows
      : syncedStaffingRows.filter((row) => rowValue(row, "position_name") === staffingPositionFilter),
    [staffingPositionFilter, syncedStaffingRows],
  );
  const visibleStaffingIssues = useMemo(
    () => positionManagementIssues([], [], visibleStaffingRows),
    [visibleStaffingRows],
  );
  useEffect(() => {
    if (staffingPositionFilter !== "all" && !staffingPositionOptions.some((option) => option.value === staffingPositionFilter)) {
      setStaffingPositionFilter("all");
    }
  }, [staffingPositionFilter, staffingPositionOptions]);
  const setVisibleStaffingRows = useCallback((rows: AnyRow[]) => {
    setStaffingRows((current) => mergeStaffingEdits(current, rows));
  }, []);
  const startStaffingTransition = useCallback((identity: string, tone: StaffingTransition["tone"]) => {
    if (staffingTransitionTimer.current !== null) window.clearTimeout(staffingTransitionTimer.current);
    setStaffingTransition({ identity, tone });
    setStaffingSortResetKey((current) => current + 1);
    staffingTransitionTimer.current = window.setTimeout(() => {
      setStaffingTransition(null);
      staffingTransitionTimer.current = null;
    }, STAFFING_TRANSITION_MS);
  }, []);
  const syncAffectedStaffingActivation = useCallback((nextPositions: AnyRow[], nextShifts: AnyRow[], matches: (row: AnyRow) => boolean) => {
    const positionEnabled = new Map(nextPositions.map((row) => [positionIdentity(row), truthyCell(rowValue(row, "is_active") || "是")]));
    const shiftEnabled = new Map(nextShifts.map((row) => [shiftIdentity(row), truthyCell(rowValue(row, "is_work_shift") || "是")]));
    setStaffingRows((current) => {
      let changed = false;
      const next = current.map((row) => {
        if (!matches(row)) return row;
        const positionIsEnabled = positionEnabled.get(rowValue(row, "position_name")) ?? true;
        const shiftIsEnabled = shiftEnabled.get(staffingShiftIdentity(row)) ?? true;
        const nextValue = positionIsEnabled && shiftIsEnabled ? "是" : "否";
        if (rowValue(row, "is_active") === nextValue) return row;
        changed = true;
        return { ...row, is_active: nextValue };
      });
      return changed ? next : current;
    });
    setStaffingSortResetKey((current) => current + 1);
  }, []);
  const settlePositionDraftRows = useCallback(() => {
    const shouldRemoveBlankDrafts = positionsRef.current.some((row) => (
      rowValue(row, POSITION_DRAFT_STATE) === "active" && isBlankDraftRow(row, POSITION_DRAFT_KEYS)
    ));
    setPositions((current) => {
      let changed = false;
      const next = current.map((row) => {
        if (rowValue(row, POSITION_DRAFT_STATE) !== "active") return row;
        changed = true;
        return {
          ...row,
          [POSITION_DRAFT_STATE]: isBlankDraftRow(row, POSITION_DRAFT_KEYS) ? "fading" : "settled",
        };
      });
      return changed ? next : current;
    });
    if (!shouldRemoveBlankDrafts) return;
    if (positionDraftCleanupTimer.current) window.clearTimeout(positionDraftCleanupTimer.current);
    positionDraftCleanupTimer.current = window.setTimeout(() => {
      setPositions((current) => current.filter((row) => (
        rowValue(row, POSITION_DRAFT_STATE) !== "fading" || !isBlankDraftRow(row, POSITION_DRAFT_KEYS)
      )));
      positionDraftCleanupTimer.current = null;
    }, SHIFT_DRAFT_FADE_MS);
  }, []);
  const settleShiftDraftRows = useCallback(() => {
    const shouldRemoveBlankDrafts = shiftsRef.current.some((row) => (
      rowValue(row, SHIFT_DRAFT_STATE) === "active" && isBlankDraftRow(row, SHIFT_DRAFT_KEYS)
    ));
    setShifts((current) => {
      let changed = false;
      const next = current.map((row) => {
        if (rowValue(row, SHIFT_DRAFT_STATE) !== "active") return row;
        changed = true;
        if (isBlankDraftRow(row, SHIFT_DRAFT_KEYS)) {
          return { ...row, [SHIFT_DRAFT_STATE]: "fading" };
        }
        return { ...row, [SHIFT_DRAFT_STATE]: "settled" };
      });
      return changed ? next : current;
    });
    if (!shouldRemoveBlankDrafts) return;
    if (shiftDraftCleanupTimer.current) window.clearTimeout(shiftDraftCleanupTimer.current);
    shiftDraftCleanupTimer.current = window.setTimeout(() => {
      setShifts((current) => current.filter((row) => rowValue(row, SHIFT_DRAFT_STATE) !== "fading" || !isBlankDraftRow(row, SHIFT_DRAFT_KEYS)));
      shiftDraftCleanupTimer.current = null;
    }, SHIFT_DRAFT_FADE_MS);
  }, []);

  const load = useCallback(async () => {
    if (!isActive) return false;
    const generation = beginDataRequest();
    setLoadError("");
    setBusy(true);
    try {
      const [positionRows, shiftRows, staffing] = await Promise.all([
        scheduler.get<AnyRow[]>("/positions"),
        scheduler.get<AnyRow[]>("/shifts"),
        scheduler.get<AnyRow[]>("/position-shift-staffing"),
      ]);
      const shiftTimePreviews = await Promise.all(shiftRows.map((row) => scheduler.post<ShiftTimePreview>("/shifts/time-preview", {
        name: rowValue(row, "name"),
        start_time: rowValue(row, "start_time"),
        end_time: rowValue(row, "end_time"),
        paid_hours: rowValue(row, "paid_hours"),
        allow_name_inference: false,
      }).catch(() => null)));
      const committed = await commitViewData("positionCpd", () => isDataRequestCurrent(generation), () => {
        const syncedStaffing = derivedStaffingRows(staffing, shiftRows);
        const nextPositions = copyRows(positionRows);
        const nextShifts = copyRows(shiftRows).map((row, index) => {
          const preview = shiftTimePreviews[index];
          const storedEnd = rowValue(row, "end_time").slice(0, 5);
          const needsConfirmation = Boolean(preview && preview.end_time !== storedEnd);
          return {
            ...row,
            __start_time_source: "persisted",
            __time_preview_state: !preview ? "error" : needsConfirmation ? "legacy-warning" : "ready",
            __time_preview_message: !preview
              ? "暂时无法确认这个旧班次的结束时间；重新读取成功前不会保存。"
              : needsConfirmation
              ? `当前保存的结束时间为 ${storedEnd || "空"}；按开始时间和工时保存后将变为 ${preview?.end_time}。请调整开始时间或工时以确认。`
              : "",
          };
        });
        const nextStaffingRows = copyRows(syncedStaffing);
        baselineRef.current = {
          positions: copyRows(nextPositions),
          shifts: copyRows(nextShifts),
          staffingRows: copyRows(nextStaffingRows),
          snapshot: positionSnapshot(nextPositions, nextShifts, nextStaffingRows),
        };
        setPositions(nextPositions);
        setShifts(nextShifts);
        setStaffingRows(nextStaffingRows);
        setRowsLoaded(true);
        setBusy(false);
      });
      if (!committed) initialLoadStartedRef.current = false;
      return committed;
    } catch (error) {
      if (isDataRequestCurrent(generation)) {
        setBusy(false);
        setLoadError(failureMessage("读取岗位配置", error));
        throw error;
      }
      initialLoadStartedRef.current = false;
      return false;
    }
  }, [beginDataRequest, isActive, isDataRequestCurrent]);

  const refreshData = useCallback((action = "刷新", requireGuard = false) => {
    if (requireGuard && !confirmLeave(action)) return;
    cancelRowDeletionAnimations();
    if (staffingTransitionTimer.current !== null) {
      window.clearTimeout(staffingTransitionTimer.current);
      staffingTransitionTimer.current = null;
    }
    setStaffingTransition(null);
    deletions.cancelAll();
    void load().catch((error) => notifyFailure(onToast, action, error));
  }, [cancelRowDeletionAnimations, confirmLeave, deletions.cancelAll, load, onToast]);

  const prepareImport = useCallback(async (action: string) => {
    if (!isDirty) return true;
    if (!confirmLeave(action)) return false;
    cancelRowDeletionAnimations();
    deletions.cancelAll();
    try {
      await load();
      return true;
    } catch (error) {
      notifyFailure(onToast, "放弃修改并重新读取岗位配置", error);
      return false;
    }
  }, [cancelRowDeletionAnimations, confirmLeave, deletions.cancelAll, isDirty, load, onToast]);

  useEffect(() => {
    if (!isActive || isDirty) return;
    if (initialLoadStartedRef.current && requestedImportRevisionRef.current === positionImportRevision) return;
    initialLoadStartedRef.current = true;
    requestedImportRevisionRef.current = positionImportRevision;
    refreshData("读取岗位");
  }, [isActive, isDirty, positionImportRevision, refreshData]);

  useEffect(() => {
    setStaffingRows((current) => mergeStaffingRowsForShifts(current, shifts));
  }, [shifts]);

  useEffect(() => () => {
    if (positionDraftCleanupTimer.current) window.clearTimeout(positionDraftCleanupTimer.current);
    if (shiftDraftCleanupTimer.current) window.clearTimeout(shiftDraftCleanupTimer.current);
    if (positionDeletionTimer.current !== null) window.clearTimeout(positionDeletionTimer.current);
    if (shiftDeletionTimer.current !== null) window.clearTimeout(shiftDeletionTimer.current);
    if (staffingTransitionTimer.current !== null) window.clearTimeout(staffingTransitionTimer.current);
    if (returnDraftPulseTimer.current !== null) window.clearTimeout(returnDraftPulseTimer.current);
    if (returnDraftPulseFrame.current !== null) window.cancelAnimationFrame(returnDraftPulseFrame.current);
  }, []);

  useEffect(() => {
    if (!isActive) return;
    const closeDraftOnOutsidePointer = (event: PointerEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target?.closest(".position-cpd-page")) return;
      if (target.closest(".position-draft-row") || target.closest(".shift-draft-row") || target.closest(".glass-select-menu")) return;
      settlePositionDraftRows();
      settleShiftDraftRows();
    };
    window.addEventListener("pointerdown", closeDraftOnOutsidePointer);
    return () => window.removeEventListener("pointerdown", closeDraftOnOutsidePointer);
  }, [isActive, settlePositionDraftRows, settleShiftDraftRows]);

  const setInputNotice = useCallback((key: string, message = "") => {
    setInputNotices((current) => {
      if (current[key] === message) return current;
      const next = { ...current };
      if (message) next[key] = message;
      else delete next[key];
      return next;
    });
  }, []);

  const previewShiftTime = useCallback((rowIndex: number, patch: AnyRow, allowNameInference = false) => {
    const currentRow = shiftsRef.current[rowIndex];
    if (!currentRow) return;
    const nextRow = { ...currentRow, ...patch };
    const rowKey = shiftIdentity(nextRow) || `row:${rowIndex}`;
    const generation = (shiftPreviewGeneration.current.get(rowKey) ?? 0) + 1;
    shiftPreviewGeneration.current.set(rowKey, generation);
    setShifts((current) => current.map((row, index) => index === rowIndex ? {
      ...row,
      ...patch,
      __time_preview_state: "loading",
      __time_preview_message: "",
    } : row));
    void scheduler.post<ShiftTimePreview>("/shifts/time-preview", {
      name: rowValue(nextRow, "name"),
      start_time: rowValue(nextRow, "start_time"),
      end_time: rowValue(nextRow, "end_time"),
      paid_hours: rowValue(nextRow, "paid_hours"),
      allow_name_inference: allowNameInference,
    }).then((preview) => {
      if (shiftPreviewGeneration.current.get(rowKey) !== generation) return;
      setShifts((current) => current.map((row) => shiftIdentity(row) === rowKey ? {
        ...row,
        start_time: preview.start_time,
        end_time: preview.end_time,
        paid_hours: preview.paid_hours,
        __time_preview_state: "ready",
        __time_preview_message: preview.inference === "applied" ? "" : preview.message,
        __start_time_source: allowNameInference && preview.inference === "applied" ? "name" : rowValue(row, "__start_time_source") || "user",
      } : row));
    }).catch(() => {
      if (shiftPreviewGeneration.current.get(rowKey) !== generation) return;
      setShifts((current) => current.map((row) => shiftIdentity(row) === rowKey ? {
        ...row,
        __time_preview_state: "error",
        __time_preview_message: "结束时间暂时无法预览；请重试，保存前不会提交不确定结果。",
      } : row));
    });
  }, []);

  const rejectNumericPaste = useCallback((
    event: React.ClipboardEvent<HTMLInputElement>,
    key: string,
    valid: (value: string) => boolean,
    message: string,
  ) => {
    const value = event.clipboardData.getData("text").trim();
    if (valid(value)) {
      setInputNotice(key);
      return;
    }
    event.preventDefault();
    setInputNotice(key, message);
  }, [setInputNotice]);

  const rejectNumericKey = useCallback((
    event: React.KeyboardEvent<HTMLInputElement>,
    key: string,
    integer: boolean,
  ) => {
    if (["e", "E", "+", "-"].includes(event.key) || (integer && event.key === ".")) {
      event.preventDefault();
      setInputNotice(key, integer ? "只能填写非负整数" : "只能填写大于 0 的数字");
    }
  }, [setInputNotice]);

  async function save() {
    const holidayIssue = holidayRef.current?.validate() ?? "";
    if (holidayIssue) {
      onToast(`日期规则还有 ${holidayIssue}`, "error");
      return;
    }
    const prunedPositions = pruneBlankDraftRows(positions, POSITION_DRAFT_KEYS);
    const prunedShifts = pruneBlankDraftRows(shifts, SHIFT_DRAFT_KEYS);
    const syncedRows = derivedStaffingRows(mergeStaffingRowsForShifts(staffingRows, prunedShifts), prunedShifts);
    const issues = positionManagementIssues(prunedPositions, prunedShifts, syncedRows);
    if (issues.length) {
      const first = issues[0];
      if (first.scope === "staffing") setStaffingPositionFilter("all");
      window.requestAnimationFrame(() => {
        const target = document.querySelector<HTMLElement>(`[data-position-validation="${first.scope}:${first.rowIndex}:${first.field}"]`);
        target?.focus({ preventScroll: false });
        target?.scrollIntoView({ block: "center", behavior: "smooth" });
      });
      onToast(`还有 ${issues.length} 处输入需要修正，已定位到第一处。`, "error");
      return;
    }
    if (prunedShifts.some((row) => ["loading", "error", "legacy-warning"].includes(rowValue(row, "__time_preview_state")))) {
      onToast("请等待时间预览完成，并逐行确认旧班次的开始时间或工时后再保存。", "error");
      return;
    }
    setPositions(prunedPositions);
    setShifts(prunedShifts);
    setStaffingRows(syncedRows);
    setBusy(true);
    try {
      const positionResult = await scheduler.put<{ saved: number }>("/positions", prunedPositions);
      const shiftResult = await scheduler.put<{ saved: number }>("/shifts", prunedShifts);
      const savedShifts = await scheduler.get<AnyRow[]>("/shifts");
      const staffingRowsToSave = staffingRowsForSave(syncedRows, prunedShifts, savedShifts);
      const staffingResult = await scheduler.put<{ saved: number }>("/position-shift-staffing", staffingRowsToSave);
      const holidayResult = await holidayRef.current?.save() ?? { ok: true, message: "" };
      if (!holidayResult.ok) {
        onToast(`岗位、班次与人力已保存；日期规则未保存：${holidayResult.message}`, "error");
        setInputNotices({});
        await load();
        return;
      }
      onToast(`已保存 ${positionResult.saved} 个岗位、${shiftResult.saved} 个班次、${staffingResult.saved} 条人力配置与日期规则`);
      setInputNotices({});
      await load();
    } catch (error) {
      notifyFailure(onToast, "保存岗位", error);
    } finally {
      setBusy(false);
    }
  }
  function deletePositions(selected: AnyRow[]) {
    const { remaining, removed } = separateRows(positionsRef.current, selected);
    if (!removed.length) return;
    setPositions(remaining);
    deletions.queue({
      label: `已删除 ${removed.length} 个岗位`,
      undo: () => setPositions((current) => restoreRows(current, removed)),
      commit: async () => {
        const positionNames = removed.map(({ row }) => rowValue(row, "position_name")).filter(Boolean);
        setBusy(true);
        try {
          if (positionNames.length) {
            const result = await scheduler.delete<{ deleted: number }>("/positions", { position_names: positionNames });
            onToast(`已删除 ${result.deleted} 个岗位`);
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
  function deleteShifts(selected: AnyRow[]) {
    const { remaining, removed } = separateRows(shiftsRef.current, selected);
    if (!removed.length) return;
    const removedShiftKeys = new Set(removed.map(({ row }) => shiftIdentity(row)).filter(Boolean));
    const removedStaffingRows = staffingRowsRef.current.filter((row) => {
      const shiftKey = rowValue(row, "shift_id") ? `id:${rowValue(row, "shift_id")}` : rowValue(row, SHIFT_DRAFT_KEY) ? `draft:${rowValue(row, SHIFT_DRAFT_KEY)}` : "";
      return removedShiftKeys.has(shiftKey);
    });
    setShifts(remaining);
    setStaffingRows((current) => current.filter((row) => {
      const shiftKey = rowValue(row, "shift_id") ? `id:${rowValue(row, "shift_id")}` : rowValue(row, SHIFT_DRAFT_KEY) ? `draft:${rowValue(row, SHIFT_DRAFT_KEY)}` : "";
      return !removedShiftKeys.has(shiftKey);
    }));
    deletions.queue({
      label: `已删除 ${removed.length} 个班次`,
      undo: () => {
        setShifts((current) => restoreRows(current, removed));
        setStaffingRows((current) => mergeStaffingEdits(current, removedStaffingRows));
      },
      commit: async () => {
        const ids = removed.map(({ row }) => Number(row.id)).filter(Number.isInteger);
        setBusy(true);
        try {
          if (ids.length) {
            const result = await scheduler.delete<{ deleted: number }>("/shifts", { ids });
            onToast(`已删除 ${result.deleted} 个班次`);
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

  function stagePositionDeletion(selected: AnyRow[]) {
    if (!selected.length || positionDeletionTimer.current !== null) return;
    setRemovingPositionRows(selected);
    const finish = () => {
      positionDeletionTimer.current = null;
      setRemovingPositionRows([]);
      setSelectedPositionRows([]);
      deletePositions(selected);
    };
    positionDeletionTimer.current = window.setTimeout(finish, DELETE_ROW_EXIT_MS);
  }

  function stageShiftDeletion(selected: AnyRow[]) {
    if (!selected.length || shiftDeletionTimer.current !== null) return;
    setRemovingShiftRows(selected);
    const finish = () => {
      shiftDeletionTimer.current = null;
      setRemovingShiftRows([]);
      setSelectedShiftRows([]);
      deleteShifts(selected);
    };
    shiftDeletionTimer.current = window.setTimeout(finish, DELETE_ROW_EXIT_MS);
  }

  const pageClassName = "page position-cpd-page";

  return (
    <section className={pageClassName}>
      <PageHeader
        icon={BriefcaseBusiness}
        page="positionCpd"
        subtitle="先建岗位，再关联班次，最后核对人数和节假日安排。"
        secondaryActions={<>
          {(busy || pageDirty) && <span className="editor-draft-status" role="status">{busy ? "正在同步" : "有未保存修改"}</span>}
          <IconButton
            icon={editMode ? CheckCircle2 : PencilSimple}
            label={editMode ? "完成编辑" : "编辑"}
            primary={!editMode && !pageDirty && positions.length > 0}
            onClick={() => {
              if (!editMode) { setEditMode(true); return; }
              if (pageDirty) { onToast("有未保存修改，请先保存或还原草稿再退出编辑。", "info"); return; }
              setEditMode(false);
            }}
          />
          <IconButton
            icon={RotateCcw}
            label="还原草稿"
            title="放弃本地未保存修改，恢复到最近读取或保存的数据"
            onClick={restoreDraft}
            disabled={draftActionDisabled}
            disabledReason={restoreDisabledReason}
          />
        </>}
        primaryAction={<IconButton icon={Save} label="保存" onClick={save} disabled={draftActionDisabled} disabledReason={saveDisabledReason} primary={pageDirty} />}
      />
      <div className="position-cpd-workbench">
        <div className="position-cpd-configuration-lane">
        <div className="position-cpd-section position-cpd-section-positions">
          <Panel
            title="岗位配置"
            description="CPD：每人每天可处理的工作量。"
            icon={BriefcaseBusiness}
            actions={<div className="position-cpd-panel-actions">
              <ImportButton
                importType="productivity"
                label="导入岗位产能"
                beforeImport={() => prepareImport("导入岗位产能")}
                active={isActive}
                onImported={(msg) => { onToast(msg); refreshData("刷新岗位产能"); }}
                onError={onToast}
              />
              <AnimatePresence initial={false}>
              {selectedPositionRows.length > 0 && (
                <motion.button
                  key="delete-selected-positions"
                  type="button"
                  className="button danger position-cpd-delete-selected"
                  onClick={() => stagePositionDeletion(selectedPositionRows)}
                  disabled={removingPositionRows.length > 0}
                  title={removingPositionRows.length ? "正在移除选中岗位" : "删除所选岗位"}
                  initial={{ opacity: 0, x: 5, scale: 0.98 }}
                  animate={{ opacity: 1, x: 0, scale: 1 }}
                  exit={{ opacity: 0, x: 5, scale: 0.98 }}
                  transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
                >
                  <Trash2 size={16} />
                  <span>删除所选</span>
                </motion.button>
              )}
              </AnimatePresence>
              <IconButton icon={Sparkles} label="新增岗位" primary={!positions.length && !pageDirty} onClick={() => {
                const draft = { ...newRow(positionColumns), [DRAFT_ENTRY_MOTION]: "enter", [POSITION_DRAFT_STATE]: "active" };
                requestDraftFocus(draft);
                setEditMode(true);
                setPositions((current) => appendDraftRow(current, draft, POSITION_DRAFT_KEYS));
              }} disabled={busy || editingUnavailable} disabledReason={busy ? "正在同步岗位" : "请先重新读取岗位配置"} />
            </div>}
          >
            <EditableGrid
              columns={positionColumns}
              rows={positions}
              setRows={setPositions}
        editingEnabled={editMode}
              animateRowLayout
              compact
              shellClassName="master-data-fit master-data-position-grid people-data-table"
              getColumnClassName={(column) => `position-cpd-column-${column.key}`}
              loading={!rowsLoaded && busy}
              loadingLabel="正在读取岗位"
              errorMessage={loadError}
              onRetry={() => refreshData("重新读取岗位")}
              emptyLabel="尚未维护岗位；新增岗位后才能配置班次。"
              getRowClassName={(row) => {
                const state = rowValue(row, POSITION_DRAFT_STATE);
                const draftEntryClass = rowValue(row, DRAFT_ENTRY_MOTION) === "enter" && state !== "fading" ? "draft-row-enter" : "";
                const removingClass = removingPositionRows.includes(row) ? "position-cpd-row-removing" : "";
                if (state === "active") return ["position-draft-row", "position-draft-row-active", draftEntryClass, removingClass].filter(Boolean).join(" ");
                if (state === "fading") return ["position-draft-row", "position-draft-row-fading", draftEntryClass, removingClass].filter(Boolean).join(" ");
                return [draftEntryClass, removingClass].filter(Boolean).join(" ");
              }}
              getCellClassName={(row, column) => {
                const unsaved = hasUnsavedPersistedCell(
                  row,
                  column,
                  baselineRef.current.positions,
                  positionIdentity,
                  POSITION_DRAFT_KEYS,
                );
                if (!unsaved) return "";
                return [
                  "cell-unsaved",
                  column.type === "boolean" && "cell-unsaved-switch",
                  returnDraftPulseActive && "cell-unsaved-return-pulse",
                ].filter(Boolean).join(" ");
              }}
              renderEditor={({ row, column, value, index, ariaLabel, onChange }) => {
                if (column.key === "position_name") {
                  return <div className="cell-editor"><input ref={draftField(row)} type="text" value={value} title={value || undefined} aria-label={ariaLabel} onChange={(event) => onChange(event.target.value)} /></div>;
                }
                if (column.key === "default_cpd") {
                  const noticeKey = `position:${index}:default_cpd`;
                  return <div className="cell-editor">
                    <NumericInput
                      value={value}
                      min={0.01}
                      step={0.01}
                      aria-label={ariaLabel}
                      data-position-validation={noticeKey}
                      aria-invalid={issuesForRow(validationIssues, "position", index).some((issue) => issue.field === column.key) || undefined}
                      onPaste={(event) => rejectNumericPaste(event, noticeKey, isValidPositiveDecimalInput, "默认 CPD 只能填写大于 0 的数字")}
                      onKeyDown={(event) => rejectNumericKey(event, noticeKey, false)}
                      onValueChange={(nextValue) => { setInputNotice(noticeKey); onChange(nextValue); }}
                    />
                  </div>;
                }
                if (column.type !== "boolean") return undefined;
                return <BooleanSwitch
                  value={value}
                  ariaLabel={ariaLabel}
                  disabled={busy || editingUnavailable}
                  title={busy ? "正在同步岗位" : editingUnavailable ? "请先重新读取岗位配置" : undefined}
                  onChange={(nextValue) => {
                    onChange(nextValue);
                    if (column.key !== "is_active") return;
                    const positionName = positionIdentity(row);
                    const nextPositions = positions.map((candidate) => positionIdentity(candidate) === positionName ? { ...candidate, is_active: nextValue } : candidate);
                    syncAffectedStaffingActivation(nextPositions, shifts, (staffingRow) => rowValue(staffingRow, "position_name") === positionName);
                  }}
                />;
              }}
              renderAfterRow={(_row, index, columnSpan) => {
                const issues = issuesForRow(validationIssues, "position", index);
                const notice = inputNotices[`position:${index}:default_cpd`];
                if (!issues.length && !notice) return null;
                return <tr className="position-cpd-row-feedback"><td colSpan={columnSpan}><div role="alert">{notice || issues[0]?.message}</div></td></tr>;
              }}
              selection={{
                getRowKey: (row, index) => `position:${rowValue(row, "position_name") || index}`,
                onDeleteSelected: stagePositionDeletion,
                onSelectionChange: setSelectedPositionRows,
                hideToolbar: true,
                allowContextDelete: false,
              }}
            />
          </Panel>
        </div>
        <div className="position-cpd-section position-cpd-section-shifts">
          <Panel
            title="班次配置"
            description="班次可关联一个或多个已启用岗位。"
            icon={CalendarDays}
            actions={<div className="position-cpd-panel-actions">
              <ImportButton
                importType="shift"
                label="导入班次"
                beforeImport={() => prepareImport("导入班次数据")}
                active={isActive}
                onImported={(msg) => { onToast(msg); refreshData("刷新班次"); }}
                onError={onToast}
              />
              <AnimatePresence initial={false}>
              {selectedShiftRows.length > 0 && (
                <motion.button
                  key="delete-selected-shifts"
                  type="button"
                  className="button danger position-cpd-delete-selected"
                  onClick={() => stageShiftDeletion(selectedShiftRows)}
                  disabled={removingShiftRows.length > 0}
                  title={removingShiftRows.length ? "正在移除选中班次" : "删除所选班次"}
                  initial={{ opacity: 0, x: 5, scale: 0.98 }}
                  animate={{ opacity: 1, x: 0, scale: 1 }}
                  exit={{ opacity: 0, x: 5, scale: 0.98 }}
                  transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
                >
                  <Trash2 size={16} />
                  <span>删除所选</span>
                </motion.button>
              )}
              </AnimatePresence>
              <IconButton icon={CalendarDays} label="新增班次" onClick={() => {
                const pruned = pruneBlankDraftRows(shifts, SHIFT_DRAFT_KEYS);
                const draft = { ...newShiftRow(pruned), [DRAFT_ENTRY_MOTION]: "enter" };
                requestDraftFocus(draft);
                setEditMode(true);
                setShifts([...pruned, draft]);
              }} disabled={busy || editingUnavailable} disabledReason={busy ? "正在同步岗位" : "请先重新读取岗位配置"} />
            </div>}
          >
            <EditableGrid
              columns={visibleShiftColumns}
              rows={shifts}
              setRows={setShifts}
        editingEnabled={editMode}
              animateRowLayout
              compact
              shellClassName="master-data-fit master-data-shift-grid people-data-table"
              getColumnClassName={(column) => `position-cpd-column-${column.key}`}
              loading={!rowsLoaded && busy}
              loadingLabel="正在读取班次"
              errorMessage={loadError}
              onRetry={() => refreshData("重新读取岗位")}
              emptyLabel="尚未维护班次；请先新增班次并关联岗位。"
              getRowKey={(row, index) => `shift-row:${rowValue(row, "id") || rowValue(row, SHIFT_DRAFT_KEY) || rowValue(row, "shift_code") || index}`}
              getRowClassName={(row) => {
                const state = rowValue(row, SHIFT_DRAFT_STATE);
                const draftEntryClass = rowValue(row, DRAFT_ENTRY_MOTION) === "enter" && state !== "fading" ? "draft-row-enter" : "";
                const removingClass = removingShiftRows.includes(row) ? "position-cpd-row-removing" : "";
                if (state === "active") return ["shift-draft-row", "shift-draft-row-active", draftEntryClass, removingClass].filter(Boolean).join(" ");
                if (state === "fading") return ["shift-draft-row", "shift-draft-row-fading", draftEntryClass, removingClass].filter(Boolean).join(" ");
                return [draftEntryClass, removingClass].filter(Boolean).join(" ");
              }}
              getCellClassName={(row, column) => {
                const unsaved = hasUnsavedPersistedCell(
                  row,
                  column,
                  baselineRef.current.shifts,
                  shiftIdentity,
                  SHIFT_DRAFT_KEYS,
                );
                if (!unsaved) return "";
                return [
                  "cell-unsaved",
                  column.type === "boolean" && "cell-unsaved-switch",
                  returnDraftPulseActive && "cell-unsaved-return-pulse",
                ].filter(Boolean).join(" ");
              }}
              renderEditor={({ row, column, value, index, ariaLabel, onChange }) => {
                if (column.key === "name") {
                  return <div className="cell-editor"><input
                    ref={draftField(row)}
                    type="text"
                    value={value}
                    title={value || undefined}
                    aria-label={ariaLabel}
                    onChange={(event) => onChange(event.target.value)}
                    onBlur={() => {
                      const source = rowValue(row, "__start_time_source");
                      if (source === "default" || source === "name") previewShiftTime(index, { name: value }, true);
                    }}
                  /></div>;
                }
                if (column.key === "start_time") {
                  return <TimeSelect
                    value={value}
                    ariaLabel={ariaLabel}
                    disabled={busy || editingUnavailable}
                    validationKey={`shift:${index}:start_time`}
                    onChange={(nextValue) => previewShiftTime(index, { start_time: nextValue, __start_time_source: "user" })}
                  />;
                }
                if (column.key === "end_time") {
                  return <TimeSelect value={value} ariaLabel={`${ariaLabel}，由开始时间和工时计算`} readOnly pending={rowValue(row, "__time_preview_state") === "loading"} />;
                }
                if (column.key === "paid_hours") {
                  const noticeKey = `shift:${index}:paid_hours`;
                  const invalid = issuesForRow(validationIssues, "shift", index).some((issue) => issue.field === column.key);
                  return <div className="cell-editor">
                    <NumericInput
                      value={value}
                      min={0.01}
                      step={0.25}
                      aria-label={ariaLabel}
                      data-position-validation={noticeKey}
                      aria-invalid={invalid || undefined}
                      onPaste={(event) => rejectNumericPaste(event, noticeKey, isValidPositiveDecimalInput, "工时只能填写大于 0 的数字")}
                      onKeyDown={(event) => rejectNumericKey(event, noticeKey, false)}
                      onValueChange={(nextValue) => {
                        setInputNotice(noticeKey);
                        if (isValidPositiveDecimalInput(nextValue)) previewShiftTime(index, { paid_hours: nextValue });
                        else onChange(nextValue);
                      }}
                    />
                  </div>;
                }
                if (column.type !== "boolean") return undefined;
                return <BooleanSwitch
                  value={value}
                  ariaLabel={ariaLabel}
                  disabled={busy || editingUnavailable}
                  title={busy ? "正在同步岗位" : editingUnavailable ? "请先重新读取岗位配置" : undefined}
                  onChange={(nextValue) => {
                    onChange(nextValue);
                    if (column.key !== "is_work_shift") return;
                    const shiftKey = shiftIdentity(row);
                    const nextShifts = shifts.map((candidate) => shiftIdentity(candidate) === shiftKey ? { ...candidate, is_work_shift: nextValue } : candidate);
                    syncAffectedStaffingActivation(positions, nextShifts, (staffingRow) => staffingShiftIdentity(staffingRow) === shiftKey);
                  }}
                />;
              }}
              renderAfterRow={(row, index, columnSpan) => {
                const issues = issuesForRow(validationIssues, "shift", index);
                const notice = inputNotices[`shift:${index}:paid_hours`];
                const previewState = rowValue(row, "__time_preview_state");
                const previewMessage = rowValue(row, "__time_preview_message");
                if (!issues.length && !notice && !previewMessage) return null;
                const tone = issues.length || notice || previewState === "error" ? "error" : "info";
                return <tr className={`position-cpd-row-feedback position-cpd-row-feedback-${tone}`}><td colSpan={columnSpan}>
                  <div role={tone === "error" ? "alert" : "status"}>{notice || issues[0]?.message || previewMessage}</div>
                </td></tr>;
              }}
              selection={{
                getRowKey: (row, index) => `shift:${rowValue(row, "id") || rowValue(row, "shift_code") || index}`,
                onDeleteSelected: stageShiftDeletion,
                onSelectionChange: setSelectedShiftRows,
                hideToolbar: true,
                allowContextDelete: false,
              }}
            />
          </Panel>
        </div>
        <div className="position-cpd-section position-cpd-section-staffing">
          <Panel
            title="岗位班次人力"
            description="设置每个岗位班次的默认最低和最高人数。"
            icon={ListChecks}
            toolbar={<div className="staffing-filter-toolbar">
              <div className="filter-pills" role="group" aria-label="按岗位筛选人力配置">
                <button
                  type="button"
                  className={staffingPositionFilter === "all" ? "filter-pill active" : "filter-pill"}
                  aria-pressed={staffingPositionFilter === "all"}
                  onClick={() => setStaffingPositionFilter("all")}
                >
                  <span>全部</span><small>{syncedStaffingRows.length}</small>
                </button>
                {staffingPositionOptions.map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    className={staffingPositionFilter === option.value ? "filter-pill active" : "filter-pill"}
                    aria-pressed={staffingPositionFilter === option.value}
                    onClick={() => setStaffingPositionFilter(option.value)}
                  >
                  <span title={option.label}>{option.label}</span><small>{option.count}</small>
                  </button>
                ))}
              </div>
              <span className="staffing-filter-summary" aria-live="polite">显示 {visibleStaffingRows.length} / {syncedStaffingRows.length} 条</span>
            </div>}
          >
            <AnimatePresence initial={false} mode="wait">
            <motion.div
              key={staffingPositionFilter}
              className="staffing-filter-results"
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -3 }}
              transition={{ duration: 0.12, ease: [0.16, 1, 0.3, 1] }}
            >
            <EditableGrid
              columns={staffingColumns}
              rows={visibleStaffingRows}
              setRows={setVisibleStaffingRows}
              editingEnabled={editMode}
              animateRowLayout
              rowLayoutDuration={0.42}
              resetSortKey={staffingSortResetKey}
              compact
              shellClassName="master-data-fit master-data-staffing-grid people-data-table"
              getColumnClassName={(column) => `position-cpd-column-${column.key}`}
              loading={!rowsLoaded && busy}
              loadingLabel="正在读取岗位班次人力"
              errorMessage={loadError}
              onRetry={() => refreshData("重新读取岗位")}
              emptyLabel="勾选上方班次岗位后自动生成"
              getRowKey={(row, index) => `staffing:${staffingIdentity(row) || index}`}
              getRowClassName={(row) => {
                const disabled = !truthyCell(rowValue(row, "is_active"));
                const transitionClass = staffingTransition?.identity === staffingIdentity(row)
                  ? `staffing-row-transition staffing-row-transition-${staffingTransition.tone}`
                  : "";
                return [disabled && "staffing-row-disabled", transitionClass].filter(Boolean).join(" ");
              }}
              getCellClassName={(row, column) => {
                const unsaved = hasUnsavedPersistedCell(
                  row,
                  column,
                  baselineRef.current.staffingRows,
                  staffingIdentity,
                );
                if (!unsaved) return "";
                return [
                  "cell-unsaved",
                  column.type === "boolean" && "cell-unsaved-switch",
                  returnDraftPulseActive && "cell-unsaved-return-pulse",
                ].filter(Boolean).join(" ");
              }}
              renderCell={(row, column) => {
                if (column.key !== "position_shift") return undefined;
                const color = rowValue(row, "color_hex");
                const positionName = rowValue(row, "position_name") || "未指定岗位";
                const shiftName = shiftDisplayName(row) || "未命名班次";
                return <span className="staffing-identity">
                  <strong title={positionName}>{positionName}</strong>
                  <span className="staffing-identity-shift">
                    {color && <i className="staffing-identity-color" style={{ background: color }} aria-hidden="true" />}
                    <span title={shiftName}>{shiftName}</span>
                  </span>
                </span>;
              }}
              renderEditor={({ row, column, value, index, ariaLabel, onChange }) => {
                if (column.key === "minimum_staff" || column.key === "maximum_staff") {
                  const noticeKey = `staffing:${staffingIdentity(row) || index}:${column.key}`;
                  const validationKey = `staffing:${index}:${column.key}`;
                  const invalid = issuesForRow(visibleStaffingIssues, "staffing", index).some((issue) => issue.field === column.key);
                  const emptyMaximum = column.key === "maximum_staff" && !value.trim();
                  return <div className="cell-editor">
                    <NumericInput
                      value={value}
                      min={emptyMaximum ? Number(rowValue(row, "minimum_staff")) || 0 : 0}
                      step={1}
                      aria-label={ariaLabel}
                      data-position-validation={validationKey}
                      aria-invalid={invalid || undefined}
                      onPaste={(event) => rejectNumericPaste(event, noticeKey, isValidNonNegativeIntegerInput, "人数只能填写非负整数")}
                      onKeyDown={(event) => rejectNumericKey(event, noticeKey, true)}
                      onValueChange={(nextValue) => {
                        setInputNotice(noticeKey);
                        const minimum = column.key === "minimum_staff" ? nextValue : rowValue(row, "minimum_staff");
                        const maximum = column.key === "maximum_staff" ? nextValue : rowValue(row, "maximum_staff");
                        if (isValidNonNegativeIntegerInput(minimum) && isValidNonNegativeIntegerInput(maximum) && Number(maximum) < Number(minimum)) {
                          onToast("最高人数不能小于最低人数，已保留原值。", "error");
                          return;
                        }
                        onChange(nextValue);
                      }}
                    />
                  </div>;
                }
                if (column.key !== "is_active") return undefined;
                const enabled = truthyCell(value);
                return <BooleanSwitch
                  value={value}
                  ariaLabel={ariaLabel}
                  disabled={busy || editingUnavailable}
                  title={busy ? "正在同步岗位" : editingUnavailable ? "请先重新读取岗位配置" : undefined}
                  onChange={(nextValue) => {
                    if (enabled) {
                      const positionName = rowValue(row, "position_name") || "未指定岗位";
                      const shiftName = shiftDisplayName(row) || "未命名班次";
                      onToast(`已关闭“${positionName} · ${shiftName}”，记录已移至列表底部。`, "info");
                    }
                    startStaffingTransition(staffingIdentity(row), truthyCell(nextValue) ? "enabled" : "disabled");
                    onChange(nextValue);
                  }}
                />;
              }}
              renderAfterRow={(row, index, columnSpan) => {
                const issues = issuesForRow(visibleStaffingIssues, "staffing", index);
                const rowKey = staffingIdentity(row) || index;
                const notice = inputNotices[`staffing:${rowKey}:minimum_staff`] || inputNotices[`staffing:${rowKey}:maximum_staff`];
                if (!issues.length && !notice) return null;
                return <tr className="position-cpd-row-feedback"><td colSpan={columnSpan}><div role="alert">{notice || issues[0]?.message}</div></td></tr>;
              }}
            />
            </motion.div>
            </AnimatePresence>
          </Panel>
        </div>
        </div>
        <div className="position-cpd-section position-cpd-section-holidays">
          <HolidayRulesPanel ref={holidayRef} busy={busy} active={isActive} onDirtyChange={setHolidayDirty} />
        </div>
      </div>
      <BusyOverlay show={busy} label="同步基础配置" active={isActive} />
      <UndoDeletionToasts pending={deletions.pending} onUndo={deletions.undo} />
    </section>
  );
}
