from __future__ import annotations

import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.exports import ExcelExporter
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.cycle_service import CycleService
from local_scheduler.services.import_service import ImportService
from local_scheduler.services.schedule_service import ScheduleService


WORK_DIR = ROOT / "tmp" / "existing_excel_template"
POSITION = "热线-跨境"


def _setup(db: Database) -> int:
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        for code, name in [("GJZG_阿森", "陈森"), ("GJZG_凯文", "姜观照"), ("GJZG_白榆", "王菁茵")]:
            repo.upsert_employee(
                {
                    "employee_code": code,
                    "name": name,
                    "alias": code,
                    "primary_position": POSITION,
                    "status": "active",
                    "default_cpd": 80,
                }
            )
        for code, name in [
            ("N15", "晚15"),
            ("M13", "中13"),
            ("A8", "早8"),
            ("A9", "早9"),
            ("A10", "早10"),
            ("A11", "早11"),
            ("H8", "0.5早8"),
            ("OA9", "在线早9"),
        ]:
            repo.upsert_shift(
                {
                    "shift_code": code,
                    "name": name,
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "position_name": POSITION,
                    "is_work_shift": 1,
                    "is_night": 1 if "晚" in name else 0,
                }
            )
    return CycleService(db).create_cycle("截图模板兼容周期", date(2026, 5, 20), date(2026, 6, 9))


