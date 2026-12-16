from __future__ import annotations

import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.models import Assignment, Request
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.cycle_service import CycleService
from local_scheduler.services.schedule_service import ScheduleService


WORK_DIR = ROOT / "tmp" / "rule_constraints"


def _employee_id(conn: sqlite3.Connection, code: str) -> int:
    return int(conn.execute("SELECT id FROM employee WHERE employee_code = ?", (code,)).fetchone()["id"])


def _shift_id(conn: sqlite3.Connection, code: str) -> int:
    return int(conn.execute("SELECT id FROM shift WHERE shift_code = ?", (code,)).fetchone()["id"])


def _setup_feasible_week(db: Database) -> int:
    cycle_service = CycleService(db)
    schedule_service = ScheduleService(db)
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        employees = [
            ("TL01", "TL一", "TL", ["一线"]),
            ("TL02", "TL二", "TL", ["一线"]),
            ("TL03", "TL三", "TL", ["一线"]),
            ("TL04", "TL四", "TL", ["一线"]),
            ("ST01", "升投一", "二线升投", []),
            ("ST02", "升投二", "二线升投", []),
            ("F01", "一线一", "一线", []),
            ("F02", "一线二", "一线", []),
            ("F03", "一线三", "一线", []),
            ("F04", "一线四", "一线", []),
        ]
        for code, name, position, backups in employees:
            employee_id = repo.upsert_employee(
                {
                    "employee_code": code,
                    "name": name,
                    "alias": code,
                    "primary_position": position,
                    "status": "active",
                    "notes": "偏好班次:早8" if code == "F01" else "",
                }
            )
            repo.set_backup_capabilities(employee_id, backups)
        for data in [
            {"shift_code": "早8", "name": "早8", "start_time": "08:00", "end_time": "17:00", "position_name": "一线、TL", "is_work_shift": 1},
            {"shift_code": "中13", "name": "中13", "start_time": "13:00", "end_time": "22:00", "position_name": "二线升投", "is_work_shift": 1},
            {"shift_code": "晚15", "name": "晚15", "start_time": "15:00", "end_time": "00:00", "position_name": "一线、TL", "is_work_shift": 1},
        ]:
            repo.upsert_shift(data)
    cycle_id = cycle_service.create_cycle("规则完整周", date(2026, 8, 3), date(2026, 8, 9))
    demand_rows = []
    for offset in range(7):
        day = date(2026, 8, 3) + timedelta(days=offset)
        demand_rows.extend(
            [
                {"demand_date": day.isoformat(), "shift_name": "早8", "position_name": "一线", "minimum_staff": 2},
                {"demand_date": day.isoformat(), "shift_name": "晚15", "position_name": "一线", "minimum_staff": 2},
                {"demand_date": day.isoformat(), "shift_name": "中13", "position_name": "二线升投", "minimum_staff": 1},
            ]
        )
    schedule_service.save_demands(cycle_id, demand_rows)
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        repo.add_requests(
            cycle_id,
            [
                Request(_employee_id(conn, "F02"), date(2026, 8, 5), "rest_prefer", leave_type="休息", raw_value="休息"),
                Request(_employee_id(conn, "F03"), date(2026, 8, 6), "leave", leave_type="年假", raw_value="年假"),
            ],
        )
    return cycle_id


