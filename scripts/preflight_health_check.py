from __future__ import annotations

import sqlite3
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.cycle_service import CycleService
from local_scheduler.services.schedule_service import ScheduleService


WORK_DIR = ROOT / "tmp" / "preflight_health"
POSITION = "客服-在线"


def _new_db(name: str) -> tuple[Database, int]:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    db_path = WORK_DIR / f"{name}.db"
    if db_path.exists():
        db_path.unlink()
    db = Database(db_path)
    db.initialize()
    cycle_id = CycleService(db).create_cycle(name, date(2026, 7, 1), date(2026, 7, 1))
    return db, cycle_id


def _base(db: Database, employees: int = 2, shifts: bool = True, position: str = POSITION, cpd: float | None = 80) -> int | None:
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        repo.upsert_position(position, default_cpd=cpd, use_forecast_capacity=True)
        for index in range(employees):
            repo.upsert_employee(
                {
                    "employee_code": f"E{index + 1:03d}",
                    "name": f"员工{index + 1}",
                    "primary_position": position,
                    "status": "active",
                }
            )
        if shifts:
            return repo.upsert_shift(
                {
                    "shift_code": "M",
                    "name": "早班",
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "position_name": position,
                    "paid_hours": 8,
                    "is_work_shift": 1,
                }
            )
    return None


def _health(db: Database, cycle_id: int) -> dict:
    return ScheduleService(db).schedule_preflight(cycle_id)


def _has_issue(result: dict, code: str) -> bool:
    return any(item.get("code") == code for item in result.get("blocking_issues", [])) or any(
        item.get("code") == code for item in result.get("warnings", [])
    )


def _check_no_employees() -> list[str]:
    db, cycle_id = _new_db("no_employees")
    shift_id = _base(db, employees=0)
    with db.session() as conn:
        ScheduleRepository(conn).save_position_shift_staffing_rows(
            [{"position_name": POSITION, "shift_id": shift_id, "minimum_staff": 1, "is_active": "是"}]
        )
    result = _health(db, cycle_id)
    return [] if result["status"] == "blocked" and _has_issue(result, "missing_active_employees") else [f"无员工场景未阻断：{result}"]


def _check_no_shifts() -> list[str]:
    db, cycle_id = _new_db("no_shifts")
    _base(db, employees=1, shifts=False)
    result = _health(db, cycle_id)
    return [] if result["status"] == "blocked" and _has_issue(result, "missing_work_shifts") else [f"无班次场景未阻断：{result}"]


def _check_no_staffing() -> list[str]:
    db, cycle_id = _new_db("no_staffing")
    _base(db, employees=1)
    result = _health(db, cycle_id)
    return [] if result["status"] == "blocked" and _has_issue(result, "missing_staffing_demand") else [f"无岗位人力需求场景未阻断：{result}"]


def _check_insufficient_employees() -> list[str]:
    db, cycle_id = _new_db("insufficient_employees")
    shift_id = _base(db, employees=1)
    with db.session() as conn:
        ScheduleRepository(conn).save_position_shift_staffing_rows(
            [{"position_name": POSITION, "shift_id": shift_id, "minimum_staff": 2, "is_active": "是"}]
        )
    result = _health(db, cycle_id)
    shortages = result.get("staffing_gaps_by_date_shift_position", [])
    if result["status"] == "blocked" and _has_issue(result, "insufficient_available_employees") and any(row.get("shortage") == 1 for row in shortages):
        return []
    return [f"员工不足场景未给出缺口：{result}"]


def _check_missing_position_and_shift() -> list[str]:
    db, cycle_id = _new_db("missing_position_shift")
    shift_id = _base(db, employees=1)
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        repo.upsert_demand(cycle_id, "2026-07-01", shift_id, "不存在岗位", 1)
    db_path = db.path
    raw = sqlite3.connect(db_path)
    try:
        raw.execute("PRAGMA foreign_keys = OFF")
        raw.execute(
            """
            INSERT INTO demand_forecast(cycle_id, demand_date, shift_id, position_name, minimum_staff, source)
            VALUES(?, '2026-07-01', 9999, ?, 1, 'test')
            """,
            (cycle_id, POSITION),
        )
        raw.commit()
    finally:
        raw.close()
    result = _health(db, cycle_id)
    if result["status"] == "blocked" and _has_issue(result, "demand_missing_position") and _has_issue(result, "demand_missing_shift"):
        return []
    return [f"需求引用不存在岗位/班次场景未阻断：{result}"]


def _check_forecast_missing_cpd() -> list[str]:
    db, cycle_id = _new_db("forecast_missing_cpd")
    position = "未维护CPD岗位"
    _base(db, employees=1, position=position, cpd=None)
    with db.session() as conn:
        conn.execute("UPDATE position SET default_cpd = NULL WHERE position_name = ?", (position,))
        ScheduleRepository(conn).replace_forecast_intervals(
            cycle_id,
            [
                {
                    "forecast_date": "2026-07-01",
                    "start_minute": 600,
                    "end_minute": 660,
                    "position_name": position,
                    "forecast_volume": 10,
                }
            ],
        )
    result = _health(db, cycle_id)
    summary = result.get("forecast_capacity_summary", {})
    if result["status"] == "blocked" and _has_issue(result, "forecast_missing_cpd") and position in summary.get("missing_cpd_positions", []):
        return []
    return [f"有 forecast 但 CPD 缺失场景未阻断：{result}"]


def main() -> int:
    checks = [
        _check_no_employees,
        _check_no_shifts,
        _check_no_staffing,
        _check_insufficient_employees,
        _check_missing_position_and_shift,
        _check_forecast_missing_cpd,
    ]
    failures: list[str] = []
    for check in checks:
        failures.extend(check())
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("排班健康检查通过：无员工、无班次、无岗位人力需求、员工不足、需求引用缺失岗位/班次、forecast 缺 CPD 均已覆盖。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
