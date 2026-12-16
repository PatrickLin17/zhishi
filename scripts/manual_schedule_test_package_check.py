from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api import create_app
from local_scheduler.db import Database


SPEC_PATH = ROOT / "scripts" / "manual_schedule_test_package_spec.json"
DEFAULT_PACKAGE = ROOT / "tmp" / "manual_schedule_test_package" / "排班算法手动测试数据"
DEFAULT_STATE = ROOT / "tmp" / "manual_schedule_test_package" / "validation_state.json"
DEFAULT_VALIDATION_ROOT = ROOT / "tmp" / "manual_schedule_test_package" / "validation"

EMPLOYEE_MAPPING = {
    "工号": "employee_code",
    "姓名": "name",
    "花名": "alias",
    "主岗位": "primary_position",
    "状态": "status",
    "入职日期": "hire_date",
    "离职日期": "leave_date",
    "Backup岗位1": "backup_position_1",
    "Backup岗位2": "backup_position_2",
    "Backup岗位3": "backup_position_3",
    "备注": "notes",
}
SHIFT_MAPPING = {
    "班次编号": "shift_code",
    "班次名称": "name",
    "开始时间": "start_time",
    "结束时间": "end_time",
    "是否晚班": "is_night",
    "适用岗位": "position_name",
    "工作小时": "paid_hours",
    "是否工作班": "is_work_shift",
    "颜色": "color_hex",
    "备注": "notes",
}
PRODUCTIVITY_MAPPING = {
    "工号": "employee_code",
    "姓名": "name",
    "岗位": "position_name",
    "CPD": "cpd",
    "CPD设置方式": "cpd_mode",
    "CPD百分比": "cpd_percent",
    "生效开始": "effective_from",
    "生效结束": "effective_to",
    "备注": "notes",
}
FORECAST_MAPPING = {
    "日期": "forecast_date",
    "小时": "forecast_hour",
    "班次": "shift_name",
    "岗位": "position_name",
    "流入量": "forecast_volume",
}


class PackageFailure(AssertionError):
    pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prepare and validate the manual scheduling Excel package.")
    parser.add_argument("phase", choices=("prepare", "validate", "finalize", "accept"))
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--source-package", type=Path, default=Path.home() / "Desktop" / "排班算法手动测试数据")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--validation-root", type=Path, default=DEFAULT_VALIDATION_ROOT)
    parser.add_argument("--report", type=Path)
    return parser.parse_args()


def load_spec() -> dict[str, Any]:
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    common = spec["common"]
    for scenario in spec["scenarios"]:
        overrides = {item["name"]: item for item in scenario.get("position_overrides") or []}
        scenario["positions"] = [{**item, **overrides.get(item["name"], {})} for item in common["positions"]]
        scenario["shifts"] = list(common["shifts"])
        staffing_overrides = {
            (item["position"], item["shift"]): item
            for item in scenario.get("staffing") or []
        }
        scenario["staffing"] = [
            {**item, **staffing_overrides.get((item["position"], item["shift"]), {})}
            for item in common["staffing"]
        ]
        scenario["employees"] = list(common["employees"])
    return spec


def response_json(response, expected: int = 200) -> Any:
    if response.status_code != expected:
        raise PackageFailure(f"HTTP {response.request.method} {response.request.url.path} failed: {response.status_code} {response.text}")
    return response.json()


def post(client: TestClient, path: str, body: dict[str, Any] | None = None, expected: int = 200) -> Any:
    return response_json(client.post(path, json=body or {}), expected)


def put(client: TestClient, path: str, body: Any) -> Any:
    return response_json(client.put(path, json=body))


def get(client: TestClient, path: str) -> Any:
    return response_json(client.get(path))


def preview_and_commit(
    client: TestClient,
    import_type: str,
    path: Path,
    *,
    cycle_id: int | None = None,
    mapping: dict[str, str] | None = None,
    mode: str = "matrix",
    position_scope: list[str] | None = None,
    include_request_semantics: bool = False,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "path": str(path.resolve()),
        "sheet_name": "Sheet1",
        "header_row": 1,
        "mode": mode,
    }
    if cycle_id is not None:
        body["cycle_id"] = cycle_id
    if mapping:
        body["mapping"] = mapping
    if position_scope is not None:
        body["position_scope"] = position_scope
    report = post(client, f"/imports/{import_type}/validate", body)
    if not report.get("ready"):
        raise PackageFailure(f"{path.name} 预检未就绪：{json.dumps(report, ensure_ascii=False, default=str)}")
    rows = report.get("rows") or []
    if not rows:
        raise PackageFailure(f"{path.name} 预检没有有效数据行。")
    commit_body: dict[str, Any] = {
        "rows": rows,
        "cycle_id": cycle_id,
        "mapping": mapping or report.get("field_mapping_used") or {},
        "sheet_name": "Sheet1",
        "operator_name": "manual-package-check",
    }
    if position_scope is not None:
        commit_body["position_scope"] = position_scope
    commit_result = post(client, f"/imports/{import_type}/commit", commit_body)
    if int(commit_result.get("imported") or 0) <= 0:
        raise PackageFailure(f"{path.name} 确认导入为 0：{commit_result}")
    result = {
        "file": path.name,
        "ready": bool(report.get("ready")),
        "valid_rows": len(rows),
        "warning_rows": int(report.get("warning_rows") or 0),
        "error_rows": int(report.get("error_rows") or 0),
        "imported": int(commit_result.get("imported") or 0),
        "warnings": commit_result.get("warnings") or report.get("warnings") or [],
    }
    if include_request_semantics:
        result["request_semantics"] = request_semantic_summary(rows)
    return result


