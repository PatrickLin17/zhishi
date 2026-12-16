from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api import create_app
from local_scheduler.db import Database
from local_scheduler.models import Assignment, Request
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


WORK_DIR = ROOT / "tmp" / "local_reschedule"
HOTLINE = "Hotline"
EMAIL = "Email"


def _make_client(db_path: Path) -> TestClient:
    token = "local-reschedule-check"
    return TestClient(create_app(db_path, token=token), headers={"x-scheduler-token": token})


def _seed_master(repo: ScheduleRepository, suffix: str, start: date, days: int = 3) -> dict:
    repo.upsert_position(HOTLINE, default_minimum_staff=0, is_active=True)
    repo.upsert_position(EMAIL, default_minimum_staff=0, is_active=True)
    day_shift = repo.upsert_shift(
        {
            "shift_code": f"D{suffix}",
            "name": f"Day-{suffix}",
            "start_time": "09:00",
            "end_time": "17:00",
            "position_name": HOTLINE,
            "is_work_shift": 1,
        }
    )
    email_shift = repo.upsert_shift(
        {
            "shift_code": f"E{suffix}",
            "name": f"Email-{suffix}",
            "start_time": "09:00",
            "end_time": "17:00",
            "position_name": EMAIL,
            "is_work_shift": 1,
        }
    )
    alice = repo.upsert_employee({"employee_code": f"A{suffix}", "name": f"Alice-{suffix}", "primary_position": HOTLINE, "status": "active"})
    bob = repo.upsert_employee({"employee_code": f"B{suffix}", "name": f"Bob-{suffix}", "primary_position": HOTLINE, "status": "active"})
    carol = repo.upsert_employee({"employee_code": f"C{suffix}", "name": f"Carol-{suffix}", "primary_position": EMAIL, "status": "active"})
    cycle_id = repo.create_cycle(f"局部重排{suffix}", start, start + timedelta(days=days - 1))
    return {
        "cycle_id": cycle_id,
        "day_shift": day_shift,
        "email_shift": email_shift,
        "alice": alice,
        "bob": bob,
        "carol": carol,
        "start": start,
    }


def _body(start: date, positions: list[str] | None = None, include_locked: bool = False, employee_ids: list[int] | None = None) -> dict:
    return {
        "date_range": {"start_date": start.isoformat(), "end_date": start.isoformat()},
        "positions": positions or [],
        "employee_ids": employee_ids or [],
        "include_locked": include_locked,
        "preserve_manual_adjustments": True,
        "objective_mode": "balanced",
    }


