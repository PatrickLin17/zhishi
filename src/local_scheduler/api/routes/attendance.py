from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query

from local_scheduler.db import Database
from local_scheduler.services.attendance_service import AttendanceService, AttendanceStateChangedError


def register_attendance_routes(app: FastAPI, db: Database, jsonable: Callable[[Any], Any]) -> None:
    @app.post("/attendance-exceptions/{cycle_id}/preview")
    def preview_attendance_exception(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(AttendanceService(db).preview_rows(cycle_id, [body], source="manual"))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"实际出勤检查失败：{error}") from error

    @app.post("/attendance-exceptions/{cycle_id}")
    def confirm_attendance_exception(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        row = body.get("row") if isinstance(body.get("row"), dict) else body
        try:
            return jsonable(AttendanceService(db).confirm_rows(cycle_id, [row], source="manual"))
        except AttendanceStateChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"确认实际出勤失败：{error}") from error

    @app.get("/attendance-exceptions/{cycle_id}")
    def list_attendance_exceptions(cycle_id: int, include_revoked: bool = Query(default=False)) -> list[dict[str, Any]]:
        try:
            return jsonable(AttendanceService(db).list(cycle_id, include_revoked=include_revoked))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.get("/attendance-differences/{cycle_id}")
    def attendance_differences(
        cycle_id: int,
        employee_id: int | None = Query(default=None),
        position_name: str = Query(default=""),
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
    ) -> dict[str, Any]:
        try:
            return jsonable(AttendanceService(db).differences(
                cycle_id,
                employee_id=employee_id,
                position_name=position_name,
                date_from=date_from,
                date_to=date_to,
            ))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"读取出勤差异失败：{error}") from error

    @app.get("/attendance-differences/{cycle_id}/{exception_id}")
    def attendance_difference_detail(cycle_id: int, exception_id: int) -> dict[str, Any]:
        try:
            return jsonable(AttendanceService(db).difference_detail(cycle_id, exception_id))
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.post("/attendance-exceptions/{cycle_id}/{exception_id}/correction-preview")
    def preview_attendance_correction(cycle_id: int, exception_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(AttendanceService(db).correction_preview(cycle_id, exception_id, body))
        except AttendanceStateChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"实际出勤改正检查失败：{error}") from error

    @app.post("/attendance-exceptions/{cycle_id}/{exception_id}/correct")
    def correct_attendance_exception(cycle_id: int, exception_id: int, body: dict[str, Any]) -> dict[str, Any]:
        changes = body.get("changes") if isinstance(body.get("changes"), dict) else {}
        try:
            return jsonable(AttendanceService(db).correct(cycle_id, exception_id, changes, body.get("write_guard") or {}))
        except AttendanceStateChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"实际出勤改正失败：{error}") from error

    @app.post("/attendance-exceptions/{cycle_id}/{exception_id}/revoke-preview")
    def preview_attendance_revoke(cycle_id: int, exception_id: int) -> dict[str, Any]:
        try:
            return jsonable(AttendanceService(db).revoke_preview(cycle_id, exception_id))
        except AttendanceStateChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"实际出勤撤销检查失败：{error}") from error

    @app.post("/attendance-exceptions/{cycle_id}/{exception_id}/revoke")
    def revoke_attendance_exception(cycle_id: int, exception_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return jsonable(AttendanceService(db).revoke(cycle_id, exception_id, body.get("write_guard") or {}))
        except AttendanceStateChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"实际出勤撤销失败：{error}") from error
