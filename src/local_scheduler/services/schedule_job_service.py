from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from local_scheduler.db import Database
from local_scheduler.paths import runtime_root, state_root
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.runtime_io import (
    iso_time as _time_text,
    parse_iso_time as _parse_time,
    read_json_object,
    utc_now as _now,
)
from local_scheduler.services.schedule_service import BaseVersionChangedError, ScheduleService


ACTIVE_STATUSES = {"queued", "running", "cancelling"}
SUCCESS_STATUSES = {"optimal", "feasible"}
BACKGROUND_SOLVE_MAX_SECONDS = 300

DEFAULT_PERFORMANCE_PROFILE = "balanced"
PERFORMANCE_PROFILES = {
    "quiet": {
        "label": "安静后台",
        "windows_priority": "idle",
    },
    "balanced": {
        "label": "平衡运行",
        "windows_priority": "below_normal",
    },
    "priority": {
        "label": "优先完成",
        "windows_priority": "normal",
    },
}


class ScheduleJobNotFoundError(ValueError):
    pass


class ScheduleJobAlreadyRunningError(ValueError):
    def __init__(self, job: dict) -> None:
        super().__init__("当前已有自动排班任务在运行，请先查看或取消该任务。")
        self.job = job


def normalize_performance_profile(value: object | None) -> str:
    profile = str(value or DEFAULT_PERFORMANCE_PROFILE).strip().lower()
    if profile not in PERFORMANCE_PROFILES:
        raise ValueError("运行方式仅支持安静后台、平衡运行或优先完成。")
    return profile


