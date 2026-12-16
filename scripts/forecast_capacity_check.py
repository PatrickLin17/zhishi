from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.api import create_app
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.cycle_service import CycleService
from local_scheduler.services.schedule_service import ScheduleService


WORK_DIR = ROOT / "tmp" / "forecast_capacity"
POSITION = "客服-在线"


def main() -> int:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    workbook = WORK_DIR / "任意列名预测.xlsx"
    pd.DataFrame(
        [
            {"业务日期": "2026-07-01", "客流时段": "10:00-12:00", "预计会话": 110, "服务组": POSITION},
            {"业务日期": "2026-07-01", "客流时段": "12:00-13:00", "预计会话": 110, "服务组": POSITION},
        ]
    ).to_excel(workbook, index=False)

    db = Database(db_path)
    db.initialize()
    cycle_id = CycleService(db).create_cycle("预测产能", date(2026, 7, 1), date(2026, 7, 1))
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        repo.upsert_position(POSITION, 50)
        repo.upsert_employee({"employee_code": "E1", "name": "甲", "primary_position": POSITION, "status": "active"})
        repo.upsert_employee({"employee_code": "E2", "name": "乙", "primary_position": POSITION, "status": "active"})
        repo.upsert_shift({"shift_code": "M", "name": "早班", "start_time": "09:00", "end_time": "13:00", "position_name": POSITION, "paid_hours": 4, "is_work_shift": 1})
        repo.upsert_shift({"shift_code": "A", "name": "中班", "start_time": "12:00", "end_time": "16:00", "position_name": POSITION, "paid_hours": 4, "is_work_shift": 1})
        employee_id = repo.employee_name_to_id()["甲"]
        repo.upsert_productivity(employee_id, POSITION, 60, effective_from="2026-07-01")

    mapping = {
        "业务日期": "forecast_date",
        "客流时段": "forecast_hour",
        "预计会话": "forecast_volume",
        "服务组": "position_name",
    }
    client = TestClient(create_app(db_path, token="forecast-check"), headers={"x-scheduler-token": "forecast-check"})
    sheets_response = client.post("/import-sheets", json={"path": str(workbook)})
    preview_response = client.post(
        "/imports/forecast/preview",
        json={"cycle_id": cycle_id, "path": str(workbook), "mapping": mapping},
    )
    preview = preview_response.json() if preview_response.status_code == 200 else {"ready": False, "rows": [], "warnings": [preview_response.text]}
    failures: list[str] = []
    if sheets_response.status_code != 200 or not sheets_response.json().get("sheets"):
        failures.append(f"工作表读取失败：{sheets_response.status_code} {sheets_response.text}")
    if not preview["ready"] or len(preview["rows"]) != 2:
        failures.append(f"任意列名预测预览失败：{preview}")
    with db.session() as conn:
        if ScheduleRepository(conn).list_forecast_intervals(cycle_id):
            failures.append("预览阶段不应写入预测时段。")
    confirm_response = client.post(
        "/imports/forecast/confirm",
        json={"cycle_id": cycle_id, "rows": preview["rows"], "mapping": mapping},
    )
    if confirm_response.status_code != 200 or confirm_response.json().get("imported") != 2:
        failures.append(f"确认导入数量异常：{confirm_response.status_code} {confirm_response.text}")

    schedule_result = ScheduleService(db).auto_schedule(cycle_id)
    if schedule_result.status not in {"optimal", "feasible"}:
        failures.append(f"预测产能排班失败：{schedule_result.status} {schedule_result.summary}")
    conflicts = ScheduleService(db).validate_cycle(cycle_id)
    if any(item["conflict_type"] == "forecast_capacity_shortage" for item in conflicts):
        failures.append(f"预测产能未被满足：{conflicts}")

    with db.session() as conn:
        ScheduleRepository(conn).upsert_shift(
            {"shift_code": "U", "name": "未维护班", "start_time": "09:00", "end_time": "13:00", "position_name": "未维护岗位", "paid_hours": 4, "is_work_shift": 1}
        )
    pd.DataFrame(
        [{"业务日期": "2026-07-01", "客流时段": "10:00-11:00", "预计会话": 10, "服务组": "未维护岗位"}]
    ).to_excel(workbook, index=False)
    missing_response = client.post(
        "/imports/forecast/preview",
        json={"cycle_id": cycle_id, "path": str(workbook), "mapping": mapping},
    )
    missing_cpd = missing_response.json() if missing_response.status_code == 200 else {"ready": False, "warnings": [missing_response.text]}
    if missing_cpd["ready"] or not any("没有可用个人或岗位默认 CPD" in warning for warning in missing_cpd["warnings"]):
        failures.append(f"缺失 CPD 未阻止确认：{missing_cpd}")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("流入量预测检查通过：任意列映射、预览不落库、确认替换、个人CPD/岗位默认CPD产能与缺失CPD阻断均已验证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
