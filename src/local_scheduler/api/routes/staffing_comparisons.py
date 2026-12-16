from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query

from local_scheduler.services.staffing_comparison_service import (
    StaffingComparisonAlreadyRunningError,
    StaffingComparisonNotFoundError,
    StaffingComparisonService,
)


def register_staffing_comparison_routes(
    app: FastAPI,
    staffing_comparisons: StaffingComparisonService,
    jsonable: Callable[[Any], Any],
) -> None:
    @app.post("/schedule/{cycle_id}/staffing-comparisons", status_code=202)
    def start_staffing_comparison(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        try:
            return jsonable(
                staffing_comparisons.start_task(
                    cycle_id,
                    body.get("scenarios"),
                    body.get("performance_profile"),
                    body.get("position_scope") if "position_scope" in body else None,
                )
            )
        except StaffingComparisonAlreadyRunningError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/schedule/{cycle_id}/staffing-comparisons/{task_id}")
    def get_staffing_comparison(
        cycle_id: int,
        task_id: str,
        position_scope: list[str] | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            task = staffing_comparisons.get_task(task_id, position_scope)
        except StaffingComparisonNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if int(task["cycle_id"]) != cycle_id:
            raise HTTPException(status_code=404, detail="找不到该周期的临时比较。")
        return jsonable(task)

    @app.get("/schedule/{cycle_id}/staffing-comparisons/{task_id}/comparisons/{comparison_key}/details")
    def get_staffing_comparison_details(
        cycle_id: int,
        task_id: str,
        comparison_key: str,
        position_scope: list[str] | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            task = staffing_comparisons.get_task(task_id, position_scope)
            if int(task["cycle_id"]) != cycle_id:
                raise HTTPException(status_code=404, detail="找不到该周期的临时比较。")
            return jsonable(staffing_comparisons.get_details(task_id, comparison_key, position_scope))
        except StaffingComparisonNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/schedule/{cycle_id}/staffing-comparisons/{task_id}/cancel")
    def cancel_staffing_comparison(cycle_id: int, task_id: str) -> dict[str, Any]:
        try:
            task = staffing_comparisons.cancel_task(task_id)
        except StaffingComparisonNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if int(task["cycle_id"]) != cycle_id:
            raise HTTPException(status_code=404, detail="找不到该周期的临时比较。")
        return jsonable(task)

    @app.delete("/schedule/{cycle_id}/staffing-comparisons/{task_id}")
    def discard_staffing_comparison(cycle_id: int, task_id: str) -> dict[str, bool]:
        try:
            task = staffing_comparisons.get_task(task_id)
        except StaffingComparisonNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if int(task["cycle_id"]) != cycle_id:
            raise HTTPException(status_code=404, detail="找不到该周期的临时比较。")
        staffing_comparisons.discard_task(task_id)
        return {"discarded": True}
