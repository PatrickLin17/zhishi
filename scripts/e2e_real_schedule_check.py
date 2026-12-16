from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

import pandas as pd
from fastapi.testclient import TestClient
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    from ortools.sat.python import cp_model  # noqa: F401
except Exception as exc:  # pragma: no cover - this is reported as an acceptance failure.
    cp_model = None  # type: ignore[assignment]
    ORTOOLS_IMPORT_ERROR = exc
else:
    ORTOOLS_IMPORT_ERROR = None

from local_scheduler.api import create_app
from local_scheduler.db import Database


DEFAULT_WORK_DIR = ROOT / "tmp" / "e2e_real_schedule"
DEFAULT_FIXTURE_DIR = ROOT / "sample_data" / "e2e_realistic"
START_DATE = date(2026, 7, 6)
END_DATE = date(2026, 7, 19)
POSITIONS = ["客服-在线", "客服-热线", "客服-工单"]
SHIFT_NAMES = ["早班", "日班", "中班", "晚班", "夜班"]

EMPLOYEE_MAPPING = {
    "工号": "employee_code",
    "姓名": "name",
    "花名": "alias",
    "主岗位": "primary_position",
    "Backup岗位1": "backup_position_1",
    "Backup岗位2": "backup_position_2",
    "Backup岗位3": "backup_position_3",
    "状态": "status",
    "备注": "notes",
}
SHIFT_MAPPING = {
    "班次编号": "shift_code",
    "班次名称": "name",
    "开始时间": "start_time",
    "结束时间": "end_time",
    "是否晚班": "is_night",
    "适用岗位": "position_name",
    "最小休息小时": "min_rest_hours",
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
    "生效开始": "effective_from",
    "生效结束": "effective_to",
    "备注": "notes",
}
FORECAST_MAPPING = {
    "日期": "forecast_date",
    "班次": "shift_name",
    "小时": "forecast_hour",
    "岗位": "position_name",
    "流入量": "forecast_volume",
}


@dataclass
class StepResult:
    name: str
    status: str
    elapsed_seconds: float
    error: str = ""


@dataclass
class RunReport:
    status: str = "failed"
    total_elapsed_seconds: float = 0.0
    steps: list[StepResult] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    exports: dict[str, str] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "total_elapsed_seconds": round(self.total_elapsed_seconds, 3),
            "steps": [
                {
                    "name": item.name,
                    "status": item.status,
                    "elapsed_seconds": round(item.elapsed_seconds, 3),
                    "error": item.error,
                }
                for item in self.steps
            ],
            "stats": self.stats,
            "exports": self.exports,
            "failures": self.failures,
        }


class E2EFailure(AssertionError):
    pass


def _cycle_dates() -> list[date]:
    return [START_DATE + timedelta(days=offset) for offset in range((END_DATE - START_DATE).days + 1)]


def _employee_rows() -> list[dict[str, str]]:
    primary_by_index = (
        ["客服-在线"] * 11
        + ["客服-热线"] * 9
        + ["客服-工单"] * 4
    )
    names = [
        "张晓",
        "李安",
        "王宁",
        "赵敏",
        "陈晨",
        "周可",
        "吴越",
        "郑怡",
        "孙航",
        "钱诺",
        "刘溪",
        "何晴",
        "郭然",
        "马越",
        "高宁",
        "林书",
        "唐羽",
        "谢明",
        "罗青",
        "韩一",
        "杜若",
        "梁川",
        "蒋远",
        "傅南",
    ]
    rows: list[dict[str, str]] = []
    for index, (name, primary) in enumerate(zip(names, primary_by_index, strict=True), start=1):
        backups: list[str] = []
        if primary == "客服-在线":
            backups = ["客服-热线" if index % 2 else "客服-工单"]
        elif primary == "客服-热线":
            backups = ["客服-在线", "客服-工单"] if index % 3 == 0 else ["客服-工单"]
        else:
            backups = ["客服-在线"] if index % 2 else ["客服-热线"]
        rows.append(
            {
                "工号": f"E{index:03d}",
                "姓名": name,
                "花名": f"员工{index:02d}",
                "主岗位": primary,
                "Backup岗位1": backups[0] if backups else "",
                "Backup岗位2": backups[1] if len(backups) > 1 else "",
                "Backup岗位3": "",
                "状态": "在职",
                "备注": "E2E真实排班验收样例",
            }
        )
    return rows


