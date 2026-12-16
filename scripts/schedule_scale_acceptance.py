from __future__ import annotations

"""Temporary-database acceptance for the scheduler scale iteration.

This script deliberately uses the public FastAPI routes for the scale, background,
and candidate-batch paths.  It never opens the configured business database:
every database lives in a fresh temporary child of --work-dir, while short-lived
worker payloads use the repository's ignored tmp runtime path.
"""

import argparse
import hashlib
import json
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

import ortools
from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.models import Assignment, Request
from local_scheduler.repositories import AppRepository, ScheduleRepository
from local_scheduler.services.schedule_job_service import ScheduleJobService
from local_scheduler.services.schedule_service import ScheduleService
import local_scheduler.services.schedule_job_service as job_module


POSITION = "规模客服"
SCALE_COUNTS = (50, 300, 1000)
ACTIVE_JOB_STATUSES = {"queued", "running", "cancelling"}
TEMPORARY_STATE_TABLES = (
    "schedule_detail",
    "schedule_conflict",
    "rest_debt",
    "fairness_ledger",
    "schedule_scorecard",
    "schedule_run_config",
    "schedule_run_history",
    "schedule_version",
)


class AcceptanceFailure(AssertionError):
    pass


@dataclass(frozen=True)
class Fixture:
    db_path: Path
    cycle_id: int
    start_date: date
    employee_ids: tuple[int, ...]
    day_shift_id: int
    evening_shift_id: int
    night_shift_id: int


class ControlledProcess:
    """Small process double for persisted-result safety cases only."""

    next_pid = 12000

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        self.pid = ControlledProcess.next_pid
        ControlledProcess.next_pid += 1
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = -15


def _expect(condition: bool, message: str) -> None:
    if not condition:
        raise AcceptanceFailure(message)


def _response_json(response, expected_status: int = 200) -> Any:
    if response.status_code != expected_status:
        raise AcceptanceFailure(
            f"{response.request.method} {response.request.url.path} returned "
            f"{response.status_code}, expected {expected_status}: {response.text}"
        )
    return response.json()


