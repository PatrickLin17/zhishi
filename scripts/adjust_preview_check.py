from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api import create_app
from local_scheduler.db import Database
from local_scheduler.models import Request
from local_scheduler.repositories import ScheduleRepository


WORK_DIR = ROOT / "tmp" / "adjust_preview"
POSITION = "Hotline"


def _make_client(db_path: Path) -> TestClient:
    token = "adjust-preview-check"
    return TestClient(create_app(db_path, token=token), headers={"x-scheduler-token": token})


def _seed_base(repo: ScheduleRepository, name: str) -> dict:
    cycle_id = repo.create_cycle(name, date(2026, 7, 1), date(2026, 7, 7))
    repo.upsert_position(POSITION, default_minimum_staff=0, is_active=True)
    morning_id = repo.upsert_shift(
        {
            "shift_code": f"M{name[-1]}",
            "name": f"Morning-{name[-1]}",
            "start_time": "08:00",
            "end_time": "16:00",
            "position_name": POSITION,
            "is_work_shift": 1,
        }
    )
    night_id = repo.upsert_shift(
        {
            "shift_code": f"N{name[-1]}",
            "name": f"Night-{name[-1]}",
            "start_time": "22:00",
            "end_time": "02:00",
            "is_night": 1,
            "position_name": POSITION,
            "is_work_shift": 1,
        }
    )
    alice_id = repo.upsert_employee({"employee_code": f"A{name[-1]}", "name": f"Alice-{name[-1]}", "primary_position": POSITION, "status": "active"})
    bob_id = repo.upsert_employee({"employee_code": f"B{name[-1]}", "name": f"Bob-{name[-1]}", "primary_position": POSITION, "status": "active"})
    carol_id = repo.upsert_employee({"employee_code": f"C{name[-1]}", "name": f"Carol-{name[-1]}", "primary_position": POSITION, "status": "active"})
    repo.upsert_demand(cycle_id, date(2026, 7, 2), morning_id, POSITION, 1, None, "manual")
    return {
        "cycle_id": cycle_id,
        "morning_id": morning_id,
        "night_id": night_id,
        "alice_id": alice_id,
        "bob_id": bob_id,
        "carol_id": carol_id,
    }


def _apply_body(ids: dict, employee_key: str = "bob_id", force: bool = False) -> dict:
    return {
        "schedule_date": "2026-07-02",
        "current_employee_id": ids["alice_id"],
        "employee_id": ids[employee_key],
        "shift_id": ids["morning_id"],
        "position_name": POSITION,
        "reason": "adjust preview check",
        "operator_name": "adjust-preview-check",
        "force": force,
    }


def main() -> int:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()
    db = Database(db_path)
    db.initialize()

    failures: list[str] = []
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        normal = _seed_base(repo, "normal1")
        repo.manual_adjust(normal["cycle_id"], date(2026, 7, 2), normal["alice_id"], normal["morning_id"], False, "seed current", "seed")

        conflict = _seed_base(repo, "conflict2")
        repo.manual_adjust(conflict["cycle_id"], date(2026, 7, 1), conflict["carol_id"], conflict["night_id"], False, "seed night", "seed")
        repo.manual_adjust(conflict["cycle_id"], date(2026, 7, 2), conflict["alice_id"], conflict["morning_id"], False, "seed current", "seed")

        resolved = _seed_base(repo, "resolved3")
        repo.manual_adjust(resolved["cycle_id"], date(2026, 7, 2), resolved["alice_id"], resolved["morning_id"], False, "seed leave conflict", "seed")
        repo.add_requests(
            resolved["cycle_id"],
            [
                Request(
                    employee_id=resolved["alice_id"],
                    request_date=date(2026, 7, 2),
                    request_type="leave",
                    leave_type="年假",
                    raw_value="年假",
                    source="adjust_preview_check",
                )
            ],
        )

        locked = _seed_base(repo, "locked4")
        repo.manual_adjust(locked["cycle_id"], date(2026, 7, 2), locked["alice_id"], locked["morning_id"], True, "seed locked", "seed")

    client = _make_client(db_path)

    normal_preview = client.post(f"/schedule/{normal['cycle_id']}/adjust/preview", json=_apply_body(normal))
    if normal_preview.status_code != 200 or len(normal_preview.json().get("changed_cells", [])) != 2:
        failures.append(f"normal preview failed: {normal_preview.status_code} {normal_preview.text}")
    required_diff_keys = {
        "changed_cells",
        "new_conflicts",
        "resolved_conflicts",
        "unchanged_conflicts",
        "score_before",
        "score_after",
        "score_delta",
        "conflict_delta",
        "fairness_delta",
        "request_satisfaction_delta",
        "rest_debt_delta",
        "warning_text",
    }
    if normal_preview.status_code == 200 and not required_diff_keys.issubset(normal_preview.json()):
        failures.append(f"preview diff missing keys: {normal_preview.json()}")
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        alice_row = repo.get_schedule_row(normal["cycle_id"], date(2026, 7, 2), normal["alice_id"])
        bob_row = repo.get_schedule_row(normal["cycle_id"], date(2026, 7, 2), normal["bob_id"])
        log_rows = [dict(row) for row in repo.list_change_log_rows(normal["cycle_id"])]
    if not alice_row or int(alice_row["shift_id"]) != normal["morning_id"] or bob_row is not None:
        failures.append("preview wrote schedule_detail unexpectedly")
    if len(log_rows) != 1:
        failures.append(f"preview wrote change_log unexpectedly: {log_rows}")
    normal_apply = client.post(f"/schedule/{normal['cycle_id']}/adjust/apply", json=_apply_body(normal))
    if normal_apply.status_code != 200:
        failures.append(f"normal apply failed: {normal_apply.status_code} {normal_apply.text}")

    conflict_preview = client.post(f"/schedule/{conflict['cycle_id']}/adjust/preview", json=_apply_body(conflict, "carol_id"))
    if conflict_preview.status_code != 200 or not conflict_preview.json().get("new_conflicts"):
        failures.append(f"new conflict preview missing: {conflict_preview.status_code} {conflict_preview.text}")

    resolved_preview = client.post(f"/schedule/{resolved['cycle_id']}/adjust/preview", json=_apply_body(resolved))
    if resolved_preview.status_code != 200 or not resolved_preview.json().get("resolved_conflicts"):
        failures.append(f"resolved conflict preview missing: {resolved_preview.status_code} {resolved_preview.text}")

    locked_preview = client.post(f"/schedule/{locked['cycle_id']}/adjust/preview", json=_apply_body(locked))
    if locked_preview.status_code != 409:
        failures.append(f"locked preview was not rejected: {locked_preview.status_code} {locked_preview.text}")
    locked_apply = client.post(f"/schedule/{locked['cycle_id']}/adjust/apply", json=_apply_body(locked))
    if locked_apply.status_code != 409:
        failures.append(f"locked apply was not rejected: {locked_apply.status_code} {locked_apply.text}")

    force_apply = client.post(f"/schedule/{locked['cycle_id']}/adjust/apply", json=_apply_body(locked, force=True))
    if force_apply.status_code != 200:
        failures.append(f"force apply failed: {force_apply.status_code} {force_apply.text}")
    with db.session() as conn:
        rows = [dict(row) for row in ScheduleRepository(conn).list_change_log_rows(locked["cycle_id"])]
    if not any("高风险" in str(row.get("reason") or "") and "force=true" in str(row.get("reason") or "") for row in rows):
        failures.append(f"force apply did not write high risk change log: {rows}")

    if failures:
        for failure in failures:
            print(failure)
        return 1
    print("adjust preview check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
