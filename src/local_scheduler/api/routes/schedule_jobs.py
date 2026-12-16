from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException

from local_scheduler.services.schedule_job_service import (
    ScheduleJobAlreadyRunningError,
    ScheduleJobNotFoundError,
    ScheduleJobService,
)


def register_schedule_job_routes(
    app: FastAPI,
    schedule_jobs: ScheduleJobService,
    jsonable: Callable[[Any], Any],
) -> None:
    @app.post("/schedule/{cycle_id}/jobs", status_code=202)
    def start_schedule_job(cycle_id: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        try:
            return jsonable(
                schedule_jobs.start_job(
                    cycle_id,
                    body.get("performance_profile"),
                    body.get("staffing_strategy"),
                    body.get("position_scope") if "position_scope" in body else None,
                )
            )
        except ScheduleJobAlreadyRunningError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/schedule/{cycle_id}/jobs")
    def list_schedule_jobs(cycle_id: int) -> list[dict[str, Any]]:
        return jsonable(schedule_jobs.list_jobs(cycle_id))

    @app.get("/schedule/{cycle_id}/jobs/{job_id}")
    def get_schedule_job(cycle_id: int, job_id: str) -> dict[str, Any]:
        try:
            job = schedule_jobs.get_job(job_id)
        except ScheduleJobNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if int(job["cycle_id"]) != cycle_id:
            raise HTTPException(status_code=404, detail="找不到该周期的自动排班任务。")
        return jsonable(job)

    @app.post("/schedule/{cycle_id}/jobs/{job_id}/cancel")
    def cancel_schedule_job(cycle_id: int, job_id: str) -> dict[str, Any]:
        try:
            job = schedule_jobs.cancel_job(job_id)
        except ScheduleJobNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if int(job["cycle_id"]) != cycle_id:
            raise HTTPException(status_code=404, detail="找不到该周期的自动排班任务。")
        return jsonable(job)