def _assert_feasible_week(db: Database, cycle_id: int, failures: list[str]) -> None:
    result = ScheduleService(db).auto_schedule(cycle_id)
    if result.status not in {"optimal", "feasible"}:
        failures.append(f"完整周规则场景未求解成功：{result.status} {result.summary}")
        return
    with db.session() as conn:
        rows = [dict(row) for row in ScheduleRepository(conn).list_schedule_rows(cycle_id)]
        by_day = {}
        for row in rows:
            by_day.setdefault(row["schedule_date"], []).append(row)
        for offset in range(7):
            day = (date(2026, 8, 3) + timedelta(days=offset)).isoformat()
            day_rows = by_day.get(day, [])
            early_frontline = [row for row in day_rows if row["shift_code"] == "早8" and row["position_name"] == "一线"]
            late_frontline = [row for row in day_rows if row["shift_code"] == "晚15" and row["position_name"] == "一线"]
            mid13_shengtou = [row for row in day_rows if row["shift_code"] == "中13" and row["position_name"] == "二线升投"]
            if len(early_frontline) < 2:
                failures.append(f"{day} 一线早班最低人数不足")
            if len(late_frontline) < 2:
                failures.append(f"{day} 一线晚班最低人数不足")
            if not mid13_shengtou:
                failures.append(f"{day} 二线升投中13最低人数不足")
        leave_count = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_detail sd
            JOIN employee e ON e.id = sd.employee_id
            WHERE sd.cycle_id = ? AND e.employee_code = 'F03' AND sd.schedule_date = '2026-08-06'
            """,
            (cycle_id,),
        ).fetchone()["count"]
        if leave_count:
            failures.append("确认年假没有被硬保护")
        conflicts = [dict(row) for row in ScheduleRepository(conn).list_conflict_rows(cycle_id)]
        retired_conflicts = [row for row in conflicts if row.get("conflict_type", "").startswith(("H09_", "H10_"))]
        if retired_conflicts:
            failures.append(f"已停用专项规则仍产生新冲突：{retired_conflicts}")
        if any(row["severity"] == "error" for row in conflicts):
            failures.append(f"完整周场景产生硬冲突：{[row['message'] for row in conflicts]}")


def _assert_infeasible_cases(db: Database, failures: list[str]) -> None:
    cycle_service = CycleService(db)
    schedule_service = ScheduleService(db)
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        employee_id = repo.upsert_employee({"employee_code": "ONE", "name": "单人", "primary_position": "热线", "status": "active"})
        repo.upsert_shift({"shift_code": "LATE", "name": "晚班", "start_time": "15:00", "end_time": "00:00", "position_name": "热线", "is_work_shift": 1})
        repo.upsert_shift({"shift_code": "EARLY", "name": "早班", "start_time": "08:00", "end_time": "17:00", "position_name": "热线", "is_work_shift": 1})
    interval_cycle = cycle_service.create_cycle("规则间隔无解", date(2026, 8, 20), date(2026, 8, 21))
    schedule_service.save_demands(
        interval_cycle,
        [
            {"demand_date": "2026-08-20", "shift_name": "晚班", "position_name": "热线", "minimum_staff": 1},
            {"demand_date": "2026-08-21", "shift_name": "早班", "position_name": "热线", "minimum_staff": 1},
        ],
    )
    interval_result = schedule_service.auto_schedule(interval_cycle)
    if interval_result.status not in {"optimal", "feasible"}:
        failures.append("晚班到早班间隔不足场景应该产出最佳草案")
    with db.session() as conn:
        conflict = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_conflict
            WHERE cycle_id = ? AND conflict_type = 'H03_shift_rest_interval' AND severity = 'error'
            """,
            (interval_cycle,),
        ).fetchone()["count"]
        if not conflict:
            failures.append("晚班到早班间隔不足场景应写入强冲突")

    comp_cycle = cycle_service.create_cycle("还休保护无解", date(2026, 8, 22), date(2026, 8, 22))
    schedule_service.save_demands(
        comp_cycle,
        [{"demand_date": "2026-08-22", "shift_name": "早班", "position_name": "热线", "minimum_staff": 1}],
    )
    with db.session() as conn:
        ScheduleRepository(conn).add_requests(
            comp_cycle,
            [Request(employee_id, date(2026, 8, 22), "leave", leave_type="还休", raw_value="还休")],
        )
    comp_result = schedule_service.auto_schedule(comp_cycle)
    if comp_result.status not in {"optimal", "feasible"}:
        failures.append("还休保护场景应该产出带缺口的最佳草案")
    with db.session() as conn:
        assigned = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_detail
            WHERE cycle_id = ? AND employee_id = ?
            """,
            (comp_cycle, employee_id),
        ).fetchone()["count"]
        if assigned:
            failures.append("还休需求没有被绝对保护")
        conflict = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_conflict
            WHERE cycle_id = ? AND conflict_type = 'demand_shortage' AND severity = 'error'
            """,
            (comp_cycle,),
        ).fetchone()["count"]
        if not conflict:
            failures.append("还休导致的人力缺口应写入强冲突")


