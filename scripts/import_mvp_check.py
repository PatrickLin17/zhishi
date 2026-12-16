from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db.database import Database
from local_scheduler.repositories.schedule_repository import ScheduleRepository
from local_scheduler.services.import_service import ImportService


WORK_DIR = ROOT / "tmp" / "import_mvp"


def _write_samples() -> tuple[Path, Path, Path]:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    employee_path = WORK_DIR / "employees_custom.xlsx"
    shift_path = WORK_DIR / "shifts_custom.xlsx"
    productivity_path = WORK_DIR / "productivity_custom.xlsx"

    pd.DataFrame(
        [
            {
                "员工唯一号": "E901",
                "员工姓名": "导入前员工",
                "员工花名": "导入花名",
                "主岗位字段": "客服-在线",
                "在职字段": "在职",
                "备岗1字段": "客服-热线",
                "备岗2字段": "客服-质检",
                "备岗3字段": "客服-售后",
                "旧可支援字段": "不应导入",
                "说明字段": "导入样例",
            }
        ]
    ).to_excel(employee_path, index=False)

    pd.DataFrame(
        [
            {
                "班码": "MVP-M",
                "班名": "导入前早班",
                "上班": "09:00",
                "下班": "18:00",
                "晚班标记": "否",
                "岗位范围": "客服-在线",
                "休息间隔": 10,
                "工时字段": 8,
                "工作班字段": "是",
                "备注字段": "导入样例",
            }
        ]
    ).to_excel(shift_path, index=False)

    pd.DataFrame(
        [
            {
                "员工编号字段": "E901",
                "人员姓名字段": "编辑后员工",
                "岗位字段": "客服-在线",
                "产能值": 83,
                "开始字段": "2026-06-01",
                "结束字段": "",
                "备注字段": "个人主岗 CPD",
            },
            {
                "员工编号字段": "",
                "人员姓名字段": "",
                "岗位字段": "客服-热线",
                "产能值": 65,
                "开始字段": "2026-06-01",
                "结束字段": "",
                "备注字段": "岗位默认 CPD",
            },
            {
                "员工编号字段": "E901",
                "人员姓名字段": "编辑后员工",
                "岗位字段": "客服-热线",
                "产能值": 61,
                "开始字段": "2026-06-01",
                "结束字段": "",
                "备注字段": "个人Backup岗 CPD",
            },
        ]
    ).to_excel(productivity_path, index=False)
    return employee_path, shift_path, productivity_path


