from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from local_scheduler.api import create_app


def main() -> int:
    out_dir = ROOT / "tmp" / "api_smoke"
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    token = "api-smoke-token"
    app = create_app(db_path, token=token)
    client = TestClient(app, headers={"x-scheduler-token": token})

    health = client.get("/health")
    if health.status_code != 200 or not health.json().get("ok"):
        print(f"health failed: {health.status_code} {health.text}")
        return 1

    unauthorized = TestClient(app).get("/overview")
    if unauthorized.status_code != 401:
        print(f"token guard failed: {unauthorized.status_code} {unauthorized.text}")
        return 1

    settings = client.get("/settings")
    if (
        settings.status_code != 200
        or settings.json().get("date_format") != "yyyy-mm-dd"
        or settings.json().get("employee_label_fields") != ["name", "employee_code"]
    ):
        print(f"settings default failed: {settings.status_code} {settings.text}")
        return 1
    saved_settings = client.put("/settings", json={"date_format": "m月d日", "employee_label_fields": ["alias", "employee_code"]})
    if (
        saved_settings.status_code != 200
        or saved_settings.json().get("date_format") != "m月d日"
        or saved_settings.json().get("employee_label_fields") != ["alias", "employee_code"]
    ):
        print(f"settings save failed: {saved_settings.status_code} {saved_settings.text}")
        return 1
    read_settings = client.get("/settings")
    if read_settings.json().get("date_format") != "m月d日":
        print(f"settings readback failed: {read_settings.status_code} {read_settings.text}")
        return 1

    cycle = client.post(
        "/cycles",
        json={"name": "API Smoke", "start_date": "2026-07-01", "end_date": "2026-07-07"},
    )
    if cycle.status_code != 200 or not cycle.json().get("id"):
        print(f"cycle create failed: {cycle.status_code} {cycle.text}")
        return 1
    cycle_id = cycle.json()["id"]

    employees = client.put(
        "/employees",
        json=[
            {
                "employee_code": "E001",
                "name": "Alice",
                "alias": "A",
                "primary_position": "Hotline",
                "status": "active",
            }
        ],
    )
    shifts = client.put(
        "/shifts",
        json=[
            {
                "name": "Morning",
                "start_time": "09:00",
                "end_time": "18:00",
                "position_name": "Hotline",
                "paid_hours": 8,
                "is_work_shift": 1,
            }
        ],
    )
    if employees.status_code != 200 or shifts.status_code != 200:
        print(f"master data failed: {employees.status_code}/{shifts.status_code}")
        return 1
    saved_shift = next(row for row in client.get("/shifts").json() if row["name"] == "Morning")
    if not saved_shift.get("shift_code") or not saved_shift.get("color_hex"):
        print(f"shift auto code/color failed: {saved_shift}")
        return 1
    staffing = client.put(
        "/position-shift-staffing",
        json=[
            {
                "position_name": "Hotline",
                "shift_id": saved_shift["id"],
                "minimum_staff": 1,
                "maximum_staff": 1,
                "is_active": "是",
            }
        ],
    )
    if staffing.status_code != 200 or staffing.json().get("saved") != 1:
        print(f"position shift staffing save failed: {staffing.status_code} {staffing.text}")
        return 1
    staffing_rows = client.get("/position-shift-staffing").json()
    if not any(row.get("position_name") == "Hotline" and row.get("maximum_staff") == 1 for row in staffing_rows):
        print(f"position shift staffing read failed: {staffing_rows}")
        return 1

    overview = client.get("/overview")
    if overview.status_code != 200 or overview.json()["counts"]["employees"] != 1:
        print(f"overview failed: {overview.status_code} {overview.text}")
        return 1
    recent_changes = overview.json().get("recent_changes", [])
    employee_change = next((row for row in recent_changes if row.get("source") == "人员"), {})
    position_change = next((row for row in recent_changes if row.get("source") == "岗位"), {})
    if not employee_change:
        print(f"overview employee recent change missing: {recent_changes}")
        return 1
    if not position_change:
        print(f"overview position recent change missing: {recent_changes}")
        return 1
    if not isinstance(employee_change.get("details"), list) or employee_change.get("count", 0) < 1:
        print(f"overview grouped employee change malformed: {employee_change}")
        return 1
    if not isinstance(position_change.get("details"), list) or position_change.get("count", 0) < 1:
        print(f"overview grouped position change malformed: {position_change}")
        return 1

    employee_template_path = out_dir / "employee_template.xlsx"
    employee_template = client.post("/exports/employee_template", json={"path": str(employee_template_path)})
    expected_employee_headers = ["工号", "姓名", "花名", "主岗位", "Backup岗位1", "Backup岗位2", "Backup岗位3", "入职日期", "离职日期", "备注"]
    if employee_template.status_code != 200 or not employee_template_path.exists():
        print(f"employee template export failed: {employee_template.status_code} {employee_template.text}")
        return 1
    template_wb = load_workbook(employee_template_path)
    template_headers = [cell.value for cell in next(template_wb["人员模板"].iter_rows(min_row=1, max_row=1))]
    if template_headers != expected_employee_headers:
        print(f"employee template headers mismatch: {template_headers}")
        return 1

    blocked_position = client.request("DELETE", "/positions", json={"position_names": ["Hotline"]})
    if blocked_position.status_code != 409:
        print(f"referenced position delete was not blocked: {blocked_position.status_code} {blocked_position.text}")
        return 1

    disposable_position = client.put(
        "/positions",
        json=[{"position_name": "Disposable", "default_cpd": 80, "is_active": "是"}],
    )
    if disposable_position.status_code != 200:
        print(f"disposable position create failed: {disposable_position.status_code} {disposable_position.text}")
        return 1
    deleted_position = client.request("DELETE", "/positions", json={"position_names": ["Disposable"]})
    if deleted_position.status_code != 200 or deleted_position.json().get("deleted") != 1:
        print(f"disposable position delete failed: {deleted_position.status_code} {deleted_position.text}")
        return 1

    disposable_shift = client.put(
        "/shifts",
        json=[
            {
                "shift_code": "X001",
                "name": "Disposable Shift",
                "start_time": "10:00",
                "end_time": "18:00",
                "paid_hours": 8,
                "is_work_shift": 1,
            }
        ],
    )
    if disposable_shift.status_code != 200:
        print(f"disposable shift create failed: {disposable_shift.status_code} {disposable_shift.text}")
        return 1
    disposable_shift_id = next(row["id"] for row in client.get("/shifts").json() if row["name"] == "Disposable Shift")
    deleted_shift = client.request("DELETE", "/shifts", json={"ids": [disposable_shift_id]})
    if deleted_shift.status_code != 200 or deleted_shift.json().get("deleted") != 1:
        print(f"disposable shift delete failed: {deleted_shift.status_code} {deleted_shift.text}")
        return 1

    retired_demand = client.put(
        f"/demand/{cycle_id}",
        json=[{"demand_date": "2026-07-01", "shift_name": "Morning", "minimum_staff": 1, "position_name": "Hotline"}],
    )
    if retired_demand.status_code != 410:
        print(f"retired demand write was not rejected: {retired_demand.status_code} {retired_demand.text}")
        return 1
    forecast = client.post(
        "/imports/forecast/confirm",
        json={
            "cycle_id": cycle_id,
            "rows": [
                {
                    "forecast_date": "2026-07-01",
                    "start_minute": 540,
                    "end_minute": 600,
                    "position_name": "Hotline",
                    "forecast_volume": 42,
                }
            ],
        },
    )
    if forecast.status_code != 200 or forecast.json().get("imported") != 1:
        print(f"forecast create failed: {forecast.status_code} {forecast.text}")
        return 1
    request_book = out_dir / "request_collection.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws["A1"] = "姓名"
    ws["B1"] = "花名"
    ws["C1"] = "岗位"
    ws["D1"] = "7月1日"
    ws["D2"] = "周三"
    ws["Z1"] = "备注"
    ws["A3"] = "Alice"
    ws["B3"] = "A"
    ws["C3"] = "Hotline"
    ws["D3"] = "希望休息"
    ws["Z3"] = "整行备注"
    wb.save(request_book)
    imported_requests = client.post("/imports/requests", json={"cycle_id": cycle_id, "path": str(request_book)})
    if imported_requests.status_code != 200 or imported_requests.json().get("imported") != 2:
        print(f"request import failed: {imported_requests.status_code} {imported_requests.text}")
        return 1
    request_rows = client.get(f"/requests/{cycle_id}").json()
    if not any(row.get("source") == "existing_request_template" for row in request_rows):
        print(f"dated request source missing: {request_rows}")
        return 1
    if not any(row.get("source") == "existing_request_template_remark" and row.get("raw_value") == "整行备注" for row in request_rows):
        print(f"remark request source missing: {request_rows}")
        return 1
    cleared_requests = client.request("DELETE", f"/requests/{cycle_id}/imported")
    if cleared_requests.status_code != 200 or cleared_requests.json().get("deleted") != 2:
        print(f"clear imported requests failed: {cleared_requests.status_code} {cleared_requests.text}")
        return 1
    remaining_requests = client.get(f"/requests/{cycle_id}").json()
    if any(row.get("source") in {"existing_request_template", "existing_request_template_remark", "request_matrix"} for row in remaining_requests):
        print(f"imported requests were not cleared: {remaining_requests}")
        return 1
    staffing_after_request_clear = client.get("/position-shift-staffing")
    if staffing_after_request_clear.status_code != 200 or not any(
        row.get("position_name") == "Hotline"
        and row.get("shift_id") == saved_shift["id"]
        and row.get("minimum_staff") == 1
        and row.get("maximum_staff") == 1
        for row in staffing_after_request_clear.json()
    ):
        print(f"position staffing changed after clear imported requests: {staffing_after_request_clear.text}")
        return 1
    if not client.get(f"/forecast/{cycle_id}").json():
        print("forecast rows were deleted by clear imported requests")
        return 1
    employee_with_cpd = client.put(
        "/employees",
        json=[
            {
                "employee_code": "E002",
                "name": "Bob",
                "alias": "B",
                "primary_position": "Hotline",
                "status": "active",
            }
        ],
    )
    if employee_with_cpd.status_code != 200:
        print(f"employee create failed: {employee_with_cpd.status_code} {employee_with_cpd.text}")
        return 1
    cpd_override = client.put(
        "/productivity",
        json={"personal_rows": [{"employee_code": "E002", "position_name": "Hotline", "cpd": 72}]},
    )
    if cpd_override.status_code != 200:
        print(f"personal CPD create failed: {cpd_override.status_code} {cpd_override.text}")
        return 1
    employee_with_reference = next(row for row in client.get("/employees").json() if row["employee_code"] == "E002")
    employee_delete_preview = client.post("/employees/delete-preview", json={"ids": [employee_with_reference["id"]]})
    if employee_delete_preview.status_code != 200:
        print(f"employee delete preview failed: {employee_delete_preview.status_code} {employee_delete_preview.text}")
        return 1
    delete_preview_payload = employee_delete_preview.json()
    removable_labels = {item.get("label") for item in delete_preview_payload.get("removable_references", [])}
    if not delete_preview_payload.get("can_delete") or "个人 CPD" not in removable_labels:
        print(f"safe employee delete preview did not describe personal CPD cleanup: {delete_preview_payload}")
        return 1
    deleted_employee = client.request("DELETE", "/employees", json={"ids": [employee_with_reference["id"]]})
    removed_labels = {item.get("label") for item in deleted_employee.json().get("removed_references", [])} if deleted_employee.status_code == 200 else set()
    if deleted_employee.status_code != 200 or deleted_employee.json().get("deleted") != 1 or "个人 CPD" not in removed_labels:
        print(f"employee delete failed: {deleted_employee.status_code} {deleted_employee.text}")
        return 1

    rules = client.get("/rules")
    if rules.status_code != 200:
        print(f"rules failed: {rules.status_code} {rules.text}")
        return 1
    edited_rules = rules.json()
    for rule in edited_rules:
        if rule["rule_key"] == "H02":
            rule["is_enabled"] = 0
            rule["params_json"] = json.dumps({"max_days": 3})
        if rule["rule_key"] == "S01":
            rule["weight"] = 11
    save_rules = client.put("/rules", json=edited_rules)
    if save_rules.status_code != 200:
        print(f"rule save failed: {save_rules.status_code} {save_rules.text}")
        return 1
    reset_rules = client.post("/rules/reset")
    if reset_rules.status_code != 200:
        print(f"rule reset failed: {reset_rules.status_code} {reset_rules.text}")
        return 1
    reset_rows = client.get("/rules").json()
    h02 = next((rule for rule in reset_rows if rule["rule_key"] == "H02"), {})
    s01 = next((rule for rule in reset_rows if rule["rule_key"] == "S01"), {})
    if h02.get("is_enabled") != 1 or json.loads(h02.get("params_json", "{}")).get("max_days") != 6:
        print(f"rule reset H02 mismatch: {h02}")
        return 1
    if s01.get("weight") != 2000:
        print(f"rule reset S01 mismatch: {s01}")
        return 1

    preflight = client.get(f"/schedule/{cycle_id}/preflight", params=[("position_scope", "Hotline")])
    if (
        preflight.status_code != 200
        or preflight.json().get("position_scope") != ["Hotline"]
        or preflight.json().get("backup_mode") != "disabled"
        or preflight.json().get("request_status_summary", {}).get("no_request") != 1
    ):
        print(f"position scope preflight failed: {preflight.status_code} {preflight.text}")
        return 1

    schedule_run = client.post(
        f"/schedule/{cycle_id}/run",
        json={"use_position_defaults": True, "use_forecast_capacity": True, "position_scope": ["Hotline"]},
    )
    if (
        schedule_run.status_code != 200
        or schedule_run.json().get("status") not in {"optimal", "feasible", "infeasible", "missing_ortools"}
        or schedule_run.json().get("position_scope") != ["Hotline"]
        or schedule_run.json().get("backup_mode") != "disabled"
    ):
        print(f"schedule run failed: {schedule_run.status_code} {schedule_run.text}")
        return 1

    rest_debt_details = client.get(f"/rest-debts?detail=true&through_cycle_id={cycle_id}")
    if rest_debt_details.status_code != 200 or not isinstance(rest_debt_details.json(), list):
        print(f"daily rest debt detail failed: {rest_debt_details.status_code} {rest_debt_details.text}")
        return 1

    matrix = client.get(f"/schedule/{cycle_id}/matrix")
    if matrix.status_code != 200 or "columns" not in matrix.json():
        print(f"matrix failed: {matrix.status_code} {matrix.text}")
        return 1
    transposed_matrix = client.get(f"/schedule/{cycle_id}/matrix?row_axis=employee&column_axis=date")
    if transposed_matrix.status_code != 200 or transposed_matrix.json().get("row_axis") != "employee":
        print(f"transposed matrix failed: {transposed_matrix.status_code} {transposed_matrix.text}")
        return 1

    versions = client.get(f"/schedule/{cycle_id}/versions")
    if versions.status_code != 200 or not versions.json():
        print(f"versions failed: {versions.status_code} {versions.text}")
        return 1
    current_version = next((row for row in versions.json() if row.get("is_current")), versions.json()[0])
    if current_version.get("position_scope") != ["Hotline"] or current_version.get("backup_mode") != "disabled":
        print(f"version scope snapshot failed: {current_version}")
        return 1
    version_id = current_version.get("version_id")
    version_matrix = client.get(f"/schedule/{cycle_id}/versions/{version_id}/matrix")
    if version_matrix.status_code != 200 or "columns" not in version_matrix.json():
        print(f"version matrix failed: {version_matrix.status_code} {version_matrix.text}")
        return 1
    version_compare = client.post(
        f"/schedule/{cycle_id}/versions/compare",
        json={"left_version_id": version_id, "right_version_id": version_id},
    )
    if version_compare.status_code != 200 or "changed_cells" not in version_compare.json():
        print(f"version compare failed: {version_compare.status_code} {version_compare.text}")
        return 1

    referenced_shift_id = saved_shift["id"]
    blocked_shift = client.request("DELETE", "/shifts", json={"ids": [referenced_shift_id]})
    if blocked_shift.status_code != 409:
        print(f"referenced shift delete was not blocked: {blocked_shift.status_code} {blocked_shift.text}")
        return 1

    publication_status = client.get(f"/schedule/{cycle_id}/publication")
    if publication_status.status_code != 200 or publication_status.json().get("state") != "draft":
        print(f"publication draft status failed: {publication_status.status_code} {publication_status.text}")
        return 1
    publication_preview = client.post(
        f"/schedule/{cycle_id}/publications/preview",
        json={"version_id": version_id},
    )
    if publication_preview.status_code != 200 or publication_preview.json().get("target_version", {}).get("version_id") != version_id:
        print(f"publication preview failed: {publication_preview.status_code} {publication_preview.text}")
        return 1
    publication = client.post(
        f"/schedule/{cycle_id}/publications",
        json={
            "version_id": version_id,
            "write_guard": publication_preview.json().get("write_guard"),
            "operator_name": "api-smoke",
        },
    )
    if (
        publication.status_code != 200
        or publication.json().get("publication_status", {}).get("state") != "published"
        or publication.json().get("delivery_summary", {}).get("delivered") != 0
    ):
        print(f"publication failed or auto-delivered: {publication.status_code} {publication.text}")
        return 1
    publication_id = publication.json().get("publication_id")
    deliveries = client.get(f"/schedule/{cycle_id}/publications/{publication_id}/deliveries")
    if deliveries.status_code != 200 or not isinstance(deliveries.json().get("rows"), list):
        print(f"publication deliveries failed: {deliveries.status_code} {deliveries.text}")
        return 1
    delivery_rows = deliveries.json().get("rows", [])
    if delivery_rows:
        delivered = client.post(
            f"/schedule/{cycle_id}/publications/{publication_id}/deliveries/status",
            json={
                "delivery_ids": [delivery_rows[0]["delivery_id"]],
                "status": "delivered",
                "operator_name": "api-smoke",
            },
        )
        if delivered.status_code != 200 or delivered.json().get("delivery_summary", {}).get("delivered") != 1:
            print(f"publication delivery status failed: {delivered.status_code} {delivered.text}")
            return 1
        confirmed = client.post(
            f"/schedule/{cycle_id}/publications/{publication_id}/deliveries/status",
            json={
                "delivery_ids": [delivery_rows[0]["delivery_id"]],
                "status": "confirmed",
                "operator_name": "api-smoke",
            },
        )
        if confirmed.status_code != 200 or confirmed.json().get("delivery_summary", {}).get("confirmed") != 1:
            print(f"publication confirmation status failed: {confirmed.status_code} {confirmed.text}")
            return 1
    withdrawn = client.post(
        f"/schedule/{cycle_id}/publications/{publication_id}/withdraw",
        json={"operator_name": "api-smoke"},
    )
    if (
        withdrawn.status_code != 200
        or withdrawn.json().get("publication_status", {}).get("state") != "withdrawn"
        or withdrawn.json().get("publication_status", {}).get("execution_version") is not None
    ):
        print(f"publication withdrawal failed: {withdrawn.status_code} {withdrawn.text}")
        return 1

    conflicts = client.get(f"/conflicts/{cycle_id}")
    if conflicts.status_code != 200 or not isinstance(conflicts.json(), list):
        print(f"conflicts failed: {conflicts.status_code} {conflicts.text}")
        return 1

    export_path = out_dir / "conflicts.xlsx"
    export = client.post("/exports/conflict", json={"cycle_id": cycle_id, "path": str(export_path)})
    if export.status_code != 200 or not export_path.exists():
        print(f"export failed: {export.status_code} {export.text}")
        return 1
    version_export_path = out_dir / "version_schedule.xlsx"
    version_export = client.post("/exports/final", json={"cycle_id": cycle_id, "version_id": version_id, "path": str(version_export_path)})
    if version_export.status_code != 200 or not version_export_path.exists():
        print(f"version export failed: {version_export.status_code} {version_export.text}")
        return 1

    version_fairness_path = out_dir / "version_fairness.xlsx"
    version_fairness = client.post("/exports/fairness_ledger", json={"cycle_id": cycle_id, "version_id": version_id, "path": str(version_fairness_path)})
    if version_fairness.status_code != 200 or not version_fairness_path.exists():
        print(f"version fairness export failed: {version_fairness.status_code} {version_fairness.text}")
        return 1

    print("API smoke passed")
    return 0


if __name__ == "__main__":
    os.environ.setdefault("LOCAL_SCHEDULER_DB", "")
    raise SystemExit(main())