def _shift_rows() -> list[dict[str, Any]]:
    all_positions = ",".join(POSITIONS)
    return [
        {
            "班次编号": "M",
            "班次名称": "早班",
            "开始时间": "08:00",
            "结束时间": "16:00",
            "是否晚班": "否",
            "适用岗位": all_positions,
            "最小休息小时": 10,
            "工作小时": 8,
            "是否工作班": "是",
            "颜色": "#73D13D",
            "备注": "",
        },
        {
            "班次编号": "D",
            "班次名称": "日班",
            "开始时间": "09:00",
            "结束时间": "18:00",
            "是否晚班": "否",
            "适用岗位": all_positions,
            "最小休息小时": 10,
            "工作小时": 8,
            "是否工作班": "是",
            "颜色": "#40A9FF",
            "备注": "",
        },
        {
            "班次编号": "A",
            "班次名称": "中班",
            "开始时间": "12:00",
            "结束时间": "20:00",
            "是否晚班": "否",
            "适用岗位": all_positions,
            "最小休息小时": 10,
            "工作小时": 8,
            "是否工作班": "是",
            "颜色": "#FFC53D",
            "备注": "",
        },
        {
            "班次编号": "E",
            "班次名称": "晚班",
            "开始时间": "14:00",
            "结束时间": "23:00",
            "是否晚班": "是",
            "适用岗位": all_positions,
            "最小休息小时": 10,
            "工作小时": 8,
            "是否工作班": "是",
            "颜色": "#9254DE",
            "备注": "",
        },
        {
            "班次编号": "N",
            "班次名称": "夜班",
            "开始时间": "22:00",
            "结束时间": "06:00",
            "是否晚班": "是",
            "适用岗位": all_positions,
            "最小休息小时": 12,
            "工作小时": 8,
            "是否工作班": "是",
            "颜色": "#F759AB",
            "备注": "",
        },
    ]


def _demand_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    base = {
        "客服-在线": {"早班": 1, "日班": 1, "中班": 1, "晚班": 1, "夜班": 0},
        "客服-热线": {"早班": 1, "日班": 1, "中班": 0, "晚班": 1, "夜班": 0},
        "客服-工单": {"早班": 1, "日班": 2, "中班": 0, "晚班": 1, "夜班": 0},
    }
    for day_index, day in enumerate(_cycle_dates()):
        weekend = day.weekday() >= 5
        for position, shifts in base.items():
            for shift_name, amount in shifts.items():
                minimum = amount
                if position == "客服-在线" and shift_name == "夜班" and day_index in {1, 4, 8, 11}:
                    minimum = 1
                if weekend and shift_name == "日班" and position != "客服-工单":
                    minimum = max(0, minimum - 1)
                if position == "客服-工单" and shift_name == "日班" and day_index in {2, 8}:
                    minimum += 1
                if minimum <= 0:
                    continue
                rows.append(
                    {
                        "日期": day.isoformat(),
                        "班次": shift_name,
                        "岗位": position,
                        "最低人数": minimum,
                    }
                )
    return rows


