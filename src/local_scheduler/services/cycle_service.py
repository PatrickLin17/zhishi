from __future__ import annotations

from datetime import date

from local_scheduler.db import Database
from local_scheduler.models import Cycle
from local_scheduler.repositories import AppRepository, ScheduleRepository


class CycleService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def create_cycle(self, name: str, start_date: date, end_date: date) -> int:
        if end_date < start_date:
            raise ValueError("结束日期不能早于开始日期。")
        with self.db.session() as conn:
            cycle_id = ScheduleRepository(conn).create_cycle(name, start_date, end_date)
            AppRepository(conn).set_config("last_cycle_id", str(cycle_id))
            return cycle_id

    def list_cycles(self) -> list[Cycle]:
        with self.db.session() as conn:
            return ScheduleRepository(conn).list_cycles()

    def last_cycle_id(self) -> int | None:
        with self.db.session() as conn:
            value = AppRepository(conn).get_config("last_cycle_id")
            return int(value) if value and value.isdigit() else None
