from __future__ import annotations

import os
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from local_scheduler.db import Database
from local_scheduler.api.routes import (
    register_attendance_routes,
    register_duty_roster_routes,
    register_master_data_routes,
    register_rest_debt_routes,
    register_schedule_adjustment_routes,
    register_schedule_candidate_batch_routes,
    register_schedule_fairness_routes,
    register_schedule_job_routes,
    register_schedule_publication_routes,
    register_schedule_request_routes,
    register_schedule_version_routes,
    register_staffing_comparison_routes,
)
from local_scheduler.paths import runtime_root, state_root
from local_scheduler.repositories import AppRepository, ScheduleRepository
from local_scheduler.services.cycle_service import CycleService
from local_scheduler.services.attendance_service import AttendanceService, AttendanceStateChangedError
from local_scheduler.services.master_data_service import MasterDataService
from local_scheduler.services.rule_service import RuleService
from local_scheduler.services.settings_backup_service import (
    SettingsBackupService,
    SettingsBackupStaleError,
    SettingsBackupValidationError,
)
from local_scheduler.services.schedule_service import BaseVersionChangedError, ScheduleService
from local_scheduler.services.schedule_job_service import ScheduleJobService
from local_scheduler.services.schedule_candidate_batch_service import ScheduleCandidateBatchService
from local_scheduler.services.staffing_comparison_service import StaffingComparisonService


if TYPE_CHECKING:
    from local_scheduler.services.import_service import ImportResult, ImportService


