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


WORK_DIR = ROOT / "tmp" / "leave_impact"
HOTLINE = "Hotline"
BILLING = "Billing"


def _item(payload: dict, name: str, day: str) -> dict:
    for item in payload.get("items", []):
        if item.get("employee_name") == name and item.get("date") == day:
            return item
    raise AssertionError(f"missing {name} on {day}: {payload}")


def main() -> int:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    db_path = WORK_DIR / "scheduler.db"
    if db_path.exists():
        db_path.unlink()

    db = Database(db_path)
    db.initialize()
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        cycle_id = repo.create_cycle("leave-impact", date(2026, 7, 1), date(2026, 7, 5))
        repo.upsert_position(HOTLINE, default_minimum_staff=0, is_active=True)
        repo.upsert_position(BILLING, default_minimum_staff=0, is_active=True)
        shift_id = repo.upsert_shift(
            {
                "shift_code": "M",
                "name": "Morning",
                "start_time": "08:00",
                "end_time": "16:00",
                "position_name": f"{HOTLINE}、{BILLING}",
                "is_work_shift": 1,
            }
        )
        direct_id = repo.upsert_employee({"employee_code": "E1", "name": "Direct", "primary_position": HOTLINE, "status": "active"})
        absent_direct_id = repo.upsert_employee({"employee_code": "E2", "name": "Absent direct", "primary_position": HOTLINE, "status": "active"})
        absent_chain_id = repo.upsert_employee({"employee_code": "E3", "name": "Absent chain", "primary_position": HOTLINE, "status": "active"})
        absent_locked_id = repo.upsert_employee({"employee_code": "E4", "name": "Absent locked", "primary_position": HOTLINE, "status": "active"})
        absent_none_id = repo.upsert_employee({"employee_code": "E8", "name": "Absent none", "primary_position": HOTLINE, "status": "active"})
        chain_id = repo.upsert_employee({"employee_code": "E5", "name": "Chain", "primary_position": HOTLINE, "status": "active"})
        support_id = repo.upsert_employee({"employee_code": "E6", "name": "Support", "primary_position": BILLING, "status": "active"})
        billing_id = repo.upsert_employee({"employee_code": "E7", "name": "Billing cover", "primary_position": BILLING, "status": "active"})
        repo.set_backup_capabilities(support_id, [HOTLINE])

        for day in (date(2026, 7, 2), date(2026, 7, 3), date(2026, 7, 4), date(2026, 7, 5)):
            repo.upsert_demand(cycle_id, day, shift_id, HOTLINE, 2, None, "manual")
            repo.upsert_demand(cycle_id, day, shift_id, BILLING, 1, None, "manual")
        repo.manual_adjust(cycle_id, date(2026, 7, 2), absent_direct_id, shift_id, False, "seed", "leave-impact")
        repo.manual_adjust(cycle_id, date(2026, 7, 2), chain_id, shift_id, False, "seed", "leave-impact")
        repo.manual_adjust(cycle_id, date(2026, 7, 2), support_id, shift_id, False, "seed", "leave-impact")
        repo.manual_adjust(cycle_id, date(2026, 7, 2), billing_id, shift_id, False, "seed", "leave-impact")
        repo.manual_adjust(cycle_id, date(2026, 7, 3), absent_chain_id, shift_id, False, "seed", "leave-impact")
        repo.manual_adjust(cycle_id, date(2026, 7, 3), chain_id, shift_id, False, "seed", "leave-impact")
        repo.manual_adjust(cycle_id, date(2026, 7, 4), absent_locked_id, shift_id, True, "seed locked", "leave-impact")
        repo.manual_adjust(cycle_id, date(2026, 7, 4), chain_id, shift_id, False, "seed", "leave-impact")
        repo.manual_adjust(cycle_id, date(2026, 7, 5), absent_none_id, shift_id, False, "seed", "leave-impact")
        repo.add_requests(
            cycle_id,
            [
                Request(absent_direct_id, date(2026, 7, 2), "leave", leave_type="年假", raw_value="年假"),
                Request(absent_direct_id, date(2026, 7, 3), "leave", leave_type="年假", raw_value="年假"),
                Request(absent_chain_id, date(2026, 7, 3), "leave", leave_type="病假", raw_value="病假"),
                Request(direct_id, date(2026, 7, 3), "leave", leave_type="事假", raw_value="事假"),
                Request(absent_locked_id, date(2026, 7, 3), "leave", leave_type="事假", raw_value="事假"),
                Request(absent_none_id, date(2026, 7, 3), "leave", leave_type="年假", raw_value="年假"),
                Request(support_id, date(2026, 7, 3), "leave", leave_type="培训", raw_value="培训"),
                Request(billing_id, date(2026, 7, 3), "leave", leave_type="事假", raw_value="事假"),
                Request(absent_locked_id, date(2026, 7, 4), "leave", leave_type="丧假", raw_value="丧假"),
                Request(absent_none_id, date(2026, 7, 5), "leave", leave_type="年假", raw_value="年假"),
                Request(direct_id, date(2026, 7, 5), "leave", leave_type="事假", raw_value="事假"),
                Request(absent_direct_id, date(2026, 7, 5), "leave", leave_type="年假", raw_value="年假"),
                Request(absent_chain_id, date(2026, 7, 5), "leave", leave_type="病假", raw_value="病假"),
                Request(absent_locked_id, date(2026, 7, 5), "leave", leave_type="事假", raw_value="事假"),
                Request(chain_id, date(2026, 7, 5), "leave", leave_type="事假", raw_value="事假"),
                Request(support_id, date(2026, 7, 5), "leave", leave_type="培训", raw_value="培训"),
                Request(billing_id, date(2026, 7, 5), "leave", leave_type="事假", raw_value="事假"),
            ],
            clear_source="leave-impact",
        )

    token = "leave-impact"
    client = TestClient(create_app(db_path, token=token), headers={"x-scheduler-token": token})
    response = client.get(f"/schedule/{cycle_id}/leave-impact?as_of_date=2026-07-02")
    if response.status_code != 200:
        print(f"leave impact API failed: {response.status_code} {response.text}")
        return 1
    payload = response.json()
    failures: list[str] = []
    direct = _item(payload, "Absent direct", "2026-07-02")
    chain = _item(payload, "Absent chain", "2026-07-03")
    locked = _item(payload, "Absent locked", "2026-07-04")
    none = _item(payload, "Absent none", "2026-07-05")
    if direct.get("action_kind") != "direct" or not direct.get("direct_candidates"):
        failures.append(f"direct replacement was not surfaced: {direct}")
    if direct.get("gap_after_leave") != 1:
        failures.append(f"expected direct leave gap 1, got {direct.get('gap_after_leave')}")
    if chain.get("action_kind") != "chain" or not chain.get("chain_candidates"):
        failures.append(f"chain adjustment was not surfaced: {chain}")
    if locked.get("action_kind") != "locked_conflict" or not locked.get("locked_conflict"):
        failures.append(f"locked leave was not preserved: {locked}")
    if none.get("action_kind") != "no_candidate" or none.get("direct_candidates") or none.get("chain_candidates"):
        failures.append(f"no-candidate result was not explained correctly: {none}")
    if not payload.get("support_suggestions"):
        failures.append(f"flexible support suggestion was not surfaced: {payload}")
    if any(item.get("action_kind") == "no_candidate" and item.get("direct_candidates") for item in payload.get("items", [])):
        failures.append(f"no-candidate result unexpectedly carried direct candidates: {payload}")

    with db.session() as conn:
        row = conn.execute("SELECT COUNT(*) AS count FROM schedule_detail WHERE cycle_id = ?", (cycle_id,)).fetchone()
        if int(row["count"]) != 9:
            failures.append("read-only leave impact endpoint changed schedule rows")

    if failures:
        for failure in failures:
            print(failure)
        return 1
    print("leave impact check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
