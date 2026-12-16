import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { DEFAULT_SETTINGS } from "./constants";
import type { Cycle, DateFormat, IdentityField, MatrixAxis } from "./types";

export const DateFormatContext = createContext<DateFormat>(DEFAULT_SETTINGS.date_format);
export const EmployeeLabelFieldsContext = createContext<IdentityField[]>(DEFAULT_SETTINGS.employee_label_fields);

export function storedMatrixAxis(storageKey: string, fallback: MatrixAxis): MatrixAxis {
  try {
    const value = window.localStorage.getItem(storageKey);
    if (value === "date" || value === "employee") return value;
  } catch {
    // Local display preferences must never prevent the page from rendering.
  }
  return fallback;
}

export function saveMatrixAxis(storageKey: string, axis: MatrixAxis): void {
  if (axis !== "date" && axis !== "employee") return;
  try {
    window.localStorage.setItem(storageKey, axis);
  } catch {
    // Local display preferences must never prevent the page from rendering.
  }
}

type LeaveGuardContextValue = {
  confirmLeave: (action: string, excludedIds?: string[]) => boolean;
  getDirtyLabels: (ids?: string[]) => string[];
  registerDirty: (id: string, label: string, dirty: boolean, discard: (() => void) | undefined, owner: symbol) => void;
  unregisterDirty: (id: string, owner: symbol) => void;
};

const LeaveGuardContext = createContext<LeaveGuardContextValue | null>(null);

type DirtyEntry = {
  label: string;
  dirty: boolean;
  discard?: () => void;
  owner: symbol;
};

function dirtyMessage(action: string, labels: string[]): string {
  return `${action}会放弃以下未保存内容：\n${labels.map((label) => `- ${label}`).join("\n")}\n\n选择“确定”放弃修改并继续；选择“取消”留在当前页。`;
}

