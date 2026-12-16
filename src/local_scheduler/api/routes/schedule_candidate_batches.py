from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException

from local_scheduler.db import Database
from local_scheduler.services.schedule_candidate_batch_service import (
    ScheduleCandidateBatchAlreadyRunningError,
    ScheduleCandidateBatchNotFoundError,
    ScheduleCandidateBatchService,
    ScheduleCandidateBatchStaleError,
    ScheduleCandidatePlanNotReadyError,
)


def register_schedule_candidate_batch_routes(
    app: FastAPI,
    db: Database,
    candidate_batches: ScheduleCandidateBatchService,
    jsonable: Callable[[Any], Any],
    settings_payload: Callable[[Any], dict[str, Any]],
) -> None:
    @app.post("/schedule/{cycle_id}/candidate-batches", status_code=202)
    def start_candidate_batch(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        try:
            return jsonable(
                candidate_batches.start_batch(
                    cycle_id,
                    body.get("performance_profile"),
                    body.get("staffing_strategy"),
                    body.get("position_scope") if "position_scope" in body else None,
                )
            )
        except ScheduleCandidateBatchAlreadyRunningError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/schedule/{cycle_id}/candidate-batches")
    def list_candidate_batches(cycle_id: int) -> list[dict[str, Any]]:
        return jsonable(candidate_batches.list_batches(cycle_id))

    @app.get("/schedule/{cycle_id}/candidate-batches/{batch_id}")
    def get_candidate_batch(cycle_id: int, batch_id: str) -> dict[str, Any]:
        try:
            batch = candidate_batches.get_batch(batch_id)
        except ScheduleCandidateBatchNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if int(batch["cycle_id"]) != cycle_id:
            raise HTTPException(status_code=404, detail="找不到该周期的候选批次。")
        return jsonable(batch)

    @app.post("/schedule/{cycle_id}/candidate-batches/{batch_id}/cancel")
    def cancel_candidate_batch(cycle_id: int, batch_id: str) -> dict[str, Any]:
        try:
            batch = candidate_batches.cancel_batch(batch_id)
        except ScheduleCandidateBatchNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if int(batch["cycle_id"]) != cycle_id:
            raise HTTPException(status_code=404, detail="找不到该周期的候选批次。")
        return jsonable(batch)

    @app.get("/schedule/{cycle_id}/candidate-batches/{batch_id}/plans/{plan_id}/matrix")
    def candidate_plan_matrix(
        cycle_id: int,
        batch_id: str,
        plan_id: str,
        row_axis: str = "date",
        column_axis: str = "employee",
    ) -> dict[str, Any]:
        try:
            batch = candidate_batches.get_batch(batch_id)
            if int(batch["cycle_id"]) != cycle_id:
                raise HTTPException(status_code=404, detail="找不到该周期的候选批次。")
            with db.session() as conn:
                employee_label_fields = settings_payload(conn)["employee_label_fields"]
            matrix = candidate_batches.get_plan_matrix(batch_id, plan_id, row_axis, column_axis, employee_label_fields)
            return jsonable(matrix)
        except ScheduleCandidateBatchNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ScheduleCandidatePlanNotReadyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/schedule/{cycle_id}/candidate-batches/{batch_id}/plans/{plan_id}/apply")
    def apply_candidate_plan(cycle_id: int, batch_id: str, plan_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        try:
            batch = candidate_batches.get_batch(batch_id)
            if int(batch["cycle_id"]) != cycle_id:
                raise HTTPException(status_code=404, detail="找不到该周期的候选批次。")
            result = candidate_batches.apply_plan(
                batch_id,
                plan_id,
                str(body.get("operator_name") or "本机用户"),
                str(body.get("note") or body.get("reason") or ""),
            )
        except ScheduleCandidateBatchNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ScheduleCandidateBatchStaleError, ScheduleCandidatePlanNotReadyError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return jsonable(result)
