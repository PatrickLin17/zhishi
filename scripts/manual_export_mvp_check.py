from __future__ import annotations

import sqlite3
import sys
from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.exports import ExcelExporter
from local_scheduler.importers import DemandSheetOptions
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.cycle_service import CycleService
from local_scheduler.services.import_service import ImportService
from local_scheduler.services.schedule_service import ScheduleService


WORK_DIR = ROOT / "tmp" / "manual_export_mvp"
POSITION = "Support"


def _setup(db: Database) -> int:
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        for code, name in [("E001", "Alice"), ("E002", "Bob"), ("E003", "Cindy")]:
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
        repo.upsert_shift(
            {
                "shift_code": "M",
                "name": "Morning",
                "start_time": "09:00",
                "end_time": "18:00",
                "position_name": POSITION,
                "is_work_shift": 1,
                "color_hex": "#73D13D",
            }
        )
        repo.upsert_shift(
            {
                "shift_code": "E",
                "name": "Evening",
                "start_time": "14:00",
                "end_time": "23:00",
                "position_name": POSITION,
                "is_work_shift": 1,
                "is_night": 1,
                "color_hex": "#9254DE",
            }
        )
    cycle_id = CycleService(db).create_cycle("manual-export-mvp", date(2026, 7, 1), date(2026, 7, 2))
    ScheduleService(db).save_demands(
        cycle_id,
        [
            {"demand_date": "2026-07-01", "shift_name": "Morning", "position_name": POSITION, "minimum_staff": 1},
            {"demand_date": "2026-07-01", "shift_name": "Evening", "position_name": POSITION, "minimum_staff": 1},
            {"demand_date": "2026-07-02", "shift_name": "Morning", "position_name": POSITION, "minimum_staff": 1},
            {"demand_date": "2026-07-02", "shift_name": "Evening", "position_name": POSITION, "minimum_staff": 1},
        ],
    )
    result = ScheduleService(db).auto_schedule(cycle_id)
    if result.status not in {"optimal", "feasible"} or result.engine != "cp-sat":
        raise AssertionError(f"auto schedule failed: {result.status} {result.summary}")
    return cycle_id