def request_semantic_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_type = Counter(str(row.get("request_type") or "note") for row in rows)
    leave_types = Counter(
        str(row.get("leave_type") or row.get("raw_value") or "其他假期")
        for row in rows
        if str(row.get("request_type") or "") == "leave"
    )
    preferred_shifts = Counter(
        str(row.get("target_shift_name") or "")
        for row in rows
        if str(row.get("request_type") or "") == "prefer" and row.get("target_shift_name")
    )
    return {
        "request_type_counts": dict(sorted(by_type.items())),
        "leave_type_counts": dict(sorted(leave_types.items())),
        "preferred_shift_counts": dict(sorted(preferred_shifts.items())),
        "hard_block_count": sum(by_type.get(item, 0) for item in ("leave", "training", "unavailable", "lastday")),
        "ordinary_preference_count": sum(by_type.get(item, 0) for item in ("rest_prefer", "must_work", "prefer", "avoid")),
    }


def scenario_scope(scenario: dict[str, Any]) -> list[str]:
    return list(scenario.get("run", {}).get("position_scope") or [item["name"] for item in scenario["positions"]])


def request_template_name(scenario: dict[str, Any], cycle_id: int) -> str:
    return f"04-个人需求-场景{scenario['id']}专用.xlsx"


def fill_request_template(path: Path, requests: list[dict[str, Any]]) -> None:
    workbook = load_workbook(path)
    sheet = workbook["个人需求"]
    date_columns: dict[str, int] = {}
    for column in range(6, sheet.max_column):
        value = sheet.cell(4, column).value
        if hasattr(value, "date"):
            value = value.date()
        if value is not None:
            date_columns[str(value)] = column
    employee_rows = {
        str(sheet.cell(row, 2).value): row
        for row in range(5, sheet.max_row + 1)
        if sheet.cell(row, 2).value
    }
    for request in requests:
        employee_code = str(request["employee"])
        request_date = str(request["date"])
        if employee_code not in employee_rows or request_date not in date_columns:
            workbook.close()
            raise PackageFailure(f"个人需求填写目标不存在：{employee_code} {request_date}")
        sheet.cell(employee_rows[employee_code], date_columns[request_date], str(request["value"]))
    workbook.save(path)
    workbook.close()


