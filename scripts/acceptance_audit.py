from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import smoke_test


REQUIRED_TABLES = {
    "employee",
    "position",
    "backup_capability",
    "shift",
    "schedule_request",
    "demand_forecast",
    "productivity",
    "schedule_cycle",
    "schedule_detail",
    "schedule_conflict",
    "schedule_change_log",
    "rule_config",
    "import_mapping",
    "app_config",
    "leave_quota",
    "position_assignment",
    "schedule_archive",
}

REQUIRED_SAMPLE_FILES = {
    "employees.xlsx",
    "shifts.xlsx",
    "demand.xlsx",
    "request_matrix.xlsx",
    "productivity.xlsx",
    "forecast.xlsx",
}

REQUIRED_EXPORT_SHEETS = {"最终班表", "冲突报告", "变更日志", "公平性统计", "需求表模板"}


def main() -> int:
    smoke_rc = smoke_test.main()
    if smoke_rc != 0:
        return smoke_rc

    db_path = ROOT / "tmp" / "smoke" / "scheduler.db"
    export_path = ROOT / "tmp" / "smoke" / "schedule_bundle.xlsx"
    sample_dir = ROOT / "sample_data"
    failures: list[str] = []

    missing_samples = [name for name in REQUIRED_SAMPLE_FILES if not (sample_dir / name).exists()]
    if missing_samples:
        failures.append(f"缺少样例文件：{missing_samples}")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        missing_tables = sorted(REQUIRED_TABLES - tables)
        if missing_tables:
            failures.append(f"缺少数据库表：{missing_tables}")

        for import_type in ("employee", "shift", "demand", "forecast", "productivity"):
            count = conn.execute(
                "SELECT COUNT(*) AS count FROM import_mapping WHERE import_type = ?",
                (import_type,),
            ).fetchone()["count"]
            if count == 0:
                failures.append(f"字段映射未保存：{import_type}")

        confirmed = conn.execute(
            "SELECT COUNT(*) AS count FROM schedule_cycle WHERE name = '样例周期' AND status = 'confirmed'"
        ).fetchone()["count"]
        if confirmed != 1:
            failures.append("样例周期未确认。")

        changes = conn.execute("SELECT COUNT(*) AS count FROM schedule_change_log").fetchone()["count"]
        if changes < 1:
            failures.append("人工调整未写入 change_log。")

        archives = conn.execute("SELECT COUNT(*) AS count FROM schedule_archive").fetchone()["count"]
        if archives < 1:
            failures.append("确认班表未归档。")

        leave_quotas = conn.execute("SELECT COUNT(*) AS count FROM leave_quota").fetchone()["count"]
        if leave_quotas < 1:
            failures.append("休假额度未保存。")

        transfers = conn.execute("SELECT COUNT(*) AS count FROM position_assignment").fetchone()["count"]
        if transfers < 1:
            failures.append("调岗记录未保存。")

        infeasible_conflicts = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM schedule_conflict c
            JOIN schedule_cycle sc ON sc.id = c.cycle_id
            WHERE sc.name = '无解样例周期'
              AND c.severity = 'error'
              AND c.suggestion <> ''
              AND c.resolution_status = 'offline_resolved'
            """
        ).fetchone()["count"]
        if infeasible_conflicts < 1:
            failures.append("无解样例未生成带建议且已线下处理的冲突报告。")
    finally:
        conn.close()

    if not export_path.exists():
        failures.append("未生成导出工作簿。")
    else:
        workbook = openpyxl.load_workbook(export_path, read_only=True)
        try:
            missing_sheets = sorted(REQUIRED_EXPORT_SHEETS - set(workbook.sheetnames))
            if missing_sheets:
                failures.append(f"导出工作簿缺少 sheet：{missing_sheets}")
        finally:
            workbook.close()

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1

    print("验收检查通过：数据库、样例数据、导入映射、排班、确认、调整留痕、无解诊断和 Excel 导出均有证据。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