def _assert_rest_debt(db: Database, failures: list[str]) -> None:
    cycle_service = CycleService(db)
    schedule_service = ScheduleService(db)
    tail_cycle = cycle_service.create_cycle("尾段欠休", date(2026, 8, 24), date(2026, 8, 26))
    schedule_service.save_demands(
        tail_cycle,
        [
            {"demand_date": "2026-08-24", "shift_name": "早班", "position_name": "热线", "minimum_staff": 1},
            {"demand_date": "2026-08-25", "shift_name": "早班", "position_name": "热线", "minimum_staff": 1},
            {"demand_date": "2026-08-26", "shift_name": "早班", "position_name": "热线", "minimum_staff": 1},
        ],
    )
    result = schedule_service.auto_schedule(tail_cycle)
    if result.status not in {"optimal", "feasible"}:
        failures.append(f"尾段欠休场景应可求解：{result.status}")
        return
    with db.session() as conn:
        debt = conn.execute(
            """
            SELECT owed_rest_days
            FROM rest_debt rd
            JOIN employee e ON e.id = rd.employee_id
            WHERE rd.cycle_id = ? AND e.employee_code = 'ONE'
            """,
            (tail_cycle,),
        ).fetchone()
        if not debt or int(debt["owed_rest_days"]) < 1:
            failures.append("尾段欠休没有记录 owed_rest_days")

    full_cycle = cycle_service.create_cycle("完整周单休欠休", date(2026, 8, 31), date(2026, 9, 6))
    schedule_service.save_demands(
        full_cycle,
        [
            {"demand_date": (date(2026, 8, 31) + timedelta(days=offset)).isoformat(), "shift_name": "早班", "position_name": "热线", "minimum_staff": 1}
            for offset in range(6)
        ],
    )
    full_result = schedule_service.auto_schedule(full_cycle)
    if full_result.status not in {"optimal", "feasible"}:
        failures.append(f"完整周单休欠休场景应可求解：{full_result.status}")
        return
    with db.session() as conn:
        debt = conn.execute(
            """
            SELECT owed_rest_days
            FROM rest_debt rd
            JOIN employee e ON e.id = rd.employee_id
            WHERE rd.cycle_id = ? AND e.employee_code = 'ONE' AND rd.segment_type = 'full_week'
            """,
            (full_cycle,),
        ).fetchone()
        if not debt or int(debt["owed_rest_days"]) < 1:
            failures.append("完整7天单休没有记录 owed_rest_days")
        conflict = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_conflict
            WHERE cycle_id = ? AND conflict_type = 'H04_weekly_rest_days' AND severity = 'warning'
            """,
            (full_cycle,),
        ).fetchone()["count"]
        if not conflict:
            failures.append("完整7天单休应写入弱冲突")


def _assert_daily_rest_debt_details(db: Database, failures: list[str]) -> None:
    cycle_service = CycleService(db)
    schedule_service = ScheduleService(db)
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        employee_id = repo.upsert_employee({"employee_code": "DAILY", "name": "逐日欠休", "primary_position": "热线", "status": "active"})
        shift_id = _shift_id(conn, "EARLY")
    debt_cycle = cycle_service.create_cycle("逐日欠休", date(2026, 9, 14), date(2026, 9, 20))
    with db.session() as conn:
        ScheduleRepository(conn).replace_auto_schedule(
            debt_cycle,
            [
                Assignment(date(2026, 9, 14) + timedelta(days=offset), employee_id, shift_id, "热线")
                for offset in range(7)
            ],
            [],
        )
    schedule_service.validate_cycle(debt_cycle)

    repayment_cycle = cycle_service.create_cycle("逐日还休", date(2026, 9, 21), date(2026, 9, 27))
    with db.session() as conn:
        ScheduleRepository(conn).add_requests(
            repayment_cycle,
            [
                Request(employee_id, date(2026, 9, 21), "leave", leave_type="还休", raw_value="还休"),
                Request(employee_id, date(2026, 9, 22), "leave", leave_type="还休", raw_value="还休"),
            ],
        )
    schedule_service.refresh_fairness_ledger(repayment_cycle)
    first = [
        row
        for row in schedule_service.rest_debt_detail_rows(repayment_cycle)
        if int(row["employee_id"]) == employee_id and int(row["cycle_id"]) == debt_cycle
    ]
    if [row["debt_date"] for row in first] != ["2026-09-19", "2026-09-20"]:
        failures.append(f"逐日欠休没有按超出可工作额度生成两条明细：{first}")
    if [row["repayment_date"] for row in first] != ["2026-09-21", "2026-09-22"]:
        failures.append(f"两次还休没有按最早未还欠休匹配：{first}")
    second = [
        row
        for row in schedule_service.rest_debt_detail_rows(repayment_cycle)
        if int(row["employee_id"]) == employee_id and int(row["cycle_id"]) == debt_cycle
    ]
    if [(row["detail_id"], row["repayment_date"]) for row in first] != [(row["detail_id"], row["repayment_date"]) for row in second]:
        failures.append("重复刷新账本后逐日欠休出现重复或还休错配")


def _assert_preflight_history(db: Database, failures: list[str]) -> None:
    cycle_service = CycleService(db)
    schedule_service = ScheduleService(db)
    cycle_id = cycle_service.create_cycle("历史预检查", date(2026, 9, 7), date(2026, 9, 13))
    preflight = schedule_service.schedule_preflight(cycle_id)
    if not preflight["previous_cycles"]:
        failures.append("预检查未返回最近周期")
    if not preflight["history_rows"]:
        failures.append("预检查未返回历史班次统计")
    if not any(row["employee_name"] == "一线一" for row in preflight["preference_exemptions"]):
        failures.append("预检查未返回长期班次偏好豁免名单")


def main() -> int:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    db = Database(db_path)
    db.initialize()
    failures: list[str] = []
    feasible_cycle = _setup_feasible_week(db)
    _assert_feasible_week(db, feasible_cycle, failures)
    _assert_infeasible_cases(db, failures)
    _assert_rest_debt(db, failures)
    _assert_daily_rest_debt_details(db, failures)
    _assert_preflight_history(db, failures)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("rule constraints check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
