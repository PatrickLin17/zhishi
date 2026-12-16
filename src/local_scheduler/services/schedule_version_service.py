from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import date, datetime, timedelta

from local_scheduler.position_scope import position_scope_contract
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.rules import RULE_TEMPLATE_CONFIG_KEY
from local_scheduler.services.schedule_preview_repository import _PreviewScheduleRepository
from local_scheduler.services.schedule_service_errors import BaseVersionChangedError
from local_scheduler.services.schedule_service_values import (
    any_position_matches as _any_position_matches,
    positions_match as _positions_match,
)
from local_scheduler.solver.scheduler import _time_minutes


VERSION_ACTION_LABELS = {
    "baseline": "初始版本",
    "auto_run": "自动排班",
    "manual_adjust": "人工调整",
    "local_reschedule": "局部重排",
    "import_adjustment": "导入调整",
    "rollback": "版本回滚",
}


class ScheduleVersionServiceMixin:
    def change_log_rows(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            return [dict(row) for row in ScheduleRepository(conn).list_change_log_rows(cycle_id)]

    def ensure_baseline_version(self, cycle_id: int) -> dict | None:
        with self.db.session() as conn:
            return self._ensure_baseline_version(ScheduleRepository(conn), cycle_id)

    def list_versions(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            self._ensure_baseline_version(repo, cycle_id)
            versions = repo.list_schedule_versions(cycle_id)
            for version in versions:
                version["rule_template"] = self._normalize_rule_template_snapshot(version.get("rule_template"))
                if version.get("score_snapshot"):
                    score_snapshot = dict(version["score_snapshot"])
                    score_snapshot["rule_template"] = self._normalize_rule_template_snapshot(
                        score_snapshot.get("rule_template")
                    )
                    version["score_snapshot"] = score_snapshot
            return versions


    def schedule_view_summary(
        self,
        cycle_id: int,
        purpose: str,
        week_start: date | str | None = None,
        version_id: int | None = None,
        position_scope: object | None = None,
    ) -> dict:
        normalized_purpose = str(purpose or "").strip().lower()
        if normalized_purpose not in {"execution", "version_check"}:
            raise ValueError("用途仅支持 execution（正式执行观察）或 version_check（班表版本检查）。")
        if normalized_purpose == "execution" and version_id is not None:
            raise ValueError("正式执行观察始终绑定当前未撤回发布，不能指定其他版本。")

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            requested_start = date.fromisoformat(str(week_start)) if week_start else cycle.start_date
            if requested_start < cycle.start_date or requested_start > cycle.end_date:
                raise ValueError("周起始日期必须位于所选排班周期内。")
            requested_end = min(cycle.end_date, requested_start + timedelta(days=6))
            publication_status = self._publication_status_from_repo(repo, cycle_id)
            current_version = repo.current_schedule_version(cycle_id)
            execution_publication = repo.current_schedule_publication(cycle_id)

            source_publication = None
            source_kind = ""
            if normalized_purpose == "execution":
                source_publication = execution_publication
                source_version = (
                    repo.get_schedule_version(cycle_id, int(source_publication["version_id"]))
                    if source_publication is not None
                    else None
                )
                source_kind = "execution_version" if source_version is not None else ""
                empty_status = "no_execution_publication"
                empty_label = "当前没有正在执行的正式班表"
            else:
                source_version = (
                    repo.get_schedule_version(cycle_id, int(version_id))
                    if version_id is not None
                    else current_version
                )
                if version_id is not None and source_version is None:
                    raise ValueError("找不到指定班表版本。")
                source_kind = (
                    "working_version"
                    if source_version is not None and bool(source_version.get("is_current"))
                    else "historical_version" if source_version is not None else ""
                )
                empty_status = "no_working_version"
                empty_label = "当前还没有可检查的班表版本"

            rows = (
                repo.list_schedule_version_assignment_rows(cycle_id, int(source_version["version_id"]))
                if source_version is not None
                else []
            )
            frozen_scope = list(source_version.get("position_scope") or []) if source_version is not None else []
            row_positions = sorted({str(row.get("position_name") or "").strip() for row in rows if str(row.get("position_name") or "").strip()})
            known_positions = list(dict.fromkeys([*frozen_scope, *row_positions, *repo.position_defaults().keys()]))
            selected_scope = self._schedule_summary_position_scope(position_scope, frozen_scope, known_positions)
            scope_contract = position_scope_contract(selected_scope)

            if source_version is None:
                request_identity = {
                    "purpose": normalized_purpose,
                    "cycle_id": int(cycle_id),
                    "week_start": requested_start.isoformat(),
                    "week_end": requested_end.isoformat(),
                    "version_id": None,
                    "publication_id": None,
                    "position_scope": list(scope_contract["position_scope"]),
                }
                request_identity["fingerprint"] = self._fingerprint_payload(request_identity)
                return {
                    "cycle_id": int(cycle_id),
                    "purpose": normalized_purpose,
                    "status": empty_status,
                    "status_label": empty_label,
                    "cycle": {
                        "name": cycle.name,
                        "start_date": cycle.start_date.isoformat(),
                        "end_date": cycle.end_date.isoformat(),
                    },
                    "week": {"start_date": requested_start.isoformat(), "end_date": requested_end.isoformat()},
                    "request_identity": request_identity,
                    "source": None,
                    **scope_contract,
                    "totals": {"assignments": 0, "employees": 0, "planned_hours": 0.0, "gaps": 0, "conflicts": 0, "errors": 0, "warnings": 0},
                    "days": [],
                    "shifts": [],
                    "employees": [],
                    "issues": [],
                }

            version_id_value = int(source_version["version_id"])
            publication_rows = repo.list_schedule_publications(cycle_id)
            hours_publication = source_publication
            if hours_publication is None:
                hours_publication = next(
                    (
                        item for item in publication_rows
                        if int(item.get("version_id") or 0) == version_id_value and item.get("action") != "withdraw"
                    ),
                    None,
                )
            frozen_facts = list(hours_publication.get("facts") or []) if hours_publication is not None else []
            facts_by_assignment = {
                (str(item.get("schedule_date") or ""), int(item.get("employee_id") or 0), int(item.get("shift_id") or 0)): item
                for item in frozen_facts
            }
            shifts_by_id = {shift.id: shift for shift in repo.list_shifts(work_only=False)}
            scope_set = set(scope_contract["position_scope"])

            def row_in_scope(row: dict) -> bool:
                position_name = str(row.get("position_name") or "").strip()
                return not scope_set or not position_name or _any_position_matches(position_name, scope_set)

            all_week_rows = [
                dict(row) for row in rows
                if requested_start.isoformat() <= str(row.get("schedule_date") or "") <= requested_end.isoformat()
            ]
            week_rows = [row for row in all_week_rows if row_in_scope(row)]
            row_lookup = {
                (str(row.get("schedule_date") or ""), int(row.get("employee_id") or 0), int(row.get("shift_id") or 0)): row
                for row in all_week_rows
            }

            def assignment_time(row: dict) -> tuple[str, str, float, bool]:
                key = (
                    str(row.get("schedule_date") or ""),
                    int(row.get("employee_id") or 0),
                    int(row.get("shift_id") or 0),
                )
                fact = facts_by_assignment.get(key)
                shift = shifts_by_id.get(int(row.get("shift_id") or 0))
                start_time = str((fact or {}).get("start_time") or (shift.start_time if shift else ""))
                end_time = str((fact or {}).get("end_time") or (shift.end_time if shift else ""))
                if not start_time or not end_time:
                    return start_time, end_time, 0.0, False
                start_minutes = _time_minutes(start_time)
                end_minutes = _time_minutes(end_time)
                if end_minutes <= start_minutes:
                    end_minutes += 24 * 60
                return start_time, end_time, round((end_minutes - start_minutes) / 60, 2), True

            conflict_rows = [dict(item) for item in source_version.get("conflict_snapshot") or []]
            issues: list[dict] = []
            for conflict in conflict_rows:
                conflict_date = str(conflict.get("conflict_date") or conflict.get("date") or "")
                if conflict_date and not (requested_start.isoformat() <= conflict_date <= requested_end.isoformat()):
                    continue
                metadata = conflict.get("metadata") if isinstance(conflict.get("metadata"), dict) else {}
                position_name = self._schedule_summary_conflict_position(conflict, metadata, row_lookup, all_week_rows)
                if scope_set and position_name and not _any_position_matches(position_name, scope_set):
                    continue
                gap_count = int(conflict.get("gap_count") or metadata.get("gap_count") or metadata.get("shortage") or 0)
                if str(conflict.get("conflict_type") or "") != "demand_shortage":
                    gap_count = 0
                issues.append({
                    "conflict_date": conflict_date,
                    "shift_id": self._payload_int(conflict.get("shift_id")),
                    "employee_id": self._payload_int(conflict.get("employee_id")),
                    "employee_name": str(conflict.get("employee_name") or ""),
                    "position_name": position_name,
                    "conflict_type": str(conflict.get("conflict_type") or ""),
                    "severity": str(conflict.get("severity") or "warning"),
                    "message": str(conflict.get("message") or conflict.get("explain_text") or ""),
                    "next_action": str(conflict.get("next_best_action") or conflict.get("suggestion") or ""),
                    "required_count": conflict.get("required_count", metadata.get("required_count")),
                    "assigned_count": conflict.get("assigned_count", metadata.get("assigned_count")),
                    "gap_count": gap_count,
                })

            shift_groups: dict[tuple[str, int, str], dict] = {}
            employee_groups: dict[int, dict] = {}
            for row in week_rows:
                schedule_date = str(row.get("schedule_date") or "")
                shift_id = int(row.get("shift_id") or 0)
                employee_id = int(row.get("employee_id") or 0)
                position_name = str(row.get("position_name") or "")
                start_time, end_time, planned_hours, hours_complete = assignment_time(row)
                shift = shifts_by_id.get(shift_id)
                group_key = (schedule_date, shift_id, position_name)
                group = shift_groups.setdefault(group_key, {
                    "date": schedule_date,
                    "shift_id": shift_id or None,
                    "shift_code": str(row.get("shift_code") or (shift.shift_code if shift else "")),
                    "shift_name": str(row.get("shift_name") or (shift.name if shift else "")),
                    "start_time": start_time,
                    "end_time": end_time,
                    "position_name": position_name,
                    "assigned_count": 0,
                    "planned_hours": 0.0,
                    "gap_count": 0,
                    "conflict_count": 0,
                    "error_count": 0,
                    "warning_count": 0,
                    "employee_ids": [],
                })
                group["assigned_count"] += 1
                group["planned_hours"] = round(float(group["planned_hours"]) + planned_hours, 2)
                group["employee_ids"].append(employee_id)

                employee = employee_groups.setdefault(employee_id, {
                    "employee_id": employee_id,
                    "employee_code": str(row.get("employee_code") or ""),
                    "employee_name": str(row.get("employee_name") or ""),
                    "positions": set(),
                    "assignment_count": 0,
                    "planned_hours": 0.0,
                    "hours_complete": True,
                    "conflict_count": 0,
                    "error_count": 0,
                    "warning_count": 0,
                })
                if position_name:
                    employee["positions"].add(position_name)
                employee["assignment_count"] += 1
                employee["planned_hours"] = round(float(employee["planned_hours"]) + planned_hours, 2)
                employee["hours_complete"] = bool(employee["hours_complete"] and hours_complete)

            for issue in issues:
                issue_date = str(issue.get("conflict_date") or "")
                shift_id = int(issue.get("shift_id") or 0)
                position_name = str(issue.get("position_name") or "")
                candidate_keys = [
                    key for key in shift_groups
                    if key[0] == issue_date and key[1] == shift_id and (not position_name or _positions_match(key[2], position_name))
                ]
                if len(candidate_keys) == 1:
                    group_key = candidate_keys[0]
                else:
                    group_key = (issue_date, shift_id, position_name)
                if issue_date and shift_id and group_key not in shift_groups:
                    shift = shifts_by_id.get(shift_id)
                    shift_groups[group_key] = {
                        "date": issue_date,
                        "shift_id": shift_id,
                        "shift_code": shift.shift_code if shift else "",
                        "shift_name": shift.name if shift else "",
                        "start_time": shift.start_time if shift else "",
                        "end_time": shift.end_time if shift else "",
                        "position_name": position_name,
                        "assigned_count": int(issue.get("assigned_count") or 0),
                        "planned_hours": 0.0,
                        "gap_count": 0,
                        "conflict_count": 0,
                        "error_count": 0,
                        "warning_count": 0,
                        "employee_ids": [],
                    }
                group = shift_groups.get(group_key)
                if group is not None:
                    group["gap_count"] = max(int(group["gap_count"]), int(issue.get("gap_count") or 0))
                    group["conflict_count"] += 1
                    count_key = "error_count" if issue.get("severity") == "error" else "warning_count"
                    group[count_key] += 1
                employee_id = self._payload_int(issue.get("employee_id"))
                if employee_id is not None:
                    employee = employee_groups.setdefault(employee_id, {
                        "employee_id": employee_id,
                        "employee_code": "",
                        "employee_name": str(issue.get("employee_name") or ""),
                        "positions": set(),
                        "assignment_count": 0,
                        "planned_hours": 0.0,
                        "hours_complete": True,
                        "conflict_count": 0,
                        "error_count": 0,
                        "warning_count": 0,
                    })
                    if position_name:
                        employee["positions"].add(position_name)
                    employee["conflict_count"] += 1
                    count_key = "error_count" if issue.get("severity") == "error" else "warning_count"
                    employee[count_key] += 1

            shift_summaries = sorted(shift_groups.values(), key=lambda item: (item["date"], item["start_time"], item["shift_code"], item["position_name"]))
            day_groups: dict[str, dict] = {}
            for item in shift_summaries:
                day = day_groups.setdefault(item["date"], {
                    "date": item["date"],
                    "shift_count": 0,
                    "assigned_count": 0,
                    "planned_hours": 0.0,
                    "gap_count": 0,
                    "conflict_count": 0,
                    "error_count": 0,
                    "warning_count": 0,
                })
                day["shift_count"] += 1
                day["assigned_count"] += int(item["assigned_count"])
                day["planned_hours"] = round(float(day["planned_hours"]) + float(item["planned_hours"]), 2)
                day["gap_count"] += int(item["gap_count"])
                day["conflict_count"] += int(item["conflict_count"])
                day["error_count"] += int(item["error_count"])
                day["warning_count"] += int(item["warning_count"])

            employee_summaries = []
            for employee in sorted(employee_groups.values(), key=lambda item: (item["employee_code"], item["employee_name"], item["employee_id"])):
                employee_summaries.append({
                    **{key: value for key, value in employee.items() if key != "positions"},
                    "positions": sorted(employee["positions"]),
                })

            publication_id = int(source_publication["publication_id"]) if source_publication is not None else None
            request_identity = {
                "purpose": normalized_purpose,
                "cycle_id": int(cycle_id),
                "week_start": requested_start.isoformat(),
                "week_end": requested_end.isoformat(),
                "version_id": version_id_value,
                "publication_id": publication_id,
                "position_scope": list(scope_contract["position_scope"]),
            }
            request_identity["fingerprint"] = self._fingerprint_payload(request_identity)
            errors = sum(1 for item in issues if item["severity"] == "error")
            warnings = len(issues) - errors
            hours_basis = "publication_frozen_times" if frozen_facts else "current_shift_definitions"
            delivery_attention = None
            if normalized_purpose == "execution" and source_publication is not None:
                delivery_summary = repo.schedule_publication_delivery_summary(int(source_publication["publication_id"]))
                if int(delivery_summary.get("unconfirmed") or 0) > 0:
                    delivery_attention = {
                        "publication_id": int(source_publication["publication_id"]),
                        "total": int(delivery_summary.get("total") or 0),
                        "pending": int(delivery_summary.get("pending") or 0),
                        "delivered": int(delivery_summary.get("delivered") or 0),
                        "confirmed": int(delivery_summary.get("confirmed") or 0),
                        "unconfirmed": int(delivery_summary.get("unconfirmed") or 0),
                        "needs_reconfirmation": int(delivery_summary.get("needs_reconfirmation") or 0),
                    }
            return {
                "cycle_id": int(cycle_id),
                "purpose": normalized_purpose,
                "status": "ready",
                "status_label": "正式执行摘要已就绪" if normalized_purpose == "execution" else "班表版本摘要已就绪",
                "cycle": {
                    "name": cycle.name,
                    "start_date": cycle.start_date.isoformat(),
                    "end_date": cycle.end_date.isoformat(),
                },
                "week": {"start_date": requested_start.isoformat(), "end_date": requested_end.isoformat()},
                "request_identity": request_identity,
                "source": {
                    "kind": source_kind,
                    "version_id": version_id_value,
                    "version_name": str(source_version.get("version_name") or ""),
                    "version_created_at": str(source_version.get("created_at") or ""),
                    "is_current": bool(source_version.get("is_current")),
                    "publication_id": publication_id,
                    "publication_action": str(source_publication.get("action") or "") if source_publication is not None else "",
                    "published_at": str(source_publication.get("created_at") or "") if source_publication is not None else "",
                    "current_publication_state": str(publication_status.get("state") or ""),
                    "hours_basis": hours_basis,
                    "hours_publication_id": int(hours_publication["publication_id"]) if hours_publication is not None else None,
                    "frozen_position_scope": frozen_scope,
                },
                **scope_contract,
                "totals": {
                    "assignments": len(week_rows),
                    "employees": len(employee_summaries),
                    "planned_hours": round(sum(float(item["planned_hours"]) for item in employee_summaries), 2),
                    "gaps": sum(int(item["gap_count"]) for item in shift_summaries),
                    "conflicts": len(issues),
                    "errors": errors,
                    "warnings": warnings,
                },
                "days": sorted(day_groups.values(), key=lambda item: item["date"]),
                "shifts": shift_summaries,
                "employees": employee_summaries,
                "issues": issues,
                "delivery_attention": delivery_attention,
            }

    @staticmethod
    def _schedule_summary_position_scope(
        requested_scope: object | None,
        frozen_scope: list[str],
        known_positions: list[str],
    ) -> list[str]:
        if requested_scope is None:
            return list(frozen_scope)
        if isinstance(requested_scope, (str, bytes)) or not hasattr(requested_scope, "__iter__"):
            raise ValueError("岗位范围必须是一个或多个岗位名称。")
        allowed_positions = frozen_scope or known_positions
        normalized: list[str] = []
        unknown: list[str] = []
        for raw in requested_scope:
            name = str(raw or "").strip()
            if not name:
                continue
            canonical = next((item for item in allowed_positions if item == name or _positions_match(item, name)), None)
            if canonical is None:
                unknown.append(name)
            elif canonical not in normalized:
                normalized.append(canonical)
        if unknown:
            raise ValueError(f"所选岗位不存在于该班表口径：{'、'.join(dict.fromkeys(unknown))}。")
        if not normalized:
            raise ValueError("请至少选择一个班表岗位。")
        return normalized

    def _schedule_summary_conflict_position(
        self,
        conflict: dict,
        metadata: dict,
        row_lookup: dict[tuple[str, int, int], dict],
        week_rows: list[dict],
    ) -> str:
        direct = str(conflict.get("position_name") or metadata.get("position_name") or "").strip()
        if direct:
            return direct
        for option in conflict.get("repair_options") or metadata.get("repair_options") or []:
            params = option.get("action_payload") if isinstance(option, dict) and isinstance(option.get("action_payload"), dict) else {}
            candidate = str(params.get("position_name") or "").strip()
            if candidate:
                return candidate
        conflict_date = str(conflict.get("conflict_date") or conflict.get("date") or "")
        employee_id = self._payload_int(conflict.get("employee_id"))
        shift_id = self._payload_int(conflict.get("shift_id"))
        if conflict_date and employee_id is not None:
            if shift_id is not None:
                row = row_lookup.get((conflict_date, employee_id, shift_id))
                if row is not None:
                    return str(row.get("position_name") or "")
            employee_positions = {
                str(row.get("position_name") or "").strip()
                for row in week_rows
                if str(row.get("schedule_date") or "") == conflict_date
                and int(row.get("employee_id") or 0) == employee_id
                and str(row.get("position_name") or "").strip()
            }
            if len(employee_positions) == 1:
                return next(iter(employee_positions))
        matching_positions = {
            str(row.get("position_name") or "").strip()
            for row in week_rows
            if str(row.get("schedule_date") or "") == conflict_date
            and (shift_id is None or int(row.get("shift_id") or 0) == shift_id)
            and str(row.get("position_name") or "").strip()
        }
        return next(iter(matching_positions)) if len(matching_positions) == 1 else ""


    @staticmethod
    def _fingerprint_payload(payload: dict) -> str:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _upstream_schedule_with_basis(self, upstream_schedule: dict) -> dict:
        item = dict(upstream_schedule or {})
        basis = {
            "status": str(item.get("status") or ""),
            "cycle_id": self._payload_int(item.get("cycle_id")),
            "publication_id": self._payload_int(item.get("publication_id")),
            "version_id": self._payload_int(item.get("version_id")),
            "fingerprint": str(item.get("fingerprint") or ""),
            "candidate_cycle_ids": sorted(
                int(value)
                for value in item.get("candidate_cycle_ids") or []
                if self._payload_int(value) is not None
            ),
        }
        item["basis_fingerprint"] = self._fingerprint_payload(basis)
        return item

    def _write_guard_from_parts(
        self,
        base_version_id: int | None,
        upstream_schedule: dict,
        input_fingerprint: str = "",
    ) -> dict:
        upstream = self._upstream_schedule_with_basis(upstream_schedule)
        basis = {
            "base_version_id": base_version_id,
            "upstream_basis_fingerprint": upstream["basis_fingerprint"],
            "input_fingerprint": str(input_fingerprint or ""),
        }
        return {
            "base_version_id": base_version_id,
            "upstream_schedule": upstream,
            "input_fingerprint": basis["input_fingerprint"],
            "fingerprint": self._fingerprint_payload(basis),
        }

    def _schedule_input_fingerprint(self, repo: ScheduleRepository, cycle_id: int) -> str:
        """Fingerprint raw server facts without repeating solver preprocessing."""
        cycle = repo.get_cycle(cycle_id)
        cycle_start = cycle.start_date.isoformat()
        cycle_end = cycle.end_date.isoformat()

        def rows(sql: str, params: tuple = ()) -> list[dict]:
            return [dict(row) for row in repo.conn.execute(sql, params).fetchall()]

        payload = {
            "cycle": {"id": cycle.id, "start": cycle_start, "end": cycle_end},
            "positions": rows("SELECT * FROM position ORDER BY id"),
            "employees": rows("SELECT * FROM employee ORDER BY id"),
            "backups": rows("SELECT * FROM backup_capability ORDER BY employee_id, position_name, id"),
            "shifts": rows("SELECT * FROM shift ORDER BY id"),
            "staffing_defaults": rows("SELECT * FROM position_shift_staffing ORDER BY position_name, shift_id, id"),
            "demands": rows("SELECT * FROM demand_forecast WHERE cycle_id = ? ORDER BY demand_date, shift_id, position_name, id", (cycle_id,)),
            "forecasts": rows("SELECT * FROM forecast_interval WHERE cycle_id = ? ORDER BY forecast_date, position_name, start_minute, id", (cycle_id,)),
            "requests": rows("SELECT * FROM schedule_request WHERE cycle_id = ? ORDER BY request_date, employee_id, id", (cycle_id,)),
            "locked_schedule": rows("SELECT * FROM schedule_detail WHERE cycle_id = ? AND is_locked = 1 ORDER BY schedule_date, employee_id, id", (cycle_id,)),
            "position_assignments": rows("SELECT * FROM position_assignment WHERE effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?) ORDER BY employee_id, effective_from, id", (cycle_end, cycle_start)),
            "productivity": rows("SELECT * FROM productivity WHERE (effective_from IS NULL OR effective_from <= ?) AND (effective_to IS NULL OR effective_to >= ?) ORDER BY employee_id, position_name, effective_from, id", (cycle_end, cycle_start)),
            "rules": rows("SELECT rule_key, is_enabled, params_json, weight FROM rule_config ORDER BY rule_key"),
            "template": rows("SELECT key, value FROM app_config WHERE key = ?", (RULE_TEMPLATE_CONFIG_KEY,)),
            "calendar_policy": rows("SELECT holiday_date, holiday_name, day_type, staffing_mode FROM local_holiday WHERE holiday_date BETWEEN ? AND ? ORDER BY holiday_date, id", (cycle_start, cycle_end)),
        }
        return self._fingerprint_payload(payload)

    def _current_write_guard(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        upstream_schedule: dict | None = None,
    ) -> dict:
        current = repo.current_schedule_version(cycle_id)
        base_version_id = int(current["version_id"]) if current else None
        if upstream_schedule is None:
            cycle = repo.get_cycle(cycle_id)
            _, upstream_schedule = self._previous_published_schedule_context(repo, cycle)
        return self._write_guard_from_parts(
            base_version_id,
            upstream_schedule,
            self._schedule_input_fingerprint(repo, cycle_id),
        )

    def _assert_write_guard_current(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        expected_guard: dict | None,
        stale_subject: str,
    ) -> dict:
        current_guard = self._current_write_guard(repo, cycle_id)
        expected_fingerprint = str((expected_guard or {}).get("fingerprint") or "")
        if expected_fingerprint and expected_fingerprint != current_guard["fingerprint"]:
            raise BaseVersionChangedError(
                f"{stale_subject}已过期：班表版本、排班输入或上一期正式发布已变化，当前班表未改动；请重新生成后再确认。"
            )
        return current_guard

    def create_version_from_current(
        self,
        cycle_id: int,
        action: str,
        base_version_id: int | None = None,
        version_name: str = "",
        note: str = "",
        change_log_ids: list[int] | None = None,
    ) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            if base_version_id is None:
                current = repo.current_schedule_version(cycle_id)
                base_version_id = int(current["version_id"]) if current else None
            return self._create_version_from_current(
                repo,
                cycle_id,
                action,
                base_version_id=base_version_id,
                version_name=version_name,
                note=note,
                change_log_ids=change_log_ids,
            )

    def rename_version(self, cycle_id: int, version_id: int, version_name: str, note: str | None = None) -> dict:
        clean_name = str(version_name or "").strip()
        if not clean_name:
            raise ValueError("version_name is required.")
        with self.db.session() as conn:
            return ScheduleRepository(conn).update_schedule_version_name(cycle_id, version_id, clean_name, note)

    def get_version_matrix(
        self,
        cycle_id: int,
        version_id: int,
        row_axis: str = "date",
        column_axis: str = "employee",
        employee_label_fields: list[str] | None = None,
    ) -> dict:
        if {row_axis, column_axis} != {"date", "employee"}:
            raise ValueError("班表矩阵只支持日期和员工两个轴互换。")
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            version = repo.get_schedule_version(cycle_id, version_id)
            if not version:
                raise ValueError("找不到指定班表版本。")
            data = self._load_input(repo, cycle_id)
            rows = repo.list_schedule_version_assignment_rows(cycle_id, version_id)
            matrix = self._schedule_matrix_from_rows(data, rows, row_axis, column_axis, employee_label_fields)
            matrix["version"] = version
            return matrix

    def compare_versions(self, cycle_id: int, left_version_id: int, right_version_id: int) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            left = repo.get_schedule_version(cycle_id, left_version_id)
            right = repo.get_schedule_version(cycle_id, right_version_id)
            if not left or not right:
                raise ValueError("找不到要对比的班表版本。")
            left_rows = repo.list_schedule_version_assignment_rows(cycle_id, left_version_id)
            right_rows = repo.list_schedule_version_assignment_rows(cycle_id, right_version_id)
        return self._version_diff(left, right, left_rows, right_rows)

    def version_fairness_snapshot(self, cycle_id: int, version_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            version = repo.get_schedule_version(cycle_id, version_id)
            if not version:
                raise ValueError("找不到指定班表版本。")
            snapshot = [self._fairness_ledger_row_to_dict(row) for row in version.get("fairness_snapshot") or []]
            if snapshot:
                return snapshot
            return self._build_version_fairness_snapshot(repo, cycle_id, version_id)

    def _build_version_fairness_snapshot(self, repo: ScheduleRepository, cycle_id: int, version_id: int) -> list[dict]:
        version_rows = repo.list_schedule_version_assignment_rows(cycle_id, version_id)
        preview_repo = _PreviewScheduleRepository(repo, version_rows)
        rest_debt_rows = self._compute_rest_debt_rows(preview_repo, cycle_id)
        preview_repo = _PreviewScheduleRepository(repo, version_rows, [], rest_debt_rows)
        cycle = repo.get_cycle(cycle_id)
        rows = self._compute_fairness_ledger_rows(
            preview_repo,
            cycle_id,
            self._previous_cumulative_before_cycle(repo, cycle_id),
        )
        result = []
        for row in rows:
            item = {
                **row,
                "cycle_id": cycle.id,
                "cycle_name": cycle.name,
                "cycle_start_date": cycle.start_date.isoformat(),
                "cycle_end_date": cycle.end_date.isoformat(),
                "current_employee_status": row.get("employee_status", ""),
            }
            result.append(self._fairness_ledger_row_to_dict(item))
        return result

    def _previous_cumulative_before_cycle(self, repo: ScheduleRepository, cycle_id: int) -> dict[int, int]:
        target = repo.get_cycle(cycle_id)
        result: dict[int, int] = {}
        for raw in repo.list_fairness_ledger_rows(include_inactive=True):
            row = dict(raw)
            if int(row["cycle_id"]) == cycle_id:
                continue
            cycle_end = date.fromisoformat(str(row.get("cycle_end_date") or target.start_date.isoformat())[:10])
            if cycle_end > target.end_date:
                continue
            result[int(row["employee_id"])] = int(row.get("rest_debt_cumulative") or 0)
        return result

    def rollback_to_version(
        self,
        cycle_id: int,
        version_id: int,
        operator_name: str = "本机用户",
        note: str = "",
    ) -> dict:
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            target = repo.get_schedule_version(cycle_id, version_id)
            if not target:
                raise ValueError("找不到指定班表版本。")
            current = repo.current_schedule_version(cycle_id)
            target_policy = target.get("policy_snapshot") or {}
            target_rules = target.get("rule_snapshot") or {}
            run_config = repo.get_schedule_run_config(cycle_id) or {}
            repo.replace_schedule_run_config(
                cycle_id,
                dict(target.get("rule_template") or run_config.get("template") or self._active_rule_template(repo)),
                dict(target_rules or run_config.get("rule_snapshot") or {}),
                policy_snapshot=self._policy_snapshot(target_policy or run_config.get("policy_snapshot")),
                position_scope=list(target.get("position_scope") or run_config.get("position_scope") or []),
                backup_mode=str(target.get("backup_mode") or run_config.get("backup_mode") or "disabled"),
            )
            repo.restore_schedule_version_assignments(cycle_id, version_id)
            rollback_data = self._load_input(repo, cycle_id, policy_snapshot=self._policy_snapshot(target_policy or run_config.get("policy_snapshot")))
            if target_rules:
                rollback_data = replace(rollback_data, rules=self._rules_from_snapshot(rollback_data.rules, target_rules))
            current_conflicts = self._validate_current_schedule(repo, cycle_id, data=rollback_data)
            repo.replace_conflicts(cycle_id, current_conflicts)
            self._refresh_rest_debt(repo, cycle_id, data=rollback_data)
            scorecard = self._refresh_scorecard(repo, cycle_id)
            rollback_note = note or f"由 {operator_name} 回滚到版本 {target['version_name']}（#{target['version_id']}）"
            version = self._create_version_from_current(
                repo,
                cycle_id,
                "rollback",
                base_version_id=int(current["version_id"]) if current else None,
                version_name=f"回滚到 {target['version_name']}",
                note=rollback_note,
            )
            conflicts = [self._conflict_to_dict(item) for item in current_conflicts]
            return {
                "rolled_back": True,
                "target_version": target,
                "version": version,
                "conflicts": conflicts,
                "scorecard": scorecard,
            }

    def _with_solve_score_breakdown(self, scorecard: dict, solve_score_breakdown: list[dict]) -> dict:
        payload = dict(scorecard or {})
        if solve_score_breakdown:
            payload["solve_score_breakdown"] = [dict(item) for item in solve_score_breakdown]
        else:
            payload.pop("solve_score_breakdown", None)
        return payload

    def _default_version_name(self, action: str) -> str:
        label = VERSION_ACTION_LABELS.get(action, action or "版本")
        if action == "baseline":
            return label
        return f"{label} {datetime.now().strftime('%Y-%m-%d %H:%M')}"

    def _version_snapshot_payload(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        scorecard_override: dict | None = None,
    ) -> tuple[dict, dict, dict, list[dict], list[dict], dict, list[dict], list[str], str]:
        self._refresh_fairness_ledger(repo, cycle_id)
        scorecard = dict(scorecard_override) if scorecard_override is not None else self._refresh_scorecard(repo, cycle_id, refresh_ledger=False)
        run_config = repo.get_schedule_run_config(cycle_id) or {}
        rule_template = dict(scorecard.get("rule_template") or run_config.get("template") or self._active_rule_template(repo))
        rule_snapshot = dict(run_config.get("rule_snapshot") or self._rule_snapshot(self._load_input(repo, cycle_id).rules))
        policy_snapshot = self._policy_snapshot(scorecard.get("staffing_policy") or run_config.get("policy_snapshot"))
        conflicts = [self._conflict_row_to_dict(dict(row)) for row in repo.list_conflict_rows(cycle_id)]
        fairness_rows = [
            self._fairness_ledger_row_to_dict(dict(row))
            for row in repo.list_fairness_ledger_rows(cycle_id)
        ]
        forecast_snapshot = self._forecast_rows_from_repo(repo, cycle_id)
        scope_contract = position_scope_contract(
            run_config.get("position_scope") or [],
            run_config.get("backup_mode"),
        )
        return (
            rule_template,
            rule_snapshot,
            scorecard,
            conflicts,
            fairness_rows,
            policy_snapshot,
            forecast_snapshot,
            scope_contract["position_scope"],
            scope_contract["backup_mode"],
        )

    def _ensure_baseline_version(self, repo: ScheduleRepository, cycle_id: int) -> dict | None:
        current = repo.current_schedule_version(cycle_id)
        if current:
            return current
        has_state = bool(repo.list_schedule_rows(cycle_id) or repo.list_conflict_rows(cycle_id) or repo.get_scorecard(cycle_id))
        if not has_state:
            return None
        return self._create_version_from_current(
            repo,
            cycle_id,
            "baseline",
            base_version_id=None,
            version_name="初始版本",
            note="版本功能启用前的当前班表快照",
        )

    def _create_version_from_current(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        action: str,
        base_version_id: int | None,
        version_name: str = "",
        note: str = "",
        change_log_ids: list[int] | None = None,
        scorecard_override: dict | None = None,
        upstream_schedule: dict | None = None,
    ) -> dict:
        (
            rule_template,
            rule_snapshot,
            scorecard,
            conflicts,
            fairness_rows,
            policy_snapshot,
            forecast_snapshot,
            position_scope,
            backup_mode,
        ) = self._version_snapshot_payload(repo, cycle_id, scorecard_override=scorecard_override)
        if upstream_schedule is None:
            _, upstream_schedule = self._previous_published_schedule_context(repo, repo.get_cycle(cycle_id))
        version = repo.create_schedule_version(
            cycle_id,
            version_name or self._default_version_name(action),
            action,
            base_version_id,
            rule_template,
            rule_snapshot,
            scorecard,
            conflicts,
            fairness_rows,
            note,
            policy_snapshot=policy_snapshot,
            forecast_snapshot=forecast_snapshot,
            position_scope=position_scope,
            backup_mode=backup_mode,
            upstream_schedule=upstream_schedule,
        )
        repo.link_change_logs_to_version(cycle_id, change_log_ids or [], int(version["version_id"]))
        return version

    def _version_row_key(self, row: dict) -> tuple[str, int]:
        return (str(row.get("schedule_date") or ""), int(row.get("employee_id") or 0))

    def _version_row_changed(self, left: dict, right: dict) -> bool:
        return any(
            str(left.get(key) or "") != str(right.get(key) or "")
            for key in ("shift_id", "position_name", "is_backup", "source", "is_locked")
        )

    def _version_cell(self, row: dict, prefix: str = "") -> dict:
        return {
            f"{prefix}shift_id": self._payload_int(row.get("shift_id")),
            f"{prefix}shift_name": str(row.get("shift_name") or ""),
            f"{prefix}position_name": str(row.get("position_name") or ""),
            f"{prefix}is_backup": bool(int(row.get("is_backup") or 0)),
            f"{prefix}source": str(row.get("source") or ""),
            f"{prefix}is_locked": bool(int(row.get("is_locked") or 0)),
        }

    def _version_assignment_item(self, row: dict) -> dict:
        return {
            "date": str(row.get("schedule_date") or ""),
            "employee_id": int(row.get("employee_id") or 0),
            "employee_name": str(row.get("employee_name") or ""),
            **self._version_cell(row),
        }

    def _score_delta(self, left: dict, right: dict) -> dict:
        keys = (
            "overall_score",
            "coverage_score",
            "hard_conflict_count",
            "soft_conflict_count",
            "staffing_gap_count",
            "request_satisfaction_rate",
            "rest_target_completion_rate",
            "weekend_fairness_gap",
            "night_shift_fairness_gap",
            "backup_usage_count",
            "buffer_staff_planned",
            "buffer_staff_actual",
            "buffer_staff_unmet",
            "scheduled_paid_hours",
            "scheduled_assignment_count",
        )
        result: dict[str, dict] = {}
        for key in keys:
            left_value = float(left.get(key) or 0)
            right_value = float(right.get(key) or 0)
            result[key] = {"before": left_value, "after": right_value, "delta": round(right_value - left_value, 2)}
        return result

    def _version_diff(self, left: dict, right: dict, left_rows: list[dict], right_rows: list[dict]) -> dict:
        left_by_key = {self._version_row_key(row): row for row in left_rows}
        right_by_key = {self._version_row_key(row): row for row in right_rows}
        changed_cells: list[dict] = []
        for key in sorted(left_by_key.keys() & right_by_key.keys()):
            old = left_by_key[key]
            new = right_by_key[key]
            if not self._version_row_changed(old, new):
                continue
            changed_cells.append(
                {
                    "date": key[0],
                    "employee_id": key[1],
                    "employee_name": str(old.get("employee_name") or new.get("employee_name") or ""),
                    **self._version_cell(old, "old_"),
                    **self._version_cell(new, "new_"),
                }
            )
        added_assignments = [self._version_assignment_item(right_by_key[key]) for key in sorted(right_by_key.keys() - left_by_key.keys())]
        removed_assignments = [self._version_assignment_item(left_by_key[key]) for key in sorted(left_by_key.keys() - right_by_key.keys())]

        employees = sorted({key[1] for key in left_by_key} | {key[1] for key in right_by_key})
        employee_level_diff = []
        for employee_id in employees:
            left_employee_rows = [row for row in left_rows if int(row.get("employee_id") or 0) == employee_id]
            right_employee_rows = [row for row in right_rows if int(row.get("employee_id") or 0) == employee_id]
            changed = [row for row in changed_cells if int(row.get("employee_id") or 0) == employee_id]
            added = [row for row in added_assignments if int(row.get("employee_id") or 0) == employee_id]
            removed = [row for row in removed_assignments if int(row.get("employee_id") or 0) == employee_id]
            if not (changed or added or removed):
                continue
            label_row = (right_employee_rows or left_employee_rows or [{}])[0]
            employee_level_diff.append(
                {
                    "employee_id": employee_id,
                    "employee_name": str(label_row.get("employee_name") or ""),
                    "changed_cells": len(changed),
                    "added_assignments": len(added),
                    "removed_assignments": len(removed),
                    "workday_delta": len(right_employee_rows) - len(left_employee_rows),
                }
            )

        dates = sorted({key[0] for key in left_by_key} | {key[0] for key in right_by_key})
        date_level_diff = []
        for day in dates:
            left_date_rows = [row for row in left_rows if str(row.get("schedule_date") or "") == day]
            right_date_rows = [row for row in right_rows if str(row.get("schedule_date") or "") == day]
            changed = [row for row in changed_cells if str(row.get("date") or "") == day]
            added = [row for row in added_assignments if str(row.get("date") or "") == day]
            removed = [row for row in removed_assignments if str(row.get("date") or "") == day]
            if not (changed or added or removed):
                continue
            date_level_diff.append(
                {
                    "date": day,
                    "changed_cells": len(changed),
                    "added_assignments": len(added),
                    "removed_assignments": len(removed),
                    "assignment_delta": len(right_date_rows) - len(left_date_rows),
                }
            )

        left_conflicts = left.get("conflict_snapshot") or []
        right_conflicts = right.get("conflict_snapshot") or []
        return {
            "left_version": left,
            "right_version": right,
            "changed_cells": changed_cells,
            "added_assignments": added_assignments,
            "removed_assignments": removed_assignments,
            "employee_level_diff": employee_level_diff,
            "date_level_diff": date_level_diff,
            "score_delta": self._score_delta(left.get("score_snapshot") or {}, right.get("score_snapshot") or {}),
            "conflict_delta": self._conflict_delta(left_conflicts, right_conflicts),
        }