def _forecast_rows(demand_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cpd = {"客服-在线": 90, "客服-热线": 75, "客服-工单": 65}
    hour_by_shift = {
        "早班": "08:00-09:00",
        "日班": "10:00-11:00",
        "中班": "13:00-14:00",
        "晚班": "18:00-19:00",
        "夜班": "22:00-23:00",
    }
    rows = []
    for item in demand_rows:
        minimum = int(item["最低人数"])
        position = str(item["岗位"])
        rows.append(
            {
                "日期": item["日期"],
                "班次": item["班次"],
                "小时": hour_by_shift[str(item["班次"])],
                "岗位": position,
                "流入量": int(minimum * cpd[position] * 0.72),
            }
        )
    return rows


def _request_rows() -> list[dict[str, Any]]:
    names = [row["姓名"] for row in _employee_rows()]
    rows: list[dict[str, Any]] = []
    for offset, day in enumerate(_cycle_dates()):
        row: dict[str, Any] = {"日期": day.isoformat(), **{name: "" for name in names}, "备注": ""}
        if offset == 0:
            row["张晓"] = "偏好:早班"
            row["李安"] = "避免:夜班"
        if offset == 2:
            row["王宁"] = "请假"
            row["赵敏"] = "不可排"
            row["杜若"] = "偏好:日班"
        if offset == 4:
            row["陈晨"] = "病假"
            row["何晴"] = "避免:晚班"
        if offset == 6:
            row["周可"] = "偏好:日班"
            row["高宁"] = "请假"
        if offset == 9:
            row["傅南"] = "lastday"
            row["备注"] = "工单岗位后半周期需要Backup支援"
        if offset == 11:
            row["梁川"] = "不可排"
            row["郭然"] = "偏好:中班"
        rows.append(row)
    return rows


def _productivity_rows() -> list[dict[str, Any]]:
    rows = [
        {"工号": "", "姓名": "", "岗位": "客服-在线", "CPD": 90, "生效开始": START_DATE.isoformat(), "生效结束": "", "备注": "岗位默认CPD"},
        {"工号": "", "姓名": "", "岗位": "客服-热线", "CPD": 75, "生效开始": START_DATE.isoformat(), "生效结束": "", "备注": "岗位默认CPD"},
        {"工号": "", "姓名": "", "岗位": "客服-工单", "CPD": 65, "生效开始": START_DATE.isoformat(), "生效结束": "", "备注": "岗位默认CPD"},
    ]
    personal = [
        ("E001", "张晓", "客服-在线", 98),
        ("E006", "周可", "客服-工单", 68),
        ("E012", "何晴", "客服-热线", 82),
        ("E015", "高宁", "客服-工单", 66),
        ("E021", "杜若", "客服-工单", 72),
    ]
    for code, name, position, cpd in personal:
        rows.append({"工号": code, "姓名": name, "岗位": position, "CPD": cpd, "生效开始": START_DATE.isoformat(), "生效结束": "", "备注": "个人CPD"})
    return rows


def _locked_rows() -> list[dict[str, Any]]:
    return [
        {
            "日期": START_DATE.isoformat(),
            "员工": "E001",
            "班次": "早班",
            "锁定": "是",
            "原因": "E2E锁定班次",
        }
    ]


def ensure_fixtures(fixture_dir: Path, refresh: bool = False) -> dict[str, Path]:
    fixture_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "employees": fixture_dir / "employees.xlsx",
        "shifts": fixture_dir / "shifts.xlsx",
        "productivity": fixture_dir / "productivity.xlsx",
        "forecast": fixture_dir / "forecast.xlsx",
        "request_matrix": fixture_dir / "request_matrix.xlsx",
        "locked_schedule": fixture_dir / "locked_schedule.xlsx",
    }
    if not refresh and all(path.exists() for path in paths.values()):
        return paths

    demand = _demand_rows()
    frames = {
        "employees": pd.DataFrame(_employee_rows()),
        "shifts": pd.DataFrame(_shift_rows()),
        "productivity": pd.DataFrame(_productivity_rows()),
        "forecast": pd.DataFrame(_forecast_rows(demand)),
        "request_matrix": pd.DataFrame(_request_rows()),
        "locked_schedule": pd.DataFrame(_locked_rows()),
    }
    for key, frame in frames.items():
        frame.to_excel(paths[key], index=False)
    return paths


