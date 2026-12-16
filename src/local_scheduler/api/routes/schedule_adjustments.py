from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query

from local_scheduler.db import Database
from local_scheduler.services.schedule_service import (
    AdjustmentRequestChangedError,
    BaseVersionChangedError,
    LockedAssignmentError,
    ScheduleService,
)


def register_schedule_adjustment_routes(
    app: FastAPI,
    db: Database,
    jsonable: Callable[[Any], Any],
    settings_payload: Callable[[Any], dict[str, Any]],
) -> None:
    @app.post("/schedule/{cycle_id}/candidates")
    def schedule_candidates(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).assignment_candidates(cycle_id, body))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.get("/schedule/{cycle_id}/adjustment-requests")
    def list_adjustment_requests(
        cycle_id: int,
        schedule_date: str | None = Query(default=None),
        shift_id: int | None = Query(default=None),
        employee_id: int | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        try:
            return jsonable(
                ScheduleService(db).list_adjustment_requests(
                    cycle_id,
                    schedule_date=schedule_date,
                    shift_id=shift_id,
                    employee_id=employee_id,
                )
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/adjustment-requests")
    def register_adjustment_request(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).register_adjustment_request(cycle_id, body))
        except AdjustmentRequestChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.get("/schedule/{cycle_id}/adjustment-requests/{request_id}")
    def get_adjustment_request(cycle_id: int, request_id: int) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).get_adjustment_request(cycle_id, request_id))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/adjustment-requests/{request_id}/preview")
    def preview_adjustment_request(cycle_id: int, request_id: int) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).preview_adjustment_request(cycle_id, request_id))
        except AdjustmentRequestChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/adjustment-requests/{request_id}/decision")
    def decide_adjustment_request(cycle_id: int, request_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(
                ScheduleService(db).decide_adjustment_request(
                    cycle_id,
                    request_id,
                    str(body.get("action") or ""),
                )
            )
        except AdjustmentRequestChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/adjustment-requests/{request_id}/apply")
    def apply_adjustment_request(cycle_id: int, request_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).apply_adjustment_request(cycle_id, request_id, body))
        except AdjustmentRequestChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/adjust/preview")
    def preview_schedule_adjust(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).preview_manual_adjust(cycle_id, body))
        except LockedAssignmentError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/adjust/apply")
    def apply_schedule_adjust(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).apply_manual_adjust(cycle_id, body))
        except BaseVersionChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except LockedAssignmentError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/local-reschedule/preview")
    def preview_local_reschedule(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            with db.session() as conn:
                employee_label_fields = settings_payload(conn)["employee_label_fields"]
            return jsonable(ScheduleService(db).local_reschedule_preview(cycle_id, body or {}, employee_label_fields))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/local-reschedule/apply")
    def apply_local_reschedule(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).apply_local_reschedule(cycle_id, body or {}))
        except BaseVersionChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/adjust")
    def adjust_schedule(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            conflicts = ScheduleService(db).manual_adjust(
                cycle_id,
                body.get("schedule_date"),
                int(body.get("employee_id")),
                int(body["shift_id"]) if body.get("shift_id") not in (None, "") else None,
                body.get("is_locked", False),
                str(body.get("reason") or ""),
                str(body.get("operator_name") or "desktop"),
                int(body["current_employee_id"]) if body.get("current_employee_id") not in (None, "") else None,
                body.get("force", False),
                str(body.get("position_name") or ""),
            )
        except LockedAssignmentError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return {"conflicts": jsonable(conflicts)}

    @app.post("/schedule/{cycle_id}/lock")
    def lock_schedule(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        conflicts = ScheduleService(db).set_lock(
            cycle_id,
            body.get("schedule_date"),
            int(body.get("employee_id")),
            bool(body.get("is_locked", True)),
            str(body.get("reason") or ""),
            str(body.get("operator_name") or "desktop"),
        )
        return {"conflicts": jsonable(conflicts)}

    @app.post("/schedule/{cycle_id}/batch-items/preview")
    def preview_batch_items(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).preview_batch_items(cycle_id, body))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/batch-items/apply")
    def apply_batch_items(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).apply_batch_items(cycle_id, body))
        except BaseVersionChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except LockedAssignmentError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
