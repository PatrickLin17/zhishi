from __future__ import annotations

import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    from ortools.sat.python import cp_model  # noqa: F401
except Exception as exc:
    print(f"FAIL: OR-Tools 不可用，无法验证 CP-SAT 排班：{exc}")
    raise SystemExit(1)

from local_scheduler.db import Database
from local_scheduler.importers import DemandSheetOptions
from local_scheduler.services.cycle_service import CycleService
from local_scheduler.services.import_service import ImportService
from local_scheduler.services.master_data_service import MasterDataService
from local_scheduler.services.schedule_service import ScheduleService


WORK_DIR = ROOT / "tmp" / "scheduling_mvp"
POSITION = "客服-在线"


def _write_samples() -> dict[str, Path]:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    start = date(2026, 6, 1)
    employees = pd.DataFrame(
        [
            {"工号": "E001", "姓名": "张晓", "花名": "晓晓", "主岗位": POSITION, "Backup岗位1": "", "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E002", "姓名": "李安", "花名": "安安", "主岗位": POSITION, "Backup岗位1": "", "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E003", "姓名": "王宁", "花名": "宁宁", "主岗位": POSITION, "Backup岗位1": "", "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E004", "姓名": "赵敏", "花名": "敏敏", "主岗位": "运营-质检", "Backup岗位1": POSITION, "Backup岗位2": "客服-热线", "Backup岗位3": "客服-售后", "状态": "在职", "备注": "Backup补缺样例"},
            {"工号": "E005", "姓名": "陈晨", "花名": "晨晨", "主岗位": POSITION, "Backup岗位1": "", "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": "lastday样例"},
            {"工号": "E006", "姓名": "周可", "花名": "可可", "主岗位": POSITION, "Backup岗位1": "", "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
        ]
    )
    shifts = pd.DataFrame(
        [
            {"班次编号": "M", "班次名称": "早班", "开始时间": "09:00", "结束时间": "18:00", "是否晚班": "否", "适用岗位": POSITION, "最小休息小时": 10, "工作小时": 8, "是否工作班": "是", "备注": ""},
            {"班次编号": "E", "班次名称": "晚班", "开始时间": "14:00", "结束时间": "23:00", "是否晚班": "是", "适用岗位": POSITION, "最小休息小时": 10, "工作小时": 8, "是否工作班": "是", "备注": ""},
        ]
    )
    demand_rows = []
    for i in range(3):
        day = start + timedelta(days=i)
        demand_rows.append({"日期": day.isoformat(), "班次": "早班", "岗位": POSITION, "最低人数": 2})
        demand_rows.append({"日期": day.isoformat(), "班次": "晚班", "岗位": POSITION, "最低人数": 1})
    demands = pd.DataFrame(demand_rows)
    request_rows = []
    names = list(employees["姓名"])
    for i in range(3):
        day = start + timedelta(days=i)
        row = {"日期": day.isoformat(), **{name: "" for name in names}}
        if i == 0:
            row["张晓"] = "请假"
            row["李安"] = "避免:晚班"
        if i == 1:
            row["李安"] = "不可排"
            row["陈晨"] = "lastday"
        if i == 2:
            row["王宁"] = "偏好:早班"
        request_rows.append(row)
    requests = pd.DataFrame(request_rows)

    paths = {
        "employees": WORK_DIR / "employees.xlsx",
        "shifts": WORK_DIR / "shifts.xlsx",
        "demands": WORK_DIR / "demands.xlsx",
        "requests": WORK_DIR / "requests.xlsx",
    }
    employees.to_excel(paths["employees"], index=False)
    shifts.to_excel(paths["shifts"], index=False)
    demands.to_excel(paths["demands"], index=False)
    requests.to_excel(paths["requests"], index=False)
    return paths


def _employee_id(conn: sqlite3.Connection, code: str) -> int:
    return int(conn.execute("SELECT id FROM employee WHERE employee_code = ?", (code,)).fetchone()["id"])


def _shift_id(conn: sqlite3.Connection, code: str) -> int:
    return int(conn.execute("SELECT id FROM shift WHERE shift_code = ?", (code,)).fetchone()["id"])


def _coverage_ok(conn: sqlite3.Connection, cycle_id: int) -> list[str]:
    failures: list[str] = []
    rows = conn.execute(
        """
        SELECT df.demand_date, df.shift_id, df.position_name, df.minimum_staff, s.name AS shift_name,
               COUNT(sd.id) AS actual
        FROM demand_forecast df
        JOIN shift s ON s.id = df.shift_id
        LEFT JOIN schedule_detail sd
          ON sd.cycle_id = df.cycle_id
         AND sd.schedule_date = df.demand_date
         AND sd.shift_id = df.shift_id
         AND sd.position_name = df.position_name
        WHERE df.cycle_id = ?
        GROUP BY df.id
        ORDER BY df.demand_date, s.shift_code
        """,
        (cycle_id,),
    ).fetchall()
    for row in rows:
        if int(row["actual"]) < int(row["minimum_staff"]):
            failures.append(
                f"{row['demand_date']} {row['shift_name']} 最低 {row['minimum_staff']} 人，实际 {row['actual']} 人。"
            )
    return failures


def main() -> int:
    paths = _write_samples()
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    db = Database(db_path)
    db.initialize()
    importer = ImportService(db)
    cycle_service = CycleService(db)
    master_service = MasterDataService(db)
    schedule_service = ScheduleService(db)

    employees = importer.import_employees(paths["employees"])
    shifts = importer.import_shifts(paths["shifts"])
    master_service.save_positions(
        [
            {
                "position_name": POSITION,
                "default_cpd": 80,
                "use_forecast_capacity": "是",
                "is_active": "是",
            }
        ]
    )
    master_service.save_position_shift_staffing(
        [
            {"position_name": POSITION, "shift_name": "早班", "minimum_staff": 1, "maximum_staff": 1, "is_active": "是"},
            {"position_name": POSITION, "shift_name": "晚班", "minimum_staff": 1, "maximum_staff": "", "is_active": "是"},
        ]
    )
    cycle_id = cycle_service.create_cycle("单岗位MVP周期", date(2026, 6, 1), date(2026, 6, 3))
    demands = importer.import_simple_demand(cycle_id, paths["demands"])
    requests = importer.import_request_matrix(
        cycle_id,
        paths["requests"],
        DemandSheetOptions(sheet_name="Sheet1", header_row=1, date_column="日期", employee_start_column="B", employee_end_column="G"),
    )
    result = schedule_service.auto_schedule(cycle_id)

    failures: list[str] = []
    if employees.imported != 6:
        failures.append(f"人员导入数量异常：{employees.imported}")
    if shifts.imported != 2:
        failures.append(f"班次导入数量异常：{shifts.imported}")
    if demands.imported != 6:
        failures.append(f"需求导入数量异常：{demands.imported}")
    if requests.imported < 5:
        failures.append(f"员工请求导入数量异常：{requests.imported}")
    if result.engine != "cp-sat" or result.status not in {"optimal", "feasible"}:
        failures.append(f"排班未使用 CP-SAT 成功求解：status={result.status}, engine={result.engine}")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        default_cycle_id = cycle_service.create_cycle("岗位班次默认人力周期", date(2026, 6, 1), date(2026, 6, 1))
        importer.import_request_matrix(
            default_cycle_id,
            paths["requests"],
            DemandSheetOptions(sheet_name="Sheet1", header_row=1, date_column="日期", employee_start_column="B", employee_end_column="G"),
        )
        default_result = schedule_service.auto_schedule(default_cycle_id)
        if default_result.status not in {"optimal", "feasible"}:
            failures.append(f"仅个人需求和岗位班次默认人力未成功求解：status={default_result.status}")
        default_count = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_detail
            WHERE cycle_id = ?
            """,
            (default_cycle_id,),
        ).fetchone()["count"]
        if default_count < 2:
            failures.append(f"岗位班次默认人力未生成足够班表：实际 {default_count} 条。")
        m_shift = _shift_id(conn, "M")
        default_m_count = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_detail
            WHERE cycle_id = ? AND shift_id = ?
            """,
            (default_cycle_id, m_shift),
        ).fetchone()["count"]
        if default_m_count > 1:
            failures.append(f"岗位班次最高人数未生效：早班最高 1 人，实际 {default_m_count} 人。")

        failures.extend(_coverage_ok(conn, cycle_id))
        e001 = _employee_id(conn, "E001")
        e002 = _employee_id(conn, "E002")
        e004 = _employee_id(conn, "E004")
        e005 = _employee_id(conn, "E005")
        checks = [
            ("请假不可排", "2026-06-01", e001),
            ("不可排不可排", "2026-06-02", e002),
            ("lastday 后不可排", "2026-06-03", e005),
        ]
        for label, day, employee_id in checks:
            count = conn.execute(
                """
                SELECT COUNT(*) AS count
                FROM schedule_detail
                WHERE cycle_id = ? AND schedule_date = ? AND employee_id = ?
                """,
                (cycle_id, day, employee_id),
            ).fetchone()["count"]
            if count:
                failures.append(f"{label} 失败：员工 {employee_id} 在 {day} 仍被排班。")
        support_when_primary_enough = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_detail
            WHERE cycle_id = ? AND employee_id = ?
            """,
            (cycle_id, e004),
        ).fetchone()["count"]
        if support_when_primary_enough:
            failures.append("主岗位人力足够时不应调用 Backup 员工。")
        backup_count = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_detail
            WHERE cycle_id = ? AND is_backup = 1
            """,
            (cycle_id,),
        ).fetchone()["count"]
        if backup_count:
            failures.append("主岗位人力足够的周期不应产生支援排班。")

        support_cycle_id = cycle_service.create_cycle("单岗位MVP Backup补缺周期", date(2026, 6, 20), date(2026, 6, 20))
        conn.execute(
            """
            INSERT INTO demand_forecast(cycle_id, demand_date, shift_id, position_name, minimum_staff, source)
            VALUES(?, '2026-06-20', ?, ?, 6, 'test')
            """,
            (support_cycle_id, m_shift, POSITION),
        )
        conn.commit()
        support_result = schedule_service.auto_schedule(support_cycle_id, use_position_defaults=False)
        if support_result.status not in {"optimal", "feasible"}:
            failures.append(f"Backup 补缺周期未成功求解：status={support_result.status}")
        support_backup = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_detail
            WHERE cycle_id = ? AND employee_id = ? AND is_backup = 1
            """,
            (support_cycle_id, e004),
        ).fetchone()["count"]
        if support_backup != 1:
            failures.append("主岗位人力不足时未调用具备 Backup 岗位的员工。")
        support_summary = support_result.summary
        if "Backup 岗位" not in support_summary:
            failures.append("Backup 补缺结果缺少业务说明。")

        impossible_cycle_id = cycle_service.create_cycle("单岗位MVP无解周期", date(2026, 6, 10), date(2026, 6, 10))
        conn.execute(
            """
            INSERT INTO demand_forecast(cycle_id, demand_date, shift_id, position_name, minimum_staff, source)
            VALUES(?, '2026-06-10', ?, ?, 99, 'test')
            """,
            (impossible_cycle_id, m_shift, POSITION),
        )
        conn.commit()
        impossible = schedule_service.auto_schedule(impossible_cycle_id, use_position_defaults=False)
        if impossible.status not in {"optimal", "feasible"} or impossible.engine != "cp-sat":
            failures.append(f"缺口周期状态异常：status={impossible.status}, engine={impossible.engine}")
        impossible_assignments = conn.execute(
            "SELECT COUNT(*) AS count FROM schedule_detail WHERE cycle_id = ?",
            (impossible_cycle_id,),
        ).fetchone()["count"]
        if impossible_assignments < 1:
            failures.append("缺口周期应该写入最佳草案班表。")
        conflict = conn.execute(
            """
            SELECT message, suggestion, severity
            FROM schedule_conflict
            WHERE cycle_id = ? AND conflict_type = 'demand_shortage'
            ORDER BY id
            LIMIT 1
            """,
            (impossible_cycle_id,),
        ).fetchone()
        if not conflict:
            failures.append("缺口周期未写入 demand_shortage 强冲突。")
        else:
            if conflict["severity"] != "error":
                failures.append("缺口周期的人力缺口应为强冲突。")
            text = f"{conflict['message']} {conflict['suggestion']}"
            for token in ("2026-06-10", "早班", "缺", "降低最低人数", "配置 Backup 岗位", "线下协调"):
                if token not in text:
                    failures.append(f"强冲突缺少关键信息：{token}")
        blocking = schedule_service.confirm_cycle(impossible_cycle_id)
        if not blocking:
            failures.append("未处理强冲突应阻止确认班表。")
    finally:
        conn.close()

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1

    print("单岗位排班 MVP 检查通过：周期、需求解析、lastday、请假/不可排、主岗位优先、Backup补缺、最低人数、CP-SAT 和冲突输出均已验证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