def _row(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> sqlite3.Row:
    row = conn.execute(sql, params).fetchone()
    if row is None:
        raise AssertionError(f"missing row for query: {sql}")
    return row


def main() -> int:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    db = Database(db_path)
    db.initialize()
    cycle_id = _setup(db)
    schedule_service = ScheduleService(db)
    importer = ImportService(db)
    exporter = ExcelExporter(db)
    failures: list[str] = []

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        locked_target = _row(
            conn,
            """
            SELECT sd.schedule_date, sd.employee_id, sd.shift_id, e.employee_code
            FROM schedule_detail sd
            JOIN employee e ON e.id = sd.employee_id
            WHERE sd.cycle_id = ?
            ORDER BY sd.schedule_date, e.employee_code
            LIMIT 1
            """,
            (cycle_id,),
        )
        evening_id = int(_row(conn, "SELECT id FROM shift WHERE shift_code = 'E'")["id"])
        schedule_service.manual_adjust(
            cycle_id,
            locked_target["schedule_date"],
            int(locked_target["employee_id"]),
            evening_id,
            True,
            "test manual adjust and lock",
            "tester",
        )
        changed = _row(
            conn,
            """
            SELECT shift_id, is_locked
            FROM schedule_detail
            WHERE cycle_id = ? AND schedule_date = ? AND employee_id = ?
            """,
            (cycle_id, locked_target["schedule_date"], locked_target["employee_id"]),
        )
        if int(changed["shift_id"]) != evening_id or int(changed["is_locked"]) != 1:
            failures.append("manual adjustment or lock was not saved")
        change_count = _row(
            conn,
            "SELECT COUNT(*) AS count FROM schedule_change_log WHERE cycle_id = ?",
            (cycle_id,),
        )["count"]
        if int(change_count) < 1:
            failures.append("manual adjustment did not write change_log")

        schedule_service.auto_schedule(cycle_id)
        preserved = _row(
            conn,
            """
            SELECT shift_id, is_locked
            FROM schedule_detail
            WHERE cycle_id = ? AND schedule_date = ? AND employee_id = ?
            """,
            (cycle_id, locked_target["schedule_date"], locked_target["employee_id"]),
        )
        if int(preserved["shift_id"]) != evening_id or int(preserved["is_locked"]) != 1:
            failures.append("locked cell was overwritten by auto scheduling")

        date_employee_matrix = schedule_service.schedule_matrix(cycle_id, "date", "employee")
        employee_date_matrix = schedule_service.schedule_matrix(cycle_id, "employee", "date")
        if not date_employee_matrix["rows"] or not employee_date_matrix["rows"]:
            failures.append("schedule matrix axis switching returned empty data")

        request_axis_path = WORK_DIR / "request_employee_date.xlsx"
        pd.DataFrame([{"员工": "E001", "2026-07-01": "lastday"}]).to_excel(request_axis_path, index=False)
        request_rows, request_warnings = importer.preview_request_matrix(
            request_axis_path,
            DemandSheetOptions(
                sheet_name="Sheet1",
                header_row=1,
                row_axis="employee",
                column_axis="date",
            ),
        )
        if not request_rows or request_rows[0]["request_type"] != "lastday" or request_warnings:
            failures.append(f"employee x date request matrix parsing failed: {request_warnings}")

        demand_axis_path = WORK_DIR / "demand_shift_date.xlsx"
        pd.DataFrame([{"班次": "Morning", "2026-07-01": 2}]).to_excel(demand_axis_path, index=False)
        demand_rows, demand_warnings = importer.preview_demand_matrix(
            demand_axis_path,
            DemandSheetOptions(
                sheet_name="Sheet1",
                header_row=1,
                row_axis="shift",
                column_axis="date",
            ),
        )
        if not demand_rows or demand_rows[0]["shift_name"] != "Morning" or demand_warnings:
            failures.append(f"shift x date demand matrix parsing failed: {demand_warnings}")

        date_employee_path = WORK_DIR / "adjust_date_employee.xlsx"
        pd.DataFrame([{"日期": "2026-07-01", "E002": "Morning"}]).to_excel(date_employee_path, index=False)
        result = importer.import_schedule_adjustments(
            cycle_id,
            date_employee_path,
            mode="matrix",
            row_axis="date",
            column_axis="employee",
            sheet_name="Sheet1",
            header_row=1,
            operator_name="tester",
        )
        if result.imported < 1:
            failures.append("date x employee adjustment import did not import rows")

        employee_date_path = WORK_DIR / "adjust_employee_date.xlsx"
        pd.DataFrame([{"员工": "E003", "2026-07-02": "Evening[锁]"}]).to_excel(employee_date_path, index=False)
        result = importer.import_schedule_adjustments(
            cycle_id,
            employee_date_path,
            mode="matrix",
            row_axis="employee",
            column_axis="date",
            sheet_name="Sheet1",
            header_row=1,
            operator_name="tester",
        )
        if result.imported < 1:
            failures.append("employee x date adjustment import did not import rows")
        locked_import = _row(
            conn,
            """
            SELECT sd.is_locked
            FROM schedule_detail sd
            JOIN employee e ON e.id = sd.employee_id
            WHERE sd.cycle_id = ? AND sd.schedule_date = '2026-07-02' AND e.employee_code = 'E003'
            """,
            (cycle_id,),
        )
        if int(locked_import["is_locked"]) != 1:
            failures.append("imported [lock] marker did not lock the cell")

        clear_target = _row(
            conn,
            """
            SELECT sd.schedule_date, sd.employee_id
            FROM schedule_detail sd
            WHERE sd.cycle_id = ?
              AND sd.is_locked = 0
              AND EXISTS (
                  SELECT 1
                  FROM demand_forecast df
                  WHERE df.cycle_id = sd.cycle_id
                    AND df.demand_date = sd.schedule_date
                    AND df.shift_id = sd.shift_id
                    AND (
                        SELECT COUNT(*)
                        FROM schedule_detail covered
                        WHERE covered.cycle_id = sd.cycle_id
                          AND covered.schedule_date = sd.schedule_date
                          AND covered.shift_id = sd.shift_id
                    ) <= df.minimum_staff
              )
            ORDER BY sd.schedule_date, sd.employee_id
            LIMIT 1
            """,
            (cycle_id,),
        )
        conflicts = schedule_service.manual_adjust(
            cycle_id,
            clear_target["schedule_date"],
            int(clear_target["employee_id"]),
            None,
            False,
            "test clear",
            "tester",
        )
        if not conflicts:
            failures.append("clearing a required assignment did not produce a conflict")
        conflict_count = _row(
            conn,
            "SELECT COUNT(*) AS count FROM schedule_conflict WHERE cycle_id = ?",
            (cycle_id,),
        )["count"]
        if int(conflict_count) < 1:
            failures.append("conflict report was not written after validation")

        schedule_path = WORK_DIR / "final_schedule.xlsx"
        existing_style_path = WORK_DIR / "existing_style_schedule.xlsx"
        conflict_path = WORK_DIR / "conflicts.xlsx"
        exporter.export_final_schedule(cycle_id, schedule_path, {"all"})
        exporter.export_existing_style_schedule(cycle_id, existing_style_path)
        exporter.export_conflict_report(cycle_id, conflict_path)
        schedule_book = pd.ExcelFile(schedule_path)
        required_sheets = {"最终班表-明细", "最终班表-日期x员工", "最终班表-员工x日期", "变更日志"}
        if not required_sheets.issubset(set(schedule_book.sheet_names)):
            failures.append(f"final schedule sheets missing: {schedule_book.sheet_names}")
        workbook = load_workbook(schedule_path)
        matrix_sheet = workbook["最终班表-日期x员工"]
        expected_colors = {"Morning": "73D13D", "Evening": "9254DE"}
        colored_shift = False
        for row in matrix_sheet.iter_rows(min_row=2, min_col=2):
            for cell in row:
                value = str(cell.value or "").replace("[锁]", "")
                expected = expected_colors.get(value)
                if expected:
                    colored_shift = str(cell.fill.fgColor.rgb or "").endswith(expected)
                    break
            if colored_shift:
                break
        if not colored_shift:
            failures.append("final schedule matrix did not use configured shift color")
        existing_workbook = load_workbook(existing_style_path)
        existing_sheet = existing_workbook["最终班表"]
        existing_colored_shift = False
        for row in existing_sheet.iter_rows(min_row=3, min_col=5):
            for cell in row:
                value = str(cell.value or "").replace("[锁]", "")
                expected = expected_colors.get(value)
                if expected:
                    existing_colored_shift = str(cell.fill.fgColor.rgb or "").endswith(expected)
                    break
            if existing_colored_shift:
                break
        if not existing_colored_shift:
            failures.append("existing-style schedule export did not use configured shift color")
        conflict_book = pd.ExcelFile(conflict_path)
        if "冲突报告" not in conflict_book.sheet_names:
            failures.append("conflict report sheet missing")
        conflict_df = pd.read_excel(conflict_path, sheet_name="冲突报告")
        for column in ["日期", "班次", "业务解释", "建议"]:
            if column not in conflict_df.columns:
                failures.append(f"conflict export missing column: {column}")
    finally:
        conn.close()

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("manual/export MVP check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
