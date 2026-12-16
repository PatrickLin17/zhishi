from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException

from local_scheduler.db import Database
from local_scheduler.services.duty_roster_service import DutyRosterService


def register_duty_roster_routes(app: FastAPI, db: Database, jsonable: Callable[[Any], Any]) -> None:
    @app.get("/schedule/{cycle_id}/duty-rosters")
    def duty_roster_plans(cycle_id: int) -> list[dict[str, Any]]:
        return jsonable(DutyRosterService(db).list_plans(cycle_id))

    @app.post("/schedule/{cycle_id}/duty-rosters")
    def create_duty_roster(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return jsonable(DutyRosterService(db).create_plan(cycle_id, body))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.get("/schedule/{cycle_id}/duty-rosters/{plan_id}")
    def duty_roster_detail(cycle_id: int, plan_id: int) -> dict[str, Any]:
        try:
            return jsonable(DutyRosterService(db).get_plan(cycle_id, plan_id))
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.put("/schedule/{cycle_id}/duty-rosters/{plan_id}")
    def update_duty_roster(cycle_id: int, plan_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(DutyRosterService(db).update_plan(cycle_id, plan_id, body))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/duty-rosters/{plan_id}/preview")
    def preview_duty_roster(cycle_id: int, plan_id: int) -> dict[str, Any]:
        try:
            return jsonable(DutyRosterService(db).preview(cycle_id, plan_id))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/duty-rosters/{plan_id}/publish")
    def publish_duty_roster(cycle_id: int, plan_id: int) -> dict[str, Any]:
        try:
            return jsonable(DutyRosterService(db).publish(cycle_id, plan_id))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/duty-rosters/{plan_id}/assignments/{slot_id}/{duty_date}/{employee_id}/lock")
    def lock_duty_roster_assignment(cycle_id: int, plan_id: int, slot_id: int, duty_date: str, employee_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            payload = body or {}
            expected_version = payload.get("base_version_id")
            return jsonable(DutyRosterService(db).set_lock(
                cycle_id,
                plan_id,
                slot_id,
                duty_date,
                employee_id,
                bool(payload.get("is_locked", True)),
                int(expected_version) if expected_version is not None else None,
            ))
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/schedule/{cycle_id}/duty-rosters/{plan_id}/assignments/edit")
    def edit_duty_roster_assignment(cycle_id: int, plan_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(DutyRosterService(db).edit_assignment(cycle_id, plan_id, body))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
