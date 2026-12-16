from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api import create_app
from local_scheduler.db import Database
from local_scheduler.repositories import ScheduleRepository


WORK_DIR = ROOT / "tmp" / "candidate_recommendation"
POSITION = "Hotline"


def _candidate_by_name(payload: dict, name: str) -> dict:
    for candidate in payload.get("candidates", []):
        if candidate.get("employee_name") == name:
            return candidate
    raise AssertionError(f"missing candidate {name}: {payload}")


def main() -> int:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()

    db = Database(db_path)
    db.initialize()
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        cycle_id = repo.create_cycle("candidate-check", date(2026, 7, 1), date(2026, 7, 8))
        repo.upsert_position(POSITION, default_minimum_staff=0, is_active=True)
        morning_id = repo.upsert_shift(
            {
                "shift_code": "M",
                "name": "Morning",
                "start_time": "08:00",
                "end_time": "16:00",
                "position_name": POSITION,
                "is_work_shift": 1,
            }
        )
        night_id = repo.upsert_shift(
            {
                "shift_code": "N",
                "name": "Night",
                "start_time": "22:00",
                "end_time": "02:00",
                "is_night": 1,
                "position_name": POSITION,
                "is_work_shift": 1,
            }
        )
        recommended_id = repo.upsert_employee({"employee_code": "E1", "name": "Recommended", "primary_position": POSITION, "status": "active"})
        possible_id = repo.upsert_employee({"employee_code": "E2", "name": "Possible", "primary_position": "Billing", "status": "active"})
        risky_id = repo.upsert_employee({"employee_code": "E3", "name": "Risky", "primary_position": POSITION, "status": "active"})
        unavailable_id = repo.upsert_employee({"employee_code": "E4", "name": "Unavailable", "primary_position": POSITION, "status": "inactive"})
        repo.set_backup_capabilities(possible_id, [POSITION])
        repo.upsert_demand(cycle_id, date(2026, 7, 2), morning_id, POSITION, 1, None, "manual")
        repo.manual_adjust(cycle_id, date(2026, 7, 1), risky_id, night_id, False, "制造班次间隔风险", "candidate-check")

        # Keep the variables referenced so accidental fixture edits are obvious.
        assert recommended_id and possible_id and risky_id and unavailable_id

    token = "candidate-check"
    client = TestClient(create_app(db_path, token=token), headers={"x-scheduler-token": token})
    response = client.post(
        f"/schedule/{cycle_id}/candidates",
        json={
            "date": "2026-07-02",
            "position_name": POSITION,
            "shift_id": morning_id,
            "respect_locked": True,
        },
    )
    if response.status_code != 200:
        print(f"candidate API failed: {response.status_code} {response.text}")
        return 1

    payload = response.json()
    expected = {
        "Recommended": "recommended",
        "Possible": "possible",
        "Risky": "risky",
        "Unavailable": "unavailable",
    }
    failures: list[str] = []
    for name, status in expected.items():
        candidate = _candidate_by_name(payload, name)
        if candidate.get("candidate_status") != status:
            failures.append(f"{name} expected {status}, got {candidate}")

    possible = _candidate_by_name(payload, "Possible")
    if not possible.get("backup_required") or possible.get("backup_penalty", 0) <= 0:
        failures.append(f"possible candidate did not carry backup penalty: {possible}")

    risky = _candidate_by_name(payload, "Risky")
    if not risky.get("would_create_conflicts"):
        failures.append(f"risky candidate did not report conflicts: {risky}")

    recommended = _candidate_by_name(payload, "Recommended")
    if not recommended.get("would_resolve_conflicts"):
        failures.append(f"recommended candidate did not report resolution impact: {recommended}")

    if failures:
        for failure in failures:
            print(failure)
        return 1

    print("candidate recommendation check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
