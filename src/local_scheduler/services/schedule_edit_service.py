from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

from local_scheduler.models import Assignment, Cycle, Demand, Employee, LockedAssignment, Request, Shift
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.repositories.schedule_repository import cycle_dates
from local_scheduler.rules import RuleConfig
from local_scheduler.services.schedule_preview_repository import _PreviewScheduleRepository
from local_scheduler.services.schedule_service_errors import BaseVersionChangedError, LockedAssignmentError
from local_scheduler.services.schedule_service_values import (
    _position_options,
    _split_config_values,
    payload_bool as _payload_bool,
    positions_match as _positions_match,
)
from local_scheduler.solver import ScheduleInput


class ScheduleEditingServiceMixin:
    def manual_adjust(
        self,
        cycle_id: int,
        schedule_date: date | str,
        employee_id: int,
        shift_id: int | None,
        is_locked: bool = False,
        reason: str = "",
        operator_name: str = "本机用户",
        current_employee_id: int | None = None,
        force: bool = False,
        position_name: str = "",
    ) -> list[dict]:
        result = self.apply_manual_adjust(
            cycle_id,
            {
                "schedule_date": schedule_date,
                "employee_id": employee_id,
                "shift_id": shift_id,
                "is_locked": is_locked,
                "reason": reason,
                "operator_name": operator_name,
                "current_employee_id": current_employee_id,
                "force": force,
                "position_name": position_name,
            },
        )
        return list(result["conflicts"])

    def preview_manual_adjust(self, cycle_id: int, body: dict) -> dict:
        target = self._adjust_target(body)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
            locked_warnings = self._locked_override_warnings(schedule_rows, target)
            if locked_warnings and not target["force"]:
                raise LockedAssignmentError("；".join(locked_warnings))
            data = self._load_input(repo, cycle_id)
            before_conflicts = self._validate_current_schedule(repo, cycle_id)
            before_conflict_rows = [self._conflict_to_dict(item) for item in before_conflicts]
            before_rest_debt = self._compute_rest_debt_rows(repo, cycle_id)
            before_score = self.score_service.build(
                _PreviewScheduleRepository(repo, schedule_rows, before_conflict_rows, before_rest_debt),
                data,
                cycle_id,
            )

            after_rows = self._simulate_adjust_rows(data, schedule_rows, target)
            after_repo = _PreviewScheduleRepository(repo, after_rows)
            after_conflicts = self._validate_current_schedule(after_repo, cycle_id)
            after_conflict_rows = [self._conflict_to_dict(item) for item in after_conflicts]
            after_rest_debt = self._compute_rest_debt_rows(after_repo, cycle_id)
            after_score = self.score_service.build(
                _PreviewScheduleRepository(repo, after_rows, after_conflict_rows, after_rest_debt),
                self._load_input(after_repo, cycle_id),
                cycle_id,
            )
            changed_cells = self._changed_cells(data, schedule_rows, after_rows, target)
            diff = self._adjust_diff(
                target,
                changed_cells,
                before_conflict_rows,
                after_conflict_rows,
                before_score,
                after_score,
                before_rest_debt,
                after_rest_debt,
                locked_warnings,
            )
            diff["write_guard"] = self._current_write_guard(repo, cycle_id, data.upstream_schedule)
            return diff

    def apply_manual_adjust(self, cycle_id: int, body: dict) -> dict:
        target = self._adjust_target(body)
        preview = self.preview_manual_adjust(cycle_id, target)
        expected_guard = body.get("write_guard") if isinstance(body.get("write_guard"), dict) else preview.get("write_guard")
        if (
            isinstance(body.get("write_guard"), dict)
            and str(body["write_guard"].get("fingerprint") or "")
            != str((preview.get("write_guard") or {}).get("fingerprint") or "")
        ):
            raise BaseVersionChangedError(
                "人工调班预览已过期：本期基础版本或上一期正式发布已变化，当前班表未改动；请重新生成后再确认。"
            )
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            self._assert_write_guard_current(repo, cycle_id, expected_guard, "人工调班预览")
            base_version = self._ensure_baseline_version(repo, cycle_id)
            base_version_id = int(base_version["version_id"]) if base_version else None
            change_log_ids: list[int] = []
            locked_warnings = self._locked_override_warnings([dict(row) for row in repo.list_schedule_rows(cycle_id)], target)
            if locked_warnings and not target["force"]:
                raise LockedAssignmentError("；".join(locked_warnings))
            reason = target["reason"] or "人工调整"
            if locked_warnings and target["force"]:
                reason = f"高风险：force=true 覆盖锁定项；{reason}"
            current_employee_id = target["current_employee_id"]
            if current_employee_id is not None and current_employee_id != target["employee_id"]:
                repo.manual_adjust(
                    cycle_id,
                    target["schedule_date"],
                    current_employee_id,
                    None,
                    False,
                    reason,
                    target["operator_name"],
                    change_log_ids=change_log_ids,
                )
            repo.manual_adjust(
                cycle_id,
                target["schedule_date"],
                target["employee_id"],
                target["shift_id"],
                target["is_locked"],
                reason,
                target["operator_name"],
                position_name=target["position_name"],
                change_log_ids=change_log_ids,
            )
            conflicts = self._validate_current_schedule(repo, cycle_id)
            repo.replace_conflicts(cycle_id, conflicts)
            self._refresh_rest_debt(repo, cycle_id)
            scorecard = self._refresh_scorecard(repo, cycle_id)
            version = None
            if change_log_ids or preview.get("changed_cells"):
                version = self._create_version_from_current(
                    repo,
                    cycle_id,
                    "manual_adjust",
                    base_version_id=base_version_id,
                    note=reason,
                    change_log_ids=change_log_ids,
                )
            return {
                "applied": True,
                "preview": preview,
                "conflicts": [self._conflict_to_dict(item) for item in conflicts],
                "scorecard": scorecard,
                "version": version,
            }

    def _adjust_target(self, body: dict) -> dict:
        raw_day = body.get("schedule_date") or body.get("date")
        if not raw_day:
            raise ValueError("schedule_date is required.")
        schedule_date = raw_day if isinstance(raw_day, date) else date.fromisoformat(str(raw_day))
        employee_id = self._payload_int(body.get("employee_id"))
        if employee_id is None:
            raise ValueError("employee_id is required.")
        shift_id = self._payload_int(body.get("shift_id"))
        is_locked = _payload_bool(body.get("is_locked"), False)
        if shift_id is None and is_locked:
            raise ValueError("请先指定班次后再锁定。")
        return {
            "schedule_date": schedule_date,
            "employee_id": employee_id,
            "shift_id": shift_id,
            "is_locked": is_locked,
            "reason": str(body.get("reason") or "").strip(),
            "operator_name": str(body.get("operator_name") or "本机用户"),
            "current_employee_id": self._payload_int(body.get("current_employee_id")),
            "force": _payload_bool(body.get("force"), False),
            "position_name": str(body.get("position_name") or "").strip(),
        }

    def _locked_override_warnings(self, schedule_rows: list[dict], target: dict) -> list[str]:
        warnings: list[str] = []
        day = target["schedule_date"].isoformat()
        employee_id = int(target["employee_id"])
        current_employee_id = target.get("current_employee_id")
        affected = {employee_id}
        if current_employee_id is not None:
            affected.add(int(current_employee_id))
        for row in schedule_rows:
            if str(row.get("schedule_date")) != day:
                continue
            row_employee_id = int(row.get("employee_id") or 0)
            if row_employee_id not in affected or not int(row.get("is_locked") or 0):
                continue
            old_shift_id = self._payload_int(row.get("shift_id"))
            if row_employee_id == current_employee_id and current_employee_id != employee_id:
                warnings.append(f"{day} 当前被替换员工 {row.get('employee_name') or row_employee_id} 的单元格已锁定。")
                continue
            if target["shift_id"] is None:
                warnings.append(f"{day} {row.get('employee_name') or row_employee_id} 的锁定班次不能直接清空。")
            elif old_shift_id != target["shift_id"] or not target["is_locked"]:
                warnings.append(f"{day} {row.get('employee_name') or row_employee_id} 的锁定班次不能被覆盖。")
        return warnings

    def _resolve_assignment_position(self, data: ScheduleInput, employee: Employee, shift: Shift, requested_position: str = "", schedule_date: date | None = None) -> str:
        if requested_position:
            return requested_position
        shift_positions = list(_position_options(shift.position_name))
        primary_position = data.primary_position_at(employee, schedule_date or data.cycle.start_date)
        primary_match = next((position for position in shift_positions if _positions_match(primary_position, position)), "")
        if primary_match:
            return primary_match
        backups = data.backup_positions.get(employee.id, set())
        backup_match = next((position for position in shift_positions if any(_positions_match(backup, position) for backup in backups)), "")
        return backup_match or (shift_positions[0] if shift_positions else primary_position or "")

    def _simulate_adjust_rows(self, data: ScheduleInput, schedule_rows: list[dict], target: dict) -> list[dict]:
        day = target["schedule_date"].isoformat()
        employee_id = int(target["employee_id"])
        current_employee_id = target.get("current_employee_id")
        rows_by_key = {
            (int(row["employee_id"]), str(row["schedule_date"])): dict(row)
            for row in schedule_rows
        }
        if current_employee_id is not None and int(current_employee_id) != employee_id:
            rows_by_key.pop((int(current_employee_id), day), None)
        key = (employee_id, day)
        if target["shift_id"] is None:
            rows_by_key.pop(key, None)
            return sorted(rows_by_key.values(), key=lambda item: (str(item.get("schedule_date")), str(item.get("shift_code") or ""), str(item.get("employee_code") or "")))

        employee = next((item for item in data.employees if item.id == employee_id), None)
        shift = next((item for item in data.shifts if item.id == target["shift_id"]), None)
        if not employee:
            raise ValueError("找不到要调整的员工。")
        if not shift:
            raise ValueError("找不到要调整到的班次。")
        position_name = self._resolve_assignment_position(data, employee, shift, target["position_name"], target["schedule_date"])
        is_backup = bool(position_name and not _positions_match(data.primary_position_at(employee, target["schedule_date"]), position_name))
        previous = rows_by_key.get(key, {})
        rows_by_key[key] = {
            **previous,
            "cycle_id": data.cycle.id,
            "schedule_date": day,
            "employee_id": employee.id,
            "employee_code": employee.employee_code,
            "employee_name": employee.name,
            "shift_id": shift.id,
            "shift_code": shift.shift_code,
            "shift_name": shift.name,
            "position_name": position_name,
            "is_backup": 1 if is_backup else 0,
            "source": "manual",
            "is_locked": 1 if target["is_locked"] else 0,
            "status": "draft",
            "explanation": target["reason"] or "人工调整",
        }
        return sorted(rows_by_key.values(), key=lambda item: (str(item.get("schedule_date")), str(item.get("shift_code") or ""), str(item.get("employee_code") or "")))

    def _changed_cells(self, data: ScheduleInput, before_rows: list[dict], after_rows: list[dict], target: dict) -> list[dict]:
        day = target["schedule_date"].isoformat()
        affected = {int(target["employee_id"])}
        if target.get("current_employee_id") is not None:
            affected.add(int(target["current_employee_id"]))
        before = {
            int(row["employee_id"]): row
            for row in before_rows
            if str(row.get("schedule_date")) == day and int(row.get("employee_id") or 0) in affected
        }
        after = {
            int(row["employee_id"]): row
            for row in after_rows
            if str(row.get("schedule_date")) == day and int(row.get("employee_id") or 0) in affected
        }
        employees = {employee.id: employee for employee in data.employees}
        result = []
        for employee_id in sorted(affected):
            old = before.get(employee_id, {})
            new = after.get(employee_id, {})
            if self._payload_int(old.get("shift_id")) == self._payload_int(new.get("shift_id")) and int(old.get("is_locked") or 0) == int(new.get("is_locked") or 0) and str(old.get("position_name") or "") == str(new.get("position_name") or ""):
                continue
            employee = employees.get(employee_id)
            result.append(
                {
                    "date": day,
                    "employee_id": employee_id,
                    "employee_name": str(old.get("employee_name") or new.get("employee_name") or (employee.name if employee else "")),
                    "old_shift_id": self._payload_int(old.get("shift_id")),
                    "old_shift_name": str(old.get("shift_name") or ""),
                    "new_shift_id": self._payload_int(new.get("shift_id")),
                    "new_shift_name": str(new.get("shift_name") or ""),
                    "old_position_name": str(old.get("position_name") or ""),
                    "new_position_name": str(new.get("position_name") or ""),
                    "old_locked": bool(int(old.get("is_locked") or 0)),
                    "new_locked": bool(int(new.get("is_locked") or 0)),
                }
            )
        return result

    def _conflict_key(self, row: dict) -> tuple:
        metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        if not metadata and row.get("metadata_json"):
            try:
                parsed = json.loads(str(row.get("metadata_json") or "{}"))
                metadata = parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                metadata = {}
        return (
            str(row.get("conflict_type") or ""),
            str(row.get("conflict_date") or row.get("date") or ""),
            self._payload_int(row.get("shift_id")),
            self._payload_int(row.get("employee_id")),
            str(metadata.get("rule") or row.get("rule") or ""),
            str(row.get("message") or ""),
        )

    def _rest_debt_summary(self, rows: list[dict]) -> dict:
        owed_days = sum(float(row.get("owed_rest_days") or 0) for row in rows)
        employees = {
            int(row["employee_id"])
            for row in rows
            if row.get("employee_id") not in (None, "") and float(row.get("owed_rest_days") or 0) > 0
        }
        return {"owed_rest_days": owed_days, "employee_count": len(employees)}

    def _adjust_diff(
        self,
        target: dict,
        changed_cells: list[dict],
        before_conflicts: list[dict],
        after_conflicts: list[dict],
        before_score: dict,
        after_score: dict,
        before_rest_debt: list[dict],
        after_rest_debt: list[dict],
        locked_warnings: list[str],
    ) -> dict:
        before_by_key = {self._conflict_key(row): row for row in before_conflicts}
        after_by_key = {self._conflict_key(row): row for row in after_conflicts}
        new_conflicts = [after_by_key[key] for key in after_by_key.keys() - before_by_key.keys()]
        resolved_conflicts = [before_by_key[key] for key in before_by_key.keys() - after_by_key.keys()]
        unchanged_conflicts = [after_by_key[key] for key in after_by_key.keys() & before_by_key.keys()]
        score_before = int(before_score.get("overall_score") or 0)
        score_after = int(after_score.get("overall_score") or 0)
        before_debt = self._rest_debt_summary(before_rest_debt)
        after_debt = self._rest_debt_summary(after_rest_debt)
        conflict_delta = self._conflict_delta(before_conflicts, after_conflicts)
        warning_parts = []
        if locked_warnings and target["force"]:
            warning_parts.append("高风险：force=true 将覆盖锁定项。")
        if new_conflicts:
            warning_parts.append(f"预计新增 {len(new_conflicts)} 条冲突。")
        if resolved_conflicts:
            warning_parts.append(f"预计减少 {len(resolved_conflicts)} 条冲突。")
        if score_after < score_before:
            warning_parts.append(f"评分下降 {score_before - score_after} 分。")
        if not warning_parts:
            warning_parts.append("未发现新增强风险；仍建议应用后复核完整班表。")
        return {
            "changed_cells": changed_cells,
            "new_conflicts": new_conflicts,
            "resolved_conflicts": resolved_conflicts,
            "unchanged_conflicts": unchanged_conflicts,
            "score_before": score_before,
            "score_after": score_after,
            "score_delta": score_after - score_before,
            "conflict_delta": conflict_delta,
            "fairness_delta": {
                "weekend_fairness_gap": int(after_score.get("weekend_fairness_gap") or 0) - int(before_score.get("weekend_fairness_gap") or 0),
                "night_shift_fairness_gap": int(after_score.get("night_shift_fairness_gap") or 0) - int(before_score.get("night_shift_fairness_gap") or 0),
                "backup_usage_count": int(after_score.get("backup_usage_count") or 0) - int(before_score.get("backup_usage_count") or 0),
            },
            "request_satisfaction_delta": round(float(after_score.get("request_satisfaction_rate") or 0) - float(before_score.get("request_satisfaction_rate") or 0), 2),
            "rest_debt_delta": {
                "owed_rest_days": round(after_debt["owed_rest_days"] - before_debt["owed_rest_days"], 2),
                "employee_count": after_debt["employee_count"] - before_debt["employee_count"],
            },
            "warning_text": " ".join(warning_parts),
        }

    def _conflict_delta(self, before_conflicts: list[dict], after_conflicts: list[dict]) -> dict:
        before_errors = self._hard_conflict_count(before_conflicts)
        after_errors = self._hard_conflict_count(after_conflicts)
        return {
            "total": len(after_conflicts) - len(before_conflicts),
            "error": after_errors - before_errors,
            "warning": (len(after_conflicts) - after_errors) - (len(before_conflicts) - before_errors),
        }

    def local_reschedule_preview(self, cycle_id: int, body: dict | None, employee_label_fields: list[str] | None = None) -> dict:
        body = body or {}
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            target = self._local_reschedule_target(repo, cycle_id, body)
            data = self._load_input(repo, cycle_id)
            schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
            before_conflicts = self._validate_current_schedule(repo, cycle_id)
            before_conflict_rows = [self._conflict_to_dict(item) for item in before_conflicts]
            before_rest_debt = self._compute_rest_debt_rows(repo, cycle_id)
            before_score = self.score_service.build(
                _PreviewScheduleRepository(repo, schedule_rows, before_conflict_rows, before_rest_debt),
                data,
                cycle_id,
            )

            local_data = self._local_reschedule_input(data, schedule_rows, target)
            solve_result = self.scheduler.solve(local_data)
            solve_result.upstream_schedule = dict(local_data.upstream_schedule)
            if solve_result.status in {"optimal", "feasible"}:
                after_rows = self._merge_local_reschedule_rows(data, schedule_rows, solve_result.assignments, target)
                after_repo = _PreviewScheduleRepository(repo, after_rows)
                after_conflicts = self._validate_current_schedule(after_repo, cycle_id)
                after_conflict_rows = [self._conflict_to_dict(item) for item in after_conflicts]
                after_rest_debt = self._compute_rest_debt_rows(after_repo, cycle_id)
                after_score = self.score_service.build(
                    _PreviewScheduleRepository(repo, after_rows, after_conflict_rows, after_rest_debt),
                    self._load_input(after_repo, cycle_id),
                    cycle_id,
                )
            else:
                after_rows = schedule_rows
                after_conflict_rows = [self._conflict_to_dict(item) for item in solve_result.conflicts] or before_conflict_rows
                after_rest_debt = before_rest_debt
                after_score = dict(before_score)

            changed_cells = self._local_changed_cells(data, schedule_rows, after_rows, target)
            unchanged_cells = self._local_unchanged_cells(data, schedule_rows, after_rows, changed_cells, target)
            score_before = int(before_score.get("overall_score") or 0)
            score_after = int(after_score.get("overall_score") or 0)
            hard_before = self._hard_conflict_count(before_conflict_rows)
            hard_after = self._hard_conflict_count(after_conflict_rows)
            recommended_apply = bool(
                solve_result.status in {"optimal", "feasible"}
                and changed_cells
                and score_after >= score_before
                and hard_after <= hard_before
            )
            write_guard = self._current_write_guard(repo, cycle_id, data.upstream_schedule)
            return {
                "cycle_id": cycle_id,
                "solver_status": solve_result.status,
                "summary": solve_result.summary,
                "objective_mode": target["objective_mode"],
                "new_schedule_preview": self._schedule_matrix_from_rows(
                    data,
                    after_rows,
                    target["row_axis"],
                    target["column_axis"],
                    employee_label_fields,
                ),
                "changed_cells": changed_cells,
                "unchanged_cells": unchanged_cells,
                "conflicts_before": before_conflict_rows,
                "conflicts_after": after_conflict_rows,
                "score_before": score_before,
                "score_after": score_after,
                "score_delta": score_after - score_before,
                "conflict_delta": self._conflict_delta(before_conflict_rows, after_conflict_rows),
                "recommended_apply": recommended_apply,
                "write_guard": write_guard,
                "warning_text": self._local_reschedule_warning(
                    solve_result.status,
                    changed_cells,
                    score_before,
                    score_after,
                    hard_before,
                    hard_after,
                    recommended_apply,
                ),
            }

    def apply_local_reschedule(self, cycle_id: int, body: dict | None) -> dict:
        body = body or {}
        preview = self.local_reschedule_preview(cycle_id, body)
        expected_guard = body.get("write_guard") if isinstance(body.get("write_guard"), dict) else preview.get("write_guard")
        if (
            isinstance(body.get("write_guard"), dict)
            and str(body["write_guard"].get("fingerprint") or "")
            != str((preview.get("write_guard") or {}).get("fingerprint") or "")
        ):
            raise BaseVersionChangedError(
                "局部重排预览已过期：本期基础版本或上一期正式发布已变化，当前班表未改动；请重新生成后再确认。"
            )
        operator_name = str(body.get("operator_name") or "本机用户")
        reason = str(body.get("reason") or f"局部重排（{preview.get('objective_mode') or 'balanced'}）")
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            self._assert_write_guard_current(repo, cycle_id, expected_guard, "局部重排预览")
            base_version = self._ensure_baseline_version(repo, cycle_id)
            base_version_id = int(base_version["version_id"]) if base_version else None
            change_log_ids: list[int] = []
            applied = repo.apply_local_reschedule_cells(cycle_id, preview.get("changed_cells") or [], operator_name, reason, change_log_ids=change_log_ids)
            conflicts = self._validate_current_schedule(repo, cycle_id)
            repo.replace_conflicts(cycle_id, conflicts)
            self._refresh_rest_debt(repo, cycle_id)
            scorecard = self._refresh_scorecard(repo, cycle_id)
            version = None
            if applied > 0:
                version = self._create_version_from_current(
                    repo,
                    cycle_id,
                    "local_reschedule",
                    base_version_id=base_version_id,
                    note=reason,
                    change_log_ids=change_log_ids,
                )
            return {
                "applied": applied > 0,
                "applied_count": applied,
                "preview": preview,
                "conflicts": [self._conflict_to_dict(item) for item in conflicts],
                "scorecard": scorecard,
                "version": version,
            }

    def _local_reschedule_target(self, repo: ScheduleRepository, cycle_id: int, body: dict) -> dict:
        body_cycle_id = self._payload_int(body.get("cycle_id"))
        if body_cycle_id is not None and body_cycle_id != cycle_id:
            raise ValueError("body.cycle_id 与路径 cycle_id 不一致。")
        cycle = repo.get_cycle(cycle_id)
        raw_range = body.get("date_range") if isinstance(body.get("date_range"), dict) else {}
        start = self._local_date(raw_range.get("start_date") or raw_range.get("start") or cycle.start_date)
        end = self._local_date(raw_range.get("end_date") or raw_range.get("end") or cycle.end_date)
        if start > end:
            raise ValueError("date_range.start_date 不能晚于 end_date。")
        start = max(start, cycle.start_date)
        end = min(end, cycle.end_date)
        dates = {day for day in cycle_dates(cycle) if start <= day <= end}
        if not dates:
            raise ValueError("date_range 与当前周期没有重叠日期。")
        positions = self._local_string_list(body.get("positions"))
        employee_ids = {int(value) for value in self._local_int_list(body.get("employee_ids"))}
        objective_mode = str(body.get("objective_mode") or "balanced").strip() or "balanced"
        if objective_mode not in {"coverage_first", "fairness_first", "preference_first", "balanced"}:
            raise ValueError("objective_mode 只能是 coverage_first / fairness_first / preference_first / balanced。")
        row_axis = str(body.get("row_axis") or "date")
        column_axis = str(body.get("column_axis") or ("employee" if row_axis == "date" else "date"))
        if {row_axis, column_axis} != {"date", "employee"}:
            row_axis, column_axis = "date", "employee"
        return {
            "dates": dates,
            "positions": positions,
            "employee_ids": employee_ids,
            "include_locked": _payload_bool(body.get("include_locked"), False),
            "preserve_manual_adjustments": _payload_bool(body.get("preserve_manual_adjustments"), True),
            "objective_mode": objective_mode,
            "row_axis": row_axis,
            "column_axis": column_axis,
        }

    def _local_date(self, value: object) -> date:
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value)[:10])

    def _local_string_list(self, value: object) -> list[str]:
        if value in (None, ""):
            return []
        if isinstance(value, list):
            raw = value
        else:
            raw = _split_config_values(value)
        result: list[str] = []
        for item in raw:
            text = str(item or "").strip()
            if text and not any(_positions_match(text, existing) for existing in result):
                result.append(text)
        return result

    def _local_int_list(self, value: object) -> list[int]:
        if value in (None, ""):
            return []
        raw = value if isinstance(value, list) else _split_config_values(value)
        result: list[int] = []
        for item in raw:
            parsed = self._payload_int(item)
            if parsed is not None:
                result.append(parsed)
        return result

    def _local_reschedule_input(self, data: ScheduleInput, schedule_rows: list[dict], target: dict) -> ScheduleInput:
        days = cycle_dates(data.cycle)
        shift_by_id = {shift.id: shift for shift in data.shifts}
        rows_by_key = {
            (int(row["employee_id"]), date.fromisoformat(str(row["schedule_date"])[:10])): row
            for row in schedule_rows
        }
        locked_assignments: list[LockedAssignment] = []
        requests = list(data.requests)
        for employee in data.employees:
            for day in days:
                row = rows_by_key.get((employee.id, day))
                if row:
                    if not self._local_existing_row_mutable(row, target, shift_by_id):
                        locked_assignments.append(
                            LockedAssignment(
                                date=day,
                                employee_id=employee.id,
                                shift_id=self._payload_int(row.get("shift_id")),
                                position_name=str(row.get("position_name") or ""),
                            )
                        )
                    continue
                if not self._local_employee_day_in_scope(employee.id, day, target):
                    locked_assignments.append(LockedAssignment(date=day, employee_id=employee.id, shift_id=None, position_name=""))
                    requests.append(
                        Request(
                            employee_id=employee.id,
                            request_date=day,
                            request_type="unavailable",
                            raw_value="局部重排范围外冻结",
                            source="local_reschedule_freeze",
                        )
                    )
        demands = [
            demand
            for demand in data.demands
            if demand.date in target["dates"] and self._local_demand_matches_positions(demand, shift_by_id, target["positions"])
        ]
        forecast_intervals = [
            interval
            for interval in data.forecast_intervals
            if interval.date in target["dates"] and self._local_position_matches(interval.position_name, target["positions"])
        ]
        return ScheduleInput(
            cycle=data.cycle,
            employees=data.employees,
            shifts=data.shifts,
            demands=demands,
            requests=requests,
            backup_positions=data.backup_positions,
            locked_assignments=locked_assignments,
            position_assignments=data.position_assignments,
            forecast_intervals=forecast_intervals,
            cpd_by_assignment=data.cpd_by_assignment,
            rules=self._local_objective_rules(data.rules, target["objective_mode"]),
            rule_template=data.rule_template,
            history_shift_counts=data.history_shift_counts,
            history_stats=data.history_stats,
            previous_schedule_facts=data.previous_schedule_facts,
            upstream_schedule=data.upstream_schedule,
        )

    def _local_objective_rules(self, rules: dict[str, RuleConfig], objective_mode: str) -> dict[str, RuleConfig]:
        result = dict(rules)
        if objective_mode == "balanced":
            return result
        multipliers: dict[str, float] = {}
        if objective_mode == "coverage_first":
            multipliers = {"S01": 0.5, "S08": 0.5, "S09": 0.5, "S10": 0.5, "S11": 0.5}
        elif objective_mode == "fairness_first":
            multipliers = {"S01": 0.6, "S08": 3.0, "S09": 3.0, "S10": 3.0, "S11": 0.6}
        elif objective_mode == "preference_first":
            multipliers = {"S01": 3.0, "S08": 0.6, "S09": 0.6, "S10": 0.6, "S11": 3.0}
        for key, multiplier in multipliers.items():
            config = result.get(key)
            if config:
                result[key] = replace(config, weight=max(1, int(round(config.weight * multiplier))))
        return result

    def _local_employee_day_in_scope(self, employee_id: int, day: date, target: dict) -> bool:
        return day in target["dates"] and (not target["employee_ids"] or employee_id in target["employee_ids"])

    def _local_existing_row_mutable(self, row: dict, target: dict, shift_by_id: dict[int, Shift]) -> bool:
        day = date.fromisoformat(str(row["schedule_date"])[:10])
        employee_id = int(row["employee_id"])
        if not self._local_employee_day_in_scope(employee_id, day, target):
            return False
        if int(row.get("is_locked") or 0):
            return False
        if target["preserve_manual_adjustments"] and str(row.get("source") or "") == "manual":
            return False
        return self._local_row_matches_positions(row, shift_by_id, target["positions"])

    def _local_row_matches_positions(self, row: dict, shift_by_id: dict[int, Shift], positions: list[str]) -> bool:
        if not positions:
            return True
        shift = shift_by_id.get(self._payload_int(row.get("shift_id")) or 0)
        candidate = str(row.get("position_name") or (shift.position_name if shift else ""))
        return self._local_position_matches(candidate, positions)

    def _local_demand_matches_positions(self, demand: Demand, shift_by_id: dict[int, Shift], positions: list[str]) -> bool:
        if not positions:
            return True
        shift = shift_by_id.get(demand.shift_id)
        candidate = demand.position_name or (shift.position_name if shift else "")
        return self._local_position_matches(candidate, positions)

    def _local_position_matches(self, candidate: str, positions: list[str]) -> bool:
        if not positions:
            return True
        options = _position_options(candidate)
        return bool(options and any(_positions_match(option, target) for option in options for target in positions))

    def _merge_local_reschedule_rows(
        self,
        data: ScheduleInput,
        before_rows: list[dict],
        assignments: list[Assignment],
        target: dict,
    ) -> list[dict]:
        shift_by_id = {shift.id: shift for shift in data.shifts}
        rows_by_key = {
            (int(row["employee_id"]), str(row["schedule_date"])): dict(row)
            for row in before_rows
        }
        for key, row in list(rows_by_key.items()):
            if self._local_existing_row_mutable(row, target, shift_by_id):
                rows_by_key.pop(key, None)
        for assignment in assignments:
            key = (assignment.employee_id, assignment.date.isoformat())
            old_row = next((row for row in before_rows if int(row["employee_id"]) == assignment.employee_id and str(row["schedule_date"]) == assignment.date.isoformat()), None)
            if old_row and not self._local_existing_row_mutable(old_row, target, shift_by_id):
                continue
            if not self._local_employee_day_in_scope(assignment.employee_id, assignment.date, target):
                continue
            if not self._local_position_matches(assignment.position_name, target["positions"]):
                continue
            rows_by_key[key] = self._row_from_assignment(data, assignment)
        return sorted(rows_by_key.values(), key=lambda item: (str(item.get("schedule_date")), str(item.get("shift_code") or ""), str(item.get("employee_code") or "")))

    def _row_from_assignment(self, data: ScheduleInput, assignment: Assignment) -> dict:
        employee = next((item for item in data.employees if item.id == assignment.employee_id), None)
        shift = next((item for item in data.shifts if item.id == assignment.shift_id), None)
        return {
            "cycle_id": data.cycle.id,
            "schedule_date": assignment.date.isoformat(),
            "employee_id": assignment.employee_id,
            "employee_code": employee.employee_code if employee else "",
            "employee_name": employee.name if employee else "",
            "shift_id": assignment.shift_id,
            "shift_code": shift.shift_code if shift else "",
            "shift_name": shift.name if shift else "",
            "position_name": assignment.position_name,
            "is_backup": 1 if assignment.is_backup else 0,
            "source": assignment.source or "auto",
            "is_locked": 0,
            "status": "draft",
            "explanation": assignment.explanation or "局部重排自动生成",
        }

    def _local_changed_cells(self, data: ScheduleInput, before_rows: list[dict], after_rows: list[dict], target: dict) -> list[dict]:
        before = {(int(row["employee_id"]), str(row["schedule_date"])): row for row in before_rows}
        after = {(int(row["employee_id"]), str(row["schedule_date"])): row for row in after_rows}
        employees = {employee.id: employee for employee in data.employees}
        shift_by_id = {shift.id: shift for shift in data.shifts}
        result: list[dict] = []
        for employee_id, day_text in sorted(before.keys() | after.keys(), key=lambda item: (item[1], item[0])):
            day = date.fromisoformat(day_text[:10])
            if not self._local_employee_day_in_scope(employee_id, day, target):
                continue
            old = before.get((employee_id, day_text), {})
            new = after.get((employee_id, day_text), {})
            if target["positions"] and not (
                self._local_row_matches_positions(old, shift_by_id, target["positions"]) if old else False
            ) and not (
                self._local_row_matches_positions(new, shift_by_id, target["positions"]) if new else False
            ):
                continue
            if not self._local_cell_differs(old, new):
                continue
            employee = employees.get(employee_id)
            result.append(
                {
                    "date": day_text,
                    "employee_id": employee_id,
                    "employee_name": str(old.get("employee_name") or new.get("employee_name") or (employee.name if employee else "")),
                    "old_shift_id": self._payload_int(old.get("shift_id")),
                    "old_shift_name": str(old.get("shift_name") or ""),
                    "new_shift_id": self._payload_int(new.get("shift_id")),
                    "new_shift_name": str(new.get("shift_name") or ""),
                    "old_position_name": str(old.get("position_name") or ""),
                    "new_position_name": str(new.get("position_name") or ""),
                    "old_source": str(old.get("source") or ""),
                    "new_source": str(new.get("source") or "auto") if new else "",
                    "old_locked": bool(int(old.get("is_locked") or 0)),
                    "new_locked": bool(int(new.get("is_locked") or 0)),
                    "new_is_backup": bool(int(new.get("is_backup") or 0)),
                    "explanation": str(new.get("explanation") or "局部重排自动生成") if new else "局部重排清空",
                }
            )
        return result

    def _local_unchanged_cells(
        self,
        data: ScheduleInput,
        before_rows: list[dict],
        after_rows: list[dict],
        changed_cells: list[dict],
        target: dict,
    ) -> list[dict]:
        changed_keys = {(int(row["employee_id"]), str(row["date"])) for row in changed_cells}
        after = {(int(row["employee_id"]), str(row["schedule_date"])): row for row in after_rows}
        shift_by_id = {shift.id: shift for shift in data.shifts}
        result: list[dict] = []
        for row in before_rows:
            day_text = str(row["schedule_date"])
            employee_id = int(row["employee_id"])
            day = date.fromisoformat(day_text[:10])
            if not self._local_employee_day_in_scope(employee_id, day, target):
                continue
            if target["positions"] and not self._local_row_matches_positions(row, shift_by_id, target["positions"]):
                continue
            if (employee_id, day_text) in changed_keys:
                continue
            reason = self._local_unchanged_reason(row, target, shift_by_id)
            if reason == "locked" and not target["include_locked"]:
                continue
            current = after.get((employee_id, day_text), row)
            result.append(
                {
                    "date": day_text,
                    "employee_id": employee_id,
                    "employee_name": str(row.get("employee_name") or ""),
                    "shift_id": self._payload_int(current.get("shift_id")),
                    "shift_name": str(current.get("shift_name") or ""),
                    "position_name": str(current.get("position_name") or ""),
                    "source": str(current.get("source") or ""),
                    "is_locked": bool(int(current.get("is_locked") or 0)),
                    "unchanged_reason": reason,
                }
            )
        return result

    def _local_unchanged_reason(self, row: dict, target: dict, shift_by_id: dict[int, Shift]) -> str:
        if int(row.get("is_locked") or 0):
            return "locked"
        if target["preserve_manual_adjustments"] and str(row.get("source") or "") == "manual":
            return "manual_preserved"
        if not self._local_row_matches_positions(row, shift_by_id, target["positions"]):
            return "out_of_position_scope"
        return "unchanged"

    def _local_cell_differs(self, old: dict, new: dict) -> bool:
        return (
            self._payload_int(old.get("shift_id")) != self._payload_int(new.get("shift_id"))
            or str(old.get("position_name") or "") != str(new.get("position_name") or "")
            or str(old.get("source") or "") != str(new.get("source") or "")
            or int(old.get("is_locked") or 0) != int(new.get("is_locked") or 0)
        )

    def _hard_conflict_count(self, rows: list[dict]) -> int:
        return sum(1 for row in rows if row.get("severity") == "error")

    def _local_reschedule_warning(
        self,
        status: str,
        changed_cells: list[dict],
        score_before: int,
        score_after: int,
        hard_before: int,
        hard_after: int,
        recommended_apply: bool,
    ) -> str:
        if status not in {"optimal", "feasible"}:
            return "局部重排没有找到可行预览，当前班表不会被覆盖。"
        parts: list[str] = []
        if not changed_cells:
            parts.append("局部重排未产生可应用变化。")
        if hard_after > hard_before:
            parts.append(f"强冲突增加 {hard_after - hard_before} 条。")
        elif hard_after < hard_before:
            parts.append(f"强冲突减少 {hard_before - hard_after} 条。")
        if score_after < score_before:
            parts.append(f"评分下降 {score_before - score_after} 分。")
        elif score_after > score_before:
            parts.append(f"评分提升 {score_after - score_before} 分。")
        if not parts:
            parts.append("局部重排未发现评分或强冲突风险。")
        if not recommended_apply:
            parts.append("系统不推荐直接应用。")
        return " ".join(parts)

    def set_lock(
        self,
        cycle_id: int,
        schedule_date: date | str,
        employee_id: int,
        is_locked: bool,
        reason: str = "",
        operator_name: str = "本机用户",
    ) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            base_version = self._ensure_baseline_version(repo, cycle_id)
            base_version_id = int(base_version["version_id"]) if base_version else None
            change_log_ids: list[int] = []
            repo.set_assignment_lock(cycle_id, schedule_date, employee_id, is_locked, reason, operator_name, change_log_ids=change_log_ids)
            conflicts = self._validate_current_schedule(repo, cycle_id)
            repo.replace_conflicts(cycle_id, conflicts)
            self._refresh_rest_debt(repo, cycle_id)
            self._refresh_scorecard(repo, cycle_id)
            if change_log_ids:
                self._create_version_from_current(
                    repo,
                    cycle_id,
                    "manual_adjust",
                    base_version_id=base_version_id,
                    note=reason or ("锁定单元格" if is_locked else "解锁单元格"),
                    change_log_ids=change_log_ids,
                )
            return [self._conflict_to_dict(item) for item in conflicts]

    def preview_batch_items(self, cycle_id: int, body: dict | None) -> dict:
        """Show the operational impact before fixed items or personnel events are saved."""
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            items = self._normalize_batch_items(repo, cycle, body or {})
            impact = self._batch_items_impact(repo, cycle_id, items)
            impact["write_guard"] = self._current_write_guard(repo, cycle_id)
            return impact

    def record_employee_import_effects(self, cycle_id: int, rows: list[dict], operator_name: str = "本机用户") -> dict:
        """Refresh protected schedule state after an employee import without deleting assignments."""
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            employees = {employee.employee_code: employee for employee in repo.list_employees(active_only=False)}
            base_version = self._ensure_baseline_version(repo, cycle_id)
            base_version_id = int(base_version["version_id"]) if base_version else None
            change_log_ids: list[int] = []
            for row in rows:
                employee = employees.get(str(row.get("employee_code") or "").strip())
                leave_date = str(row.get("leave_date") or "").strip()
                if employee is None or not leave_date:
                    continue
                try:
                    effective = date.fromisoformat(leave_date)
                except ValueError:
                    continue
                if cycle.start_date <= effective <= cycle.end_date:
                    change_log_ids.append(repo.log_schedule_event(
                        cycle_id, effective, employee.id, operator_name, "人员导入：从此日期起不排班",
                        old_content="已发布安排保持不变", new_content="离职/不可排从当天生效",
                    ))
            if not change_log_ids:
                return {"recorded": False}
            conflicts = self._validate_current_schedule(repo, cycle_id)
            repo.replace_conflicts(cycle_id, conflicts)
            self._refresh_rest_debt(repo, cycle_id)
            self._refresh_scorecard(repo, cycle_id)
            version = self._create_version_from_current(
                repo, cycle_id, "manual_adjust", base_version_id=base_version_id,
                note="人员导入生效事件", change_log_ids=change_log_ids,
            )
            return {"recorded": True, "version": version, "conflicts": [self._conflict_to_dict(item) for item in conflicts]}

    def apply_batch_items(self, cycle_id: int, body: dict | None) -> dict:
        preview = self.preview_batch_items(cycle_id, body)
        body = body or {}
        expected_guard = body.get("write_guard") if isinstance(body.get("write_guard"), dict) else preview.get("write_guard")
        if (
            isinstance(body.get("write_guard"), dict)
            and str(body["write_guard"].get("fingerprint") or "")
            != str((preview.get("write_guard") or {}).get("fingerprint") or "")
        ):
            raise BaseVersionChangedError(
                "批量事项预览已过期：本期基础版本或上一期正式发布已变化，当前班表未改动；请重新生成后再确认。"
            )
        if preview["locked_conflicts"]:
            raise LockedAssignmentError("存在锁定班次冲突；请先处理锁定项后再确认，系统不会自动覆盖。")
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            self._assert_write_guard_current(repo, cycle_id, expected_guard, "批量事项预览")
            cycle = repo.get_cycle(cycle_id)
            items = self._normalize_batch_items(repo, cycle, body)
            base_version = self._ensure_baseline_version(repo, cycle_id)
            base_version_id = int(base_version["version_id"]) if base_version else None
            operator_name = str(body.get("operator_name") or "desktop")
            reason = str(body.get("reason") or "批量固定事项/人员生效")
            change_log_ids: list[int] = []
            request_rows: list[Request] = []
            for item in items:
                for day in item["dates"]:
                    if item["kind"] == "fixed_shift":
                        repo.manual_adjust(
                            cycle_id, day, item["employee_id"], item["shift_id"], True,
                            item["remark"] or "批量固定班次", operator_name,
                            position_name=item["position_name"], change_log_ids=change_log_ids,
                        )
                    elif item["kind"] == "transfer":
                        repo.upsert_position_assignment(
                            item["employee_id"], item["position_name"], day,
                            item["remark"] or "转岗生效",
                        )
                        change_log_ids.append(repo.log_schedule_event(
                            cycle_id, day, item["employee_id"], operator_name, "转岗生效",
                            old_content="原岗位资格", new_content=f"主岗位：{item['position_name']}",
                        ))
                    else:
                        request_type = "training" if item["kind"] == "training" else "leave" if item["kind"] == "leave" else "unavailable"
                        request_rows.append(Request(
                            employee_id=item["employee_id"], request_date=day, request_type=request_type,
                            leave_type=item["leave_type"], raw_value=item["remark"],
                            remarks=item["remark"], source="batch_fixed_item",
                        ))
                        change_log_ids.append(repo.log_schedule_event(
                            cycle_id, day, item["employee_id"], operator_name,
                            {"training": "培训不可排", "leave": "请假", "no_schedule": "从此日期起不排班", "unavailable": "不可排"}[item["kind"]],
                            old_content="当前安排保持不变", new_content="后续自动排班不可安排",
                        ))
            if request_rows:
                repo.add_requests(cycle_id, request_rows)
            conflicts = self._validate_current_schedule(repo, cycle_id)
            repo.replace_conflicts(cycle_id, conflicts)
            self._refresh_rest_debt(repo, cycle_id)
            scorecard = self._refresh_scorecard(repo, cycle_id)
            version = self._create_version_from_current(
                repo, cycle_id, "manual_adjust", base_version_id=base_version_id,
                note=reason, change_log_ids=change_log_ids,
            ) if change_log_ids else None
            return {
                "applied": bool(change_log_ids), "preview": preview,
                "conflicts": [self._conflict_to_dict(item) for item in conflicts],
                "scorecard": scorecard, "version": version,
            }

    def _normalize_batch_items(self, repo: ScheduleRepository, cycle: Cycle, body: dict) -> list[dict]:
        raw_items = body.get("items") or []
        if not isinstance(raw_items, list) or not raw_items:
            raise ValueError("请至少添加一项固定事项或人员变更。")
        employees = {employee.id: employee for employee in repo.list_employees(active_only=False)}
        shift_ids = {shift.id for shift in repo.list_shifts(work_only=True)}
        leave_types = {"年假", "病假", "丧假", "事假", "婚假", "产假", "产检假", "陪产假", "陪护假", "育儿假", "还休"}
        normalized: list[dict] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                raise ValueError("固定事项格式不正确。")
            kind = str(raw.get("kind") or "").strip().lower()
            if kind not in {"fixed_shift", "leave", "training", "unavailable", "no_schedule", "transfer"}:
                raise ValueError("事项类型必须是固定班次、请假、培训、不可排、从此日期起不排班或转岗。")
            raw_ids = raw.get("employee_ids") or [raw.get("employee_id")]
            employee_ids = [self._payload_int(value) for value in raw_ids] if isinstance(raw_ids, list) else [self._payload_int(raw_ids)]
            employee_ids = [value for value in employee_ids if value is not None]
            if not employee_ids or any(value not in employees for value in employee_ids):
                raise ValueError("请选择系统中存在的员工。")
            raw_start = raw.get("start_date") or raw.get("effective_date") or raw.get("date")
            if not raw_start:
                raise ValueError("请选择生效日期。")
            start = raw_start if isinstance(raw_start, date) else date.fromisoformat(str(raw_start))
            raw_end = raw.get("end_date") or raw_start
            end = raw_end if isinstance(raw_end, date) else date.fromisoformat(str(raw_end))
            if kind == "no_schedule":
                end = cycle.end_date
            if start > end:
                raise ValueError("结束日期不能早于开始日期。")
            dates = [day for day in cycle_dates(cycle) if start <= day <= end]
            if not dates:
                raise ValueError("所选日期不在当前排班周期内。")
            shift_id = self._payload_int(raw.get("shift_id"))
            if kind == "fixed_shift" and shift_id not in shift_ids:
                raise ValueError("固定班次需要选择当前可用班次。")
            position_name = str(raw.get("position_name") or "").strip()
            if kind == "transfer" and not position_name:
                raise ValueError("转岗需要选择目标岗位。")
            for employee_id in employee_ids:
                normalized.append({
                    "kind": kind, "employee_id": employee_id, "dates": dates,
                    "shift_id": shift_id, "position_name": position_name,
                    "leave_type": str(raw.get("leave_type") or ""),
                    "remark": str(raw.get("remark") or raw.get("reason") or ""),
                })
                if kind == "leave" and normalized[-1]["leave_type"] not in leave_types:
                    raise ValueError("请假需要选择具体假期类型；员工填写的“其他假期”请在班表现有事项中细分。")
        return normalized

    def _batch_items_impact(self, repo: ScheduleRepository, cycle_id: int, items: list[dict]) -> dict:
        rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        employees = {employee.id: employee for employee in repo.list_employees(active_only=False)}
        backups = repo.backup_positions_by_employee()
        demands = {(str(item.date), item.shift_id, item.position_name): item for item in repo.list_demands(cycle_id)}
        impacted: list[dict] = []
        for row in rows:
            row_day = date.fromisoformat(str(row["schedule_date"]))
            for item in items:
                if int(row["employee_id"]) != item["employee_id"] or row_day not in item["dates"]:
                    continue
                if item["kind"] == "fixed_shift" and row.get("shift_id") == item["shift_id"]:
                    continue
                if item["kind"] == "transfer":
                    current_position = str(row.get("position_name") or "")
                    has_backup = any(_positions_match(backup, current_position) for backup in backups.get(item["employee_id"], set()))
                    if _positions_match(item["position_name"], current_position) or has_backup:
                        continue
                impacted.append({
                    "employee_id": int(row["employee_id"]), "employee_name": str(row.get("employee_name") or employees[int(row["employee_id"])].name),
                    "date": str(row["schedule_date"]), "shift_id": row.get("shift_id"), "shift_name": str(row.get("shift_name") or ""),
                    "position_name": str(row.get("position_name") or ""), "is_locked": bool(int(row.get("is_locked") or 0)),
                    "reason": {"fixed_shift": "将改为固定班次", "leave": "请假当天不可排", "training": "培训当天整班不可排", "unavailable": "不可排", "no_schedule": "从此日期起不排班", "transfer": "转岗后原岗位不再可排"}[item["kind"]],
                })
                break
        locked_conflicts = [item for item in impacted if item["is_locked"]]
        gaps: list[dict] = []
        for item in impacted:
            key = (item["date"], item["shift_id"], item["position_name"])
            demand = demands.get(key)
            if not demand:
                continue
            assigned = sum(1 for row in rows if str(row.get("schedule_date")) == item["date"] and row.get("shift_id") == item["shift_id"] and _positions_match(str(row.get("position_name") or ""), item["position_name"]))
            gap = max(0, int(demand.minimum_staff) - (assigned - 1))
            if gap:
                gaps.append({"date": item["date"], "shift_id": item["shift_id"], "position_name": item["position_name"], "minimum_staff": int(demand.minimum_staff), "assigned_after_event": assigned - 1, "gap": gap})
        return {
            "items": [{**item, "dates": [day.isoformat() for day in item["dates"]]} for item in items],
            "affected_assignments": impacted, "locked_conflicts": locked_conflicts,
            "staffing_gaps": gaps, "summary": {
                "affected_assignments": len(impacted), "locked_conflicts": len(locked_conflicts), "staffing_gaps": len(gaps),
            },
        }
