from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI

from local_scheduler.db import Database
from local_scheduler.services.rule_service import RuleService
from local_scheduler.services.schedule_service import ScheduleService


def register_rest_debt_routes(
    app: FastAPI,
    db: Database,
    jsonable: Callable[[Any], Any],
) -> None:
    @app.get("/rest-debts")
    def rest_debts(
        cycle_id: int | None = None,
        through_cycle_id: int | None = None,
        detail: bool = False,
    ) -> list[dict[str, Any]]:
        if detail:
            return jsonable(ScheduleService(db).rest_debt_detail_rows(through_cycle_id or cycle_id))
        return jsonable(RuleService(db).rest_debt_rows(cycle_id))


def register_schedule_fairness_routes(
    app: FastAPI,
    db: Database,
    jsonable: Callable[[Any], Any],
) -> None:
    @app.get("/schedule/{cycle_id}/scorecard")
    def schedule_scorecard(cycle_id: int) -> dict[str, Any]:
        return jsonable(ScheduleService(db).scorecard(cycle_id))

    @app.post("/schedule/{cycle_id}/fairness-ledger/refresh")
    def refresh_fairness_ledger(cycle_id: int) -> dict[str, Any]:
        return {"rows": jsonable(ScheduleService(db).refresh_fairness_ledger(cycle_id))}

    @app.get("/schedule/{cycle_id}/fairness-ledger")
    def schedule_fairness_ledger(cycle_id: int) -> list[dict[str, Any]]:
        return jsonable(ScheduleService(db).fairness_ledger_rows(cycle_id))

    @app.get("/fairness-ledger/ranking")
    def fairness_ledger_ranking(through_cycle_id: int | None = None, include_inactive: bool = False) -> dict[str, Any]:
        return jsonable(ScheduleService(db).fairness_ranking(through_cycle_id, include_inactive))

    @app.get("/fairness-ledger/employees/{employee_id}")
    def employee_fairness_detail(employee_id: int, through_cycle_id: int | None = None) -> dict[str, Any]:
        return jsonable(ScheduleService(db).employee_fairness_detail(employee_id, through_cycle_id))
