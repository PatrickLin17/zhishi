from __future__ import annotations

from datetime import date

from local_scheduler.repositories import ScheduleRepository


class _PreviewScheduleRepository:
    def __init__(
        self,
        base: ScheduleRepository,
        schedule_rows: list[dict],
        conflict_rows: list[dict] | None = None,
        rest_debt_rows: list[dict] | None = None,
        fairness_ledger_rows: list[dict] | None = None,
    ) -> None:
        self.base = base
        self.schedule_rows = schedule_rows
        self.conflict_rows = conflict_rows if conflict_rows is not None else []
        self.rest_debt_rows = rest_debt_rows if rest_debt_rows is not None else []
        self.fairness_ledger_rows = fairness_ledger_rows if fairness_ledger_rows is not None else []

    def __getattr__(self, name: str):
        return getattr(self.base, name)

    def list_schedule_rows(self, cycle_id: int) -> list[dict]:
        return [dict(row) for row in self.schedule_rows]

    def list_conflict_rows(self, cycle_id: int) -> list[dict]:
        return [dict(row) for row in self.conflict_rows]

    def list_rest_debt_rows(self, cycle_id: int | None = None) -> list[dict]:
        return [dict(row) for row in self.rest_debt_rows]

    def open_rest_debt_detail_counts(self, through_cycle_id: int) -> dict[int, int]:
        counts: dict[int, int] = {}
        for row in self.rest_debt_rows:
            employee_id = int(row["employee_id"])
            remaining = max(0, int(row.get("owed_rest_days") or 0) - int(row.get("used_comp_rest_days") or 0))
            if remaining:
                counts[employee_id] = counts.get(employee_id, 0) + remaining
        return counts

    def list_fairness_ledger_rows(
        self,
        cycle_id: int | None = None,
        through_cycle_id: int | None = None,
        include_inactive: bool = True,
    ) -> list[dict]:
        if through_cycle_id is not None:
            return []
        return [dict(row) for row in self.fairness_ledger_rows]

    def locked_assignments(self, cycle_id: int):
        from local_scheduler.models import LockedAssignment

        result = []
        for row in self.schedule_rows:
            if not int(row.get("is_locked") or 0) or row.get("shift_id") is None:
                continue
            result.append(
                LockedAssignment(
                    date=date.fromisoformat(str(row["schedule_date"])),
                    employee_id=int(row["employee_id"]),
                    shift_id=int(row["shift_id"]),
                    position_name=str(row.get("position_name") or ""),
                )
            )
        return result