def main() -> int:
    employee_path, shift_path, productivity_path = _write_samples()
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    db = Database(db_path)
    db.initialize()
    importer = ImportService(db)

    employee_mapping = {
        "员工唯一号": "employee_code",
        "员工姓名": "name",
        "员工花名": "alias",
        "主岗位字段": "primary_position",
        "在职字段": "status",
        "备岗1字段": "backup_position_1",
        "备岗2字段": "backup_position_2",
        "备岗3字段": "backup_position_3",
        "旧可支援字段": "backup_positions",
        "说明字段": "notes",
    }
    employee_rows = importer.preview_mapped_rows(employee_path, "employee", "Sheet1", 1, employee_mapping)
    employee_rows[0]["name"] = "编辑后员工"
    employee_result = importer.save_employee_rows(employee_rows, employee_mapping, "Sheet1")

    shift_mapping = {
        "班码": "shift_code",
        "班名": "name",
        "上班": "start_time",
        "下班": "end_time",
        "晚班标记": "is_night",
        "岗位范围": "position_name",
        "休息间隔": "min_rest_hours",
        "工时字段": "paid_hours",
        "工作班字段": "is_work_shift",
        "备注字段": "notes",
    }
    shift_rows = importer.preview_mapped_rows(shift_path, "shift", "Sheet1", 1, shift_mapping)
    shift_rows[0]["name"] = "编辑后早班"
    shift_result = importer.save_shift_rows(shift_rows, shift_mapping, "Sheet1")

    productivity_mapping = {
        "员工编号字段": "employee_code",
        "人员姓名字段": "name",
        "岗位字段": "position_name",
        "产能值": "cpd",
        "开始字段": "effective_from",
        "结束字段": "effective_to",
        "备注字段": "notes",
    }
    productivity_rows = importer.preview_mapped_rows(productivity_path, "productivity", "Sheet1", 1, productivity_mapping)
    productivity_rows[0]["cpd"] = 88
    productivity_rows[1]["cpd"] = 70
    productivity_rows[2]["cpd"] = 66
    productivity_result = importer.save_productivity_rows(productivity_rows, productivity_mapping, "Sheet1")

    with db.session() as conn:
        repo = ScheduleRepository(conn)
        repo.save_productivity_rows(
            [
                {
                    "employee_code": "E901",
                    "position_name": "客服-在线",
                    "cpd": 91,
                    "effective_from": "2026-06-01",
                    "notes": "表格编辑保存",
                }
            ]
        )

    failures: list[str] = []
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        employee = conn.execute("SELECT * FROM employee WHERE employee_code = 'E901'").fetchone()
        if not employee or employee["name"] != "编辑后员工":
            failures.append("人员导入预览编辑未保存到 SQLite。")
        if not employee or employee["alias"] != "导入花名":
            failures.append("人员花名未保存到 SQLite。")
        backup = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM backup_capability b
            JOIN employee e ON e.id = b.employee_id
            WHERE e.employee_code = 'E901' AND b.position_name = '客服-热线' AND b.is_active = 1
            """
        ).fetchone()["count"]
        if backup != 1:
            failures.append("人员 Backup岗位1 未保存。")
        backup_total = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM backup_capability b
            JOIN employee e ON e.id = b.employee_id
            WHERE e.employee_code = 'E901' AND b.is_active = 1
            """
        ).fetchone()["count"]
        if backup_total != 3:
            failures.append(f"人员 Backup 岗位应最多保存3个，实际 {backup_total} 个。")
        old_backup = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM backup_capability b
            JOIN employee e ON e.id = b.employee_id
            WHERE e.employee_code = 'E901' AND b.position_name = '不应导入' AND b.is_active = 1
            """
        ).fetchone()["count"]
        if old_backup:
            failures.append("旧可支援字段不应再兼容导入。")
        if employee["primary_position"] != "客服-在线":
            failures.append(f"主岗位未按主岗位字段保存：{employee['primary_position']}")

        shift = conn.execute("SELECT * FROM shift WHERE shift_code = 'MVP-M'").fetchone()
        if not shift or shift["name"] != "编辑后早班" or float(shift["paid_hours"]) != 8:
            failures.append("班次导入预览编辑未保存到 SQLite。")

        personal_cpd = conn.execute(
            """
            SELECT p.cpd
            FROM productivity p
            JOIN employee e ON e.id = p.employee_id
            WHERE e.employee_code = 'E901'
              AND p.position_name = '客服-在线'
              AND p.effective_from = '2026-06-01'
            """
        ).fetchone()
        if not personal_cpd or float(personal_cpd["cpd"]) != 91:
            failures.append("CPD 表格编辑保存未更新 SQLite。")

        default_cpd = conn.execute(
            """
            SELECT cpd
            FROM productivity
            WHERE employee_id IS NULL
              AND position_name = '客服-热线'
              AND effective_from = '2026-06-01'
            """
        ).fetchall()
        if len(default_cpd) != 1 or float(default_cpd[0]["cpd"]) != 70:
            failures.append("岗位默认 CPD 未正确保存或重复保存。")
        backup_personal_cpd = conn.execute(
            """
            SELECT p.cpd
            FROM productivity p
            JOIN employee e ON e.id = p.employee_id
            WHERE e.employee_code = 'E901'
              AND p.position_name = '客服-热线'
              AND p.effective_from = '2026-06-01'
            """
        ).fetchone()
        if not backup_personal_cpd or float(backup_personal_cpd["cpd"]) != 66:
            failures.append("个人 Backup 岗位 CPD 未正确保存。")

        for import_type in ("employee", "shift", "productivity"):
            count = conn.execute(
                "SELECT COUNT(*) AS count FROM import_mapping WHERE import_type = ?",
                (import_type,),
            ).fetchone()["count"]
            if count == 0:
                failures.append(f"{import_type} 字段映射未保存。")
    finally:
        conn.close()

    guessed = importer.suggest_mapping(["员工唯一号", "员工姓名", "花名", "可支援", "backup岗位", "Backup岗位1"], "employee", "Sheet1")
    if (
        guessed.get("员工唯一号") != "employee_code"
        or guessed.get("员工姓名") != "name"
        or guessed.get("花名") != "alias"
        or guessed.get("Backup岗位1") != "backup_position_1"
    ):
        failures.append("上次字段映射未能复用到预览。")
    if guessed.get("可支援") or guessed.get("backup岗位"):
        failures.append("旧 backup/可支援 单列不应再被字段映射识别。")

    loaded_solvers = [name for name in sys.modules if name.startswith("local_scheduler.solver")]
    if loaded_solvers:
        failures.append(f"导入验证不应加载排班算法模块：{loaded_solvers}")

    with db.session() as conn:
        repo = ScheduleRepository(conn)
        if repo.cpd_for_position("客服-在线") != 91:
            failures.append("个人主岗 CPD 未优先用于需求预测人力计算。")
        if repo.cpd_for_position("客服-热线") != 66:
            failures.append("个人 Backup 岗位 CPD 未优先于岗位默认 CPD。")
        if repo.cpd_for_position("客服-未知") != 80:
            failures.append("未知岗位 CPD 兜底值异常。")

    if employee_result.imported != 1 or shift_result.imported != 1 or productivity_result.imported != 3:
        failures.append("导入数量不符合预期。")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1

    print("导入 MVP 检查通过：人员、花名、班次、岗位&CPD 均完成字段映射、主岗位保存、Backup1-3 保存、SQLite 保存和映射复用；未加载排班算法模块。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
