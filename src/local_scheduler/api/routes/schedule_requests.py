from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException

from local_scheduler.db import Database
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import RequestDecisionChangedError, ScheduleService


IMPORTED_REQUEST_SOURCES = {"existing_request_template", "existing_request_template_remark", "request_matrix"}


def register_schedule_request_routes(
    app: FastAPI,
    db: Database,
    jsonable: Callable[[Any], Any],
) -> None:
    @app.get("/requests/{cycle_id}")
    def request_rows(cycle_id: int) -> list[dict[str, Any]]:
        return jsonable(ScheduleService(db).request_rows(cycle_id))

    @app.get("/requests/{cycle_id}/workflow")
    def request_workflow_snapshot(cycle_id: int) -> dict[str, Any]:
        return jsonable(ScheduleService(db).request_workflow_snapshot(cycle_id))

    @app.get("/requests/{cycle_id}/{request_id}/history")
    def request_workflow_history(cycle_id: int, request_id: int) -> list[dict[str, Any]]:
        try:
            return jsonable(ScheduleService(db).request_workflow_history(cycle_id, request_id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/requests/{cycle_id}/{request_id}/decision")
    def decide_request(cycle_id: int, request_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(
                ScheduleService(db).decide_request(
                    cycle_id,
                    request_id,
                    body.get("decision"),
                    body.get("write_guard"),
                )
            )
        except RequestDecisionChangedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/requests/{cycle_id}/imported")
    def clear_imported_requests(cycle_id: int) -> dict[str, Any]:
        with db.session() as conn:
            deleted = ScheduleRepository(conn).delete_requests_by_sources(cycle_id, IMPORTED_REQUEST_SOURCES)
        return {"deleted": deleted}