export function LeaveGuardProvider({ children }: { children: React.ReactNode }) {
  const entriesRef = useRef(new Map<string, DirtyEntry>());
  const allowUnloadRef = useRef(false);
  const registerDirty = useCallback((id: string, label: string, dirty: boolean, discard: (() => void) | undefined, owner: symbol) => {
    entriesRef.current.set(id, { label, dirty, discard, owner });
  }, []);
  const unregisterDirty = useCallback((id: string, owner: symbol) => {
    if (entriesRef.current.get(id)?.owner === owner) entriesRef.current.delete(id);
  }, []);
  const dirtyEntries = useCallback((excludedIds: string[] = []) => {
    const excluded = new Set(excludedIds);
    return [...entriesRef.current.entries()]
      .filter(([id, entry]) => entry.dirty && !excluded.has(id))
      .map(([, entry]) => entry);
  }, []);
  const getDirtyLabels = useCallback((ids?: string[]) => {
    const included = ids ? new Set(ids) : null;
    return [...entriesRef.current.entries()]
      .filter(([id, entry]) => entry.dirty && (!included || included.has(id)))
      .map(([, entry]) => entry.label);
  }, []);
  const confirmLeave = useCallback((action: string, excludedIds: string[] = []) => {
    const entries = dirtyEntries(excludedIds);
    if (!entries.length) return true;
    if (!window.confirm(dirtyMessage(action, entries.map((entry) => entry.label)))) return false;
    entries.forEach((entry) => entry.discard?.());
    return true;
  }, [dirtyEntries]);

  useEffect(() => {
    const bridgeWindow = window as Window & {
      __schedulerConfirmLeave?: (action: string) => boolean;
    };
    bridgeWindow.__schedulerConfirmLeave = (action) => {
      const confirmed = confirmLeave(action);
      if (confirmed) allowUnloadRef.current = true;
      return confirmed;
    };
    return () => {
      delete bridgeWindow.__schedulerConfirmLeave;
    };
  }, [confirmLeave]);

  useEffect(() => {
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      if (allowUnloadRef.current || !dirtyEntries().length) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [dirtyEntries]);

  const value = useMemo(
    () => ({ confirmLeave, getDirtyLabels, registerDirty, unregisterDirty }),
    [confirmLeave, getDirtyLabels, registerDirty, unregisterDirty],
  );
  return <LeaveGuardContext.Provider value={value}>{children}</LeaveGuardContext.Provider>;
}

export function useLeaveGuard(): LeaveGuardContextValue {
  const context = useContext(LeaveGuardContext);
  if (!context) throw new Error("useLeaveGuard must be used inside LeaveGuardProvider");
  return context;
}

export function useDirtyRegistration(id: string, label: string, dirty: boolean, discard?: () => void) {
  const { registerDirty, unregisterDirty } = useLeaveGuard();
  const ownerRef = useRef<symbol | null>(null);
  if (!ownerRef.current) ownerRef.current = Symbol(id);
  useEffect(() => {
    registerDirty(id, label, dirty, discard, ownerRef.current!);
  }, [dirty, discard, id, label, registerDirty]);
  useEffect(() => () => unregisterDirty(id, ownerRef.current!), [id, unregisterDirty]);
}

type CycleChangeOptions = {
  action?: string;
  excludedDirtyIds?: string[];
  skipGuard?: boolean;
};

type CurrentCycleContextValue = {
  currentCycle: Cycle | null;
  currentCycleId: number | null;
  cycles: Cycle[];
  requestCycleChange: (cycleId: number | null, options?: CycleChangeOptions) => boolean;
};

const CurrentCycleContext = createContext<CurrentCycleContextValue | null>(null);
const CURRENT_CYCLE_STORAGE_KEY = "scheduler:current-cycle-id";

function storedCycleId(): number | null {
  const value = Number(window.localStorage.getItem(CURRENT_CYCLE_STORAGE_KEY));
  return Number.isInteger(value) && value > 0 ? value : null;
}

export function CurrentCycleProvider({
  children,
  cycles,
  overviewCycleId,
  ready,
  onNotice,
}: {
  children: React.ReactNode;
  cycles: Cycle[];
  overviewCycleId: number | null;
  ready: boolean;
  onNotice: (message: string) => void;
}) {
  const { confirmLeave } = useLeaveGuard();
  const [currentCycleId, setCurrentCycleId] = useState<number | null>(null);
  const initializedRef = useRef(false);
  const requestCycleChange = useCallback((cycleId: number | null, options: CycleChangeOptions = {}) => {
    if (cycleId === currentCycleId) return true;
    if (!options.skipGuard && !confirmLeave(options.action || "切换当前周期", options.excludedDirtyIds)) return false;
    setCurrentCycleId(cycleId);
    return true;
  }, [confirmLeave, currentCycleId]);

  useEffect(() => {
    if (!ready) return;
    const validIds = new Set(cycles.map((cycle) => cycle.id));
    const validOverviewId = overviewCycleId && validIds.has(overviewCycleId) ? overviewCycleId : null;
    if (!initializedRef.current) {
      const remembered = storedCycleId();
      setCurrentCycleId(remembered && validIds.has(remembered) ? remembered : validOverviewId);
      initializedRef.current = true;
      return;
    }
    if (currentCycleId === null || validIds.has(currentCycleId)) return;
    if (!confirmLeave("当前周期已失效，需要切换周期")) {
      onNotice("当前周期已不可用；未保存内容仍保留，请处理后再切换周期");
      return;
    }
    setCurrentCycleId(validOverviewId);
    onNotice(validOverviewId ? "原周期已不可用，已切换到当前有效周期" : "原周期已不可用，请重新选择周期");
  }, [confirmLeave, currentCycleId, cycles, onNotice, overviewCycleId, ready]);

  useEffect(() => {
    if (!initializedRef.current) return;
    if (currentCycleId === null) window.localStorage.removeItem(CURRENT_CYCLE_STORAGE_KEY);
    else window.localStorage.setItem(CURRENT_CYCLE_STORAGE_KEY, String(currentCycleId));
  }, [currentCycleId]);

  const currentCycle = cycles.find((cycle) => cycle.id === currentCycleId) || null;
  const value = useMemo(
    () => ({ currentCycle, currentCycleId, cycles, requestCycleChange }),
    [currentCycle, currentCycleId, cycles, requestCycleChange],
  );
  return <CurrentCycleContext.Provider value={value}>{children}</CurrentCycleContext.Provider>;
}

export function useCurrentCycle(): CurrentCycleContextValue {
  const context = useContext(CurrentCycleContext);
  if (!context) throw new Error("useCurrentCycle must be used inside CurrentCycleProvider");
  return context;
}
