from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import uuid
from dataclasses import replace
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
from local_scheduler.services.schedule_job_service import ScheduleJobService, normalize_performance_profile
from local_scheduler.services.schedule_service import (
    CANDIDATE_PROFILES,
    BaseVersionChangedError,
    ScheduleService,
    _PreviewScheduleRepository,
)


ACTIVE_BATCH_STATUSES = {"queued", "running", "cancelling"}
READY_BATCH_STATUSES = {"succeeded", "partial", "cancelled"}


class ScheduleCandidateBatchNotFoundError(ValueError):
    pass


class ScheduleCandidateBatchAlreadyRunningError(ValueError):
    def __init__(self, job: dict) -> None:
        super().__init__("当前已有后台排班任务在运行，请等待、取消或查看结果后再生成候选。")
        self.job = job


class ScheduleCandidatePlanNotReadyError(ValueError):
    pass


class ScheduleCandidateBatchStaleError(ValueError):
    pass


class ScheduleCandidateBatchService:
    """Owns one sequential, read-only candidate-batch worker.

    The backing ``schedule_job`` row shares the existing global active-slot
    mutex with automatic scheduling.  Candidate rows store only previews; the
    live schedule is touched by ``apply_plan`` after the user explicitly picks
    one completed candidate.
    """

    def __init__(self, db: Database, poll_interval_seconds: float = 0.5) -> None:
        self.db = db
        self.poll_interval_seconds = poll_interval_seconds
        self._workers: dict[str, subprocess.Popen] = {}
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self.recover_interrupted_batches()
        self._start_monitor()

    def recover_interrupted_batches(self) -> int:
        with self.db.session() as conn:
            return ScheduleRepository(conn).interrupt_active_candidate_batches(
                "本地排班服务已重启，未完成候选不会写入当前班表。"
            )

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            for process in list(self._workers.values()):
                if process.poll() is None:
                    process.terminate()
            self._workers.clear()
            with self.db.session() as conn:
                ScheduleRepository(conn).interrupt_active_candidate_batches(
                    "本地排班服务已关闭，未完成候选不会写入当前班表。"
                )

    def start_batch(
        self,
        cycle_id: int,
        performance_profile: str = "balanced",
        staffing_strategy: object | None = None,
        position_scope: object | None = None,
    ) -> dict:
        profile = normalize_performance_profile(performance_profile)
        batch_id = uuid.uuid4().hex
        worker_job_id = uuid.uuid4().hex
        started_at = _now()
        with self._lock:
            try:
                with self.db.session() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    repo = ScheduleRepository(conn)
                    repo.get_cycle(cycle_id)
                    active = repo.active_schedule_job()
                    if active:
                        raise ScheduleCandidateBatchAlreadyRunningError(active)
                    service = ScheduleService(self.db)
                    scope_snapshot = service.position_scope_snapshot(repo, position_scope)
                    # Match the established background-job contract: a legacy
                    # live schedule first gets one baseline snapshot, so the
                    # candidate's stale check always has a concrete version.
                    baseline = service._ensure_baseline_version(repo, cycle_id)
                    base_version_id = int(baseline["version_id"]) if baseline else None
                    policy_snapshot = service.staffing_policy_snapshot(repo, staffing_strategy)
                    data = service._load_input(repo, cycle_id, policy_snapshot=policy_snapshot)
                    write_guard = service._current_write_guard(repo, cycle_id, data.upstream_schedule)
                    rule_template = dict(data.rule_template)
                    rule_snapshot = service._rule_snapshot(data.rules)
                    base_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
                    base_metrics, base_loads = self._score_rows(service, repo, data, cycle_id, base_rows)
                    repo.create_schedule_job(
                        worker_job_id,
                        cycle_id,
                        base_version_id,
                        profile,
                        job_kind="candidate_batch",
                        position_scope=scope_snapshot["position_scope"],
                        backup_mode=scope_snapshot["backup_mode"],
                        write_guard=write_guard,
                    )
                    batch = repo.create_candidate_batch(
                        batch_id,
                        worker_job_id,
                        cycle_id,
                        base_version_id,
                        profile,
                        policy_snapshot,
                        rule_template,
                        rule_snapshot,
                        base_rows,
                        base_metrics,
                        base_loads,
                        list(CANDIDATE_PROFILES),
                        position_scope=scope_snapshot["position_scope"],
                        backup_mode=scope_snapshot["backup_mode"],
                        write_guard=write_guard,
                    )
            except sqlite3.IntegrityError as exc:
                with self.db.session() as conn:
                    active = ScheduleRepository(conn).active_schedule_job()
                if active:
                    raise ScheduleCandidateBatchAlreadyRunningError(active) from exc
                raise

            result_path, progress_path = self._batch_paths(batch_id)
            policy_path = self._policy_path(batch_id)
            try:
                policy_path.parent.mkdir(parents=True, exist_ok=True)
                policy_path.write_text(
                    json.dumps(
                        {
                            "policy_snapshot": policy_snapshot,
                            "rule_template": rule_template,
                            "rule_snapshot": rule_snapshot,
                            **scope_snapshot,
                        },
                        ensure_ascii=False,
                        default=str,
                    ),
                    encoding="utf-8",
                )
                worker_env = dict(os.environ)
                source_root = runtime_root() / "src"
                worker_env["PYTHONPATH"] = str(source_root) + (os.pathsep + worker_env["PYTHONPATH"] if worker_env.get("PYTHONPATH") else "")
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "local_scheduler.candidate_batch_runner",
                        str(self.db.path),
                        str(cycle_id),
                        str(result_path),
                        str(progress_path),
                        profile,
                        str(policy_path),
                    ],
                    cwd=str(runtime_root()),
                    env=worker_env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    **ScheduleJobService._subprocess_options(profile),
                )
            except Exception as exc:
                with self.db.session() as conn:
                    repo = ScheduleRepository(conn)
                    repo.update_schedule_job(
                        worker_job_id,
                        status="failed",
                        active_slot=None,
                        phase="启动失败",
                        message="无法启动候选求解进程，当前班表未改动。",
                        result_json=json.dumps({"termination_reason": "launch_failed", "summary": "候选批次未启动。"}, ensure_ascii=False),
                        error_message=str(exc),
                        finished_at=_time_text(_now()),
                    )
                    batch = repo.update_candidate_batch(
                        batch_id,
                        status="failed",
                        phase="启动失败",
                        message="候选批次未启动，当前班表未改动。",
                        error_message=str(exc),
                        finished_at=_time_text(_now()),
                    )
                return self._present_batch(batch or {})

            self._workers[batch_id] = process
            with self.db.session() as conn:
                repo = ScheduleRepository(conn)
                repo.update_schedule_job(
                    worker_job_id,
                    status="running",
                    process_id=process.pid,
                    started_at=_time_text(started_at),
                    phase="读取数据",
                    message="正在读取四份候选共用的输入。",
                )
                batch = repo.update_candidate_batch(
                    batch_id,
                    status="running",
                    phase="读取数据",
                    message="正在读取四份候选共用的输入。",
                    started_at=_time_text(started_at),
                )
            return self._present_batch(batch or {})

    def list_batches(self, cycle_id: int) -> list[dict]:
        with self._lock:
            self._refresh_active_locked()
            with self.db.session() as conn:
                rows = ScheduleRepository(conn).list_candidate_batches(cycle_id)
            rows = [self._mark_stale_if_write_guard_changed(row) or row for row in rows]
            return [self._present_batch(row) for row in rows]

    def get_batch(self, batch_id: str) -> dict:
        with self._lock:
            batch = self._refresh_batch_locked(batch_id)
            if batch is None:
                raise ScheduleCandidateBatchNotFoundError("找不到候选批次。")
            return self._present_batch(batch)

    def cancel_batch(self, batch_id: str) -> dict:
        """Stop one read-only candidate worker without touching the live schedule."""
        with self._lock:
            batch = self._refresh_batch_locked(batch_id)
            if batch is None:
                raise ScheduleCandidateBatchNotFoundError("找不到候选批次。")
            if batch.get("status") not in ACTIVE_BATCH_STATUSES:
                return self._present_batch(batch)
            process = self._workers.get(batch_id)
            if process is None or process.poll() is not None:
                return self._present_batch(self._finish_cancelled_batch(batch_id) or batch)
            process.terminate()
            message = "正在停止候选求解；已完成的候选快照会保留，当前班表不会改动。"
            with self.db.session() as conn:
                repo = ScheduleRepository(conn)
                batch = repo.update_candidate_batch(
                    batch_id,
                    status="cancelling",
                    phase="正在取消",
                    message=message,
                )
                if batch:
                    repo.update_schedule_job(
                        str(batch.get("worker_job_id") or ""),
                        status="cancelling",
                        phase="正在取消",
                        message=message,
                    )
            return self._present_batch(batch or {})

    def get_plan_matrix(
        self,
        batch_id: str,
        plan_id: str,
        row_axis: str = "date",
        column_axis: str = "employee",
        employee_label_fields: list[str] | None = None,
    ) -> dict:
        with self._lock:
            self._refresh_batch_locked(batch_id)
            with self.db.session() as conn:
                repo = ScheduleRepository(conn)
                batch = repo.get_candidate_batch(batch_id)
                if not batch:
                    raise ScheduleCandidateBatchNotFoundError("找不到候选批次。")
                plan = repo.get_candidate_plan(batch_id, plan_id)
                if not plan:
                    raise ScheduleCandidatePlanNotReadyError("找不到候选方案。")
                if plan.get("status") not in {"succeeded", "applied"}:
                    raise ScheduleCandidatePlanNotReadyError("该候选方案尚未完成，暂不能查看矩阵。")
                rows = repo.list_candidate_plan_assignment_rows(batch_id, plan_id)
                service = ScheduleService(self.db)
                data = self._batch_input(service, repo, batch, str(plan.get("profile") or ""))
            return service._schedule_matrix_from_rows(data, rows, row_axis, column_axis, employee_label_fields)

    def apply_plan(
        self,
        batch_id: str,
        plan_id: str,
        operator_name: str = "本机用户",
        note: str = "",
    ) -> dict:
        with self._lock:
            self._refresh_batch_locked(batch_id)
            with self.db.session() as conn:
                repo = ScheduleRepository(conn)
                batch = repo.get_candidate_batch(batch_id)
                if not batch:
                    raise ScheduleCandidateBatchNotFoundError("找不到候选批次。")
                plan = repo.get_candidate_plan(batch_id, plan_id)
                if not plan:
                    raise ScheduleCandidatePlanNotReadyError("找不到候选方案。")
                if batch.get("status") not in READY_BATCH_STATUSES:
                    if batch.get("status") == "stale":
                        raise ScheduleCandidateBatchStaleError("候选基础版本已变化，请重新生成候选。")
                    raise ScheduleCandidatePlanNotReadyError("候选批次尚未结束，暂不能应用。")
                if plan.get("status") != "succeeded" or str(plan.get("solver_status") or "") != "optimal":
                    raise ScheduleCandidatePlanNotReadyError("只有已完成并证明最优的候选方案可以应用。")
                result_payload = dict(plan.get("result") or {})
                profile = str(plan.get("profile") or "")
                cycle_id = int(batch["cycle_id"])
                base_version_id = batch.get("base_version_id")

            try:
                result, version = ScheduleService(self.db).apply_candidate_plan_result(
                    cycle_id,
                    result_payload,
                    dict(batch.get("rule_template") or {}),
                    dict(batch.get("rule_snapshot") or {}),
                    dict(batch.get("policy_snapshot") or {}),
                    base_version_id,
                    profile,
                    note,
                    position_scope_snapshot={
                        "position_scope": batch.get("position_scope") or [],
                        "backup_mode": batch.get("backup_mode"),
                    },
                    expected_write_guard=dict(batch.get("write_guard") or {}),
                )
            except BaseVersionChangedError as exc:
                with self.db.session() as conn:
                    ScheduleRepository(conn).update_candidate_batch(
                        batch_id,
                        status="stale",
                        phase="基础版本已变化",
                        message=str(exc),
                        error_message=str(exc),
                        finished_at=_time_text(_now()),
                    )
                raise ScheduleCandidateBatchStaleError(str(exc)) from exc

            with self.db.session() as conn:
                repo = ScheduleRepository(conn)
                repo.update_candidate_plan(batch_id, plan_id, status="applied")
                batch = repo.update_candidate_batch(
                    batch_id,
                    status="applied",
                    phase="已应用",
                    message="已应用所选候选，并新增一个正式版本。",
                )
                plan = repo.get_candidate_plan(batch_id, plan_id)
            return {
                "applied": True,
                "batch": self._present_batch(batch or {}),
                "plan": self._present_plan(plan or {}),
                "scorecard": result.scorecard or {},
                "conflicts": [ScheduleService(self.db)._conflict_to_dict(item) for item in result.conflicts],
                "version": version,
                "operator_name": operator_name,
            }

    def _start_monitor(self) -> None:
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop,
            name="schedule-candidate-batch-monitor",
            daemon=True,
        )
        self._monitor_thread.start()

    def _monitor_loop(self) -> None:
        while not self._stop_event.wait(self.poll_interval_seconds):
            try:
                with self._lock:
                    self._refresh_active_locked()
            except Exception:
                # Durable rows retain the safe active state; a later poll can
                # recover an interrupted filesystem write without touching the
                # live schedule.
                continue

    def _refresh_active_locked(self) -> None:
        with self.db.session() as conn:
            active_rows = conn.execute(
                "SELECT batch_id FROM schedule_candidate_batch WHERE status IN ('queued', 'running', 'cancelling')"
            ).fetchall()
        for row in active_rows:
            self._refresh_batch_locked(str(row["batch_id"]))

    def _refresh_batch_locked(self, batch_id: str) -> dict | None:
        with self.db.session() as conn:
            batch = ScheduleRepository(conn).get_candidate_batch(batch_id)
        batch = self._mark_stale_if_write_guard_changed(batch)
        if batch is None or batch.get("status") not in ACTIVE_BATCH_STATUSES:
            return batch

        process = self._workers.get(batch_id)
        progress = read_json_object(self._batch_paths(batch_id)[1])
        if progress and batch.get("status") != "cancelling":
            with self.db.session() as conn:
                repo = ScheduleRepository(conn)
                percent = max(0, min(99, int(progress.get("percent") or 0)))
                batch = repo.update_candidate_batch(
                    batch_id,
                    status="running",
                    progress_percent=percent,
                    phase=str(progress.get("phase") or "求解中"),
                    message=str(progress.get("message") or "正在顺序生成候选。"),
                ) or batch
                repo.update_schedule_job(
                    str(batch.get("worker_job_id") or ""),
                    status="running",
                    progress_percent=percent,
                    phase=str(progress.get("phase") or "求解中"),
                    message=str(progress.get("message") or "正在顺序生成候选。"),
                )

        result_payload = read_json_object(self._batch_paths(batch_id)[0])
        if result_payload:
            self._sync_completed_plans(batch_id, result_payload)

        if process is None or process.poll() is None:
            with self.db.session() as conn:
                return ScheduleRepository(conn).get_candidate_batch(batch_id)

        self._workers.pop(batch_id, None)
        # One final sync catches a worker that wrote its last result immediately
        # before exiting.
        result_payload = read_json_object(self._batch_paths(batch_id)[0])
        if result_payload:
            self._sync_completed_plans(batch_id, result_payload)
        if batch.get("status") == "cancelling":
            return self._finish_cancelled_batch(batch_id, result_payload)
        return self._finish_batch(batch_id, process.returncode, result_payload)

    def _mark_stale_if_write_guard_changed(self, batch: dict | None) -> dict | None:
        if batch is None or batch.get("status") in {"applied", "stale"}:
            return batch
        expected_guard = dict(batch.get("write_guard") or {})
        if not expected_guard.get("fingerprint"):
            return batch
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            current_guard = ScheduleService(self.db)._current_write_guard(repo, int(batch["cycle_id"]))
            if str(current_guard.get("fingerprint") or "") == str(expected_guard.get("fingerprint") or ""):
                return batch
            message = "候选已过期：本期基础版本、排班输入或上一期正式发布已变化，当前班表未改动；请重新生成候选。"
            process = self._workers.pop(str(batch["batch_id"]), None)
            if process is not None and process.poll() is None:
                process.terminate()
            repo.finish_unresolved_candidate_plans(str(batch["batch_id"]), "failed", message)
            updated = repo.update_candidate_batch(
                str(batch["batch_id"]),
                status="stale",
                progress_percent=100,
                phase="候选依据已变化",
                message=message,
                error_message=message,
                finished_at=_time_text(_now()),
            )
            repo.update_schedule_job(
                str(batch.get("worker_job_id") or ""),
                status="stale",
                active_slot=None,
                progress_percent=100,
                phase="候选依据已变化",
                message=message,
                error_message=message,
                result_json=json.dumps({"termination_reason": "stale", "summary": message}, ensure_ascii=False),
                finished_at=_time_text(_now()),
            )
            return updated or batch

    def _sync_completed_plans(self, batch_id: str, payload: dict) -> None:
        raw_plans = payload.get("plans") or []
        if not isinstance(raw_plans, list):
            return
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            batch = repo.get_candidate_batch(batch_id)
            if not batch:
                return
            service = ScheduleService(self.db)
            for item in raw_plans:
                if not isinstance(item, dict):
                    continue
                profile = str(item.get("profile") or "")
                if profile not in CANDIDATE_PROFILES:
                    continue
                plan = repo.get_candidate_plan_by_profile(batch_id, profile)
                if not plan or plan.get("status") in {"succeeded", "failed", "applied"}:
                    continue
                raw_result = item.get("result")
                if not isinstance(raw_result, dict):
                    repo.update_candidate_plan(
                        batch_id,
                        str(plan["plan_id"]),
                        status="failed",
                        error_message=str(item.get("error") or "候选求解未返回结果。"),
                        finished_at=_time_text(_now()),
                    )
                    continue
                solver_status = str(raw_result.get("status") or "")
                summary = str(raw_result.get("summary") or "")
                if solver_status != "optimal":
                    repo.update_candidate_plan(
                        batch_id,
                        str(plan["plan_id"]),
                        status="failed",
                        solver_status=solver_status,
                        summary=summary,
                        result=raw_result,
                        error_message=summary or "候选未完成或未证明最优。",
                        finished_at=_time_text(_now()),
                    )
                    continue
                try:
                    data = self._batch_input(service, repo, batch, profile)
                    result = service.solve_result_from_payload(raw_result)
                    rows = self._effective_candidate_rows(
                        service,
                        data,
                        batch.get("base_schedule") or [],
                        result.assignments,
                        {
                            "position_scope": batch.get("position_scope") or [],
                            "backup_mode": batch.get("backup_mode"),
                        },
                    )
                    metrics, employee_loads = self._score_rows(service, repo, data, int(batch["cycle_id"]), rows)
                    deltas = self._employee_deltas(batch.get("base_employee_loads") or [], employee_loads)
                    repo.replace_candidate_plan_assignments(batch_id, str(plan["plan_id"]), rows)
                    repo.update_candidate_plan(
                        batch_id,
                        str(plan["plan_id"]),
                        status="succeeded",
                        solver_status=solver_status,
                        summary=summary,
                        result=raw_result,
                        metrics=metrics,
                        employee_deltas=deltas,
                        finished_at=_time_text(_now()),
                    )
                except Exception as exc:
                    repo.update_candidate_plan(
                        batch_id,
                        str(plan["plan_id"]),
                        status="failed",
                        solver_status=solver_status,
                        summary=summary,
                        result=raw_result,
                        error_message=str(exc),
                        finished_at=_time_text(_now()),
                    )

    def _finish_batch(self, batch_id: str, returncode: int | None, payload: dict) -> dict | None:
        payload = payload if isinstance(payload, dict) else {}
        runner_error = str(payload.get("error") or "").strip()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            batch = repo.get_candidate_batch(batch_id)
            if not batch:
                return None
            plans = repo.list_candidate_plans(batch_id)
            successful = [item for item in plans if item.get("status") == "succeeded"]
            unresolved_error = runner_error or "候选求解进程未完成。"
            if returncode not in (0, None) or not payload.get("ok"):
                repo.finish_unresolved_candidate_plans(batch_id, "failed", unresolved_error)
                plans = repo.list_candidate_plans(batch_id)
                successful = [item for item in plans if item.get("status") == "succeeded"]
                status = "partial" if successful else "failed"
                message = "部分候选已保留，可查看已完成方案。" if successful else "候选批次未完成，当前班表未改动。"
                batch = repo.update_candidate_batch(
                    batch_id,
                    status=status,
                    progress_percent=100,
                    phase="部分完成" if successful else "计算失败",
                    message=message,
                    error_message=unresolved_error,
                    finished_at=_time_text(_now()),
                )
                repo.update_schedule_job(
                    str(batch.get("worker_job_id") if batch else ""),
                    status="succeeded" if successful else "failed",
                    active_slot=None,
                    progress_percent=100,
                    phase="部分完成" if successful else "计算失败",
                    message=message,
                    error_message=unresolved_error,
                    result_json=json.dumps({"termination_reason": status, "summary": message}, ensure_ascii=False),
                    finished_at=_time_text(_now()),
                )
                return batch

            current = repo.current_schedule_version(int(batch["cycle_id"]))
            current_version_id = int(current["version_id"]) if current else None
            current_guard = ScheduleService(self.db)._current_write_guard(repo, int(batch["cycle_id"]))
            expected_guard = dict(batch.get("write_guard") or {})
            upstream_changed = bool(expected_guard.get("fingerprint")) and (
                str(expected_guard.get("fingerprint")) != str(current_guard.get("fingerprint"))
            )
            # A normal worker exit is terminal too.  Do not leave a plan as
            # pending/running merely because its result entry was missing or
            # malformed; completed candidates remain available as a partial
            # batch, while the unfinished ones get an honest terminal state.
            repo.finish_unresolved_candidate_plans(batch_id, "failed", unresolved_error)
            plans = repo.list_candidate_plans(batch_id)
            successful = [item for item in plans if item.get("status") == "succeeded"]
            if current_version_id != batch.get("base_version_id") or upstream_changed:
                status = "stale"
                phase = "候选依据已变化"
                message = "候选已生成，但本期基础版本、排班输入或上一期正式发布已变化，不能应用；请重新生成候选。"
            elif len(successful) == len(CANDIDATE_PROFILES):
                status = "succeeded"
                phase = "候选已完成"
                message = "四份候选已顺序生成，当前班表未改动。"
            elif successful:
                status = "partial"
                phase = "部分完成"
                message = "部分候选已生成，可比较已完成方案；当前班表未改动。"
            else:
                status = "failed"
                phase = "未生成可用候选"
                message = "候选批次未生成可应用方案，当前班表未改动。"
            batch = repo.update_candidate_batch(
                batch_id,
                status=status,
                progress_percent=100,
                phase=phase,
                message=message,
                finished_at=_time_text(_now()),
            )
            repo.update_schedule_job(
                str(batch.get("worker_job_id") if batch else ""),
                status="succeeded" if status in {"succeeded", "partial"} else status,
                active_slot=None,
                progress_percent=100,
                phase=phase,
                message=message,
                result_json=json.dumps({"termination_reason": status, "summary": message}, ensure_ascii=False),
                finished_at=_time_text(_now()),
            )
            return batch

    def _finish_cancelled_batch(self, batch_id: str, payload: dict | None = None) -> dict | None:
        """Finalize a requested cancellation and retain any already-complete plans."""
        if isinstance(payload, dict):
            self._sync_completed_plans(batch_id, payload)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            batch = repo.get_candidate_batch(batch_id)
            if not batch:
                return None
            plans = repo.list_candidate_plans(batch_id)
            completed_count = sum(1 for item in plans if item.get("status") == "succeeded")
            unresolved_message = "本次候选已由用户取消，未完成方案不会生成或写入当前班表。"
            repo.finish_unresolved_candidate_plans(batch_id, "failed", unresolved_message)
            message = (
                f"已取消；已保留 {completed_count} 份已完成候选，可继续查看或应用。当前班表未改动。"
                if completed_count
                else "已取消；未生成可应用候选，当前班表未改动。"
            )
            batch = repo.update_candidate_batch(
                batch_id,
                status="cancelled",
                progress_percent=100,
                phase="已取消",
                message=message,
                error_message="",
                finished_at=_time_text(_now()),
            )
            repo.update_schedule_job(
                str(batch.get("worker_job_id") if batch else ""),
                status="cancelled",
                active_slot=None,
                progress_percent=100,
                phase="已取消",
                message=message,
                error_message="",
                result_json=json.dumps({"termination_reason": "cancelled", "summary": message}, ensure_ascii=False),
                finished_at=_time_text(_now()),
            )
            return batch

    @staticmethod
    def _effective_candidate_rows(
        service: ScheduleService,
        data,
        base_rows: list[dict],
        assignments,
        scope_snapshot: dict | None = None,
    ) -> list[dict]:
        return service._merge_scoped_schedule_rows(
            data,
            base_rows,
            list(assignments),
            scope_snapshot or {},
        )

    @staticmethod
    def _score_rows(
        service: ScheduleService,
        repo: ScheduleRepository,
        data,
        cycle_id: int,
        rows: list[dict],
    ) -> tuple[dict, list[dict]]:
        preview = _PreviewScheduleRepository(repo, rows)
        conflicts = [service._conflict_to_dict(item) for item in service._validate_current_schedule(preview, cycle_id, data)]
        rest_debt_rows = service._compute_rest_debt_rows(preview, cycle_id, data)
        preview = _PreviewScheduleRepository(repo, rows, conflicts, rest_debt_rows, [])
        scorecard = service.score_service.build(preview, data, cycle_id)
        metrics = {
            "overall_score": int(scorecard.get("overall_score") or 0),
            "staffing_gap_count": int(scorecard.get("staffing_gap_count") or 0),
            "scheduled_paid_hours": float(scorecard.get("scheduled_paid_hours") or 0),
            "scheduled_assignment_count": int(scorecard.get("scheduled_assignment_count") or 0),
            "request_satisfaction_rate": float(scorecard.get("request_satisfaction_rate") or 0),
            "weekend_fairness_gap": int(scorecard.get("weekend_fairness_gap") or 0),
            "night_shift_fairness_gap": int(scorecard.get("night_shift_fairness_gap") or 0),
        }
        return metrics, ScheduleCandidateBatchService._employee_loads(data, scorecard)

    @staticmethod
    def _employee_loads(data, scorecard: dict) -> list[dict]:
        metrics = scorecard.get("metrics") if isinstance(scorecard.get("metrics"), dict) else {}
        weekend_counts = metrics.get("weekend_counts") if isinstance(metrics.get("weekend_counts"), dict) else {}
        night_counts = metrics.get("night_shift_counts") if isinstance(metrics.get("night_shift_counts"), dict) else {}
        rows: list[dict] = []
        for employee in data.employees:
            if employee.status != "active":
                continue
            employee_id = int(employee.id)
            rows.append(
                {
                    "employee_id": employee_id,
                    "employee_label": service_label(employee),
                    "weekend_count": int(weekend_counts.get(employee_id, weekend_counts.get(str(employee_id), 0)) or 0),
                    "night_count": int(night_counts.get(employee_id, night_counts.get(str(employee_id), 0)) or 0),
                }
            )
        return rows

    @staticmethod
    def _employee_deltas(before_rows: list[dict], after_rows: list[dict]) -> list[dict]:
        before = {int(item.get("employee_id") or 0): item for item in before_rows}
        after = {int(item.get("employee_id") or 0): item for item in after_rows}
        result: list[dict] = []
        for employee_id in sorted(set(before) | set(after)):
            old = before.get(employee_id, {})
            new = after.get(employee_id, {})
            result.append(
                {
                    "employee_id": employee_id,
                    "employee_label": str(new.get("employee_label") or old.get("employee_label") or employee_id),
                    "weekend_delta": int(new.get("weekend_count") or 0) - int(old.get("weekend_count") or 0),
                    "night_delta": int(new.get("night_count") or 0) - int(old.get("night_count") or 0),
                }
            )
        return result

    @staticmethod
    def _batch_input(service: ScheduleService, repo: ScheduleRepository, batch: dict, profile: str):
        data = service._load_input(repo, int(batch["cycle_id"]), policy_snapshot=dict(batch.get("policy_snapshot") or {}))
        data = replace(
            data,
            rules=service._rules_from_snapshot(data.rules, dict(batch.get("rule_snapshot") or {})),
            rule_template=dict(batch.get("rule_template") or {}),
        )
        return service._candidate_profile_input(data, profile)

    @staticmethod
    def _batch_paths(batch_id: str) -> tuple[Path, Path]:
        batch_dir = state_root() / "tmp" / "schedule_candidate_batches" / batch_id
        return batch_dir / "result.json", batch_dir / "progress.json"

    @staticmethod
    def _policy_path(batch_id: str) -> Path:
        return state_root() / "tmp" / "schedule_candidate_batches" / batch_id / "policy.json"

    @staticmethod
    def _present_plan(plan: dict) -> dict:
        item = dict(plan)
        # Solver assignments live in the dedicated snapshot table; keeping the
        # complete raw payload internal keeps list polling small.
        item.pop("result", None)
        if item.get("status") not in {"succeeded", "applied"}:
            item["metrics"] = None
            item["employee_deltas"] = []
        return item

    @classmethod
    def _present_batch(cls, batch: dict) -> dict:
        item = dict(batch)
        started_at = _parse_time(item.get("started_at")) or _parse_time(item.get("created_at"))
        finished_at = _parse_time(item.get("finished_at"))
        end_time = finished_at or _now()
        item["elapsed_seconds"] = max(0, int((end_time - started_at).total_seconds())) if started_at else 0
        item["plans"] = [cls._present_plan(plan) for plan in item.get("plans") or []]
        item.pop("worker_job_id", None)
        item.pop("base_schedule", None)
        item.pop("rule_snapshot", None)
        item.pop("base_employee_loads", None)
        return item


def service_label(employee) -> str:
    return str(employee.name or employee.alias or employee.employee_code or employee.id)