def _write_report(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _run_step(report: dict[str, Any], name: str, action: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        result = action()
    except Exception as exc:
        report["steps"].append(
            {
                "name": name,
                "status": "failed",
                "elapsed_seconds": round(time.perf_counter() - started, 3),
                "error": str(exc),
            }
        )
        raise
    report["steps"].append(
        {
            "name": name,
            "status": "passed",
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "result": result,
        }
    )
    return result


def _state_digest(db_path: Path, cycle_id: int) -> str:
    """Hash only live scheduling state; job and candidate snapshots are excluded."""

    conn = sqlite3.connect(db_path)
    try:
        state: dict[str, list[list[Any]]] = {}
        for table in TEMPORARY_STATE_TABLES:
            rows = conn.execute(f"SELECT * FROM {table} WHERE cycle_id = ? ORDER BY 1", (cycle_id,)).fetchall()
            state[table] = [list(row) for row in rows]
        detail_rows = conn.execute(
            """
            SELECT detail.*
            FROM rest_debt_detail AS detail
            INNER JOIN rest_debt AS debt ON debt.id = detail.rest_debt_id
            WHERE debt.cycle_id = ?
            ORDER BY detail.id
            """,
            (cycle_id,),
        ).fetchall()
        state["rest_debt_detail"] = [list(row) for row in detail_rows]
    finally:
        conn.close()
    payload = json.dumps(state, ensure_ascii=False, default=str, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _schedule_count(db_path: Path, cycle_id: int) -> int:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT COUNT(*) FROM schedule_detail WHERE cycle_id = ?", (cycle_id,)).fetchone()
    finally:
        conn.close()
    return int(row[0] if row else 0)


def _seed_scale_database(db_path: Path, employee_count: int) -> Fixture:
    db = Database(db_path)
    db.initialize()
    start = date(2026, 8, 3)
    end = start + timedelta(days=13)
    baseline_assignments: list[Assignment] = []
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        repo.upsert_position(POSITION, default_minimum_staff=0)
        day_shift_id = repo.upsert_shift(
            {
                "shift_code": "D",
                "name": "白班",
                "start_time": "08:00",
                "end_time": "16:00",
                "position_name": POSITION,
                "paid_hours": 8,
            }
        )
        evening_shift_id = repo.upsert_shift(
            {
                "shift_code": "E",
                "name": "晚班",
                "start_time": "14:00",
                "end_time": "22:00",
                "position_name": POSITION,
                "paid_hours": 8,
                "is_night": 1,
            }
        )
        night_shift_id = repo.upsert_shift(
            {
                "shift_code": "N",
                "name": "夜班",
                "start_time": "22:00",
                "end_time": "06:00",
                "position_name": POSITION,
                "paid_hours": 8,
                "is_night": 1,
            }
        )
        employee_ids = tuple(
            repo.upsert_employee(
                {
                    "employee_code": f"S{employee_count:04d}-{index:05d}",
                    "name": f"规模员工{index:05d}",
                    "primary_position": POSITION,
                }
            )
            for index in range(1, employee_count + 1)
        )
        cycle_id = repo.create_cycle(f"临时规模验收-{employee_count}", start, end)
        minimum_staff = max(1, employee_count // 50)
        shifts = (day_shift_id, evening_shift_id, night_shift_id)
        for day_offset in range(14):
            current_day = start + timedelta(days=day_offset)
            for shift_index, shift_id in enumerate(shifts):
                repo.upsert_demand(cycle_id, current_day, shift_id, POSITION, minimum_staff)
                baseline_assignments.append(
                    Assignment(
                        current_day,
                        employee_ids[(day_offset * len(shifts) + shift_index) % len(employee_ids)],
                        shift_id,
                        POSITION,
                    )
                )
        repo.replace_auto_schedule(cycle_id, baseline_assignments, [])
    ScheduleService(db).create_version_from_current(cycle_id, "manual_adjust", note="规模验收基线")
    return Fixture(
        db_path=db_path,
        cycle_id=cycle_id,
        start_date=start,
        employee_ids=employee_ids,
        day_shift_id=day_shift_id,
        evening_shift_id=evening_shift_id,
        night_shift_id=night_shift_id,
    )


def _seed_holiday_database(db_path: Path) -> Fixture:
    db = Database(db_path)
    db.initialize()
    holiday = date(2026, 10, 1)
    normal_day = date(2026, 10, 2)
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        repo.upsert_position(POSITION, default_minimum_staff=0)
        day_shift_id = repo.upsert_shift(
            {
                "shift_code": "D",
                "name": "白班",
                "start_time": "09:00",
                "end_time": "18:00",
                "position_name": POSITION,
                "paid_hours": 8,
            }
        )
        employee_ids = tuple(
            repo.upsert_employee(
                {"employee_code": f"H{index}", "name": f"节假日员工{index}", "primary_position": POSITION}
            )
            for index in range(1, 5)
        )
        cycle_id = repo.create_cycle("临时节假日日期规则验收", holiday, normal_day)
        repo.upsert_demand(cycle_id, holiday, day_shift_id, POSITION, 1, maximum_staff=4, buffer_staff=1)
        repo.upsert_demand(cycle_id, normal_day, day_shift_id, POSITION, 1, maximum_staff=4, buffer_staff=0)
        AppRepository(conn).save_staffing_policy(
            [{"holiday_date": holiday.isoformat(), "holiday_name": "临时节假日", "day_type": "holiday", "staffing_mode": "minimum"}],
        )
        repo.replace_auto_schedule(
            cycle_id,
            [
                Assignment(holiday, employee_ids[0], day_shift_id, POSITION),
                Assignment(holiday, employee_ids[1], day_shift_id, POSITION),
                Assignment(normal_day, employee_ids[2], day_shift_id, POSITION),
            ],
            [],
        )
    service = ScheduleService(db)
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        policy_snapshot = service.staffing_policy_snapshot(repo, "service_guarantee")
        repo.replace_schedule_run_config(cycle_id, {}, {}, policy_snapshot=policy_snapshot)
    return Fixture(
        db_path=db_path,
        cycle_id=cycle_id,
        start_date=holiday,
        employee_ids=employee_ids,
        day_shift_id=day_shift_id,
        evening_shift_id=day_shift_id,
        night_shift_id=day_shift_id,
    )


def _seed_candidate_database(db_path: Path) -> Fixture:
    db = Database(db_path)
    db.initialize()
    friday = date(2026, 10, 2)
    saturday = date(2026, 10, 3)
    sunday = date(2026, 10, 4)
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        repo.upsert_position(POSITION, default_minimum_staff=0)
        day_shift_id = repo.upsert_shift(
            {
                "shift_code": "D",
                "name": "白班",
                "start_time": "09:00",
                "end_time": "18:00",
                "position_name": POSITION,
                "paid_hours": 8,
            }
        )
        night_shift_id = repo.upsert_shift(
            {
                "shift_code": "N",
                "name": "晚班",
                "start_time": "18:00",
                "end_time": "06:00",
                "position_name": POSITION,
                "paid_hours": 12,
                "is_night": 1,
            }
        )
        employee_ids = (
            repo.upsert_employee({"employee_code": "C001", "name": "候选甲", "primary_position": POSITION}),
            repo.upsert_employee({"employee_code": "C002", "name": "候选乙", "primary_position": POSITION}),
        )
        cycle_id = repo.create_cycle("临时四方案验收", friday, sunday)
        repo.upsert_demand(cycle_id, friday, day_shift_id, POSITION, 1)
        repo.upsert_demand(cycle_id, saturday, day_shift_id, POSITION, 1, maximum_staff=2, buffer_staff=1)
        repo.upsert_demand(cycle_id, sunday, night_shift_id, POSITION, 1)
        repo.add_requests(
            cycle_id,
            [Request(employee_id=employee_ids[1], request_date=sunday, request_type="prefer", target_shift_id=night_shift_id)],
        )
        AppRepository(conn).save_staffing_policy(
            [{"holiday_date": saturday.isoformat(), "holiday_name": "临时节假日", "day_type": "holiday", "staffing_mode": "normal"}],
        )
        repo.replace_auto_schedule(
            cycle_id,
            [Assignment(friday, employee_ids[0], day_shift_id, POSITION)],
            [],
        )
    service = ScheduleService(db)
    service.set_lock(cycle_id, friday, employee_ids[0], True, reason="规模验收锁定班次")
    service.create_version_from_current(cycle_id, "manual_adjust", note="四方案验收基线")
    return Fixture(
        db_path=db_path,
        cycle_id=cycle_id,
        start_date=friday,
        employee_ids=employee_ids,
        day_shift_id=day_shift_id,
        evening_shift_id=day_shift_id,
        night_shift_id=night_shift_id,
    )


def _run_scale_probe(run_root: Path, employee_count: int, max_time_seconds: int) -> dict[str, Any]:
    fixture = _seed_scale_database(run_root / f"scale-{employee_count}.db", employee_count)
    before = _state_digest(fixture.db_path, fixture.cycle_id)
    before_assignments = _schedule_count(fixture.db_path, fixture.cycle_id)
    with TestClient(create_app(fixture.db_path)) as client:
        started = time.perf_counter()
        response = client.post(
            f"/schedule/{fixture.cycle_id}/run",
            json={"max_time_seconds": max_time_seconds},
        )
        api_elapsed_seconds = time.perf_counter() - started
        result = _response_json(response)
    status = str(result.get("status"))
    _expect(
        status in {"optimal", "feasible", "incomplete"},
        f"{employee_count}-person scale probe returned unexpected status {status}: {result.get('summary')}",
    )
    after = _state_digest(fixture.db_path, fixture.cycle_id)
    after_assignments = _schedule_count(fixture.db_path, fixture.cycle_id)
    if status == "incomplete":
        _expect(
            after == before,
            f"{employee_count}-person incomplete result overwrote the pre-existing live state",
        )
        acceptance_outcome = (
            "search_incomplete"
            if result.get("termination_reason") == "time_limit_without_solution"
            else "incomplete_without_solution"
        )
    else:
        _expect(
            after_assignments > 0,
            f"{employee_count}-person usable result wrote an empty schedule",
        )
        acceptance_outcome = "completed"
    return {
        "employees": employee_count,
        "product_status": status,
        "acceptance_outcome": acceptance_outcome,
        "termination_reason": result.get("termination_reason"),
        "solver_elapsed_seconds": result.get("elapsed_seconds"),
        "api_elapsed_seconds": round(api_elapsed_seconds, 3),
        "assignment_count_before": before_assignments,
        "assignment_count_after": after_assignments,
        "candidate_preprocessing": (result.get("model_statistics") or {}).get("candidate_preprocessing"),
    }


def _wait_for_job(client: TestClient, cycle_id: int, job_id: str, timeout_seconds: float) -> tuple[dict[str, Any], float]:
    started = time.perf_counter()
    deadline = started + timeout_seconds
    last_job: dict[str, Any] | None = None
    while time.perf_counter() < deadline:
        job = _response_json(client.get(f"/schedule/{cycle_id}/jobs/{job_id}"))
        last_job = job
        if str(job.get("status")) not in ACTIVE_JOB_STATUSES:
            return job, time.perf_counter() - started
        time.sleep(0.05)
    raise AcceptanceFailure(f"job {job_id} did not finish within {timeout_seconds}s: {last_job}")


def _run_background_read_and_cancel(run_root: Path, cancel_deadline_seconds: float) -> dict[str, Any]:
    fixture = _seed_scale_database(run_root / "background-cancel.db", 1000)
    before = _state_digest(fixture.db_path, fixture.cycle_id)
    job_id: str | None = None
    with TestClient(create_app(fixture.db_path)) as client:
        try:
            start_started = time.perf_counter()
            started = _response_json(
                client.post(f"/schedule/{fixture.cycle_id}/jobs", json={"performance_profile": "balanced"}),
                expected_status=202,
            )
            start_response_seconds = time.perf_counter() - start_started
            job_id = str(started["job_id"])
            _expect(
                str(started.get("status")) in {"queued", "running"},
                f"background job did not start asynchronously: {started}",
            )

            matrix_started = time.perf_counter()
            matrix = _response_json(client.get(f"/schedule/{fixture.cycle_id}/matrix"))
            matrix_response_seconds = time.perf_counter() - matrix_started
            _expect("columns" in matrix, f"running background job blocked schedule matrix: {matrix}")
            _expect(
                _state_digest(fixture.db_path, fixture.cycle_id) == before,
                "read-only matrix request changed the live scheduling state",
            )

            cancel_started = time.perf_counter()
            cancel = _response_json(client.post(f"/schedule/{fixture.cycle_id}/jobs/{job_id}/cancel"))
            _expect(
                str(cancel.get("status")) in {"cancelling", "cancelled"},
                f"background cancel was not accepted: {cancel}",
            )
            finished, poll_elapsed_seconds = _wait_for_job(
                client,
                fixture.cycle_id,
                job_id,
                cancel_deadline_seconds,
            )
            cancel_elapsed_seconds = time.perf_counter() - cancel_started
            _expect(
                str(finished.get("status")) == "cancelled",
                f"background job should be cancelled, got {finished}",
            )
            _expect(
                cancel_elapsed_seconds <= cancel_deadline_seconds,
                f"background cancellation took {cancel_elapsed_seconds:.3f}s, exceeding {cancel_deadline_seconds:.3f}s",
            )
            _expect(
                _state_digest(fixture.db_path, fixture.cycle_id) == before,
                "cancelled background job overwrote the pre-existing live state",
            )
            return {
                "employees": 1000,
                "job_id": job_id,
                "start_response_seconds": round(start_response_seconds, 3),
                "matrix_response_seconds": round(matrix_response_seconds, 3),
                "matrix_columns": len(matrix.get("columns") or []),
                "cancel_response_status": cancel.get("status"),
                "cancel_elapsed_seconds": round(cancel_elapsed_seconds, 3),
                "poll_elapsed_seconds": round(poll_elapsed_seconds, 3),
                "final_status": finished.get("status"),
            }
        finally:
            if job_id:
                try:
                    current = _response_json(client.get(f"/schedule/{fixture.cycle_id}/jobs/{job_id}"))
                    if str(current.get("status")) in ACTIVE_JOB_STATUSES:
                        client.post(f"/schedule/{fixture.cycle_id}/jobs/{job_id}/cancel")
                        _wait_for_job(client, fixture.cycle_id, job_id, cancel_deadline_seconds)
                except Exception:
                    pass


def _job_result_payload(fixture: Fixture, status: str) -> dict[str, Any]:
    successful = status == "optimal"
    if status == "incomplete":
        termination_reason = "time_limit_without_solution"
        summary = "计算时间不足，未得到可用方案；不能判断无解。"
    else:
        termination_reason = "optimal"
        summary = "临时验收 worker 已完成。"
    return {
        "ok": True,
        "rule_template": {},
        "rule_snapshot": {},
        "result": {
            "status": status,
            "engine": "acceptance",
            "summary": summary,
            "score_breakdown": [],
            "termination_reason": termination_reason,
            "elapsed_seconds": 0.01,
            "objective_value": 1.0 if successful else None,
            "best_objective_bound": 1.0 if successful else None,
            "objective_gap": 0.0 if successful else None,
            "model_statistics": {"acceptance_controlled_result": True},
            "assignments": (
                [
                    {
                        "date": fixture.start_date.isoformat(),
                        "employee_id": fixture.employee_ids[0],
                        "shift_id": fixture.day_shift_id,
                        "position_name": POSITION,
                        "is_backup": False,
                        "source": "auto",
                        "explanation": "temporary acceptance result",
                    }
                ]
                if successful
                else []
            ),
            "conflicts": [],
        },
    }


def _write_controlled_job_result(runtime_dir: Path, job_id: str, payload: dict[str, Any]) -> None:
    result_path, progress_path = ScheduleJobService._job_paths(job_id)
    _expect(runtime_dir in result_path.parents, f"job result path escaped the temporary runtime directory: {result_path}")
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    progress_path.write_text(
        json.dumps({"percent": 60, "phase": "求解中", "message": "临时验收结果"}, ensure_ascii=False),
        encoding="utf-8",
    )
    result_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _run_non_overwrite_case(run_root: Path, case: str) -> dict[str, Any]:
    fixture = _seed_scale_database(run_root / f"non-overwrite-{case}.db", 50)
    runtime_dir = run_root / f"non-overwrite-{case}-runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    processes: list[ControlledProcess] = []

    def fake_popen(*args: Any, **kwargs: Any) -> ControlledProcess:
        process = ControlledProcess(*args, **kwargs)
        processes.append(process)
        return process

    with (
        patch.object(job_module, "runtime_root", return_value=runtime_dir),
        patch.object(job_module.subprocess, "Popen", side_effect=fake_popen),
        TestClient(create_app(fixture.db_path)) as client,
    ):
        started = _response_json(client.post(f"/schedule/{fixture.cycle_id}/jobs", json={}), expected_status=202)
        job_id = str(started["job_id"])
        _expect(processes, f"{case} did not create a controlled worker process")
        if case == "timeout":
            before = _state_digest(fixture.db_path, fixture.cycle_id)
            _write_controlled_job_result(runtime_dir, job_id, _job_result_payload(fixture, "incomplete"))
            processes[-1].returncode = 0
            finished, _ = _wait_for_job(client, fixture.cycle_id, job_id, 5)
            expected_status = "failed"
            expected_reason = "time_limit_without_solution"
        elif case == "failed":
            before = _state_digest(fixture.db_path, fixture.cycle_id)
            processes[-1].returncode = 1
            finished, _ = _wait_for_job(client, fixture.cycle_id, job_id, 5)
            expected_status = "failed"
            expected_reason = "failed"
        elif case == "expired":
            _write_controlled_job_result(runtime_dir, job_id, _job_result_payload(fixture, "optimal"))
            processes[-1].returncode = 0
            with Database(fixture.db_path).session() as conn:
                conn.execute(
                    "UPDATE schedule_job SET status = 'expired', active_slot = NULL WHERE job_id = ?",
                    (job_id,),
                )
            before = _state_digest(fixture.db_path, fixture.cycle_id)
            finished = _response_json(client.get(f"/schedule/{fixture.cycle_id}/jobs/{job_id}"))
            expected_status = "expired"
            expected_reason = None
        elif case == "stale":
            _write_controlled_job_result(runtime_dir, job_id, _job_result_payload(fixture, "optimal"))
            processes[-1].returncode = 0
            ScheduleService(Database(fixture.db_path)).create_version_from_current(
                fixture.cycle_id,
                "manual_adjust",
                note="临时验收并发编辑",
            )
            before = _state_digest(fixture.db_path, fixture.cycle_id)
            finished, _ = _wait_for_job(client, fixture.cycle_id, job_id, 5)
            expected_status = "stale"
            expected_reason = None
        else:
            raise ValueError(f"unsupported non-overwrite case: {case}")

    _expect(
        str(finished.get("status")) == expected_status,
        f"{case} expected job status {expected_status}, got {finished}",
    )
    if expected_reason:
        _expect(
            (finished.get("result") or {}).get("termination_reason") == expected_reason,
            f"{case} did not retain termination reason {expected_reason}: {finished}",
        )
    _expect(
        _state_digest(fixture.db_path, fixture.cycle_id) == before,
        f"{case} job overwrote the pre-existing live state",
    )
    return {
        "case": case,
        "job_status": finished.get("status"),
        "termination_reason": (finished.get("result") or {}).get("termination_reason"),
        "live_state_preserved": True,
    }


def _run_holiday_calendar_probe(run_root: Path) -> dict[str, Any]:
    fixture = _seed_holiday_database(run_root / "holiday-calendar.db")
    with TestClient(create_app(fixture.db_path)) as client:
        scorecard = _response_json(client.get(f"/schedule/{fixture.cycle_id}/scorecard"))
    service = ScheduleService(Database(fixture.db_path))
    with service.db.session() as conn:
        data = service._load_input(ScheduleRepository(conn), fixture.cycle_id)
    holiday_target = next(item.target_staff for item in data.demands if item.date == fixture.start_date)
    _expect(holiday_target == 1, f"holiday minimum staffing mode drifted: {holiday_target}")
    _expect(scorecard.get("scheduled_paid_hours") == 24, f"scheduled paid hours drifted: {scorecard}")
    _expect((scorecard.get("metrics") or {}).get("holiday_assignment_count") == 2, f"holiday assignment count drifted: {scorecard}")
    return {
        "day_type": "holiday",
        "staffing_mode": "minimum",
        "holiday_target_staff": holiday_target,
        "holiday_assignment_count": scorecard["metrics"]["holiday_assignment_count"],
        "scheduled_paid_hours": scorecard["scheduled_paid_hours"],
    }


def _wait_for_batch(client: TestClient, cycle_id: int, batch_id: str, timeout_seconds: float) -> tuple[dict[str, Any], float]:
    started = time.perf_counter()
    deadline = started + timeout_seconds
    last_batch: dict[str, Any] | None = None
    while time.perf_counter() < deadline:
        batch = _response_json(client.get(f"/schedule/{cycle_id}/candidate-batches/{batch_id}"))
        last_batch = batch
        if str(batch.get("status")) not in {"queued", "running"}:
            return batch, time.perf_counter() - started
        time.sleep(0.1)
    raise AcceptanceFailure(f"candidate batch {batch_id} did not finish within {timeout_seconds}s: {last_batch}")


def _run_candidate_apply_probe(run_root: Path, timeout_seconds: float) -> dict[str, Any]:
    fixture = _seed_candidate_database(run_root / "candidate-apply.db")
    before = _state_digest(fixture.db_path, fixture.cycle_id)
    with TestClient(create_app(fixture.db_path)) as client:
        before_versions = _response_json(client.get(f"/schedule/{fixture.cycle_id}/versions"))
        started = _response_json(
            client.post(
                f"/schedule/{fixture.cycle_id}/candidate-batches",
                json={"performance_profile": "balanced", "staffing_strategy": "balanced"},
            ),
            expected_status=202,
        )
        batch_id = str(started["batch_id"])
        completed, elapsed_seconds = _wait_for_batch(client, fixture.cycle_id, batch_id, timeout_seconds)
        _expect(
            str(completed.get("status")) == "succeeded",
            f"candidate batch did not complete all four plans: {completed}",
        )
        plans = list(completed.get("plans") or [])
        _expect(
            [plan.get("profile") for plan in plans] == ["coverage", "cost", "fairness", "preference"],
            f"candidate profiles were not generated sequentially in product order: {plans}",
        )
        _expect(
            all(plan.get("status") == "succeeded" for plan in plans),
            f"candidate profiles contain a failed or incomplete result: {plans}",
        )
        _expect(
            _state_digest(fixture.db_path, fixture.cycle_id) == before,
            "read-only candidate generation changed the live scheduling state",
        )
        generated_versions = _response_json(client.get(f"/schedule/{fixture.cycle_id}/versions"))
        _expect(
            len(generated_versions) == len(before_versions),
            "candidate generation created a formal schedule version before apply",
        )
        coverage = next(plan for plan in plans if plan.get("profile") == "coverage")
        matrix = _response_json(
            client.get(
                f"/schedule/{fixture.cycle_id}/candidate-batches/{batch_id}/plans/{coverage['plan_id']}/matrix"
            )
        )
        _expect(bool(matrix.get("rows")), f"candidate matrix is empty: {matrix}")
        applied = _response_json(
            client.post(
                f"/schedule/{fixture.cycle_id}/candidate-batches/{batch_id}/plans/{coverage['plan_id']}/apply",
                json={"operator_name": "scale acceptance", "note": "临时规模验收应用"},
            )
        )
        _expect(bool(applied.get("applied")), f"candidate plan was not applied: {applied}")
        _expect(
            (applied.get("version") or {}).get("created_by_action") == "candidate_plan_apply",
            f"candidate application did not create its formal version: {applied}",
        )
        after_versions = _response_json(client.get(f"/schedule/{fixture.cycle_id}/versions"))
        _expect(
            len(after_versions) == len(before_versions) + 1,
            "candidate apply should create exactly one formal schedule version",
        )
    return {
        "batch_id": batch_id,
        "batch_elapsed_seconds": round(elapsed_seconds, 3),
        "profiles": [plan.get("profile") for plan in plans],
        "matrix_rows": len(matrix.get("rows") or []),
        "apply_version_action": applied["version"]["created_by_action"],
        "versions_created_by_apply": len(after_versions) - len(before_versions),
    }


def run(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir).resolve()
    report_path = work_dir / "scale_acceptance_report.json"
    report: dict[str, Any] = {
        "status": "failed",
        "script": "schedule_scale_acceptance",
        "ortools_version": ortools.__version__,
        "temporary_database_only": True,
        "temporary_database_disposed_after_run": True,
        "scale_max_time_seconds": args.scale_max_time_seconds,
        "cancel_deadline_seconds": args.cancel_deadline_seconds,
        "candidate_timeout_seconds": args.candidate_timeout_seconds,
        "steps": [],
        "started_at_epoch_seconds": round(time.time(), 3),
    }
    work_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="run-", dir=work_dir) as temporary_root:
        run_root = Path(temporary_root)
        try:
            report["scale"] = [
                _run_step(
                    report,
                    f"{employee_count}-person temporary database scale probe",
                    lambda count=employee_count: _run_scale_probe(run_root, count, args.scale_max_time_seconds),
                )
                for employee_count in SCALE_COUNTS
            ]
            report["background_read_and_cancel"] = _run_step(
                report,
                "1000-person background read response and five-second cancellation",
                lambda: _run_background_read_and_cancel(run_root, args.cancel_deadline_seconds),
            )
            report["non_overwrite"] = [
                _run_step(
                    report,
                    f"{case} result keeps live state",
                    lambda current_case=case: _run_non_overwrite_case(run_root, current_case),
                )
                for case in ("timeout", "failed", "expired", "stale")
            ]
            report["holiday_calendar"] = _run_step(
                report,
                "holiday calendar and staffing mode",
                lambda: _run_holiday_calendar_probe(run_root),
            )
            report["candidate_apply"] = _run_step(
                report,
                "four read-only candidates and one apply",
                lambda: _run_candidate_apply_probe(run_root, args.candidate_timeout_seconds),
            )
        except Exception as exc:
            report["error"] = str(exc)
            _write_report(report_path, report)
            print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
            return 1
    report["status"] = "passed"
    _write_report(report_path, report)
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run temporary-database scale, background-job, policy, and candidate acceptance checks."
    )
    parser.add_argument(
        "--work-dir",
        default=str(ROOT / "tmp" / "schedule_scale_acceptance"),
        help="Directory that receives the JSON report and contains disposable temporary databases.",
    )
    parser.add_argument(
        "--scale-max-time-seconds",
        type=int,
        default=15,
        help="Synchronous scale-probe budget only; it never changes the no-deadline background quality policy.",
    )
    parser.add_argument(
        "--cancel-deadline-seconds",
        type=float,
        default=5.0,
        help="Maximum observed time from cancel request to a cancelled background job.",
    )
    parser.add_argument(
        "--candidate-timeout-seconds",
        type=float,
        default=60.0,
        help="Maximum wait for the small real candidate-batch worker.",
    )
    args = parser.parse_args(argv)
    if args.scale_max_time_seconds <= 0:
        parser.error("--scale-max-time-seconds must be positive")
    if args.cancel_deadline_seconds <= 0:
        parser.error("--cancel-deadline-seconds must be positive")
    if args.candidate_timeout_seconds <= 0:
        parser.error("--candidate-timeout-seconds must be positive")
    return args


def main(argv: list[str] | None = None) -> int:
    return run(parse_args(argv or sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