def _write_request_workbook(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.merge_cells("A1:C1")
    ws["A1"] = "热线-跨境"
    dates = [date(2026, 5, 20) + timedelta(days=i) for i in range(21)]
    ws["A2"] = "姓名"
    ws["B2"] = "花名"
    ws["C2"] = "岗位"
    for index, day in enumerate(dates, start=4):
        ws.cell(1, index, f"{day.month}月{day.day}日")
        ws.cell(2, index, day.strftime("%a"))
    ws.merge_cells("Y1:Y2")
    ws.merge_cells("Z1:Z2")
    ws["Y1"] = "休息天数"
    ws["Z1"] = "备注"
    row1 = ["陈森", "GJZG_阿森", "在线+跨境"] + [""] * 21 + [2, "辛苦安排早班"]
    row1[3] = "上班"
    row1[4] = "休息"
    row1[5] = "病假"
    row1[6] = "偏好:晚15"
    row2 = ["姜观照", "GJZG_凯文", "热线+互动"] + [""] * 21 + [1, ""]
    row2[3] = "lastday"
    row2[4] = "不可排"
    row2[5] = "避免:中13"
    row3 = ["王菁茵", "GJZG_白榆", "在线+热线"] + [""] * 21 + [3, "假期测试"]
    row3[3] = "OFF"
    row3[4] = "婚假"
    row3[5] = "育儿假"
    ws.append(row1)
    ws.append(row2)
    ws.append(row3)
    wb.save(path)


def _write_schedule_workbook(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.merge_cells("A1:D1")
    ws["A1"] = "热线-跨境"
    ws["A1"].fill = PatternFill("solid", fgColor="002B66")
    ws["A1"].font = Font(color="FFFFFF", bold=True)
    for col, label in enumerate(["真名", "花名", "技能", "上线组"], start=1):
        ws.cell(2, col, label)
    dates = [date(2026, 5, 20) + timedelta(days=i) for i in range(4)]
    for index, day in enumerate(dates, start=5):
        ws.cell(1, index, f"{day.month}月{day.day}日")
        ws.cell(2, index, day.strftime("%a"))
    ws.append(["陈森", "GJZG_阿森", "全技能", "跨境", "晚15", "休息", "中13", "早8"])
    ws.append(["姜观照", "GJZG_凯文", "全技能", "跨境", "早9", "还休", "早10", "在线早9"])
    ws.append(["王菁茵", "GJZG_白榆", "全技能", "跨境", "休息", "早11", "0.5早8", "晚15"])
    wb.save(path)


def _count(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> int:
    return int(conn.execute(sql, params).fetchone()["count"])


def main() -> int:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    db = Database(db_path)
    db.initialize()
    cycle_id = _setup(db)
    request_path = WORK_DIR / "request_collection.xlsx"
    conflict_request_path = WORK_DIR / "request_collection_conflict.xlsx"
    schedule_path = WORK_DIR / "existing_schedule.xlsx"
    output_path = WORK_DIR / "export_existing_style.xlsx"
    _write_request_workbook(request_path)
    conflict_wb = load_workbook(request_path)
    conflict_wb["Sheet1"]["B3"] = "GJZG_凯文"
    conflict_wb.save(conflict_request_path)
    _write_schedule_workbook(schedule_path)

    importer = ImportService(db)
    exporter = ExcelExporter(db)
    failures: list[str] = []

    preview_rows, preview_warnings = importer.preview_request_collection_template(cycle_id, request_path)
    if preview_warnings:
        failures.append(f"request preview warnings: {preview_warnings}")
    _, conflict_warnings = importer.preview_request_collection_template(cycle_id, conflict_request_path)
    if not any("与现有人员清单不符合" in warning for warning in conflict_warnings):
        failures.append(f"request alias/name conflict not detected: {conflict_warnings}")
    preview_types = {row["request_type"] for row in preview_rows}
    for expected in {"must_work", "leave", "lastday", "unavailable", "prefer", "avoid", "note"}:
        if expected not in preview_types:
            failures.append(f"request template missing type: {expected}")
    request_result = importer.import_request_collection_template(cycle_id, request_path)
    if request_result.imported < 12:
        failures.append(f"request template imported too few rows: {request_result.imported}")
    request_rows = ScheduleService(db).request_rows(cycle_id)
    remark_rows = [row for row in request_rows if row.get("source") == "existing_request_template_remark"]
    remark_values = [row.get("raw_value") for row in remark_rows]
    if remark_values != ["辛苦安排早班", "假期测试"]:
        failures.append(f"request remarks not kept as row remarks: {remark_rows}")
    dated_remark_values = {
        row.get("raw_value")
        for row in request_rows
        if row.get("source") == "existing_request_template" and row.get("raw_value") in {"辛苦安排早班", "假期测试"}
    }
    if dated_remark_values:
        failures.append(f"request remarks leaked into date cells: {sorted(dated_remark_values)}")
    request_display_order = []
    for row in request_rows:
        employee_name = row.get("employee_name")
        if employee_name and employee_name not in request_display_order:
            request_display_order.append(employee_name)
    if request_display_order[:3] != ["陈森", "姜观照", "王菁茵"]:
        failures.append(f"request display order did not follow Excel rows: {request_display_order}")

    adjustment_rows, adjustment_warnings = importer.preview_schedule_template_adjustments(cycle_id, schedule_path)
    if adjustment_warnings:
        failures.append(f"schedule preview warnings: {adjustment_warnings}")
    if len(adjustment_rows) < 12:
        failures.append(f"schedule template parsed too few cells: {len(adjustment_rows)}")
    schedule_result = importer.import_schedule_template_adjustments(cycle_id, schedule_path, operator_name="tester")
    if schedule_result.imported < 8:
        failures.append(f"schedule template imported too few adjustments: {schedule_result.imported}")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        detail_count = _count(conn, "SELECT COUNT(*) AS count FROM schedule_detail WHERE cycle_id = ?", (cycle_id,))
        if detail_count < 8:
            failures.append(f"schedule_detail too few rows: {detail_count}")
        change_count = _count(conn, "SELECT COUNT(*) AS count FROM schedule_change_log WHERE cycle_id = ?", (cycle_id,))
        if change_count < 8:
            failures.append(f"change_log too few rows: {change_count}")
        leave_count = _count(
            conn,
            "SELECT COUNT(*) AS count FROM schedule_request WHERE cycle_id = ? AND request_type = 'leave'",
            (cycle_id,),
        )
        if leave_count < 3:
            failures.append(f"leave requests too few rows: {leave_count}")
    finally:
        conn.close()

    exporter.export_existing_style_schedule(cycle_id, output_path)
    wb = load_workbook(output_path)
    if {"最终班表", "最终班表-明细"} - set(wb.sheetnames):
        failures.append(f"export sheets missing: {wb.sheetnames}")
    ws = wb["最终班表"]
    if ws["A1"].value != "截图模板兼容周期":
        failures.append("export title not written")
    if ws["E1"].value != "5月20日" or ws["A2"].value != "真名":
        failures.append("export headers not in existing style shape")
    if ws["E3"].value in (None, "") or ws["E3"].fill.fgColor.rgb in (None, "00000000"):
        failures.append("export shift cell value or color missing")
    rest_header = ws.cell(1, ws.max_column - 1).value
    remark_header = ws.cell(1, ws.max_column).value
    if rest_header != "休息天数" or remark_header != "备注":
        failures.append("export missing rest count or remark headers")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("existing Excel template compatibility check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