def _post(client: TestClient, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    response = client.post(path, json=body or {})
    if response.status_code >= 400:
        raise E2EFailure(f"POST {path} failed: {response.status_code} {response.text}")
    return response.json()


def _get(client: TestClient, path: str) -> Any:
    response = client.get(path)
    if response.status_code >= 400:
        raise E2EFailure(f"GET {path} failed: {response.status_code} {response.text}")
    return response.json()


def _put(client: TestClient, path: str, body: Any) -> dict[str, Any]:
    response = client.put(path, json=body)
    if response.status_code >= 400:
        raise E2EFailure(f"PUT {path} failed: {response.status_code} {response.text}")
    return response.json()


def _preview_and_commit(
    client: TestClient,
    import_type: str,
    path: Path,
    *,
    cycle_id: int | None = None,
    mapping: dict[str, str] | None = None,
    options: dict[str, Any] | None = None,
    mode: str = "matrix",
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
    if options:
        body["options"] = options

    report = _post(client, f"/imports/{import_type}/validate", body)
    if not report.get("ready"):
        raise E2EFailure(f"{import_type} preflight not ready: {json.dumps(report, ensure_ascii=False)}")
    rows = report.get("rows") or []
    if not rows:
        raise E2EFailure(f"{import_type} preflight returned no valid rows.")
    commit_body = {
        "rows": rows,
        "cycle_id": cycle_id,
        "mapping": mapping or report.get("field_mapping_used") or {},
        "sheet_name": "Sheet1",
        "operator_name": "e2e-real-schedule",
    }
    result = _post(client, f"/imports/{import_type}/commit", commit_body)
    if int(result.get("imported") or 0) <= 0:
        raise E2EFailure(f"{import_type} commit imported no rows: {result}")
    return {"preflight": report, "commit": result}


def _query_one(db_path: Path, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(sql, params).fetchone()
        if row is None:
            raise E2EFailure(f"missing row for query: {sql}")
        return row
    finally:
        conn.close()


def _query_all(db_path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _count(db_path: Path, table: str, where: str = "", params: tuple[Any, ...] = ()) -> int:
    suffix = f" WHERE {where}" if where else ""
    return int(_query_one(db_path, f"SELECT COUNT(*) AS count FROM {table}{suffix}", params)["count"])


def _position_shift_staffing_rows(shifts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    minimums = {
        "客服-在线": {"早班": 1, "日班": 1, "中班": 1, "晚班": 1, "夜班": 1},
        "客服-热线": {"早班": 1, "日班": 1, "中班": 1, "晚班": 1, "夜班": 0},
        "客服-工单": {"早班": 1, "日班": 1, "中班": 0, "晚班": 1, "夜班": 0},
    }
    by_name = {str(item["name"]): int(item["id"]) for item in shifts}
    for position in POSITIONS:
        for shift_name in SHIFT_NAMES:
            minimum = minimums[position][shift_name]
            rows.append(
                {
                    "position_name": position,
                    "shift_id": by_name[shift_name],
                    "minimum_staff": minimum,
                    "maximum_staff": "",
                    "is_active": "是",
                }
            )
    return rows


def _save_master_data(client: TestClient, paths: dict[str, Path]) -> dict[str, Any]:
    employees = _preview_and_commit(client, "employees", paths["employees"], mapping=EMPLOYEE_MAPPING)
    positions = _put(
        client,
        "/positions",
        [
            {"position_name": "客服-在线", "default_cpd": 90, "default_minimum_staff": 0, "use_forecast_capacity": "是", "is_active": "是"},
            {"position_name": "客服-热线", "default_cpd": 75, "default_minimum_staff": 0, "use_forecast_capacity": "是", "is_active": "是"},
            {"position_name": "客服-工单", "default_cpd": 65, "default_minimum_staff": 0, "use_forecast_capacity": "是", "is_active": "是"},
        ],
    )
    shifts = _preview_and_commit(client, "shifts", paths["shifts"], mapping=SHIFT_MAPPING)
    shift_rows = _get(client, "/shifts")
    staffing = _put(client, "/position-shift-staffing", _position_shift_staffing_rows(shift_rows))
    productivity = _preview_and_commit(client, "productivity", paths["productivity"], mapping=PRODUCTIVITY_MAPPING)
    return {
        "employees_imported": employees["commit"]["imported"],
        "positions_saved": positions["saved"],
        "shifts_imported": shifts["commit"]["imported"],
        "staffing_saved": staffing["saved"],
        "productivity_imported": productivity["commit"]["imported"],
    }


def _create_cycle(client: TestClient) -> int:
    result = _post(
        client,
        "/cycles",
        {
            "name": "E2E真实排班验收周期",
            "start_date": START_DATE.isoformat(),
            "end_date": END_DATE.isoformat(),
        },
    )
    return int(result["id"])


def _import_cycle_inputs(client: TestClient, cycle_id: int, paths: dict[str, Path]) -> dict[str, Any]:
    locked = _preview_and_commit(
        client,
        "schedule_adjustments",
        paths["locked_schedule"],
        cycle_id=cycle_id,
        mode="detail",
    )
    forecast = _preview_and_commit(client, "forecast", paths["forecast"], cycle_id=cycle_id, mapping=FORECAST_MAPPING)
    requests = _preview_and_commit(
        client,
        "request_matrix",
        paths["request_matrix"],
        cycle_id=cycle_id,
        options={
            "sheet_name": "Sheet1",
            "header_row": 1,
            "date_column": "日期",
            "employee_start_column": "B",
            "employee_end_column": "Y",
            "row_axis": "date",
            "column_axis": "employee",
        },
    )
    return {
        "locked_imported": locked["commit"]["imported"],
        "forecast_imported": forecast["commit"]["imported"],
        "requests_imported": requests["commit"]["imported"],
    }


def _verify_preflight(client: TestClient, cycle_id: int) -> dict[str, Any]:
    result = _get(client, f"/schedule/{cycle_id}/preflight")
    blocking = result.get("blocking_issues") or []
    if blocking:
        raise E2EFailure(f"preflight has blocking issues: {json.dumps(blocking, ensure_ascii=False)}")
    return {"preflight_status": result.get("status"), "warnings": len(result.get("warnings") or [])}


def _run_schedule(client: TestClient, cycle_id: int, max_time_seconds: int) -> dict[str, Any]:
    result = _post(
        client,
        f"/schedule/{cycle_id}/run",
        {
            "use_position_defaults": True,
            "use_forecast_capacity": True,
            "max_time_seconds": max_time_seconds,
        },
    )
    if result.get("engine") != "cp-sat" or result.get("status") not in {"optimal", "feasible"}:
        raise E2EFailure(f"auto schedule failed: status={result.get('status')}, engine={result.get('engine')}, summary={result.get('summary')}")
    return {"solve_status": result.get("status"), "solve_engine": result.get("engine"), "solve_summary": result.get("summary")}


def _verify_scorecard(client: TestClient, cycle_id: int) -> dict[str, Any]:
    scorecard = _get(client, f"/schedule/{cycle_id}/scorecard")
    required = {"overall_score", "coverage_score", "hard_conflict_count", "soft_conflict_count"}
    missing = sorted(required - set(scorecard))
    if missing:
        raise E2EFailure(f"scorecard missing keys: {missing}")
    return {
        "overall_score": scorecard.get("overall_score"),
        "coverage_score": scorecard.get("coverage_score"),
        "hard_conflict_count": scorecard.get("hard_conflict_count"),
        "soft_conflict_count": scorecard.get("soft_conflict_count"),
    }


def _verify_conflicts(client: TestClient, cycle_id: int) -> dict[str, Any]:
    conflicts = _get(client, f"/conflicts/{cycle_id}")
    hard = [item for item in conflicts if item.get("severity") == "error"]
    soft = [item for item in conflicts if item.get("severity") != "error"]
    for item in conflicts[:10]:
        metadata = item.get("metadata") or {}
        if not (item.get("root_cause_category") or metadata.get("root_cause_category")):
            raise E2EFailure(f"conflict missing root cause metadata: {item}")
        if not (item.get("explain_text") or metadata.get("explain_text")):
            raise E2EFailure(f"conflict missing explain_text: {item}")
    return {"strong_conflicts": len(hard), "weak_conflicts": len(soft)}


def _locked_row(db_path: Path, cycle_id: int) -> sqlite3.Row:
    return _query_one(
        db_path,
        """
        SELECT sd.schedule_date, sd.employee_id, sd.shift_id, sd.position_name, e.employee_code, s.name AS shift_name
        FROM schedule_detail sd
        JOIN employee e ON e.id = sd.employee_id
        JOIN shift s ON s.id = sd.shift_id
        WHERE sd.cycle_id = ? AND sd.is_locked = 1
        ORDER BY sd.id
        LIMIT 1
        """,
        (cycle_id,),
    )


def _verify_locked_and_backup(db_path: Path, cycle_id: int) -> dict[str, Any]:
    locked = _locked_row(db_path, cycle_id)
    if locked["employee_code"] != "E001" or locked["schedule_date"] != START_DATE.isoformat() or locked["shift_name"] != "早班":
        raise E2EFailure(f"locked assignment was overwritten: {dict(locked)}")
    backup_count = _count(db_path, "schedule_detail", "cycle_id = ? AND is_backup = 1", (cycle_id,))
    if backup_count < 1:
        raise E2EFailure("expected at least one Backup assignment, got 0.")
    return {"locked_count": _count(db_path, "schedule_detail", "cycle_id = ? AND is_locked = 1", (cycle_id,)), "backup_assignment_count": backup_count}


def _select_adjustment(client: TestClient, db_path: Path, cycle_id: int) -> tuple[dict[str, Any], dict[str, Any]]:
    rows = _query_all(
        db_path,
        """
        SELECT sd.schedule_date, sd.employee_id, sd.shift_id, sd.position_name, e.employee_code, s.name AS shift_name
        FROM schedule_detail sd
        JOIN employee e ON e.id = sd.employee_id
        JOIN shift s ON s.id = sd.shift_id
        WHERE sd.cycle_id = ? AND sd.is_locked = 0 AND sd.shift_id IS NOT NULL
        ORDER BY sd.schedule_date, sd.position_name, e.employee_code
        """,
        (cycle_id,),
    )
    for row in rows:
        payload = _post(
            client,
            f"/schedule/{cycle_id}/candidates",
            {
                "date": row["schedule_date"],
                "current_employee_id": int(row["employee_id"]),
                "shift_id": int(row["shift_id"]),
                "position_name": row["position_name"],
                "respect_locked": True,
            },
        )
        candidates = payload.get("candidates") or []
        for candidate in candidates:
            candidate_id = candidate.get("employee_id")
            if candidate_id in (None, "", row["employee_id"]):
                continue
            if candidate.get("candidate_status") in {"recommended", "possible"}:
                body = {
                    "schedule_date": row["schedule_date"],
                    "current_employee_id": int(row["employee_id"]),
                    "employee_id": int(candidate_id),
                    "shift_id": int(row["shift_id"]),
                    "position_name": row["position_name"],
                    "reason": "E2E人工调整",
                    "operator_name": "e2e-real-schedule",
                    "force": False,
                }
                return body, {"target": dict(row), "candidate": candidate, "candidate_count": len(candidates)}
    raise E2EFailure("could not find a safe manual adjustment candidate.")


def _schedule_cell(db_path: Path, cycle_id: int, schedule_date: str, employee_id: int) -> sqlite3.Row | None:
    rows = _query_all(
        db_path,
        """
        SELECT schedule_date, employee_id, shift_id, position_name, is_locked
        FROM schedule_detail
        WHERE cycle_id = ? AND schedule_date = ? AND employee_id = ?
        """,
        (cycle_id, schedule_date, employee_id),
    )
    return rows[0] if rows else None


def _manual_adjustment_flow(client: TestClient, db_path: Path, cycle_id: int) -> dict[str, Any]:
    body, selection = _select_adjustment(client, db_path, cycle_id)
    before_target = _schedule_cell(db_path, cycle_id, body["schedule_date"], body["current_employee_id"])
    before_versions = _count(db_path, "schedule_version", "cycle_id = ?", (cycle_id,))
    preview = _post(client, f"/schedule/{cycle_id}/adjust/preview", body)
    required = {"changed_cells", "score_before", "score_after", "score_delta", "conflict_delta"}
    missing = sorted(required - set(preview))
    if missing:
        raise E2EFailure(f"manual preview missing keys: {missing}")
    if not preview.get("changed_cells"):
        raise E2EFailure(f"manual preview returned no changed_cells: {preview}")
    after_preview_target = _schedule_cell(db_path, cycle_id, body["schedule_date"], body["current_employee_id"])
    if dict(before_target or {}) != dict(after_preview_target or {}):
        raise E2EFailure("manual preview unexpectedly wrote schedule_detail.")

    applied = _post(client, f"/schedule/{cycle_id}/adjust/apply", body)
    new_cell = _schedule_cell(db_path, cycle_id, body["schedule_date"], body["employee_id"])
    if not new_cell or int(new_cell["shift_id"] or 0) != int(body["shift_id"]):
        raise E2EFailure(f"manual apply did not assign selected candidate: {applied}")
    after_versions = _count(db_path, "schedule_version", "cycle_id = ?", (cycle_id,))
    if after_versions <= before_versions:
        raise E2EFailure("manual apply did not create a new schedule version.")
    return {
        "manual_adjust_date": body["schedule_date"],
        "manual_adjust_position": body["position_name"],
        "manual_candidate_status": selection["candidate"].get("candidate_status"),
        "manual_preview_changed_cells": len(preview.get("changed_cells") or []),
        "manual_apply_conflicts": len(applied.get("conflicts") or []),
    }


def _local_reschedule_flow(client: TestClient, db_path: Path, cycle_id: int, target: dict[str, Any]) -> dict[str, Any]:
    before_versions = _count(db_path, "schedule_version", "cycle_id = ?", (cycle_id,))
    employee_rows = _query_all(
        db_path,
        """
        SELECT DISTINCT e.id
        FROM employee e
        LEFT JOIN backup_capability bc ON bc.employee_id = e.id
        WHERE e.status = 'active'
          AND (e.primary_position = ? OR bc.position_name = ?)
        ORDER BY e.id
        LIMIT 10
        """,
        (target["manual_adjust_position"], target["manual_adjust_position"]),
    )
    employee_ids = [int(row["id"]) for row in employee_rows]
    body = {
        "date_range": {"start_date": target["manual_adjust_date"], "end_date": target["manual_adjust_date"]},
        "positions": [target["manual_adjust_position"]],
        "employee_ids": employee_ids,
        "include_locked": True,
        "preserve_manual_adjustments": True,
        "objective_mode": "balanced",
        "operator_name": "e2e-real-schedule",
        "reason": "E2E局部重排",
    }
    preview = _post(client, f"/schedule/{cycle_id}/local-reschedule/preview", body)
    required = {"changed_cells", "unchanged_cells", "recommended_apply", "score_before", "score_after", "score_delta", "conflict_delta"}
    missing = sorted(required - set(preview))
    if missing:
        raise E2EFailure(f"local reschedule preview missing keys: {missing}")
    applied = _post(client, f"/schedule/{cycle_id}/local-reschedule/apply", body)
    if "applied" not in applied or "applied_count" not in applied or "preview" not in applied:
        raise E2EFailure(f"local reschedule apply returned unstable payload: {applied}")
    after_versions = _count(db_path, "schedule_version", "cycle_id = ?", (cycle_id,))
    if int(applied.get("applied_count") or 0) > 0 and after_versions <= before_versions:
        raise E2EFailure("local reschedule applied changes but did not create a new version.")
    return {
        "local_preview_changed_cells": len(preview.get("changed_cells") or []),
        "local_preview_unchanged_cells": len(preview.get("unchanged_cells") or []),
        "local_recommended_apply": bool(preview.get("recommended_apply")),
        "local_applied": bool(applied.get("applied")),
        "local_applied_count": int(applied.get("applied_count") or 0),
    }


def _export_flow(client: TestClient, cycle_id: int, work_dir: Path) -> dict[str, str]:
    final_path = work_dir / "final_schedule.xlsx"
    conflict_path = work_dir / "conflicts.xlsx"
    final = _post(client, "/exports/final", {"cycle_id": cycle_id, "path": str(final_path), "formats": ["all"]})
    conflicts = _post(client, "/exports/conflicts", {"cycle_id": cycle_id, "path": str(conflict_path)})
    final_file = Path(final["path"])
    conflict_file = Path(conflicts["path"])
    if not final_file.exists():
        raise E2EFailure(f"final schedule export missing: {final_file}")
    if not conflict_file.exists():
        raise E2EFailure(f"conflict export missing: {conflict_file}")

    final_book = pd.ExcelFile(final_file)
    required_sheets = {"最终班表-明细", "最终班表-日期x员工", "最终班表-员工x日期", "变更日志"}
    if not required_sheets.issubset(set(final_book.sheet_names)):
        raise E2EFailure(f"final export missing sheets: {final_book.sheet_names}")
    load_workbook(final_file)

    conflict_book = pd.ExcelFile(conflict_file)
    if "冲突报告" not in conflict_book.sheet_names:
        raise E2EFailure(f"conflict export missing sheet: {conflict_book.sheet_names}")
    conflict_frame = pd.read_excel(conflict_file, sheet_name="冲突报告")
    for column in ["日期", "班次", "类型", "业务解释", "建议"]:
        if column not in conflict_frame.columns:
            raise E2EFailure(f"conflict export missing column: {column}")
    return {"final_schedule": str(final_file), "conflict_report": str(conflict_file)}


def _collect_counts(db_path: Path, cycle_id: int) -> dict[str, Any]:
    return {
        "employees": _count(db_path, "employee"),
        "active_employees": _count(db_path, "employee", "status = 'active'"),
        "positions": _count(db_path, "position", "is_active = 1"),
        "work_shifts": _count(db_path, "shift", "is_work_shift = 1"),
        "demand_rows": _count(db_path, "demand_forecast", "cycle_id = ?", (cycle_id,)),
        "forecast_rows": _count(db_path, "forecast_interval", "cycle_id = ?", (cycle_id,)),
        "request_rows": _count(db_path, "schedule_request", "cycle_id = ?", (cycle_id,)),
        "schedule_rows": _count(db_path, "schedule_detail", "cycle_id = ?", (cycle_id,)),
        "locked_rows": _count(db_path, "schedule_detail", "cycle_id = ? AND is_locked = 1", (cycle_id,)),
        "backup_rows": _count(db_path, "schedule_detail", "cycle_id = ? AND is_backup = 1", (cycle_id,)),
        "versions": _count(db_path, "schedule_version", "cycle_id = ?", (cycle_id,)),
    }


@contextmanager
def _step(report: RunReport, name: str) -> Iterator[None]:
    started = time.perf_counter()
    try:
        yield
    except Exception as exc:
        elapsed = time.perf_counter() - started
        report.steps.append(StepResult(name=name, status="failed", elapsed_seconds=elapsed, error=str(exc)))
        raise
    else:
        elapsed = time.perf_counter() - started
        report.steps.append(StepResult(name=name, status="passed", elapsed_seconds=elapsed))


def _print_report(report: RunReport, report_path: Path) -> None:
    title = "PASSED" if report.status == "passed" else "FAILED"
    print(f"E2E real schedule acceptance: {title}")
    print(f"Report: {report_path}")
    print(f"Total: {report.total_elapsed_seconds:.3f}s")
    print("Steps:")
    for item in report.steps:
        suffix = f" - {item.error}" if item.error else ""
        print(f"  [{item.status}] {item.name}: {item.elapsed_seconds:.3f}s{suffix}")
    if report.stats:
        print("Stats:")
        for key in sorted(report.stats):
            print(f"  {key}: {report.stats[key]}")
    if report.exports:
        print("Exports:")
        for key, value in report.exports.items():
            print(f"  {key}: {value}")
    if report.failures:
        print("Failures:")
        for failure in report.failures:
            print(f"  - {failure}")


def run(args: argparse.Namespace) -> int:
    report = RunReport()
    started = time.perf_counter()
    work_dir = Path(args.work_dir).resolve()
    fixture_dir = Path(args.fixture_dir).resolve()
    report_path = work_dir / "e2e_report.json"
    cycle_id: int | None = None
    try:
        with _step(report, "check OR-Tools"):
            if ORTOOLS_IMPORT_ERROR is not None:
                raise E2EFailure(f"OR-Tools unavailable: {ORTOOLS_IMPORT_ERROR}")

        with _step(report, "prepare realistic fixtures"):
            paths = ensure_fixtures(fixture_dir, refresh=bool(args.refresh_fixtures))
            report.stats["fixture_dir"] = str(fixture_dir)

        with _step(report, "initialize database"):
            work_dir.mkdir(parents=True, exist_ok=True)
            db_path = work_dir / "scheduler.db"
            if db_path.exists() and not args.keep_db:
                db_path.unlink()
            db = Database(db_path)
            db.initialize()
            token = "e2e-real-schedule"
            client = TestClient(create_app(db_path, token=token), headers={"x-scheduler-token": token})
            report.stats["db_path"] = str(db_path)

        with _step(report, "import master data"):
            report.stats.update(_save_master_data(client, paths))

        with _step(report, "create cycle"):
            cycle_id = _create_cycle(client)
            report.stats["cycle_id"] = cycle_id
            report.stats["cycle_start"] = START_DATE.isoformat()
            report.stats["cycle_end"] = END_DATE.isoformat()

        with _step(report, "import cycle inputs"):
            report.stats.update(_import_cycle_inputs(client, cycle_id, paths))
            report.stats.update(_collect_counts(db_path, cycle_id))

        with _step(report, "run preflight"):
            report.stats.update(_verify_preflight(client, cycle_id))

        with _step(report, "run auto schedule"):
            report.stats.update(_run_schedule(client, cycle_id, int(args.max_time_seconds)))
            report.stats.update(_collect_counts(db_path, cycle_id))
            report.stats.update(_verify_locked_and_backup(db_path, cycle_id))

        with _step(report, "generate scorecard"):
            report.stats.update(_verify_scorecard(client, cycle_id))

        with _step(report, "fetch conflicts"):
            report.stats.update(_verify_conflicts(client, cycle_id))

        with _step(report, "manual adjustment preview and apply"):
            manual = _manual_adjustment_flow(client, db_path, cycle_id)
            report.stats.update(manual)
            report.stats.update(_collect_counts(db_path, cycle_id))
            report.stats.update(_verify_scorecard(client, cycle_id))

        with _step(report, "local reschedule preview and apply"):
            report.stats.update(_local_reschedule_flow(client, db_path, cycle_id, manual))
            report.stats.update(_collect_counts(db_path, cycle_id))
            report.stats.update(_verify_locked_and_backup(db_path, cycle_id))

        with _step(report, "export final schedule and conflicts"):
            report.exports.update(_export_flow(client, cycle_id, work_dir))

        report.status = "passed"
        return_code = 0
    except Exception as exc:
        report.status = "failed"
        report.failures.append(str(exc))
        return_code = 1
    finally:
        report.total_elapsed_seconds = time.perf_counter() - started
        work_dir.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        _print_report(report, report_path)
    return return_code


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the real end-to-end local scheduler acceptance flow.")
    parser.add_argument("--work-dir", default=str(DEFAULT_WORK_DIR), help="Directory for the temporary DB, exports, and JSON report.")
    parser.add_argument("--fixture-dir", default=str(DEFAULT_FIXTURE_DIR), help="Directory containing the realistic sample Excel workbooks.")
    parser.add_argument("--max-time-seconds", type=int, default=60, help="CP-SAT max solve time for the auto schedule step.")
    parser.add_argument("--keep-db", action="store_true", help="Reuse the existing temporary database instead of recreating it.")
    parser.add_argument("--refresh-fixtures", action="store_true", help="Regenerate the deterministic fixture workbooks.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    return run(parse_args(argv or sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