class _FakeScoreService:
    def __init__(self, target_employee_id: int) -> None:
        self.target_employee_id = target_employee_id

    def build(self, repo, data, cycle_id: int) -> dict:
        rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        has_target = any(int(row.get("employee_id") or 0) == self.target_employee_id and row.get("shift_id") is not None for row in rows)
        return {"overall_score": 80 if has_target else 90}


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
        main_ids = _seed_master(repo, "main", date(2026, 7, 1), 3)
        target_day = main_ids["start"] + timedelta(days=1)
        for offset in range(3):
            repo.upsert_demand(main_ids["cycle_id"], main_ids["start"] + timedelta(days=offset), main_ids["day_shift"], HOTLINE, 1)
        repo.upsert_demand(main_ids["cycle_id"], target_day, main_ids["email_shift"], EMAIL, 1)
        repo.replace_auto_schedule(
            main_ids["cycle_id"],
            [
                Assignment(date=main_ids["start"] + timedelta(days=offset), employee_id=main_ids["alice"], shift_id=main_ids["day_shift"], position_name=HOTLINE)
                for offset in range(3)
            ]
            + [Assignment(date=target_day, employee_id=main_ids["carol"], shift_id=main_ids["email_shift"], position_name=EMAIL)],
            [],
        )
        repo.add_requests(
            main_ids["cycle_id"],
            [Request(employee_id=main_ids["alice"], request_date=target_day, request_type="leave", leave_type="年假", raw_value="年假")],
        )

        locked_ids = _seed_master(repo, "lock", date(2026, 8, 1), 1)
        repo.upsert_demand(locked_ids["cycle_id"], locked_ids["start"], locked_ids["day_shift"], HOTLINE, 1)
        repo.replace_auto_schedule(
            locked_ids["cycle_id"],
            [Assignment(date=locked_ids["start"], employee_id=locked_ids["alice"], shift_id=locked_ids["day_shift"], position_name=HOTLINE)],
            [],
        )
        repo.set_assignment_lock(locked_ids["cycle_id"], locked_ids["start"], locked_ids["alice"], True, "固定班次")

        score_ids = _seed_master(repo, "score", date(2026, 9, 1), 1)
        repo.upsert_demand(score_ids["cycle_id"], score_ids["start"], score_ids["day_shift"], HOTLINE, 1)
        repo.replace_auto_schedule(
            score_ids["cycle_id"],
            [Assignment(date=score_ids["start"], employee_id=score_ids["alice"], shift_id=score_ids["day_shift"], position_name=HOTLINE)],
            [],
        )
        repo.add_requests(
            score_ids["cycle_id"],
            [Request(employee_id=score_ids["alice"], request_date=score_ids["start"], request_type="leave", leave_type="事假", raw_value="事假")],
        )

    client = _make_client(db_path)
    target_day = main_ids["start"] + timedelta(days=1)
    main_employees = [main_ids["alice"], main_ids["bob"], main_ids["carol"]]
    preview = client.post(f"/schedule/{main_ids['cycle_id']}/local-reschedule/preview", json=_body(target_day, [HOTLINE], employee_ids=main_employees))
    if preview.status_code != 200:
        failures.append(f"local preview failed: {preview.status_code} {preview.text}")
    else:
        payload = preview.json()
        changed = payload.get("changed_cells", [])
        changed_dates = {row.get("date") for row in changed}
        if changed_dates != {target_day.isoformat()}:
            failures.append(f"single-day preview changed outside target day: {changed}")
        if any(row.get("employee_id") == main_ids["carol"] or row.get("old_position_name") == EMAIL or row.get("new_position_name") == EMAIL for row in changed):
            failures.append(f"single-position preview touched Email row: {changed}")
        if len(payload.get("conflicts_after", [])) >= len(payload.get("conflicts_before", [])):
            failures.append(f"conflict count did not decrease: {payload.get('conflicts_before')} -> {payload.get('conflicts_after')}")
        conflict_delta = payload.get("conflict_delta") or {}
        if conflict_delta.get("total") is None or conflict_delta.get("error") is None or conflict_delta.get("warning") is None:
            failures.append(f"local preview missing conflict_delta: {payload}")
        if not payload.get("recommended_apply"):
            failures.append(f"conflict-reducing local preview was not recommended: {payload}")
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        alice_row = repo.get_schedule_row(main_ids["cycle_id"], target_day, main_ids["alice"])
        bob_row = repo.get_schedule_row(main_ids["cycle_id"], target_day, main_ids["bob"])
    if not alice_row or int(alice_row["shift_id"]) != main_ids["day_shift"] or bob_row is not None:
        failures.append("preview wrote schedule_detail unexpectedly")

    apply_result = client.post(f"/schedule/{main_ids['cycle_id']}/local-reschedule/apply", json=_body(target_day, [HOTLINE], employee_ids=main_employees))
    if apply_result.status_code != 200 or not apply_result.json().get("applied"):
        failures.append(f"local apply failed: {apply_result.status_code} {apply_result.text}")
    with db.session() as conn:
        repo = ScheduleRepository(conn)
        alice_row = repo.get_schedule_row(main_ids["cycle_id"], target_day, main_ids["alice"])
        bob_row = repo.get_schedule_row(main_ids["cycle_id"], target_day, main_ids["bob"])
        carol_row = repo.get_schedule_row(main_ids["cycle_id"], target_day, main_ids["carol"])
    if alice_row is not None or not bob_row or int(bob_row["shift_id"]) != main_ids["day_shift"]:
        failures.append("apply did not replace the conflicted Hotline cell with Bob")
    if not carol_row or int(carol_row["shift_id"]) != main_ids["email_shift"]:
        failures.append("single-position local apply changed the Email assignment")

    locked_employees = [locked_ids["alice"], locked_ids["bob"], locked_ids["carol"]]
    locked_preview = client.post(f"/schedule/{locked_ids['cycle_id']}/local-reschedule/preview", json=_body(locked_ids["start"], [HOTLINE], include_locked=True, employee_ids=locked_employees))
    if locked_preview.status_code != 200:
        failures.append(f"locked preview failed: {locked_preview.status_code} {locked_preview.text}")
    else:
        payload = locked_preview.json()
        if any(row.get("employee_id") == locked_ids["alice"] for row in payload.get("changed_cells", [])):
            failures.append(f"locked cell was changed in preview: {payload.get('changed_cells')}")
        if not any(row.get("employee_id") == locked_ids["alice"] and row.get("unchanged_reason") == "locked" for row in payload.get("unchanged_cells", [])):
            failures.append(f"locked cell missing from unchanged_cells: {payload.get('unchanged_cells')}")

    service = ScheduleService(db)
    service.score_service = _FakeScoreService(score_ids["bob"])
    score_preview = service.local_reschedule_preview(score_ids["cycle_id"], _body(score_ids["start"], [HOTLINE], employee_ids=[score_ids["alice"], score_ids["bob"], score_ids["carol"]]))
    if score_preview["score_after"] >= score_preview["score_before"] or score_preview["recommended_apply"]:
        failures.append(f"score-drop preview should not be recommended: {score_preview}")

    if failures:
        for failure in failures:
            print(failure)
        return 1
    print("local reschedule check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
