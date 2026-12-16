from __future__ import annotations

from pathlib import Path

from local_scheduler.db import Database
from local_scheduler.importers import ExcelTemplateProfile, ExistingExcelTemplateParser
from local_scheduler.models import Request
from local_scheduler.repositories import ExcelTemplateRepository, ScheduleRepository


class ExcelTemplateService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.parser = ExistingExcelTemplateParser()

    def list_profiles(self, kind: str | None = None) -> list[ExcelTemplateProfile]:
        with self.db.session() as conn:
            return ExcelTemplateRepository(conn).list_profiles(kind)

    def save_profile(self, profile: ExcelTemplateProfile) -> int:
        with self.db.session() as conn:
            return ExcelTemplateRepository(conn).save_profile(profile)

    def parse_request_collection(
        self,
        path: Path | str,
        profile_id: int | None,
        cycle_id: int,
    ) -> tuple[list[dict], list[Request], list[str]]:
        with self.db.session() as conn:
            template_repo = ExcelTemplateRepository(conn)
            schedule_repo = ScheduleRepository(conn)
            cycle = schedule_repo.get_cycle(cycle_id)
            profile = template_repo.get_profile(profile_id, "request_collection")
            parsed = self.parser.parse_request_collection(
                path,
                profile,
                cycle.start_date,
                cycle.end_date,
                schedule_repo.employee_name_to_id(),
                schedule_repo.shift_name_to_id(),
            )
            return parsed.rows, parsed.requests, parsed.warnings

    def parse_schedule_workbook(
        self,
        path: Path | str,
        profile_id: int | None,
        cycle_id: int,
    ) -> tuple[list[dict], list[Request], list[str]]:
        with self.db.session() as conn:
            template_repo = ExcelTemplateRepository(conn)
            schedule_repo = ScheduleRepository(conn)
            cycle = schedule_repo.get_cycle(cycle_id)
            profile = template_repo.get_profile(profile_id, "schedule_workbook")
            parsed = self.parser.parse_schedule_workbook(
                path,
                profile,
                cycle.start_date,
                cycle.end_date,
                schedule_repo.employee_name_to_id(),
                schedule_repo.shift_name_to_id(),
            )
            return parsed.adjustment_rows, parsed.requests, parsed.warnings
