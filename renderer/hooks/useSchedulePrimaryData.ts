import { useCallback, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { scheduler } from "../api";
import { EMPTY_SCORECARD } from "../constants";
import { commitViewData } from "../navigationLifecycle";
import type {
  AnyRow,
  CandidateBatch,
  MatrixAxis,
  MatrixResponse,
  ScheduleJob,
  SchedulePublicationRecord,
  SchedulePublicationStatus,
  ScheduleScorecard,
  ScheduleVersion,
} from "../types";
import { activePositionOptions, joinMultiValue, splitMultiValue } from "../utils/rows";
import { activeCandidateBatchStatuses, activeScheduleJobStatuses } from "../utils/schedulePage";

type SchedulePrimaryDataOptions = {
  cycleId: number | null;
  axis: MatrixAxis;
  selectedVersionId: number | null;
  setPositionScope: Dispatch<SetStateAction<string>>;
  setSelectedCandidateBatchId: Dispatch<SetStateAction<string | null>>;
  resetEmptyWorkflow: () => void;
};

export function useSchedulePrimaryData({
  cycleId,
  axis,
  selectedVersionId,
  setPositionScope,
  setSelectedCandidateBatchId,
  resetEmptyWorkflow,
}: SchedulePrimaryDataOptions) {
  const [matrix, setMatrix] = useState<MatrixResponse | null>(null);
  const [requests, setRequests] = useState<AnyRow[]>([]);
  const [demandRows, setDemandRows] = useState<AnyRow[]>([]);
  const [forecastRows, setForecastRows] = useState<AnyRow[]>([]);
  const [conflictRows, setConflictRows] = useState<AnyRow[]>([]);
  const [scorecard, setScorecard] = useState<ScheduleScorecard>(EMPTY_SCORECARD);
  const [versions, setVersions] = useState<ScheduleVersion[]>([]);
  const [positions, setPositions] = useState<AnyRow[]>([]);
  const [employees, setEmployees] = useState<AnyRow[]>([]);
  const [shifts, setShifts] = useState<AnyRow[]>([]);
  const [staffingRows, setStaffingRows] = useState<AnyRow[]>([]);
  const [busy, setBusy] = useState(true);
  const [primaryDataCycleId, setPrimaryDataCycleId] = useState<number | null | undefined>(undefined);
  const [scheduleJob, setScheduleJob] = useState<ScheduleJob | null>(null);
  const [candidateBatches, setCandidateBatches] = useState<CandidateBatch[]>([]);
  const [publicationStatus, setPublicationStatus] = useState<SchedulePublicationStatus | null>(null);
  const [publicationHistory, setPublicationHistory] = useState<SchedulePublicationRecord[]>([]);
  const [loadError, setLoadError] = useState("");
  const loadRequestRef = useRef(0);

  const load = useCallback(async (versionIdOverride: number | null | undefined = undefined) => {
    const requestId = ++loadRequestRef.current;
    const requestedVersionId = versionIdOverride === undefined ? selectedVersionId : versionIdOverride;
    if (!cycleId) {
      return commitViewData("schedule", () => requestId === loadRequestRef.current, () => {
        setBusy(false);
        setPrimaryDataCycleId(cycleId);
        setMatrix(null);
        setRequests([]);
        setDemandRows([]);
        setForecastRows([]);
        setConflictRows([]);
        setScorecard(EMPTY_SCORECARD);
        setVersions([]);
        setStaffingRows([]);
        setScheduleJob(null);
        setCandidateBatches([]);
        setPublicationStatus(null);
        setPublicationHistory([]);
        setLoadError("");
        resetEmptyWorkflow();
      });
    }
    setBusy(true);
    try {
      const columnAxis = axis === "date" ? "employee" : "date";
      const matrixRoute = requestedVersionId
        ? `/schedule/${cycleId}/versions/${requestedVersionId}/matrix?row_axis=${axis}&column_axis=${columnAxis}`
        : `/schedule/${cycleId}/matrix?row_axis=${axis}&column_axis=${columnAxis}`;
      const [matrixRows, requestRows, demands, forecasts, conflicts, scorecardRows, versionRows, positionRows, employeeRows, shiftRows, staffing, jobRows, candidateBatchRows, nextPublicationStatus, nextPublicationHistory] = await Promise.all([
        scheduler.get<MatrixResponse>(matrixRoute),
        scheduler.get<AnyRow[]>(`/requests/${cycleId}`),
        scheduler.get<AnyRow[]>(`/demand/${cycleId}`),
        scheduler.get<AnyRow[]>(`/forecast/${cycleId}`),
        scheduler.get<AnyRow[]>(`/conflicts/${cycleId}`),
        scheduler.get<ScheduleScorecard>(`/schedule/${cycleId}/scorecard`),
        scheduler.get<ScheduleVersion[]>(`/schedule/${cycleId}/versions`),
        scheduler.get<AnyRow[]>("/positions"),
        scheduler.get<AnyRow[]>("/employees"),
        scheduler.get<AnyRow[]>("/shifts"),
        scheduler.get<AnyRow[]>("/position-shift-staffing"),
        scheduler.get<ScheduleJob[]>(`/schedule/${cycleId}/jobs`),
        scheduler.get<CandidateBatch[]>(`/schedule/${cycleId}/candidate-batches`),
        scheduler.get<SchedulePublicationStatus>(`/schedule/${cycleId}/publication`),
        scheduler.get<SchedulePublicationRecord[]>(`/schedule/${cycleId}/publications`),
      ]);
      const selectedSnapshot = requestedVersionId ? versionRows.find((version) => version.version_id === requestedVersionId) : null;
      return commitViewData("schedule", () => requestId === loadRequestRef.current, () => {
        setMatrix(matrixRows);
        setRequests(requestRows);
        setDemandRows(demands);
        setForecastRows(forecasts);
        setVersions(versionRows);
        setConflictRows(selectedSnapshot?.conflict_snapshot || conflicts);
        setScorecard((selectedSnapshot?.score_snapshot as ScheduleScorecard | undefined) || scorecardRows);
        setPositions(positionRows);
        setPositionScope((current) => {
          const options = activePositionOptions(positionRows);
          const activeValues = new Set(options.map((option) => option.value));
          const retained = splitMultiValue(current).filter((position) => activeValues.has(position));
          if (retained.length) return joinMultiValue(retained);
          const activeJob = jobRows.find((job) => activeScheduleJobStatuses.has(job.status));
          const activeBatch = candidateBatchRows.find((batch) => activeCandidateBatchStatuses.has(batch.status));
          const runningScope = (activeJob?.position_scope || activeBatch?.position_scope || []).filter((position) => activeValues.has(position));
          return joinMultiValue(runningScope.length ? runningScope : options.map((option) => option.value));
        });
        setEmployees(employeeRows);
        setShifts(shiftRows);
        setStaffingRows(staffing);
        setScheduleJob(jobRows[0] || null);
        setCandidateBatches(candidateBatchRows);
        setPublicationStatus(nextPublicationStatus);
        setPublicationHistory(nextPublicationHistory);
        setSelectedCandidateBatchId((current) => {
          if (current && candidateBatchRows.some((batch) => batch.batch_id === current)) return current;
          return candidateBatchRows.find((batch) => activeCandidateBatchStatuses.has(batch.status))?.batch_id || candidateBatchRows[0]?.batch_id || null;
        });
        setPrimaryDataCycleId(cycleId);
        setBusy(false);
      });
    } catch (error) {
      if (requestId === loadRequestRef.current) {
        setBusy(false);
        throw error;
      }
      return false;
    }
  }, [axis, cycleId, resetEmptyWorkflow, selectedVersionId, setPositionScope, setSelectedCandidateBatchId]);

  return {
    matrix,
    requests,
    demandRows,
    forecastRows,
    conflictRows,
    setConflictRows,
    scorecard,
    setScorecard,
    versions,
    positions,
    employees,
    shifts,
    staffingRows,
    busy,
    primaryDataReady: primaryDataCycleId === cycleId,
    scheduleJob,
    setScheduleJob,
    candidateBatches,
    setCandidateBatches,
    publicationStatus,
    setPublicationStatus,
    publicationHistory,
    setPublicationHistory,
    loadError,
    setLoadError,
    load,
  };
}
