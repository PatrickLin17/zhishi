from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException

from local_scheduler.db import Database
from local_scheduler.services.master_data_service import MasterDataInUseError, MasterDataService


def register_master_data_routes(
    app: FastAPI,
    db: Database,
    _jsonable: Callable[[Any], Any],
    _require_list: Callable[[dict[str, Any], str], list[Any]],
) -> None:
    @app.get("/employees")
    def employees() -> list[dict[str, Any]]:
        return _jsonable(MasterDataService(db).employees())

    @app.put("/employees")
    def save_employees(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {"saved": MasterDataService(db).save_employees(rows)}

    @app.post("/employees/delete-preview")
    def preview_employee_delete(body: dict[str, Any]) -> dict[str, Any]:
        return _jsonable(MasterDataService(db).preview_employee_deletion([int(value) for value in _require_list(body, "ids")]))

    @app.delete("/employees")
    def delete_employees(body: dict[str, Any]) -> dict[str, Any]:
        try:
            ids = [int(value) for value in _require_list(body, "ids")]
            service = MasterDataService(db)
            preview = service.preview_employee_deletion(ids)
            return {
                "deleted": service.delete_employees(ids),
                "removed_references": preview["removable_references"],
            }
        except MasterDataInUseError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/positions")
    def positions() -> list[dict[str, Any]]:
        return _jsonable(MasterDataService(db).positions())

    @app.put("/positions")
    def save_positions(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {"saved": MasterDataService(db).save_positions(rows)}

    @app.delete("/positions")
    def delete_positions(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return {"deleted": MasterDataService(db).delete_positions([str(value) for value in _require_list(body, "position_names")])}
        except MasterDataInUseError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/position-shift-staffing")
    def position_shift_staffing() -> list[dict[str, Any]]:
        return _jsonable(MasterDataService(db).position_shift_staffing_rows())

    @app.put("/position-shift-staffing")
    def save_position_shift_staffing(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {"saved": MasterDataService(db).save_position_shift_staffing(rows)}

    @app.get("/shifts")
    def shifts() -> list[dict[str, Any]]:
        return _jsonable(MasterDataService(db).shifts())

    @app.post("/shifts/time-preview")
    def preview_shift_time(row: dict[str, Any]) -> dict[str, Any]:
        return _jsonable(MasterDataService(db).preview_shift_time(row))

    @app.put("/shifts")
    def save_shifts(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {"saved": MasterDataService(db).save_shifts(rows)}

    @app.delete("/shifts")
    def delete_shifts(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return {"deleted": MasterDataService(db).delete_shifts([int(value) for value in _require_list(body, "ids")])}
        except MasterDataInUseError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/productivity")
    def productivity() -> dict[str, Any]:
        master = MasterDataService(db)
        return _jsonable(
            {
                "position_rows": master.productivity_rows(),
                "personal_rows": master.personal_productivity_rows(),
            }
        )

    @app.put("/productivity")
    def save_productivity(body: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
        master = MasterDataService(db)
        if isinstance(body, list):
            return {"saved": master.save_productivity(body)}
        position_rows = body.get("position_rows") or []
        personal_rows = body.get("personal_rows") or []
        saved = master.save_productivity(position_rows) if position_rows else 0
        personal_saved, warnings = master.save_personal_productivity(personal_rows) if personal_rows else (0, [])
        return {"saved": saved, "personal_saved": personal_saved, "warnings": warnings}

    @app.delete("/productivity/personal")
    def delete_personal_productivity(body: dict[str, Any]) -> dict[str, Any]:
        pairs = _require_list(body, "pairs")
        if not all(isinstance(item, dict) for item in pairs):
            raise HTTPException(status_code=400, detail="pairs must contain objects.")
        return {"deleted": MasterDataService(db).delete_personal_productivity(pairs)}