def _jsonable(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    return value


def _body_path(body: dict[str, Any], key: str = "path") -> Path:
    raw = str(body.get(key) or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail=f"Missing {key}.")
    return Path(raw).expanduser().resolve()


def _require_cycle_id(body: dict[str, Any]) -> int:
    cycle_id = body.get("cycle_id")
    if cycle_id in (None, ""):
        raise HTTPException(status_code=400, detail="Missing cycle_id.")
    return int(cycle_id)


def _require_list(body: dict[str, Any], key: str) -> list[Any]:
    value = body.get(key)
    if not isinstance(value, list) or not value:
        raise HTTPException(status_code=400, detail=f"{key} must be a non-empty list.")
    return value


def _import_response(result: ImportResult) -> dict[str, Any]:
    return {
        "imported": result.imported,
        "warnings": result.warnings,
        "mapping": result.mapping,
        "impact_summary": result.impact_summary,
    }


def _import_service(db: Database) -> ImportService:
    """Import the Excel stack only on endpoints that actually read or write workbooks."""
    from local_scheduler.services.import_service import ImportService

    return ImportService(db)


DATE_FORMATS = {"yyyy-mm-dd", "yyyy/m/d", "m月d日"}
IDENTITY_FIELDS = {"name", "alias", "employee_code"}
DEFAULT_IDENTITY_FIELDS = ["name", "employee_code"]


def _settings_payload(conn) -> dict[str, Any]:
    settings = AppRepository(conn).get_json("ui_settings", {}) or {}
    date_format = str(settings.get("date_format") or "yyyy-mm-dd")
    if date_format not in DATE_FORMATS:
        date_format = "yyyy-mm-dd"
    employee_label_fields = settings.get("employee_label_fields") or DEFAULT_IDENTITY_FIELDS
    if not isinstance(employee_label_fields, list):
        employee_label_fields = DEFAULT_IDENTITY_FIELDS
    employee_label_fields = [str(item) for item in employee_label_fields if str(item) in IDENTITY_FIELDS]
    if len(dict.fromkeys(employee_label_fields)) != 2:
        employee_label_fields = DEFAULT_IDENTITY_FIELDS
    return {"date_format": date_format, "employee_label_fields": list(dict.fromkeys(employee_label_fields))}


def _default_export_path(prefix: str, cycle_id: int) -> Path:
    out_dir = state_root() / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / f"{prefix}_{cycle_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"


def _default_template_export_path(prefix: str) -> Path:
    out_dir = state_root() / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"


def _overview_recent_changes(
    employees: list[dict[str, Any]],
    positions: list[dict[str, Any]],
    schedule_changes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in employees:
        changed_at = str(row.get("updated_at") or "").strip()
        if not changed_at:
            continue
        target = str(row.get("name") or row.get("employee_code") or "").strip()
        code = str(row.get("employee_code") or "").strip()
        rows.append(
            {
                "id": f"employee:{row.get('id')}",
                "source": "人员",
                "target": f"{target} / {code}" if target and code and target != code else target or code,
                "change": "人员资料更新",
                "changed_at": changed_at,
            }
        )
    for row in positions:
        changed_at = str(row.get("updated_at") or "").strip()
        if not changed_at:
            continue
        rows.append(
            {
                "id": f"position:{row.get('position_name')}",
                "source": "岗位",
                "target": str(row.get("position_name") or "").strip(),
                "change": "岗位配置更新",
                "changed_at": changed_at,
            }
        )
    for row in schedule_changes:
        changed_at = str(row.get("created_at") or "").strip()
        if not changed_at:
            continue
        reason = str(row.get("reason") or "").strip()
        old_shift = str(row.get("old_shift_name") or row.get("old_content") or "").strip()
        new_shift = str(row.get("new_shift_name") or row.get("new_content") or "").strip()
        rows.append(
            {
                "id": f"schedule:{row.get('id')}",
                "source": "班表",
                "target": str(row.get("employee_name") or row.get("employee_code") or "").strip(),
                "change": reason or f"{old_shift or '空'} -> {new_shift or '空'}",
                "changed_at": changed_at,
            }
        )
    return _group_recent_changes(rows)


def _parse_change_time(value: object) -> datetime:
    text = str(value or "").strip()
    if not text:
        return datetime.min
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return datetime.min


def _group_recent_changes(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sorted_rows = sorted(rows, key=lambda item: _parse_change_time(item.get("changed_at")))
    groups: list[dict[str, Any]] = []
    active_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for row in sorted_rows:
        key = (str(row.get("source") or ""), str(row.get("change") or ""))
        changed_at = _parse_change_time(row.get("changed_at"))
        current = active_by_key.get(key)
        if (
            current
            and (changed_at - current["_window_start"]).total_seconds() <= 600
        ):
            current["details"].append(row)
            if changed_at >= current["_changed_time"]:
                current["_changed_time"] = changed_at
                current["changed_at"] = row.get("changed_at")
            continue
        groups.append(
            {
                "id": f"{key[0]}:{key[1]}:{row.get('changed_at')}",
                "source": row.get("source", ""),
                "change": row.get("change", ""),
                "changed_at": row.get("changed_at", ""),
                "details": [row],
                "_key": key,
                "_window_start": changed_at,
                "_changed_time": changed_at,
            }
        )
        active_by_key[key] = groups[-1]
    for group in groups:
        details = group["details"]
        count = len(details)
        targets = [str(item.get("target") or "").strip() for item in details if str(item.get("target") or "").strip()]
        group["count"] = count
        group["summary"] = targets[0] if count == 1 and targets else f"{count} 条{group.get('change') or '变更'}"
        group.pop("_key", None)
        group.pop("_window_start", None)
        group.pop("_changed_time", None)
    return sorted(groups, key=lambda item: _parse_change_time(item.get("changed_at")), reverse=True)


def create_app(db_path: str | Path | None = None, token: str | None = None) -> FastAPI:
    db = Database(db_path)
    db.initialize()
    schedule_jobs = ScheduleJobService(db)
    candidate_batches = ScheduleCandidateBatchService(db)
    staffing_comparisons = StaffingComparisonService(db)
    settings_backups = SettingsBackupService(db)
    api_token = token if token is not None else os.environ.get("LOCAL_SCHEDULER_API_TOKEN", "")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            staffing_comparisons.shutdown()
            candidate_batches.shutdown()
            schedule_jobs.shutdown()

    app = FastAPI(title="Local Scheduler Desktop API", version="0.1.0", lifespan=lifespan)
    app.state.schedule_jobs = schedule_jobs
    app.state.candidate_batches = candidate_batches
    app.state.staffing_comparisons = staffing_comparisons
    app.state.settings_backups = settings_backups

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost", "http://127.0.0.1", "file://"],
        allow_origin_regex=r"^http://(localhost|127\.0\.0\.1):\d+$",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        if api_token and request.headers.get("x-scheduler-token") != api_token:
            return JSONResponse({"detail": "Invalid scheduler API token."}, status_code=401)
        return await call_next(request)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "db_path": str(db.path),
            "runtime_root": str(runtime_root()),
        }

    @app.get("/overview")
    def overview() -> dict[str, Any]:
        master = MasterDataService(db)
        cycles = CycleService(db).list_cycles()
        last_cycle_id = CycleService(db).last_cycle_id()
        conflicts = ScheduleService(db).conflict_rows(last_cycle_id) if last_cycle_id else []
        changes = ScheduleService(db).change_log_rows(last_cycle_id) if last_cycle_id else []
        employees = master.employees()
        shifts = master.shifts()
        positions = master.positions()
        productivity = master.productivity_rows()
        recent_changes = _overview_recent_changes(
            [dict(row) for row in employees],
            [dict(row) for row in positions],
            [dict(row) for row in changes],
        )
        return _jsonable(
            {
                "db_path": db.path,
                "last_cycle_id": last_cycle_id,
                "current_cycle": next((cycle for cycle in cycles if cycle.id == last_cycle_id), None),
                "counts": {
                    "employees": len(employees),
                    "active_employees": len([row for row in employees if row.get("status") == "active"]),
                    "shifts": len(shifts),
                    "positions": len(positions),
                    "productivity": len(productivity),
                    "cycles": len(cycles),
                    "open_conflicts": len(
                        [
                            row
                            for row in conflicts
                            if row.get("resolution_status", "open") not in {"offline_resolved", "closed"}
                        ]
                    ),
                    "recent_changes": len(recent_changes),
                },
                "recent_conflicts": conflicts[:8],
                "recent_changes": recent_changes[:8],
            }
        )

    @app.get("/cycles")
    def cycles() -> list[dict[str, Any]]:
        return _jsonable(CycleService(db).list_cycles())

    @app.post("/cycles")
    def create_cycle(body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name") or "").strip()
        start_date = str(body.get("start_date") or "").strip()
        end_date = str(body.get("end_date") or "").strip()
        if not name or not start_date or not end_date:
            raise HTTPException(status_code=400, detail="name, start_date and end_date are required.")
        cycle_id = CycleService(db).create_cycle(name, date.fromisoformat(start_date), date.fromisoformat(end_date))
        return {"id": cycle_id}

    register_master_data_routes(app, db, _jsonable, _require_list)

    @app.get("/rules")
    def rules() -> list[dict[str, Any]]:
        return _jsonable(RuleService(db).rule_rows())

    @app.get("/rule-templates")
    def rule_templates() -> dict[str, Any]:
        return _jsonable(RuleService(db).template_payload())

    @app.get("/rule-settings")
    def rule_settings() -> dict[str, Any]:
        return _jsonable(RuleService(db).settings_payload())

    @app.post("/rule-templates/preview")
    def preview_rule_template(body: dict[str, Any]) -> dict[str, Any]:
        template_id = str(body.get("template_id") or "").strip()
        if not template_id:
            raise HTTPException(status_code=400, detail="Missing template_id.")
        try:
            return _jsonable(RuleService(db).preview_template(template_id))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.put("/rule-settings")
    def save_rule_settings(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return _jsonable(
                RuleService(db).save_settings(
                    _require_list(body, "rows"),
                    str(body.get("template_id") or "").strip(),
                )
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/rule-templates/apply")
    def apply_rule_template(body: dict[str, Any]) -> dict[str, Any]:
        template_id = str(body.get("template_id") or "").strip()
        if not template_id:
            raise HTTPException(status_code=400, detail="Missing template_id.")
        try:
            return _jsonable(RuleService(db).apply_template(template_id))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.put("/rules")
    def save_rules(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {"saved": RuleService(db).save_rule_rows(rows)}

    @app.post("/rules/reset")
    def reset_rules() -> dict[str, Any]:
        return {"saved": RuleService(db).reset_rule_rows()}

    register_rest_debt_routes(app, db, _jsonable)

    @app.get("/settings")
    def settings() -> dict[str, Any]:
        with db.session() as conn:
            return _settings_payload(conn)

    @app.get("/staffing-policy")
    def staffing_policy() -> dict[str, Any]:
        with db.session() as conn:
            return AppRepository(conn).staffing_policy()

    @app.put("/staffing-policy")
    def save_staffing_policy(body: dict[str, Any]) -> dict[str, Any]:
        if "holidays" not in body:
            raise HTTPException(status_code=400, detail="Missing holidays.")
        try:
            with db.session() as conn:
                return AppRepository(conn).save_staffing_policy(body["holidays"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/settings")
    def save_settings(body: dict[str, Any]) -> dict[str, Any]:
        with db.session() as conn:
            current = _settings_payload(conn)
            date_format = str(body.get("date_format") or current["date_format"])
            if date_format not in DATE_FORMATS:
                raise HTTPException(status_code=400, detail="Unsupported date_format.")
            employee_label_fields = body.get("employee_label_fields", current["employee_label_fields"])
            if not isinstance(employee_label_fields, list):
                raise HTTPException(status_code=400, detail="employee_label_fields must be a list.")
            cleaned_fields = [str(item) for item in employee_label_fields if str(item) in IDENTITY_FIELDS]
            cleaned_fields = list(dict.fromkeys(cleaned_fields))
            if len(cleaned_fields) != 2:
                raise HTTPException(status_code=400, detail="employee_label_fields must choose exactly two of name, alias and employee_code.")
            AppRepository(conn).set_json(
                "ui_settings",
                {"date_format": date_format, "employee_label_fields": cleaned_fields},
            )
            return _settings_payload(conn)

    @app.post("/settings-backups/export")
    def export_settings_backup(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return _jsonable(
                settings_backups.export_file(
                    _body_path(body),
                    body.get("local_preferences"),
                )
            )
        except (OSError, SettingsBackupValidationError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/settings-backups/preview")
    def preview_settings_backup(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return _jsonable(
                settings_backups.preview_file(
                    _body_path(body),
                    body.get("current_local_preferences"),
                )
            )
        except (OSError, SettingsBackupValidationError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.post("/settings-backups/apply")
    def apply_settings_backup(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return _jsonable(
                settings_backups.apply_preview(
                    str(body.get("preview_id") or ""),
                    str(body.get("content_digest") or ""),
                    str(body.get("baseline_version") or ""),
                    body.get("current_local_preferences"),
                )
            )
        except SettingsBackupStaleError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except SettingsBackupValidationError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.get("/import-aliases")
    def import_aliases() -> dict[str, Any]:
        with db.session() as conn:
            return _jsonable(AppRepository(conn).get_json("import_aliases", {"employees": {}, "positions": {}, "shifts": {}}))

    @app.put("/import-aliases")
    def save_import_aliases(body: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "employees": body.get("employees") if isinstance(body.get("employees"), dict) else {},
            "positions": body.get("positions") if isinstance(body.get("positions"), dict) else {},
            "shifts": body.get("shifts") if isinstance(body.get("shifts"), dict) else {},
        }
        with db.session() as conn:
            AppRepository(conn).set_json("import_aliases", payload)
        return payload

    @app.post("/imports/{import_type}/validate")
    def preview_import(import_type: str, body: dict[str, Any]) -> dict[str, Any]:
        if import_type in {"demand", "demand_matrix"}:
            raise HTTPException(status_code=410, detail="周期人数导入已停用；请在岗位页维护人数上下限，周期页只导入流入量预测。")
        importer = _import_service(db)
        try:
            report = importer.preview_import(
                import_type=import_type,
                path=_body_path(body),
                cycle_id=int(body.get("cycle_id")) if body.get("cycle_id") not in (None, "") else None,
                sheet_name=body.get("sheet_name", 0),
                header_row=int(body.get("header_row") or 1),
                mapping=body.get("mapping") or None,
                options=body.get("options") or None,
                profile_id=body.get("profile_id"),
                mode=str(body.get("mode") or "matrix"),
                position_scope=body.get("position_scope") if "position_scope" in body else None,
            )
            return _jsonable(report)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"导入预检失败：{error}") from error

    @app.post("/imports/{import_type}/commit")
    def confirm_import(import_type: str, body: dict[str, Any]) -> dict[str, Any]:
        if import_type in {"demand", "demand_matrix"}:
            raise HTTPException(status_code=410, detail="周期人数导入已停用；旧数据请先预览并停用。")
        rows = body.get("rows") or []
        if not isinstance(rows, list) or not rows:
            raise HTTPException(status_code=400, detail="没有可确认导入的有效行。")
        importer = _import_service(db)
        try:
            return _import_response(
                importer.confirm_import(
                    import_type=import_type,
                    rows=rows,
                    cycle_id=int(body.get("cycle_id")) if body.get("cycle_id") not in (None, "") else None,
                    mapping=body.get("mapping") or None,
                    sheet_name=body.get("sheet_name", ""),
                    clear_previous=bool(body.get("clear_previous", True)),
                    operator_name=str(body.get("operator_name") or "本机用户"),
                    position_scope=body.get("position_scope") if "position_scope" in body else None,
                )
            )
        except AttendanceStateChangedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"确认导入失败：{error}") from error

    @app.post("/imports/{import_type}")
    def run_import(import_type: str, body: dict[str, Any]) -> dict[str, Any]:
        importer = _import_service(db)
        path = _body_path(body)
        sheet_name = body.get("sheet_name", 0)
        header_row = int(body.get("header_row") or 1)
        mapping = body.get("mapping") or None
        cycle_id = int(body.get("cycle_id")) if body.get("cycle_id") not in (None, "") else None
        if import_type in {"employee", "employees"}:
            return _import_response(importer.import_employees(path, sheet_name, header_row, mapping))
        if import_type in {"shift", "shifts"}:
            return _import_response(importer.import_shifts(path, sheet_name, header_row, mapping))
        if import_type in {"productivity", "cpd"}:
            return _import_response(importer.import_productivity(path, sheet_name, header_row, mapping))
        if import_type == "demand":
            raise HTTPException(status_code=410, detail="周期人数导入已停用；请在岗位页维护人数上下限。")
        if import_type == "forecast":
            if cycle_id is None:
                raise HTTPException(status_code=400, detail="cycle_id is required for forecast imports.")
            return _import_response(importer.import_forecast(cycle_id, path, sheet_name, header_row, mapping))
        if import_type in {"demand_matrix", "request_matrix"}:
            if cycle_id is None:
                raise HTTPException(status_code=400, detail="cycle_id is required for matrix imports.")
            from local_scheduler.importers.request_parser import DemandSheetOptions

            options = DemandSheetOptions(**(body.get("options") or {"sheet_name": sheet_name, "header_row": header_row}))
            if import_type == "demand_matrix":
                raise HTTPException(status_code=410, detail="周期人数矩阵导入已停用；请在岗位页维护人数上下限。")
            return _import_response(importer.import_request_matrix(cycle_id, path, options))
        if import_type in {"request_collection", "requests"}:
            if cycle_id is None:
                raise HTTPException(status_code=400, detail="cycle_id is required for request imports.")
            return _import_response(
                importer.import_request_collection_template(
                    cycle_id,
                    path,
                    body.get("profile_id"),
                    bool(body.get("clear_previous", True)),
                    body.get("position_scope") if "position_scope" in body else None,
                )
            )
        if import_type in {"schedule_adjustments", "schedule_template_adjustments"}:
            if cycle_id is None:
                raise HTTPException(status_code=400, detail="cycle_id is required for schedule adjustment imports.")
            if import_type == "schedule_template_adjustments":
                return _import_response(importer.import_schedule_template_adjustments(cycle_id, path, body.get("profile_id")))
            return _import_response(importer.import_schedule_adjustments(cycle_id, path))
        raise HTTPException(status_code=404, detail=f"Unsupported import type: {import_type}")

    @app.post("/import-sheets")
    def import_sheets(body: dict[str, Any]) -> dict[str, Any]:
        return {"sheets": _import_service(db).excel.list_sheets(_body_path(body))}

    register_attendance_routes(app, db, _jsonable)

    @app.post("/imports/forecast/preview")
    def preview_forecast_import(body: dict[str, Any]) -> dict[str, Any]:
        cycle_id = _require_cycle_id(body)
        preview = _import_service(db).preview_forecast_intervals(
            cycle_id,
            _body_path(body),
            body.get("sheet_name", 0),
            int(body.get("header_row") or 1),
            body.get("mapping") or None,
            str(body.get("correction_mode") or "preserve"),
        )
        return _jsonable(preview)

    @app.post("/imports/forecast/confirm")
    def confirm_forecast_import(body: dict[str, Any]) -> dict[str, Any]:
        cycle_id = _require_cycle_id(body)
        rows = body.get("rows") or []
        if not isinstance(rows, list) or not rows:
            raise HTTPException(status_code=400, detail="没有可确认的流入量预测行。")
        return _import_response(
            _import_service(db).confirm_forecast_intervals(
                cycle_id,
                rows,
                body.get("mapping") or None,
                body.get("sheet_name", ""),
                str(body.get("correction_mode") or "preserve"),
            )
        )

    @app.get("/demand/{cycle_id}")
    def demand_rows(cycle_id: int) -> list[dict[str, Any]]:
        return _jsonable(ScheduleService(db).demand_rows(cycle_id))

    @app.put("/demand/{cycle_id}")
    def save_demand_rows(cycle_id: int, rows: list[dict[str, Any]]) -> dict[str, Any]:
        del cycle_id, rows
        raise HTTPException(status_code=410, detail="周期人数编辑已停用；请在岗位页维护长期人数上下限。")

    @app.get("/demand/{cycle_id}/retirement-preview")
    def legacy_demand_retirement_preview(cycle_id: int) -> dict[str, Any]:
        try:
            return _jsonable(ScheduleService(db).legacy_demand_retirement_preview(cycle_id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/demand/{cycle_id}/retire")
    def retire_legacy_demand_rows(cycle_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return _jsonable(ScheduleService(db).retire_legacy_demands(cycle_id, body.get("write_guard")))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/forecast/{cycle_id}")
    def forecast_rows(cycle_id: int) -> list[dict[str, Any]]:
        return _jsonable(ScheduleService(db).forecast_rows(cycle_id))

    @app.put("/forecast/{cycle_id}/corrections")
    def save_forecast_corrections(cycle_id: int, body: dict[str, Any]) -> dict[str, int]:
        rows = body.get("rows") or []
        if not isinstance(rows, list) or not rows:
            raise HTTPException(status_code=400, detail="没有可保存的预测修正。")
        try:
            with db.session() as conn:
                saved = ScheduleRepository(conn).update_forecast_corrections(cycle_id, rows)
            return {"saved": saved}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    register_schedule_request_routes(app, db, _jsonable)

    @app.post("/schedule/{cycle_id}/run")
    def run_schedule(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        try:
            result = ScheduleService(db).auto_schedule(
                cycle_id,
                use_position_defaults=bool(body.get("use_position_defaults", True)),
                use_forecast_capacity=bool(body.get("use_forecast_capacity", True)),
                max_time_seconds=body.get("max_time_seconds"),
                staffing_strategy=body.get("staffing_strategy"),
                position_scope=body.get("position_scope") if "position_scope" in body else None,
            )
        except BaseVersionChangedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _jsonable(result)

    register_schedule_job_routes(app, schedule_jobs, _jsonable)
    register_staffing_comparison_routes(app, staffing_comparisons, _jsonable)
    register_schedule_candidate_batch_routes(app, db, candidate_batches, _jsonable, _settings_payload)

    @app.get("/schedule/{cycle_id}/preflight")
    def schedule_preflight(
        cycle_id: int,
        position_scope: list[str] | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            return _jsonable(ScheduleService(db).schedule_preflight(cycle_id, position_scope))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/schedule/{cycle_id}/leave-impact")
    def leave_impact(cycle_id: int, as_of_date: str | None = None) -> dict[str, Any]:
        try:
            effective_date = date.fromisoformat(as_of_date) if as_of_date else None
            return _jsonable(ScheduleService(db).leave_impact(cycle_id, effective_date))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    register_schedule_fairness_routes(app, db, _jsonable)

    @app.get("/schedule/{cycle_id}/matrix")
    def schedule_matrix(cycle_id: int, row_axis: str = "date", column_axis: str = "employee") -> dict[str, Any]:
        with db.session() as conn:
            employee_label_fields = _settings_payload(conn)["employee_label_fields"]
        return _jsonable(ScheduleService(db).schedule_matrix(cycle_id, row_axis, column_axis, employee_label_fields))

    register_schedule_version_routes(app, db, _jsonable, _settings_payload)

    register_schedule_publication_routes(app, db, _jsonable)
    register_duty_roster_routes(app, db, _jsonable)
    register_schedule_adjustment_routes(app, db, _jsonable, _settings_payload)

    @app.get("/conflicts/{cycle_id}")
    def conflicts(cycle_id: int) -> list[dict[str, Any]]:
        return _jsonable(ScheduleService(db).conflict_rows(cycle_id))

    @app.post("/conflicts/{conflict_id}/resolve")
    def resolve_conflict(conflict_id: int, body: dict[str, Any]) -> dict[str, Any]:
        ScheduleService(db).resolve_conflict_offline(
            conflict_id,
            str(body.get("note") or ""),
            str(body.get("operator_name") or "desktop"),
        )
        return {"resolved": True}

    @app.post("/exports/{export_type}")
    def run_export(export_type: str, body: dict[str, Any]) -> dict[str, Any]:
        from local_scheduler.exports import ExcelExporter

        exporter = ExcelExporter(db)
        if export_type in {"employee_template", "employees_template"}:
            path = Path(body["path"]).expanduser().resolve() if body.get("path") else _default_template_export_path(export_type)
            result = exporter.export_employee_template(path)
            return {"path": str(result)}
        cycle_id = _require_cycle_id(body)
        path = Path(body["path"]).expanduser().resolve() if body.get("path") else _default_export_path(export_type, cycle_id)
        version_id = int(body["version_id"]) if body.get("version_id") not in (None, "") else None
        try:
            if export_type in {"final", "final_schedule"}:
                result = exporter.export_final_schedule(cycle_id, path, body.get("formats"), version_id)
            elif export_type in {"conflict", "conflicts"}:
                result = exporter.export_conflict_report(cycle_id, path, version_id)
            elif export_type == "bundle":
                result = exporter.export_schedule_bundle(cycle_id, path, version_id)
            elif export_type in {"fairness_ledger", "fairness"}:
                result = exporter.export_fairness_ledger(cycle_id, path, version_id)
            elif export_type in {"existing_style", "existing"}:
                result = exporter.export_existing_style_schedule(cycle_id, path, body.get("profile_id"), version_id)
            elif export_type in {"request_template", "requests"}:
                if version_id is not None:
                    raise ValueError("需求模板只反映当前周期输入，不属于历史班表版本；请清除版本选择后再导出。")
                result = exporter.export_request_template(
                    cycle_id,
                    path,
                    body.get("position_scope") if "position_scope" in body else None,
                )
            elif export_type in {"duty_roster", "duty"}:
                plan_id = int(body["duty_roster_id"])
                result = exporter.export_duty_roster(cycle_id, plan_id, path)
            elif export_type in {"attendance_differences", "attendance"}:
                report = AttendanceService(db).differences(
                    cycle_id,
                    employee_id=int(body["employee_id"]) if body.get("employee_id") not in (None, "") else None,
                    position_name=str(body.get("position_name") or ""),
                    date_from=str(body.get("date_from") or ""),
                    date_to=str(body.get("date_to") or ""),
                )
                result = exporter.export_attendance_differences(cycle_id, path, report=report)
            else:
                raise HTTPException(status_code=404, detail=f"Unsupported export type: {export_type}")
        except ValueError as error:
            raise HTTPException(status_code=404 if "找不到" in str(error) else 400, detail=str(error)) from error
        response = {"path": str(result)}
        if export_type in {"attendance_differences", "attendance"}:
            response["conclusion"] = report["conclusion"]
            response["exported_rows"] = len(report["rows"])
        return response

    return app