class ScheduleJobService:
    """Owns one local worker process and the durable state visible to the UI."""

    def __init__(self, db: Database, poll_interval_seconds: float = 0.5) -> None:
        self.db = db
        self.poll_interval_seconds = poll_interval_seconds
        self._workers: dict[str, subprocess.Popen] = {}
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self.recover_interrupted_jobs()
        self._start_monitor()

    def recover_interrupted_jobs(self) -> int:
        with self.db.session() as conn:
            return ScheduleRepository(conn).interrupt_active_schedule_jobs(
                "本地排班服务已重启，未完成任务不会写入班表。"
            )

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            for process in list(self._workers.values()):
                if process.poll() is None:
                    process.terminate()
            self._workers.clear()
            with self.db.session() as conn:
                ScheduleRepository(conn).interrupt_active_schedule_jobs(
                    "本地排班服务已关闭，未完成任务不会写入班表。"
                )

    def start_job(
        self,
        cycle_id: int,
        performance_profile: str = DEFAULT_PERFORMANCE_PROFILE,
        staffing_strategy: object | None = None,
        position_scope: object | None = None,
    ) -> dict:
        profile = normalize_performance_profile(performance_profile)
        job_id = uuid.uuid4().hex
        started_at = _now()
        with self._lock:
            try:
                with self.db.session() as conn:
                    repo = ScheduleRepository(conn)
                    repo.get_cycle(cycle_id)
                    active = repo.active_schedule_job()
                    if active:
                        raise ScheduleJobAlreadyRunningError(self._present(active))
                    service = ScheduleService(self.db)
                    scope_snapshot = service.position_scope_snapshot(repo, position_scope)
                    baseline = service._ensure_baseline_version(repo, cycle_id)
                    base_version_id = int(baseline["version_id"]) if baseline else None
                    write_guard = service._current_write_guard(repo, cycle_id)
                    policy_snapshot = service.staffing_policy_snapshot(repo, staffing_strategy)
                    job = repo.create_schedule_job(
                        job_id,
                        cycle_id,
                        base_version_id,
                        profile,
                        position_scope=scope_snapshot["position_scope"],
                        backup_mode=scope_snapshot["backup_mode"],
                        write_guard=write_guard,
                    )
            except sqlite3.IntegrityError as exc:
                with self.db.session() as conn:
                    active = ScheduleRepository(conn).active_schedule_job()
                if active:
                    raise ScheduleJobAlreadyRunningError(self._present(active)) from exc
                raise

            result_path, progress_path = self._job_paths(job_id)
            policy_path = self._policy_path(job_id)
            try:
                policy_path.parent.mkdir(parents=True, exist_ok=True)
                policy_path.write_text(
                    json.dumps(
                        {**policy_snapshot, **scope_snapshot},
                        ensure_ascii=False,
                        default=str,
                    ),
                    encoding="utf-8",
                )
                worker_env = dict(os.environ)
                source_root = runtime_root() / "src"
                worker_env["PYTHONPATH"] = str(source_root) + (os.pathsep + worker_env["PYTHONPATH"] if worker_env.get("PYTHONPATH") else "")
                worker_env["LOCAL_SCHEDULER_POLICY_SNAPSHOT_PATH"] = str(policy_path)
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "local_scheduler.auto_schedule_runner",
                        str(self.db.path),
                        str(cycle_id),
                        str(result_path),
                        str(progress_path),
                        profile,
                    ],
                    cwd=str(runtime_root()),
                    env=worker_env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    **self._subprocess_options(profile),
                )
            except Exception as exc:
                with self.db.session() as conn:
                    job = ScheduleRepository(conn).update_schedule_job(
                        job_id,
                        status="failed",
                        active_slot=None,
                        phase="启动失败",
                        message="无法启动本机求解进程，班表未改动。",
                        result_json=json.dumps(
                            self._terminal_result("failed", "无法启动本机求解进程，班表未改动。", "launch_failed"),
                            ensure_ascii=False,
                        ),
                        error_message=str(exc),
                        finished_at=_time_text(_now()),
                    )
                return self._present(job or {})
            self._workers[job_id] = process
            with self.db.session() as conn:
                job = ScheduleRepository(conn).update_schedule_job(
                    job_id,
                    status="running",
                    process_id=process.pid,
                    started_at=_time_text(started_at),
                    phase="读取数据",
                    message="正在读取排班输入。",
                )
            return self._present(job or {})

    def get_job(self, job_id: str) -> dict:
        with self._lock:
            job = self._refresh_job_locked(job_id)
            if job is None or job.get("job_kind") != "auto_schedule":
                raise ScheduleJobNotFoundError("找不到自动排班任务。")
            return self._present(job)

    def list_jobs(self, cycle_id: int) -> list[dict]:
        with self._lock:
            with self.db.session() as conn:
                active = ScheduleRepository(conn).active_schedule_job()
            if active:
                self._refresh_job_locked(str(active["job_id"]))
            with self.db.session() as conn:
                rows = ScheduleRepository(conn).list_schedule_jobs(cycle_id)
            return [self._present(row) for row in rows]

    def cancel_job(self, job_id: str) -> dict:
        with self._lock:
            job = self._refresh_job_locked(job_id)
            if job is None or job.get("job_kind") != "auto_schedule":
                raise ScheduleJobNotFoundError("找不到自动排班任务。")
            if job["status"] not in ACTIVE_STATUSES:
                return self._present(job)
            process = self._workers.get(job_id)
            if process is None or process.poll() is not None:
                with self.db.session() as conn:
                    job = ScheduleRepository(conn).update_schedule_job(
                        job_id,
                        status="cancelled",
                        active_slot=None,
                        phase="已取消",
                        message="已取消；后台结果不会写入班表。",
                        result_json=json.dumps(
                            self._terminal_result("cancelled", "已取消；后台结果不会写入班表。"),
                            ensure_ascii=False,
                        ),
                        finished_at=_time_text(_now()),
                    )
                return self._present(job or {})
            process.terminate()
            with self.db.session() as conn:
                job = ScheduleRepository(conn).update_schedule_job(
                    job_id,
                    status="cancelling",
                    phase="正在取消",
                    message="正在停止求解；结果不会写入班表。",
                )
            return self._present(job or {})

    def _start_monitor(self) -> None:
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop,
            name="schedule-job-monitor",
            daemon=True,
        )
        self._monitor_thread.start()

    def _monitor_loop(self) -> None:
        while not self._stop_event.wait(self.poll_interval_seconds):
            try:
                with self._lock:
                    with self.db.session() as conn:
                        active = ScheduleRepository(conn).active_schedule_job()
                    if active:
                        self._refresh_job_locked(str(active["job_id"]))
            except Exception:
                # The next polling cycle will retry; job rows retain the safe
                # active state until a terminal transition succeeds.
                continue

    def _refresh_job_locked(self, job_id: str) -> dict | None:
        with self.db.session() as conn:
            job = ScheduleRepository(conn).get_schedule_job(job_id)
        if job is None or job["status"] not in ACTIVE_STATUSES:
            return job
        process = self._workers.get(job_id)
        if process is None:
            return job
        progress = read_json_object(self._job_paths(job_id)[1])
        if progress:
            with self.db.session() as conn:
                updated = ScheduleRepository(conn).update_schedule_job(
                    job_id,
                    progress_percent=max(0, min(80, int(progress.get("percent") or 0))),
                    phase=str(progress.get("phase") or "求解中"),
                    message=str(progress.get("message") or "正在求解。"),
                )
            job = updated or job
        if process.poll() is None:
            return job

        self._workers.pop(job_id, None)
        if job["status"] == "cancelling":
            return self._finish_without_apply(
                job_id,
                "cancelled",
                "已取消",
                "已取消；后台结果不会写入班表。",
            )
        result_payload = read_json_object(self._job_paths(job_id)[0])
        if process.returncode != 0 or not result_payload.get("ok"):
            error = str(result_payload.get("error") or "本机求解进程未能完成。")
            return self._finish_without_apply(
                job_id,
                "failed",
                "计算失败",
                "计算失败，班表未改动。",
                error,
            )
        solve_result = result_payload.get("result") or {}
        if str(solve_result.get("status") or "") not in SUCCESS_STATUSES:
            summary = str(solve_result.get("summary") or "未找到可行方案。")
            phase, message = self._solver_terminal_presentation(solve_result, summary)
            return self._finish_without_apply(
                job_id,
                "failed",
                phase,
                message,
                result=self._solver_result_metadata(solve_result),
            )

        with self.db.session() as conn:
            ScheduleRepository(conn).update_schedule_job(
                job_id,
                progress_percent=82,
                phase="写入与校验",
                message="正在校验、生成评分卡和版本。",
            )
        try:
            result_payload.update(
                {
                    "position_scope": list(job.get("position_scope") or []),
                    "backup_mode": job.get("backup_mode"),
                }
            )
            result = ScheduleService(self.db).apply_background_auto_schedule_result(
                int(job["cycle_id"]),
                result_payload,
                job.get("base_version_id"),
                job.get("write_guard"),
            )
        except BaseVersionChangedError as exc:
            return self._finish_without_apply(
                job_id,
                "stale",
                "基础版本已变化",
                str(exc),
            )
        except Exception as exc:
            return self._finish_without_apply(
                job_id,
                "failed",
                "写入失败",
                "结果未写入班表。",
                str(exc),
            )
        with self.db.session() as conn:
            finished = ScheduleRepository(conn).update_schedule_job(
                job_id,
                status="succeeded",
                active_slot=None,
                progress_percent=100,
                phase="已完成",
                message=result.summary or "自动排班已完成。",
                result_json=json.dumps(
                    {
                        **self._solver_result_metadata(ScheduleService.solve_result_to_payload(result)),
                        "scorecard": result.scorecard,
                    },
                    ensure_ascii=False,
                    default=str,
                ),
                finished_at=_time_text(_now()),
            )
        return finished

    def _finish_without_apply(
        self,
        job_id: str,
        status: str,
        phase: str,
        message: str,
        error_message: str = "",
        result: dict | None = None,
    ) -> dict | None:
        terminal_result = self._terminal_result(status, message)
        if result:
            terminal_result.update(result)
        with self.db.session() as conn:
            return ScheduleRepository(conn).update_schedule_job(
                job_id,
                status=status,
                active_slot=None,
                phase=phase,
                message=message,
                error_message=error_message,
                result_json=json.dumps(terminal_result, ensure_ascii=False, default=str),
                finished_at=_time_text(_now()),
            )

    @staticmethod
    def _terminal_result(status: str, summary: str, termination_reason: str | None = None) -> dict:
        return {
            "termination_reason": termination_reason or status,
            "summary": summary,
        }

    @staticmethod
    def _solver_result_metadata(solve_result: dict) -> dict:
        solver_status = str(solve_result.get("status") or "unknown")
        raw_model_statistics = solve_result.get("model_statistics") or {}
        return {
            "solver_status": solver_status,
            "termination_reason": str(solve_result.get("termination_reason") or solver_status),
            "summary": str(solve_result.get("summary") or ""),
            "engine": str(solve_result.get("engine") or ""),
            "elapsed_seconds": solve_result.get("elapsed_seconds"),
            "objective_value": solve_result.get("objective_value"),
            "best_objective_bound": solve_result.get("best_objective_bound"),
            "objective_gap": solve_result.get("objective_gap"),
            "model_statistics": dict(raw_model_statistics) if isinstance(raw_model_statistics, dict) else {},
            "conflicts": [dict(item) for item in solve_result.get("conflicts") or [] if isinstance(item, dict)],
        }

    @staticmethod
    def _solver_terminal_presentation(solve_result: dict, summary: str) -> tuple[str, str]:
        status = str(solve_result.get("status") or "")
        reason = str(solve_result.get("termination_reason") or "")
        if status == "incomplete" and reason == "time_limit_without_solution":
            return "计算时间不足", f"{summary} 班表未改动。"
        if status == "incomplete":
            return "计算未完成", f"{summary} 班表未改动。"
        if status == "infeasible" and reason == "proven_infeasible":
            return "已证明无解", f"{summary} 班表未改动。"
        if status == "infeasible":
            return "输入无法排班", f"{summary} 班表未改动。"
        if status == "feasible":
            return "已有可用方案", summary
        return "计算失败", f"{summary} 班表未改动。"

    @staticmethod
    def _subprocess_options(performance_profile: str) -> dict:
        if sys.platform != "win32":
            return {}
        priority_by_name = {
            "idle": getattr(subprocess, "IDLE_PRIORITY_CLASS", 0),
            "below_normal": getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
            "normal": getattr(subprocess, "NORMAL_PRIORITY_CLASS", 0),
        }
        profile = normalize_performance_profile(performance_profile)
        return {
            "creationflags": (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | priority_by_name[PERFORMANCE_PROFILES[profile]["windows_priority"]]
            )
        }

    @staticmethod
    def _job_paths(job_id: str) -> tuple[Path, Path]:
        job_dir = state_root() / "tmp" / "schedule_jobs" / job_id
        return job_dir / "result.json", job_dir / "progress.json"

    @staticmethod
    def _policy_path(job_id: str) -> Path:
        return state_root() / "tmp" / "schedule_jobs" / job_id / "policy.json"

    @staticmethod
    def _present(job: dict) -> dict:
        item = dict(job)
        started_at = _parse_time(item.get("started_at")) or _parse_time(item.get("created_at"))
        finished_at = _parse_time(item.get("finished_at"))
        end_time = finished_at or _now()
        item["elapsed_seconds"] = max(0, int((end_time - started_at).total_seconds())) if started_at else 0
        item["performance_profile"] = normalize_performance_profile(item.get("performance_profile"))
        result = item.get("result")
        if not isinstance(result, dict):
            result = {}
        terminal_statuses = {"failed", "cancelled", "interrupted", "expired", "stale"}
        if item.get("status") in terminal_statuses and not result.get("termination_reason"):
            result = {
                **result,
                "termination_reason": item["status"],
                "summary": str(result.get("summary") or item.get("message") or ""),
            }
        item["result"] = result
        item.pop("max_time_seconds", None)
        item.pop("expires_at", None)
        return item
