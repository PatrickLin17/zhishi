import { useCallback, useRef, useState } from "react";
import { scheduler } from "../api";
import { commitViewData, useActiveRequestGate } from "../navigationLifecycle";
import type { AnyRow, RequestWorkflowSnapshot } from "../types";
import { failureMessage } from "../utils/errors";
import { activePositionOptions, joinMultiValue, splitMultiValue } from "../utils/rows";
import { EMPTY_REQUEST_WORKFLOW, storedRequestTemplateScope } from "../utils/cycleDemandPage";

export function useCycleDemandData({ cycleId, isActive }: { cycleId: number | null; isActive: boolean }) {
  const [rows, setRows] = useState<AnyRow[]>([]);
  const [rowsBaseline, setRowsBaseline] = useState(() => JSON.stringify([]));
  const [legacyDemandPreview, setLegacyDemandPreview] = useState<AnyRow | null>(null);
  const [rowsLoaded, setRowsLoaded] = useState(false);
  const [requestWorkflow, setRequestWorkflow] = useState<RequestWorkflowSnapshot>(EMPTY_REQUEST_WORKFLOW);
  const [positions, setPositions] = useState<AnyRow[]>([]);
  const [requestPositionScope, setRequestPositionScope] = useState(storedRequestTemplateScope);
  const [requestWorkflowLoading, setRequestWorkflowLoading] = useState(false);
  const [requestWorkflowError, setRequestWorkflowError] = useState("");
  const [forecastRows, setForecastRows] = useState<AnyRow[]>([]);
  const [forecastBaseline, setForecastBaseline] = useState(() => JSON.stringify([]));
  const [selectedForecastRows, setSelectedForecastRows] = useState<AnyRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const requestWorkflowRequestRef = useRef(0);
  const { begin: beginDataRequest, isCurrent: isDataRequestCurrent } = useActiveRequestGate(isActive);
  const { begin: beginWorkflowRequest, isCurrent: isWorkflowRequestCurrent } = useActiveRequestGate(isActive);

  const load = useCallback(async () => {
    if (!isActive) return false;
    const generation = beginDataRequest();
    setLoadError("");
    setBusy(true);
    try {
      const [positionRows, legacyPreview, intervalRows] = await Promise.all([
        scheduler.get<AnyRow[]>("/positions"),
        cycleId ? scheduler.get<AnyRow>(`/demand/${cycleId}/retirement-preview`) : Promise.resolve({ row_count: 0, rows: [], can_apply: false }),
        cycleId ? scheduler.get<AnyRow[]>(`/forecast/${cycleId}`) : Promise.resolve([]),
      ]);
      const demandRows = Array.isArray(legacyPreview.rows) ? legacyPreview.rows as AnyRow[] : [];
      const activeOptions = activePositionOptions(positionRows);
      return commitViewData("cycleDemand", () => isDataRequestCurrent(generation), () => {
        setPositions(positionRows);
        setRequestPositionScope((current) => {
          const activeValues = new Set(activeOptions.map((option) => option.value));
          const retained = splitMultiValue(current).filter((position) => activeValues.has(position));
          return joinMultiValue(retained.length ? retained : activeOptions.map((option) => option.value));
        });
        setRows(demandRows);
        setRowsBaseline(JSON.stringify(demandRows));
        setLegacyDemandPreview(legacyPreview);
        setRowsLoaded(true);
        setForecastRows(intervalRows);
        setForecastBaseline(JSON.stringify(intervalRows));
        setSelectedForecastRows([]);
        setLoadError("");
        setBusy(false);
      });
    } catch (error) {
      if (isDataRequestCurrent(generation)) {
        setBusy(false);
        setLoadError(failureMessage("读取周期、旧人数状态和预测", error));
        throw error;
      }
      return false;
    }
  }, [beginDataRequest, cycleId, isActive, isDataRequestCurrent]);

  const refreshRequestWorkflow = useCallback(async () => {
    if (!isActive) return;
    const generation = beginWorkflowRequest();
    if (!cycleId) {
      await commitViewData("cycleDemand", () => isWorkflowRequestCurrent(generation), () => {
        setRequestWorkflow(EMPTY_REQUEST_WORKFLOW);
        setRequestWorkflowError("");
        setRequestWorkflowLoading(false);
      });
      return;
    }
    const requestId = ++requestWorkflowRequestRef.current;
    setRequestWorkflowLoading(true);
    setRequestWorkflowError("");
    try {
      const result = await scheduler.get<RequestWorkflowSnapshot>(`/requests/${cycleId}/workflow`);
      await commitViewData("cycleDemand", () => requestId === requestWorkflowRequestRef.current && isWorkflowRequestCurrent(generation), () => {
        setRequestWorkflow(result);
        setRequestWorkflowLoading(false);
      });
    } catch (error) {
      if (requestId !== requestWorkflowRequestRef.current || !isWorkflowRequestCurrent(generation)) return;
      setRequestWorkflowError(failureMessage("读取个人需求", error));
    } finally {
      if (requestId === requestWorkflowRequestRef.current && isWorkflowRequestCurrent(generation)) setRequestWorkflowLoading(false);
    }
  }, [beginWorkflowRequest, cycleId, isActive, isWorkflowRequestCurrent]);

  return {
    rows,
    setRows,
    rowsBaseline,
    legacyDemandPreview,
    setLegacyDemandPreview,
    rowsLoaded,
    setRowsLoaded,
    requestWorkflow,
    setRequestWorkflow,
    positions,
    requestPositionScope,
    setRequestPositionScope,
    requestWorkflowLoading,
    requestWorkflowError,
    setRequestWorkflowError,
    forecastRows,
    setForecastRows,
    forecastBaseline,
    selectedForecastRows,
    setSelectedForecastRows,
    busy,
    setBusy,
    loadError,
    setLoadError,
    load,
    refreshRequestWorkflow,
  };
}
