from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api import create_app
from local_scheduler.db import Database
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.cycle_service import CycleService


WORK_DIR = ROOT / "tmp" / "import_preflight"
POSITION = "客服-在线"


def _client() -> tuple[TestClient, int, Path]:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    db = Database(db_path)
    db.initialize()
    cycle_id = CycleService(db).create_cycle("导入预检", date(2026, 7, 1), date(2026, 7, 3))
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        repo.upsert_position(POSITION, 80)
        repo.upsert_employee({"employee_code": "E001", "name": "张三", "alias": "小张", "primary_position": POSITION, "status": "active"})
        repo.upsert_shift({"shift_code": "M", "name": "早班", "start_time": "09:00", "end_time": "18:00", "position_name": POSITION, "is_work_shift": 1})
    client = TestClient(create_app(db_path, token="import-preflight"), headers={"x-scheduler-token": "import-preflight"})
    return client, cycle_id, WORK_DIR


def _post_preview(
    client: TestClient,
    import_type: str,
    path: Path,
    cycle_id: int | None = None,
    mapping: dict[str, str] | None = None,
) -> dict:
    payload = {"path": str(path)}
    if cycle_id is not None:
        payload["cycle_id"] = cycle_id
    if mapping:
        payload["mapping"] = mapping
    response = client.post(f"/imports/{import_type}/validate", json=payload)
    if response.status_code != 200:
        raise AssertionError(f"{import_type} preview failed: {response.status_code} {response.text}")
    return response.json()


def main() -> int:
    client, cycle_id, work_dir = _client()
    failures: list[str] = []

    retired_demand = client.post("/imports/demand/validate", json={"path": "unused.xlsx", "cycle_id": cycle_id})
    if retired_demand.status_code != 410:
        failures.append(f"旧周期人数导入未明确停用：{retired_demand.status_code} {retired_demand.text}")

    forecast_path = work_dir / "forecast_preflight.xlsx"
    pd.DataFrame(
        [
            {"日期": "2026-07-01", "小时": "09:00-18:00", "班次": "早班", "岗位": POSITION, "流入量": 80},
            {"日期": "", "小时": "", "班次": "", "岗位": "", "流入量": ""},
            {"日期": "not-a-date", "小时": "09:00-18:00", "班次": "早班", "岗位": POSITION, "流入量": 160},
            {"日期": "2026-07-02", "小时": "09:00-18:00", "班次": "早班", "岗位": "未知岗位", "流入量": 160},
            {"日期": "2026-07-03", "小时": "09:00-18:00", "班次": "不存在班", "岗位": POSITION, "流入量": 160},
            {"日期": "2026-07-01", "小时": "09:00-18:00", "班次": "早班", "岗位": POSITION, "流入量": 80},
        ]
    ).to_excel(forecast_path, index=False)
    forecast = _post_preview(
        client,
        "forecast",
        forecast_path,
        cycle_id,
        mapping={
            "日期": "forecast_date",
            "小时": "forecast_hour",
            "班次": "shift_name",
            "岗位": "position_name",
            "流入量": "forecast_volume",
        },
    )
    date_issues = forecast["invalid_dates"] + [
        item
        for item in forecast["invalid_cells"]
        if item.get("column") == "forecast_date" or "日期" in item.get("message", "")
    ]
    if not date_issues:
        failures.append("日期格式错误未进入日期类预检问题。")
    position_issues = forecast["unknown_positions"] + [
        item for item in forecast["invalid_cells"] if "岗位" in item.get("message", "")
    ]
    if not position_issues:
        failures.append("未知岗位未进入岗位类预检问题。")
    shift_issues = forecast["unknown_shifts"] + [
        item for item in forecast["invalid_cells"] if "班次" in item.get("message", "")
    ]
    if not shift_issues:
        failures.append("未知班次未进入班次类预检问题。")
    if not forecast["duplicate_records"]:
        failures.append("重复记录未进入 duplicate_records。")

    cpd_path = work_dir / "cpd_preflight.xlsx"
    pd.DataFrame(
        [
            {"昵称": "不存在员工", "岗位": POSITION, "CPD": 80},
            {"花名": "小张", "岗位": POSITION, "CPD": 90},
        ]
    ).to_excel(cpd_path, index=False)
    cpd = _post_preview(client, "productivity", cpd_path)
    if not cpd["unknown_employees"]:
        failures.append("未知员工未进入 unknown_employees。")
    if cpd["field_mapping_used"].get("昵称") not in {"alias", "english_name"}:
        failures.append(f"表头别名“昵称”未被映射到员工身份字段：{cpd['field_mapping_used']}")

    request_path = work_dir / "standard_request_collection.xlsx"
    export_response = client.post(
        "/exports/request_template",
        json={"cycle_id": cycle_id, "path": str(request_path), "position_scope": [POSITION]},
    )
    if export_response.status_code != 200:
        failures.append(f"标准个人需求模板生成失败：{export_response.status_code} {export_response.text}")
    else:
        workbook = load_workbook(request_path)
        request_sheet = workbook["个人需求"]
        if not request_sheet.protection.sheet or not request_sheet.data_validations.dataValidation:
            failures.append("标准个人需求模板缺少工作表保护或日期格下拉。")
        request_sheet["F5"] = "休息"
        workbook.save(request_path)
        request_preview = _post_preview(client, "requests", request_path, cycle_id)
        if not request_preview["ready"] or request_preview["impact_summary"].get("added") != 1:
            failures.append(f"标准个人需求预检未识别新增需求：{request_preview}")
        workbook = load_workbook(request_path)
        workbook["个人需求"]["F5"] = "未知选项"
        workbook.save(request_path)
        invalid_request = _post_preview(client, "requests", request_path, cycle_id)
        if invalid_request["ready"] or not invalid_request["invalid_cells"]:
            failures.append("标准个人需求未知选项未进入需要处理。")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("导入预检检查通过：旧周期人数导入停用，流入量预测、标准个人需求模板、未知选项、未知员工/岗位/班次、日期、重复记录和表头别名均已覆盖。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
