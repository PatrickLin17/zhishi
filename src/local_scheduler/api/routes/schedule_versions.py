from __future__ import annotations

from datetime import date
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query

from local_scheduler.db import Database
from local_scheduler.services.schedule_service import ScheduleService


def register_schedule_version_routes(
    app: FastAPI,
    db: Database,
    jsonable: Callable[[Any], Any],
    settings_payload: Callable[[Any], dict[str, Any]],
) -> None:
    @app.get("/schedule/{cycle_id}/view-summary")
    def schedule_view_summary(
        cycle_id: int,
        purpose: str,
        week_start: date | None = None,
        version_id: int | None = None,
        position_scope: list[str] | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            return jsonable(
                ScheduleService(db).schedule_view_summary(
                    cycle_id,
                    purpose,
                    week_start=week_start,
                    version_id=version_id,
                    position_scope=position_scope,
                )
            )
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error

    @app.get("/schedule/{cycle_id}/versions")
    def schedule_versions(cycle_id: int) -> list[dict[str, Any]]:
        return jsonable(ScheduleService(db).list_versions(cycle_id))

    @app.get("/schedule/{cycle_id}/versions/{version_id}/matrix")
    def schedule_version_matrix(cycle_id: int, version_id: int, row_axis: str = "date", column_axis: str = "employee") -> dict[str, Any]:
        try:
            with db.session() as conn:
                employee_label_fields = settings_payload(conn)["employee_label_fields"]
            return jsonable(ScheduleService(db).get_version_matrix(cycle_id, version_id, row_axis, column_axis, employee_label_fields))
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/versions/compare")
    def compare_schedule_versions(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        left = body.get("left_version_id") or body.get("base_version_id") or body.get("from_version_id")
        right = body.get("right_version_id") or body.get("target_version_id") or body.get("to_version_id")
        if left in (None, "") or right in (None, ""):
            raise HTTPException(status_code=400, detail="left_version_id and right_version_id are required.")
        try:
            return jsonable(ScheduleService(db).compare_versions(cycle_id, int(left), int(right)))
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/versions/{version_id}/rollback")
    def rollback_schedule_version(cycle_id: int, version_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        try:
            return jsonable(
                ScheduleService(db).rollback_to_version(
                    cycle_id,
                    version_id,
                    operator_name=str(body.get("operator_name") or "desktop"),
                    note=str(body.get("note") or ""),
                )
            )
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error

    @app.patch("/schedule/{cycle_id}/versions/{version_id}")
    def rename_schedule_version(cycle_id: int, version_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(
                ScheduleService(db).rename_version(
                    cycle_id,
                    version_id,
                    str(body.get("version_name") or ""),
                    str(body.get("note")) if body.get("note") is not None else None,
                )
            )
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error
