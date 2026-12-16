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
    read_json_object,
    utc_now as _now,
)
from local_scheduler.services.schedule_job_service import ScheduleJobService, normalize_performance_profile
from local_scheduler.services.schedule_service import ScheduleService
from local_scheduler.services.staffing_comparison_engine import load_source_snapshot, normalize_scenarios


JOB_KIND = "staffing_comparison"
ACTIVE_STATUSES = {"queued", "running", "cancelling"}
READY_STATUSES = {"succeeded", "partial"}


class StaffingComparisonNotFoundError(ValueError):
    pass


class StaffingComparisonAlreadyRunningError(ValueError):
    def __init__(self, job: dict) -> None:
        super().__init__("当前已有后台计算在运行，请先等待完成或取消后再比较。")
        self.job = job


class StaffingComparisonService:
    """Runs temporary, read-only comparisons and keeps their results in memory only."""

    def __init__(self, db: Database, poll_interval_seconds: float = 0.5) -> None:
        self.db = db
        self.poll_interval_seconds = poll_interval_seconds
        self._tasks: dict[str, dict] = {}
        self._workers: dict[str, subprocess.Popen] = {}
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        with self.db.session() as conn:
            ScheduleRepository(conn).delete_schedule_jobs_by_kind(JOB_KIND)
        self._cleanup_orphaned_files()
        self._start_monitor()

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            for task_id, process in list(self._workers.items()):
                if process.poll() is None:
                    process.terminate()
                self._cleanup_task_files(task_id)
            self._workers.clear()
            with self.db.session() as conn:
                ScheduleRepository(conn).delete_schedule_jobs_by_kind(JOB_KIND)

    def start_task(
        self,
        cycle_id: int,
        scenarios: object,
        performance_profile: object | None = None,
        position_scope: object | None = None,
    ) -> dict:
        profile = normalize_performance_profile(performance_profile)
        task_id = uuid.uuid4().hex
        created_at = _now()
        with self._lock:
            try:
                with self.db.session() as conn:
                    repo = ScheduleRepository(conn)
                    active = repo.active_schedule_job()
                    if active:
                        raise StaffingComparisonAlreadyRunningError(active)
                    service = ScheduleService(self.db)
                    data, base_rows, scope_snapshot, fingerprint = load_source_snapshot(
                        service,
                        repo,
                        cycle_id,
                        position_scope,
                    )
                    validation_data = service._scope_input(data, scope_snapshot, base_rows)
                    normalized_scenarios = normalize_scenarios(
                        validation_data,
                        scenarios,
                        list(scope_snapshot["position_scope"]),
                    )
                    current_version = repo.current_schedule_version(cycle_id)
                    base_version_id = int(current_version["version_id"]) if current_version else None
                    repo.create_schedule_job(
                        task_id,
                        cycle_id,
                        base_version_id,
                        profile,
                        job_kind=JOB_KIND,
                        position_scope=list(scope_snapshot["position_scope"]),
                        backup_mode=str(scope_snapshot["backup_mode"]),
                        write_guard={"fingerprint": fingerprint},
                    )
            except sqlite3.IntegrityError as exc:
                with self.db.session() as conn:
                    active = ScheduleRepository(conn).active_schedule_job()
                if active:
                    raise StaffingComparisonAlreadyRunningError(active) from exc
                raise

            task = {
                "task_id": task_id,
                "cycle_id": int(cycle_id),
                "status": "queued",
                "progress_percent": 0,
                "phase": "准备比较",
                "message": "正在准备当前情况和临时变化。",
                "performance_profile": profile,
                "position_scope": list(scope_snapshot["position_scope"]),
                "backup_mode": str(scope_snapshot["backup_mode"]),
                "source_fingerprint": fingerprint,
                "scenario_count": len(normalized_scenarios),
                "overall_summary": "",
                "comparisons": [],
                "created_at": _time_text(created_at),
                "started_at": None,
                "finished_at": None,
                "error_message": "",
            }
            self._tasks[task_id] = task
            result_path, progress_path, request_path = self._task_paths(task_id)
            try:
                request_path.parent.mkdir(parents=True, exist_ok=True)
                request_path.write_text(
                    json.dumps(
                        {
                            "scenarios": normalized_scenarios,
                            "source_fingerprint": fingerprint,
                            "position_scope": list(scope_snapshot["position_scope"]),
                        },
                        ensure_ascii=False,
                        default=str,
                    ),
                    encoding="utf-8",
                )
                worker_env = dict(os.environ)
                source_root = runtime_root() / "src"
                worker_env["PYTHONPATH"] = str(source_root) + (
                    os.pathsep + worker_env["PYTHONPATH"] if worker_env.get("PYTHONPATH") else ""
                )
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "local_scheduler.staffing_comparison_runner",
                        str(self.db.path),
                        str(cycle_id),
                        str(result_path),
                        str(progress_path),
                        profile,
                        str(request_path),
                    ],
                    cwd=str(runtime_root()),
                    env=worker_env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    **ScheduleJobService._subprocess_options(profile),
                )
            except Exception as exc:
                return self._finish_task(
                    task_id,
                    "failed",
                    "启动失败",
                    "无法开始比较，正式数据未改动。",
                    error_message=str(exc),
                )
            self._workers[task_id] = process
            started_at = _now()
            task.update(
                {
                    "status": "running",
                    "phase": "读取当前情况",
                    "message": "正在读取当前情况。",
                    "started_at": _time_text(started_at),
                }
            )
            with self.db.session() as conn:
                ScheduleRepository(conn).update_schedule_job(
                    task_id,
                    status="running",
                    process_id=process.pid,
                    started_at=task["started_at"],
                    phase=task["phase"],
                    message=task["message"],
                )
            return self._present(task)

    def get_task(self, task_id: str, position_scope: object | None = None) -> dict:
        with self._lock:
            task = self._refresh_task_locked(task_id)
            if task is None:
                raise StaffingComparisonNotFoundError("找不到本次临时比较；请重新开始比较。")
            if position_scope is not None and not self._scope_matches(task, position_scope):
                task = self._mark_stale(task_id)
            elif task.get("status") in READY_STATUSES and not self._source_is_current(task):
                task = self._mark_stale(task_id)
            return self._present(task)

    def get_details(self, task_id: str, comparison_key: str, position_scope: object | None = None) -> dict:
        task = self.get_task(task_id, position_scope)
        if task.get("status") not in READY_STATUSES:
            raise ValueError("本次比较尚无可展开的结果。")
        with self._lock:
            stored = self._tasks.get(task_id) or {}
            for comparison in stored.get("comparisons") or []:
                if comparison.get("comparison_key") == comparison_key:
                    return dict(comparison)
        raise ValueError("找不到要展开的比较结果。")

    def cancel_task(self, task_id: str) -> dict:
        with self._lock:
            task = self._refresh_task_locked(task_id)
            if task is None:
                raise StaffingComparisonNotFoundError("找不到本次临时比较；请重新开始比较。")
            if task.get("status") not in ACTIVE_STATUSES:
                return self._present(task)
            process = self._workers.get(task_id)
            if process is None or process.poll() is not None:
                return self._present(
                    self._finish_task(task_id, "cancelled", "已取消", "已取消比较，正式数据未改动。")
                )
            process.terminate()
            task.update(
                {
                    "status": "cancelling",
                    "phase": "正在取消",
                    "message": "正在停止计算；不会写入任何正式数据。",
                }
            )
            with self.db.session() as conn:
                ScheduleRepository(conn).update_schedule_job(
                    task_id,
                    status="cancelling",
                    phase=task["phase"],
                    message=task["message"],
                )
            if process.poll() is not None:
                task = self._finish_task(task_id, "cancelled", "已取消", "已取消比较，正式数据未改动。")
            return self._present(task)

    def discard_task(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            process = self._workers.pop(task_id, None)
            if process is not None and process.poll() is None:
                process.terminate()
            with self.db.session() as conn:
                ScheduleRepository(conn).delete_schedule_job(task_id, JOB_KIND)
            self._cleanup_task_files(task_id)
            self._tasks.pop(task_id, None)

    def _start_monitor(self) -> None:
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop,
            name="staffing-comparison-monitor",
            daemon=True,
        )
        self._monitor_thread.start()

    def _monitor_loop(self) -> None:
        while not self._stop_event.wait(self.poll_interval_seconds):
            try:
                with self._lock:
                    for task_id in list(self._tasks):
                        self._refresh_task_locked(task_id)
            except Exception:
                continue

    def _refresh_task_locked(self, task_id: str) -> dict | None:
        task = self._tasks.get(task_id)
        if task is None or task.get("status") not in ACTIVE_STATUSES:
            return task
        process = self._workers.get(task_id)
        progress = read_json_object(self._task_paths(task_id)[1])
        if progress:
            task.update(
                {
                    "progress_percent": max(0, min(99, int(progress.get("percent") or 0))),
                    "phase": str(progress.get("phase") or "计算中"),
                    "message": str(progress.get("message") or "正在比较。"),
                }
            )
            with self.db.session() as conn:
                ScheduleRepository(conn).update_schedule_job(
                    task_id,
                    progress_percent=task["progress_percent"],
                    phase=task["phase"],
                    message=task["message"],
                )
        if process is None or process.poll() is None:
            return task
        self._workers.pop(task_id, None)
        if task.get("status") == "cancelling":
            return self._finish_task(task_id, "cancelled", "已取消", "已取消比较，正式数据未改动。")
        payload = read_json_object(self._task_paths(task_id)[0])
        if process.returncode != 0 or not payload.get("ok"):
            error = str(payload.get("error") or "本机计算未能完成。")
            if error == "数据已变化，请重新比较。":
                return self._finish_task(task_id, "stale", "数据已变化", error)
            return self._finish_task(
                task_id,
                "failed",
                "计算失败",
                "本次计算失败，没有改动任何正式数据。",
                error_message=error,
            )
        if not self._source_is_current(task):
            return self._finish_task(task_id, "stale", "数据已变化", "数据已变化，请重新比较。")
        comparisons = [dict(item) for item in payload.get("comparisons") or [] if isinstance(item, dict)]
        scenario_results = [item for item in comparisons if item.get("comparison_key") != "current"]
        succeeded_count = sum(1 for item in scenario_results if item.get("status") == "succeeded")
        if scenario_results and succeeded_count == len(scenario_results):
            status, phase, message = "succeeded", "比较已完成", "临时方案比较已完成，正式数据未改动。"
        elif succeeded_count:
            status, phase, message = "partial", "部分完成", "部分临时方案已有结果，其余没有可比较结果。"
        elif any(item.get("status") == "incomplete" for item in scenario_results):
            status, phase, message = "incomplete", "计算未完成", "本次计算未完成，没有返回可比较方案。"
        elif any(item.get("status") == "no_feasible_result" for item in scenario_results):
            status, phase, message = "no_result", "没有可比较结果", "没有找到可比较的安排，正式数据未改动。"
        else:
            status, phase, message = "failed", "计算失败", "本次计算失败，没有改动任何正式数据。"
        return self._finish_task(
            task_id,
            status,
            phase,
            message,
            overall_summary=str(payload.get("overall_summary") or ""),
            comparisons=comparisons,
        )

    def _finish_task(
        self,
        task_id: str,
        status: str,
        phase: str,
        message: str,
        *,
        error_message: str = "",
        overall_summary: str = "",
        comparisons: list[dict] | None = None,
    ) -> dict:
        task = self._tasks.get(task_id)
        if task is None:
            raise StaffingComparisonNotFoundError("找不到本次临时比较；请重新开始比较。")
        task.update(
            {
                "status": status,
                "progress_percent": 100,
                "phase": phase,
                "message": message,
                "error_message": error_message,
                "overall_summary": overall_summary,
                "comparisons": list(comparisons or []),
                "finished_at": _time_text(_now()),
            }
        )
        self._workers.pop(task_id, None)
        with self.db.session() as conn:
            ScheduleRepository(conn).delete_schedule_job(task_id, JOB_KIND)
        self._cleanup_task_files(task_id)
        return task

    def _mark_stale(self, task_id: str) -> dict:
        task = self._tasks.get(task_id)
        if task is None:
            raise StaffingComparisonNotFoundError("找不到本次临时比较；请重新开始比较。")
        process = self._workers.get(task_id)
        if process is not None and process.poll() is None:
            process.terminate()
        return self._finish_task(task_id, "stale", "数据已变化", "数据已变化，请重新比较。")

    def _source_is_current(self, task: dict) -> bool:
        try:
            with self.db.session() as conn:
                _data, _rows, _scope, fingerprint = load_source_snapshot(
                    ScheduleService(self.db),
                    ScheduleRepository(conn),
                    int(task["cycle_id"]),
                    list(task.get("position_scope") or []),
                )
        except (ValueError, sqlite3.Error):
            return False
        return fingerprint == str(task.get("source_fingerprint") or "")

    def _scope_matches(self, task: dict, position_scope: object) -> bool:
        try:
            with self.db.session() as conn:
                snapshot = ScheduleService(self.db).position_scope_snapshot(ScheduleRepository(conn), position_scope)
        except ValueError:
            return False
        return list(snapshot.get("position_scope") or []) == list(task.get("position_scope") or [])

    @staticmethod
    def _present(task: dict) -> dict:
        item = {
            key: value
            for key, value in task.items()
            if key not in {"source_fingerprint", "error_message"}
        }
        comparisons = []
        for raw in item.get("comparisons") or []:
            comparison = dict(raw)
            details = comparison.pop("details", None)
            comparison["details_available"] = bool(details)
            comparisons.append(comparison)
        item["comparisons"] = comparisons
        return item

    @staticmethod
    def _task_paths(task_id: str) -> tuple[Path, Path, Path]:
        task_dir = state_root() / "tmp" / "staffing_comparisons" / task_id
        return task_dir / "result.json", task_dir / "progress.json", task_dir / "request.json"

    @classmethod
    def _cleanup_task_files(cls, task_id: str) -> None:
        result_path, progress_path, request_path = cls._task_paths(task_id)
        paths = [
            result_path,
            progress_path,
            request_path,
            result_path.with_suffix(result_path.suffix + ".tmp"),
            progress_path.with_suffix(progress_path.suffix + ".tmp"),
            request_path.with_suffix(request_path.suffix + ".tmp"),
        ]
        for path in paths:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                continue
        try:
            result_path.parent.rmdir()
        except OSError:
            pass

    @classmethod
    def _cleanup_orphaned_files(cls) -> None:
        root = state_root() / "tmp" / "staffing_comparisons"
        try:
            children = list(root.iterdir())
        except (FileNotFoundError, OSError):
            return
        for child in children:
            if child.is_dir():
                cls._cleanup_task_files(child.name)
        try:
            root.rmdir()
        except OSError:
            pass