def prepare(args: argparse.Namespace) -> int:
    spec = load_spec()
    package = args.package.resolve()
    validation_root = args.validation_root.resolve()
    if validation_root.exists():
        shutil.rmtree(validation_root)
    validation_root.mkdir(parents=True, exist_ok=True)
    state: dict[str, Any] = {
        "package": str(package),
        "validation_root": str(validation_root),
        "package_version": spec["version"],
        "scenarios": {},
    }
    common_dir = package / "01-通用基础数据"
    for scenario in spec["scenarios"]:
        scenario_dir = package / scenario["folder"]
        run_dir = validation_root / scenario["id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        db_path = run_dir / "scheduler.db"
        db = Database(db_path)
        db.initialize()
        client = TestClient(create_app(db_path, token=f"manual-{scenario['id']}"), headers={"x-scheduler-token": f"manual-{scenario['id']}"})
        try:
            imports = []
            imports.append(preview_and_commit(client, "employees", common_dir / "01-通用人员名单.xlsx", mapping=EMPLOYEE_MAPPING))
            if scenario.get("employee_delta"):
                imports.append(preview_and_commit(client, "employees", scenario_dir / "01-人员状态差量.xlsx", mapping=EMPLOYEE_MAPPING))
            put(
                client,
                "/positions",
                [
                    {
                        "position_name": item["name"],
                        "default_cpd": item["default_cpd"],
                        "default_minimum_staff": item["default_minimum_staff"],
                        "use_forecast_capacity": "是" if item["use_forecast_capacity"] else "否",
                        "is_active": "是",
                    }
                    for item in scenario["positions"]
                ],
            )
            imports.append(preview_and_commit(client, "shifts", common_dir / "02-通用班次.xlsx", mapping=SHIFT_MAPPING))
            shift_ids = {str(row["name"]): int(row["id"]) for row in get(client, "/shifts")}
            put(
                client,
                "/position-shift-staffing",
                [
                    {
                        "position_name": item["position"],
                        "shift_id": shift_ids[item["shift"]],
                        "minimum_staff": item["minimum"],
                        "maximum_staff": item.get("maximum"),
                        "is_active": "是",
                    }
                    for item in scenario["staffing"]
                ],
            )
            imports.append({"file": "02-岗位人数上下限.xlsx", "ready": True, "valid_rows": len(scenario["staffing"]), "warning_rows": 0, "error_rows": 0, "imported": len(scenario["staffing"]), "warnings": []})
            imports.append(preview_and_commit(client, "productivity", common_dir / "03-通用岗位产能.xlsx", mapping=PRODUCTIVITY_MAPPING))
            cycle_ids: dict[str, int] = {}
            for cycle in scenario["cycles"]:
                cycle_ids[cycle["key"]] = int(
                    post(
                        client,
                        "/cycles",
                        {"name": cycle["name"], "start_date": cycle["start"], "end_date": cycle["end"]},
                    )["id"]
                )
            template_file = ""
            if scenario.get("requests"):
                current_id = cycle_ids["current"]
                template_file = request_template_name(scenario, current_id)
                template_path = scenario_dir / template_file
                post(
                    client,
                    "/exports/request_template",
                    {"cycle_id": current_id, "path": str(template_path.resolve()), "position_scope": scenario_scope(scenario)},
                )
                if not template_path.exists():
                    raise PackageFailure(f"未生成个人需求模板：{template_path}")
                fill_request_template(template_path, scenario["requests"])
            state["scenarios"][scenario["id"]] = {
                "db_path": str(db_path),
                "cycle_ids": cycle_ids,
                "template_file": template_file,
                "master_imports": imports,
            }
        finally:
            client.close()
    args.state.parent.mkdir(parents=True, exist_ok=True)
    args.state.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(args.state.resolve())
    return 0


def query_all(db_path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def schedule_rows(db_path: Path, cycle_id: int) -> list[dict[str, Any]]:
    return query_all(
        db_path,
        """
        SELECT sd.schedule_date, e.employee_code, e.name AS employee_name, s.name AS shift_name,
               sd.position_name, sd.is_locked, sd.is_backup
        FROM schedule_detail sd
        JOIN employee e ON e.id = sd.employee_id
        JOIN shift s ON s.id = sd.shift_id
        WHERE sd.cycle_id = ?
        ORDER BY sd.schedule_date, sd.position_name, s.name, e.employee_code
        """,
        (cycle_id,),
    )


def date_counts(rows: list[dict[str, Any]], position: str | None = None) -> Counter:
    return Counter(row["schedule_date"] for row in rows if position is None or row["position_name"] == position)


def max_consecutive(days: list[str]) -> int:
    parsed = sorted({date.fromisoformat(day) for day in days})
    best = current = 0
    previous = None
    for day in parsed:
        current = current + 1 if previous is not None and (day - previous).days == 1 else 1
        best = max(best, current)
        previous = day
    return best


def generic_checks(
    db_path: Path,
    cycle: dict[str, Any],
    cycle_id: int,
    scenario: dict[str, Any],
    *,
    require_all_participants: bool = True,
) -> dict[str, Any]:
    rows = schedule_rows(db_path, cycle_id)
    if any(row["schedule_date"] < cycle["start"] or row["schedule_date"] > cycle["end"] for row in rows):
        raise PackageFailure("出现周期外班次。")
    duplicates = Counter((row["schedule_date"], row["employee_code"]) for row in rows)
    if any(count > 1 for count in duplicates.values()):
        raise PackageFailure("同一员工同一天出现多个班次。")
    qualifications = {employee["code"]: {employee["position"], employee.get("backup1"), employee.get("backup2"), employee.get("backup3")} - {None, ""} for employee in scenario["employees"]}
    invalid = [row for row in rows if row["position_name"] not in qualifications.get(row["employee_code"], set())]
    if invalid:
        raise PackageFailure(f"出现无资格安排：{invalid}")
    employee_count = int(query_all(db_path, "SELECT COUNT(*) AS count FROM employee")[0]["count"])
    if employee_count != 7:
        raise PackageFailure(f"通用人员池应为7人，实际为{employee_count}人。")
    scheduled_employees = {row["employee_code"] for row in rows}
    if require_all_participants and scheduled_employees != set(qualifications):
        raise PackageFailure(
            f"场景应由7人共同参与，实际有班员工={sorted(scheduled_employees)}，"
            f"缺少={sorted(set(qualifications) - scheduled_employees)}"
        )
    expected_dates: set[str] = set()
    if cycle.get("key") == "current" and any(int(row.get("minimum") or 0) > 0 for row in scenario.get("staffing") or []):
        start = date.fromisoformat(cycle["start"])
        end = date.fromisoformat(cycle["end"])
        expected_dates.update(str(date.fromordinal(ordinal)) for ordinal in range(start.toordinal(), end.toordinal() + 1))
    missing_dates = expected_dates - {row["schedule_date"] for row in rows}
    if missing_dates:
        raise PackageFailure(f"有需求日期被静默丢失：{sorted(missing_dates)}")
    versions = query_all(db_path, "SELECT version_id, version_name, created_by_action, is_current FROM schedule_version WHERE cycle_id = ? ORDER BY version_id", (cycle_id,))
    if not versions:
        raise PackageFailure("自动排班或人工锁定后没有形成版本。")
    return {
        "schedule_rows": rows,
        "versions": versions,
        "employee_pool_count": employee_count,
        "scheduled_employee_count": len(scheduled_employees),
        "cycle_days": (date.fromisoformat(cycle["end"]) - date.fromisoformat(cycle["start"])).days + 1,
    }


def assert_scenario(
    scenario: dict[str, Any],
    db_path: Path,
    cycle_ids: dict[str, int],
    conflicts: list[dict[str, Any]],
) -> dict[str, Any]:
    current_cycle = next(item for item in scenario["cycles"] if item["key"] == "current")
    current_id = cycle_ids["current"]
    checked = generic_checks(
        db_path,
        current_cycle,
        current_id,
        scenario,
        require_all_participants=scenario.get("assertion") != "shortage",
    )
    rows = checked["schedule_rows"]
    hard = [item for item in conflicts if item.get("severity") == "error"]
    soft = [item for item in conflicts if item.get("severity") != "error"]
    assertion = scenario["assertion"]

    if assertion == "normal":
        if len(rows) != 105 or set(date_counts(rows).values()) != {5} or hard:
            raise PackageFailure(f"正常覆盖不符：rows={len(rows)}, daily={dict(date_counts(rows))}, hard={len(hard)}")
    elif assertion == "shortage":
        hard_h02 = [item for item in hard if (item.get("metadata") or {}).get("rule") == "H02"]
        scheduled_employees = {row["employee_code"] for row in rows}
        if len(rows) != 14 or set(date_counts(rows).values()) != {2}:
            raise PackageFailure(f"极端缺人班表必须是首周每天2人、共14班：rows={len(rows)}, daily={dict(date_counts(rows))}")
        if scheduled_employees != {"UAT001", "UAT002"}:
            raise PackageFailure(f"极端缺人出现非预期人员：{sorted(scheduled_employees)}")
        if len(hard) != 2 or len(hard_h02) != 2:
            raise PackageFailure(f"极端缺人必须恰好形成2条H02强冲突：hard={len(hard)}, H02={len(hard_h02)}")
        conflict_employees = {str(item.get("employee_name") or "") for item in hard_h02}
        if conflict_employees != {"周谨言", "林安禾"}:
            raise PackageFailure(f"H02强冲突人员不符：{sorted(conflict_employees)}")
    elif assertion == "surplus":
        counts = date_counts(rows)
        if len(rows) != 42 or set(counts.values()) != {2} or hard:
            raise PackageFailure(f"富余场景人数不符：rows={len(rows)}, daily={dict(date_counts(rows))}, hard={len(hard)}")
    elif assertion == "backup":
        online = date_counts(rows, "在线")
        hotline = date_counts(rows, "跨境-热线")
        if len(online) != 21 or set(online.values()) != {2} or len(hotline) != 21 or set(hotline.values()) != {1}:
            raise PackageFailure(f"多岗位覆盖不符：online={dict(online)}, hotline={dict(hotline)}")
        hotline_employees = {row["employee_code"] for row in rows if row["position_name"] == "跨境-热线"}
        if not hotline_employees or not hotline_employees <= {"UAT001", "UAT002"}:
            raise PackageFailure(f"热线出现无资格员工：{sorted(hotline_employees)}")
        if not all(row["is_backup"] for row in rows if row["position_name"] == "跨境-热线"):
            raise PackageFailure("热线支援没有标记为Backup。")
    elif assertion == "eligibility":
        forbidden = set()
        forbidden.update(("UAT002", str(date.fromordinal(day))) for day in range(date(2026, 11, 30).toordinal(), date(2026, 12, 7).toordinal()))
        forbidden.update(("UAT003", str(date.fromordinal(day))) for day in range(date(2026, 12, 14).toordinal(), date(2026, 12, 21).toordinal()))
        forbidden.update({("UAT004", "2026-12-09"), ("UAT005", "2026-12-11")})
        actual = {(row["employee_code"], row["schedule_date"]) for row in rows}
        if actual & forbidden:
            raise PackageFailure(f"人员边界或硬需求被突破：{sorted(actual & forbidden)}")
        if hard:
            raise PackageFailure(f"人员边界场景本应有替补却出现强冲突：{len(hard)}")
    elif assertion == "request_competition":
        day_rows = {(row["employee_code"], row["shift_name"]) for row in rows if row["schedule_date"] == "2026-12-21"}
        preference_winners = [item for item in day_rows if item[0] in {"UAT002", "UAT003"} and item[1] == "早8"]
        if any(item[0] == "UAT001" for item in day_rows) or len(preference_winners) != 1:
            raise PackageFailure(f"需求竞争结果不符：{sorted(day_rows)}")
        if hard:
            raise PackageFailure(f"普通需求竞争不应引入强冲突：hard={len(hard)}")
        if not soft:
            raise PackageFailure(f"普通需求竞争没有形成可解释妥协：rows={sorted(day_rows)}, soft={len(soft)}")
    elif assertion == "rest_interval":
        locked = next((row for row in rows if row["schedule_date"] == "2027-01-11" and row["employee_code"] == "UAT001"), None)
        next_day = [row for row in rows if row["schedule_date"] == "2027-01-12"]
        if not locked or locked["shift_name"] != "晚15" or not locked["is_locked"]:
            raise PackageFailure("锁定晚班被覆盖。")
        if any(row["employee_code"] == "UAT001" and row["shift_name"] in {"早8", "早9"} for row in next_day):
            raise PackageFailure(f"晚转早间隔未生效：{next_day}")
        by_employee = defaultdict(list)
        for row in rows:
            by_employee[row["employee_code"]].append(row["schedule_date"])
        if max(max_consecutive(days) for days in by_employee.values()) > 6:
            raise PackageFailure("连续工作超过 6 天。")
    elif assertion == "forecast_staffing":
        counts = date_counts(rows)
        if len(rows) != 63 or len(counts) != 21 or set(counts.values()) != {3} or hard:
            raise PackageFailure(f"预测/缓冲/最高人数结果不符：counts={dict(counts)}, hard={len(hard)}")
    elif assertion == "lock_version":
        locked = next((row for row in rows if row["schedule_date"] == "2027-02-22" and row["employee_code"] == "UAT001"), None)
        if not locked or locked["shift_name"] != "晚15" or not locked["is_locked"]:
            raise PackageFailure("锁定班次被自动排班覆盖。")
        latest = checked["versions"][-1]
        version_rows = query_all(db_path, "SELECT COUNT(*) AS count FROM schedule_version_assignment WHERE version_id = ?", (latest["version_id"],))
        if int(version_rows[0]["count"]) != len(rows):
            raise PackageFailure("最新版本冻结的班表行数与当前班表不一致。")
    elif assertion == "cross_cycle":
        previous_cycle = next(item for item in scenario["cycles"] if item["key"] == "previous")
        generic_checks(db_path, previous_cycle, cycle_ids["previous"], scenario, require_all_participants=False)
        first_day = [row for row in rows if row["schedule_date"] == "2027-04-05"]
        if len(rows) != 63 or len(first_day) != 3 or any(row["employee_code"] == "UAT001" for row in first_day):
            raise PackageFailure(f"跨周期连续工作保护未生效：{first_day}")
        publications = query_all(db_path, "SELECT * FROM schedule_publication WHERE cycle_id = ? AND action = 'publish'", (cycle_ids["previous"],))
        if not publications:
            raise PackageFailure("上期未形成正式发布，不能声称完成跨周期验证。")
    else:
        raise PackageFailure(f"未知场景断言：{assertion}")

    return {
        "schedule_row_count": len(rows),
        "daily_counts": dict(sorted(date_counts(rows).items())),
        "position_counts": dict(sorted(Counter(row["position_name"] for row in rows).items())),
        "backup_count": sum(1 for row in rows if row["is_backup"]),
        "locked_count": sum(1 for row in rows if row["is_locked"]),
        "hard_conflicts": len(hard),
        "soft_conflicts": len(soft),
        "version_count": len(checked["versions"]),
        "employee_pool_count": checked["employee_pool_count"],
        "scheduled_employee_count": checked["scheduled_employee_count"],
        "cycle_days": checked["cycle_days"],
    }


def adopt_requests(client: TestClient, cycle_id: int, scenario: dict[str, Any]) -> int:
    adopt_keys = {(row["employee"], row["date"]) for row in scenario.get("requests") or [] if row.get("adopt")}
    if not adopt_keys:
        return 0
    workflow = get(client, f"/requests/{cycle_id}/workflow")
    items = workflow.get("rows") or workflow.get("items") or []
    adopted = 0
    for item in items:
        key = (str(item.get("employee_code")), str(item.get("request_date")))
        if key not in adopt_keys:
            continue
        response_json(
            client.patch(
                f"/requests/{cycle_id}/{item['request_id']}/decision",
                json={"decision": "已纳入排班", "write_guard": item["write_guard"]},
            )
        )
        adopted += 1
    if adopted != len(adopt_keys):
        raise PackageFailure(f"普通需求纳入排班数量不符：expected={len(adopt_keys)}, adopted={adopted}, items={items}")
    return adopted


def validate(args: argparse.Namespace) -> int:
    spec = load_spec()
    state = json.loads(args.state.read_text(encoding="utf-8"))
    package = args.package.resolve()
    report: dict[str, Any] = {
        "package_name": spec["package_name"],
        "package_version": spec["version"],
        "status": "failed",
        "scenario_count": len(spec["scenarios"]),
        "scenarios": [],
    }
    try:
        for scenario in spec["scenarios"]:
            scenario_state = state["scenarios"][scenario["id"]]
            db_path = Path(scenario_state["db_path"])
            cycle_ids = {key: int(value) for key, value in scenario_state["cycle_ids"].items()}
            scenario_dir = package / scenario["folder"]
            client = TestClient(create_app(db_path, token=f"manual-{scenario['id']}"), headers={"x-scheduler-token": f"manual-{scenario['id']}"})
            imports = list(scenario_state["master_imports"])
            try:
                current_id = cycle_ids["current"]
                forecast_file = scenario_dir / "03-流入量预测.xlsx"
                if forecast_file.exists():
                    imports.append(preview_and_commit(client, "forecast", forecast_file, cycle_id=current_id, mapping=FORECAST_MAPPING))

                for cycle_key, cycle_id in cycle_ids.items():
                    candidates = sorted(scenario_dir.glob("04-*锁定班表.xlsx"))
                    selected = None
                    for candidate in candidates:
                        if len(cycle_ids) == 1:
                            selected = candidate
                        elif cycle_key == "previous" and "上期" in candidate.name:
                            selected = candidate
                        elif cycle_key == "current" and "本期" in candidate.name:
                            selected = candidate
                    if selected is not None:
                        imports.append(preview_and_commit(client, "schedule_adjustments", selected, cycle_id=cycle_id, mode="detail"))

                template_file = str(scenario_state.get("template_file") or "")
                adopted_count = 0
                request_import: dict[str, Any] | None = None
                if template_file:
                    template_path = scenario_dir / template_file
                    request_import = preview_and_commit(
                        client,
                        "requests",
                        template_path,
                        cycle_id=current_id,
                        position_scope=scenario_scope(scenario),
                        include_request_semantics=True,
                    )
                    imports.append(request_import)
                    expected_hard = sum(1 for item in scenario.get("requests") or [] if item.get("value") in {"年假", "其他假期"})
                    expected_ordinary = len(scenario.get("requests") or []) - expected_hard
                    semantics = request_import.get("request_semantics") or {}
                    if int(semantics.get("hard_block_count") or 0) != expected_hard:
                        raise PackageFailure(
                            f"{template_file} 硬保护语义不符：expected={expected_hard}, actual={semantics}"
                        )
                    if int(semantics.get("ordinary_preference_count") or 0) != expected_ordinary:
                        raise PackageFailure(
                            f"{template_file} 普通需求语义不符：expected={expected_ordinary}, actual={semantics}"
                        )
                    adopted_count = adopt_requests(client, current_id, scenario)
                    scenario_state["request_import"] = request_import
                    args.state.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

                if scenario["assertion"] == "cross_cycle":
                    previous_id = cycle_ids["previous"]
                    previous_versions = get(client, f"/schedule/{previous_id}/versions")
                    if not previous_versions:
                        raise PackageFailure("上期锁定导入后没有版本。")
                    preview = post(client, f"/schedule/{previous_id}/publications/preview", {"version_id": previous_versions[0]["version_id"]})
                    post(
                        client,
                        f"/schedule/{previous_id}/publications",
                        {
                            "version_id": preview["target_version"]["version_id"],
                            "write_guard": preview["write_guard"],
                            "operator_name": "manual-package-check",
                            "note": "跨周期手动测试上期发布",
                        },
                    )

                run_body = {
                    "use_position_defaults": bool(scenario["run"]["use_position_defaults"]),
                    "use_forecast_capacity": bool(scenario["run"]["use_forecast_capacity"]),
                    "staffing_strategy": scenario["run"]["staffing_strategy"],
                    "position_scope": scenario_scope(scenario),
                    "max_time_seconds": 30,
                }
                solve = post(client, f"/schedule/{current_id}/run", run_body)
                if solve.get("status") not in {"optimal", "feasible"}:
                    raise PackageFailure(f"求解未产出可行班表：{solve}")
                conflicts = get(client, f"/conflicts/{current_id}")
                for conflict in conflicts:
                    metadata = conflict.get("metadata") or {}
                    if not (conflict.get("root_cause_category") or metadata.get("root_cause_category")):
                        raise PackageFailure(f"冲突缺少根因分类：{conflict}")
                    if not (conflict.get("explain_text") or metadata.get("explain_text")):
                        raise PackageFailure(f"冲突缺少业务解释：{conflict}")
                actual = assert_scenario(scenario, db_path, cycle_ids, conflicts)
                current_rows = schedule_rows(db_path, current_id)
                actual_summary = (
                    f"{actual['cycle_days']}天；{actual['employee_pool_count']}人主数据，实际有班{actual['scheduled_employee_count']}人；"
                    f"班表{actual['schedule_row_count']}行；强冲突{actual['hard_conflicts']}；"
                    f"软解释{actual['soft_conflicts']}；版本{actual['version_count']}个"
                )
                report["scenarios"].append(
                    {
                        "id": scenario["id"],
                        "folder": scenario["folder"],
                        "input": [item["file"] for item in imports],
                        "expected": scenario["expected"],
                        "actual": actual,
                        "actual_summary": actual_summary,
                        "schedule_rows": current_rows,
                        "solve_status": solve.get("status"),
                        "solve_engine": solve.get("engine"),
                        "request_import": request_import,
                        "ordinary_requests_adopted": adopted_count,
                        "conclusion": "passed",
                    }
                )
            finally:
                client.close()
        report["status"] = "passed"
        return 0
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        report_path = (args.report or (package / "99-自动验证报告.json")).resolve()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(report_path)


def validate_workbooks(package: Path, spec: dict[str, Any]) -> dict[str, Any]:
    employee_headers = ["工号", "姓名", "花名", "主岗位", "状态", "入职日期", "离职日期", "Backup岗位1", "Backup岗位2", "Backup岗位3", "备注"]
    shift_headers = ["班次编号", "班次名称", "开始时间", "结束时间", "是否晚班", "适用岗位", "工作小时", "是否工作班", "颜色", "备注"]
    productivity_headers = ["工号", "姓名", "岗位", "CPD", "CPD设置方式", "CPD百分比", "生效开始", "生效结束", "备注"]
    staffing_headers = ["岗位", "班次", "最低人数", "最高人数", "启用"]
    forecast_headers = ["日期", "小时", "班次", "岗位", "流入量"]
    workbooks: list[dict[str, Any]] = []
    failures: list[str] = []
    scenario_by_folder = {scenario["folder"]: scenario for scenario in spec["scenarios"]}
    legacy_daily_staffing = sorted(package.rglob("02-周期人数.xlsx"))
    if legacy_daily_staffing:
        failures.append(f"测试包仍包含已停用的每日周期人数文件：{[str(path.relative_to(package)) for path in legacy_daily_staffing]}")
    for path in sorted(package.rglob("*.xlsx")):
        if path.name.startswith("~$"):
            continue
        workbook = load_workbook(path, data_only=False)
        try:
            relative = str(path.relative_to(package))
            if not workbook.sheetnames:
                failures.append(f"{relative}: 没有工作表")
                continue
            expected = None
            date_cols: tuple[int, ...] = ()
            if path.name in {"01-通用人员名单.xlsx", "01-人员状态差量.xlsx"}:
                expected, date_cols = employee_headers, (6, 7)
            elif path.name == "02-通用班次.xlsx":
                expected = shift_headers
            elif path.name == "03-通用岗位产能.xlsx":
                expected, date_cols = productivity_headers, (7, 8)
            elif path.name == "02-岗位人数上下限.xlsx":
                expected = staffing_headers
            elif path.name == "03-流入量预测.xlsx":
                expected, date_cols = forecast_headers, (1,)
            if expected:
                sheet = workbook["Sheet1"]
                actual = [sheet.cell(1, index).value for index in range(1, len(expected) + 1)]
                if actual != expected:
                    failures.append(f"{relative}: 表头不符 {actual}")
                for column in date_cols:
                    for row in range(2, sheet.max_row + 1):
                        value = sheet.cell(row, column).value
                        if value not in (None, "") and not hasattr(value, "year"):
                            failures.append(f"{relative}: {get_column_letter(column)}{row} 不是原生日期")
                if path.name in {"01-通用人员名单.xlsx", "01-人员状态差量.xlsx", "02-通用班次.xlsx"} and not sheet.data_validations.dataValidation:
                    failures.append(f"{relative}: 缺少下拉校验")
            if "个人需求-场景" in path.name:
                if {"个人需求", "_模板信息", "_下拉选项"} - set(workbook.sheetnames):
                    failures.append(f"{relative}: 缺少标准模板工作表")
                else:
                    request_sheet = workbook["个人需求"]
                    if not request_sheet.protection.sheet or not request_sheet.column_dimensions["A"].hidden:
                        failures.append(f"{relative}: 身份列或工作表保护损坏")
                    if workbook["_模板信息"].sheet_state != "veryHidden" or workbook["_下拉选项"].sheet_state != "veryHidden":
                        failures.append(f"{relative}: 隐藏元数据或下拉表状态损坏")
                    if not request_sheet.data_validations.dataValidation:
                        failures.append(f"{relative}: 日期格下拉损坏")
                    metadata = {str(row[0].value): row[1].value for row in workbook["_模板信息"].iter_rows(min_col=1, max_col=2) if row[0].value}
                    if str(metadata.get("template_version") or "") != "2.0":
                        failures.append(f"{relative}: 标准需求模板必须是 v2.0")
                    scenario = scenario_by_folder.get(path.parent.name)
                    if scenario is None:
                        failures.append(f"{relative}: 无法匹配需求场景目录")
                    else:
                        expected_values = {str(item.get("value") or "") for item in scenario.get("requests") or []}
                        actual_values = {
                            str(request_sheet.cell(row, column).value).strip()
                            for row in range(5, request_sheet.max_row + 1)
                            for column in range(6, request_sheet.max_column)
                            if request_sheet.cell(row, column).value not in (None, "")
                        }
                        if not actual_values:
                            failures.append(f"{relative}: 员工需求日期格不能全部为空")
                        if not expected_values.issubset(actual_values):
                            failures.append(f"{relative}: 未覆盖场景需求值 {sorted(expected_values - actual_values)}")
                        if any(any(prefix in value for prefix in ("希望：", "避免：", "只能：")) for value in actual_values):
                            failures.append(f"{relative}: 日期格仍包含旧的希望/避免/只能前缀")
                        common_employees = {str(item["code"]): item for item in spec["common"]["employees"]}
                        for row in range(5, min(request_sheet.max_row, 4 + len(common_employees)) + 1):
                            code = str(request_sheet.cell(row, 2).value or "")
                            employee = common_employees.get(code)
                            if employee is None or str(request_sheet.cell(row, 3).value or "") != str(employee["name"]):
                                failures.append(f"{relative}: 员工身份列与通用人员不一致（第{row}行）")
                    for column in range(6, request_sheet.max_column):
                        value = request_sheet.cell(4, column).value
                        if not hasattr(value, "year"):
                            failures.append(f"{relative}: 日期表头 {get_column_letter(column)}4 不是原生日期")
            if path.name == "90-经验证参考班表-不可导入.xlsx":
                if {"经验证参考班表", "核对说明"} - set(workbook.sheetnames):
                    failures.append(f"{relative}: 缺少参考班表或核对说明")
                else:
                    sheet = workbook["经验证参考班表"]
                    scenario = scenario_by_folder.get(path.parent.name)
                    if scenario is None:
                        failures.append(f"{relative}: 无法匹配场景目录")
                        expected_days = 0
                    else:
                        current = next(item for item in scenario["cycles"] if item["key"] == "current")
                        expected_days = (date.fromisoformat(current["end"]) - date.fromisoformat(current["start"])).days + 1
                    expected_columns = expected_days + 5
                    if sheet.max_row != 9 or sheet.max_column != expected_columns:
                        failures.append(f"{relative}: 参考矩阵应为7名员工×{expected_days}天，实际{sheet.max_row}行×{sheet.max_column}列")
                    for column in range(4, 4 + expected_days):
                        if not hasattr(sheet.cell(1, column).value, "year"):
                            failures.append(f"{relative}: 日期表头 {get_column_letter(column)}1 不是原生日期")
            formula_errors = []
            for sheet in workbook.worksheets:
                for row in sheet.iter_rows():
                    for cell in row:
                        if cell.data_type == "e" or (isinstance(cell.value, str) and cell.value in {"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A"}):
                            formula_errors.append(f"{sheet.title}!{cell.coordinate}={cell.value}")
            if formula_errors:
                failures.append(f"{relative}: 公式错误 {formula_errors[:5]}")
            workbooks.append(
                {
                    "file": relative,
                    "sheets": workbook.sheetnames,
                    "data_validation_count": sum(len(sheet.data_validations.dataValidation) for sheet in workbook.worksheets),
                    "formula_error_count": len(formula_errors),
                }
            )
        finally:
            workbook.close()
    expected_request_templates = len(spec["scenarios"])
    actual_request_templates = sum(1 for item in workbooks if "个人需求-场景" in item["file"])
    if actual_request_templates != expected_request_templates:
        failures.append(f"版本化需求模板数量不符：expected={expected_request_templates}, actual={actual_request_templates}")
    expected_schedules = len(spec["scenarios"])
    actual_schedules = sum(1 for item in workbooks if item["file"].endswith("90-经验证参考班表-不可导入.xlsx"))
    if actual_schedules != expected_schedules:
        failures.append(f"经验证参考班表数量不符：expected={expected_schedules}, actual={actual_schedules}")
    result = {
        "status": "passed" if not failures else "failed",
        "workbook_count": len(workbooks),
        "request_template_count": actual_request_templates,
        "validated_schedule_count": actual_schedules,
        "failures": failures,
        "workbooks": workbooks,
    }
    report_path = package / "99-工作簿检查报告.json"
    report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if failures:
        raise PackageFailure(json.dumps(failures, ensure_ascii=False))
    return result


def finalize_manifest(package: Path, spec: dict[str, Any]) -> None:
    files = []
    for path in sorted(item for item in package.rglob("*") if item.is_file()):
        if path.name == "package-manifest.json":
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        files.append(
            {
                "path": str(path.relative_to(package)).replace("\\", "/"),
                "size_bytes": path.stat().st_size,
                "sha256": digest,
            }
        )
    manifest = {
        "package_name": spec["package_name"],
        "package_version": spec["version"],
        "scenario_count": len(spec["scenarios"]),
        "workbook_count": sum(1 for item in files if item["path"].lower().endswith(".xlsx")),
        "machine_readable_reports": ["99-自动验证报告.json", "99-工作簿检查报告.json"],
        "files": files,
    }
    (package / "package-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def accept(args: argparse.Namespace) -> int:
    source = args.source_package.resolve()
    if not source.is_dir():
        raise PackageFailure(f"桌面手动测试包不存在：{source}")
    acceptance_root = args.validation_root.resolve()
    package_copy = acceptance_root.parent / f"{acceptance_root.name}-package-copy"
    if package_copy.exists():
        shutil.rmtree(package_copy)
    shutil.copytree(source, package_copy)
    state = acceptance_root.parent / f"{acceptance_root.name}-state.json"
    report = (args.report or acceptance_root.parent / "manual_schedule_acceptance_report.json").resolve()
    run_args = argparse.Namespace(
        package=package_copy,
        state=state,
        validation_root=acceptance_root,
        report=report,
        source_package=source,
        phase="prepare",
    )
    prepare(run_args)
    validate(run_args)
    spec = load_spec()
    validate_workbooks(package_copy, spec)
    finalize_manifest(package_copy, spec)
    print(report)
    return 0


def main() -> int:
    args = parse_args()
    if args.phase == "prepare":
        return prepare(args)
    if args.phase == "validate":
        return validate(args)
    if args.phase == "accept":
        return accept(args)
    spec = load_spec()
    validate_workbooks(args.package.resolve(), spec)
    finalize_manifest(args.package.resolve(), spec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
