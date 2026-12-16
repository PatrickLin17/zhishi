from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException

from local_scheduler.db import Database
from local_scheduler.services.schedule_service import PublicationStateChangedError, ScheduleService


def register_schedule_publication_routes(app: FastAPI, db: Database, jsonable: Callable[[Any], Any]) -> None:
    @app.get("/schedule/{cycle_id}/publication")
    def schedule_publication_status(cycle_id: int) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).publication_status(cycle_id))
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error

    @app.get("/schedule/{cycle_id}/publications")
    def schedule_publication_history(cycle_id: int) -> list[dict[str, Any]]:
        try:
            ScheduleService(db).publication_status(cycle_id)
            return jsonable(ScheduleService(db).list_schedule_publications(cycle_id))
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/publications/preview")
    def preview_schedule_publication(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        version_id = body.get("version_id")
        try:
            return jsonable(
                ScheduleService(db).publication_preview(
                    cycle_id,
                    int(version_id) if version_id not in (None, "") else None,
                )
            )
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/publications")
    def publish_schedule(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        version_id = body.get("version_id")
        write_guard = body.get("write_guard")
        if version_id in (None, "") or not isinstance(write_guard, dict):
            raise HTTPException(status_code=400, detail="请先生成发布预览，并提交 version_id 与 write_guard。")
        try:
            return jsonable(
                ScheduleService(db).publish_schedule_version(
                    cycle_id,
                    int(version_id),
                    operator_name=str(body.get("operator_name") or "desktop"),
                    note=str(body.get("note") or ""),
                    write_guard=write_guard,
                )
            )
        except PublicationStateChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/publications/{publication_id}/withdraw")
    def withdraw_schedule_publication(cycle_id: int, publication_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        try:
            return jsonable(
                ScheduleService(db).withdraw_schedule_publication(
                    cycle_id,
                    operator_name=str(body.get("operator_name") or "desktop"),
                    note=str(body.get("note") or ""),
                    expected_publication_id=publication_id,
                )
            )
        except PublicationStateChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error

    @app.get("/schedule/{cycle_id}/publications/{publication_id}/deliveries")
    def schedule_publication_deliveries(cycle_id: int, publication_id: int) -> dict[str, Any]:
        try:
            return jsonable(ScheduleService(db).list_publication_deliveries(cycle_id, publication_id))
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/publications/{publication_id}/deliveries/status")
    def set_schedule_publication_delivery_status(cycle_id: int, publication_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(
                ScheduleService(db).set_publication_delivery_status(
                    cycle_id,
                    publication_id,
                    list(body.get("delivery_ids") or []),
                    str(body.get("status") or ""),
                    operator_name=str(body.get("operator_name") or "desktop"),
                    note=str(body.get("note") or ""),
                )
            )
        except PublicationStateChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error
