from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.exports import ExcelExporter
from local_scheduler.importers import DemandSheetOptions
from local_scheduler.services import CycleService, ImportService, ScheduleService

import make_sample_data


def main() -> int:
    make_sample_data.main()
    test_dir = ROOT / "tmp" / "smoke"
    test_dir.mkdir(parents=True, exist_ok=True)
    db_path = test_dir / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    db = Database(db_path)
    db.initialize()
    importer = ImportService(db)
    cycle_service = CycleService(db)
    schedule_service = ScheduleService(db)
    exporter = ExcelExporter(db)

    sample_dir = ROOT / "sample_data"
    employees = importer.import_employees(sample_dir / "employees.xlsx")
    shifts = importer.import_shifts(sample_dir / "shifts.xlsx")
    productivity = importer.import_productivity(sample_dir / "productivity.xlsx")
    leave_quota_count = schedule_service.save_leave_quotas(
        [
            {"employee_code": "E005", "leave_type": "病假", "quota_year": 2026, "entitlement_days": 10, "used_days": 0, "notes": "样例病假额度"},
            {"employee_code": "E001", "leave_type": "年假", "quota_year": 2026, "entitlement_days": 5, "used_days": 1, "notes": ""},
        ]
    )
    transfer_count = schedule_service.save_position_assignments(
        [
            {
                "employee_code": "E008",
                "position_name": "客服-热线",
                "effective_from": "2026-06-04",
                "effective_to": "2026-06-06",
                "reason": "临时支援热线",
            }
        ]
    )
    cycle_id = cycle_service.create_cycle("样例周期", date(2026, 6, 1), date(2026, 6, 7))
    demand = importer.import_simple_demand(cycle_id, sample_dir / "demand.xlsx")
    forecast = importer.import_forecast(cycle_id, sample_dir / "forecast.xlsx")
    manual_demand_count = schedule_service.save_demands(
        cycle_id,
        [
            {
                "demand_date": "2026-06-01",
                "shift_name": "早班",
                "position_name": "客服-在线",
                "minimum_staff": 3,
                "source": "manual",
            }
        ],
    )
    requests = importer.import_request_matrix(
        cycle_id,
        sample_dir / "request_matrix.xlsx",
        DemandSheetOptions(sheet_name="Sheet1", header_row=1, date_column="日期", employee_start_column="B", employee_end_column="I", remark_column="J"),
    )
    result = schedule_service.auto_schedule(cycle_id)
    validation_conflicts = schedule_service.validate_cycle(cycle_id)
    confirm_conflicts = schedule_service.confirm_cycle(cycle_id)
    # Manual adjustment smoke: lock an existing assignment after confirmation.
    with db.session() as conn:
        existing = conn.execute(
            """
            SELECT employee_id, shift_id
            FROM schedule_detail
            WHERE cycle_id = ? AND schedule_date = '2026-06-01'
            ORDER BY employee_id
            LIMIT 1
            """,
            (cycle_id,),
        ).fetchone()
        employee_id = existing["employee_id"]
        shift_id = existing["shift_id"]
    adjustment_conflicts = schedule_service.manual_adjust(
        cycle_id,
        date(2026, 6, 1),
        employee_id,
        shift_id,
        is_locked=True,
        operator_name="smoke_test",
        reason="验证人工调整留痕",
    )
    output = exporter.export_schedule_bundle(cycle_id, test_dir / "schedule_bundle.xlsx")
    rows = schedule_service.schedule_rows(cycle_id)
    conflicts = schedule_service.conflict_rows(cycle_id)
    with db.session() as conn:
        change_count = conn.execute("SELECT COUNT(*) AS count FROM schedule_change_log WHERE cycle_id = ?", (cycle_id,)).fetchone()["count"]

    impossible_cycle_id = cycle_service.create_cycle("无解样例周期", date(2026, 6, 10), date(2026, 6, 10))
    with db.session() as conn:
        shift_id = conn.execute("SELECT id FROM shift WHERE shift_code = 'M'").fetchone()["id"]
        from local_scheduler.repositories import ScheduleRepository

        ScheduleRepository(conn).upsert_demand(impossible_cycle_id, date(2026, 6, 10), shift_id, "客服-在线", 99, source="smoke")
    impossible = schedule_service.auto_schedule(impossible_cycle_id)
    impossible_conflicts = schedule_service.conflict_rows(impossible_cycle_id)
    for conflict in impossible_conflicts:
        schedule_service.resolve_conflict_offline(conflict["id"], "业务确认线下协调补人", "smoke_test")
    offline_confirm_conflicts = schedule_service.confirm_cycle(impossible_cycle_id, operator_name="smoke_test")
    if offline_confirm_conflicts:
        for conflict in schedule_service.conflict_rows(impossible_cycle_id):
            if conflict["resolution_status"] != "offline_resolved":
                schedule_service.resolve_conflict_offline(conflict["id"], "业务确认线下协调补人", "smoke_test")
        offline_confirm_conflicts = schedule_service.confirm_cycle(impossible_cycle_id, operator_name="smoke_test")
    print(f"人员导入：{employees.imported}")
    print(f"班次导入：{shifts.imported}")
    print(f"CPD导入：{productivity.imported}")
    print(f"休假额度保存：{leave_quota_count}")
    print(f"调岗记录保存：{transfer_count}")
    print(f"需求导入：{demand.imported}")
    print(f"预测导入：{forecast.imported}")
    print(f"请求导入：{requests.imported}")
    print(f"手工需求保存：{manual_demand_count}")
    print(f"排班状态：{result.status}，引擎：{result.engine}，记录数：{len(rows)}，校验冲突数：{len(validation_conflicts)}，确认冲突数：{len(confirm_conflicts)}，调整后冲突数：{len(adjustment_conflicts)}，变更日志：{change_count}")
    print(f"无解测试：{impossible.status}，冲突数：{len(impossible_conflicts)}，线下确认剩余冲突：{len(offline_confirm_conflicts)}")
    print(f"导出文件：{output}")
    validation_blockers = [conflict for conflict in validation_conflicts if conflict.get("severity") == "error"]
    adjustment_blockers = [conflict for conflict in adjustment_conflicts if conflict.get("severity") == "error"]
    if result.status not in {"optimal", "feasible"} or validation_blockers or confirm_conflicts or adjustment_blockers or change_count < 1:
        for conflict in conflicts:
            print(conflict.get("message", ""))
        return 1
    business_readable_conflicts = [
        conflict
        for conflict in impossible_conflicts
        if conflict.get("severity") == "error" and conflict.get("message") and conflict.get("suggestion")
    ]
    if not business_readable_conflicts or offline_confirm_conflicts:
        print("无解场景没有生成业务可读冲突。")
        return 1
    if not output.exists():
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
