from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import date, datetime, time, timedelta
from typing import Any

from local_scheduler.db import Database
from local_scheduler.repositories import AppRepository, AttendanceRepository, ScheduleRepository


EXCEPTION_LABELS = {
    "late": "迟到",
    "early_leave": "早退",
    "absence": "缺勤",
    "substitution": "临时替班",
    "unplanned_arrival": "计划外到岗",
}

EXCEPTION_ALIASES = {
    **{key: key for key in EXCEPTION_LABELS},
    **{label: key for key, label in EXCEPTION_LABELS.items()},
    "早退离岗": "early_leave",
    "替班": "substitution",
    "计划外出勤": "unplanned_arrival",
}


class AttendanceStateChangedError(ValueError):
    pass


class AttendanceValidationError(ValueError):
    def __init__(self, message: str, column: str = "", category: str = "invalid_cells") -> None:
        super().__init__(message)
        self.column = column
        self.category = category


def _text(value: object) -> str:
    return str(value or "").strip()


def _int(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _fingerprint(payload: object) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _issue(row_number: int, column: str, value: object, message: str, suggestion: str) -> dict:
    return {
        "row_number": row_number,
        "column": column,
        "value": _text(value),
        "message": message,
        "suggestion": suggestion,
    }


class AttendanceService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def preview_rows(self, cycle_id: int, rows: list[dict], source: str = "manual") -> dict:
        source = self._source(source)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            attendance_repo = AttendanceRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            publication = self._current_publication(repo, cycle_id)
            context = self._context(repo, conn, cycle_id, int(publication["version_id"]))
            return self._preview_rows_with_context(
                cycle_id,
                rows,
                source,
                cycle,
                publication,
                context,
                attendance_repo,
            )

    def confirm_rows(self, cycle_id: int, rows: list[dict], source: str = "manual") -> dict:
        if not rows:
            raise ValueError("没有可确认的有效异常记录。")
        source = self._source(source)
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            attendance_repo = AttendanceRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            publication = self._current_publication(repo, cycle_id)
            context = self._context(repo, conn, cycle_id, int(publication["version_id"]))
            prepared_rows: list[tuple[dict, dict | None]] = []
            seen: set[tuple] = set()
            for row in rows:
                self._assert_publication_guard(row.get("write_guard"), cycle_id, publication)
                payload = self._prepare_row(cycle_id, row, source, cycle, publication, context)
                self._assert_preview_guard(row.get("write_guard"), payload, publication)
                key = self._business_key(payload)
                if key in seen:
                    raise ValueError("确认内容包含重复异常；请重新检查后确认。")
                seen.add(key)
                existing = attendance_repo.find_active(*key)
                if existing is not None and not self._same_fact(existing, payload):
                    raise ValueError("同一员工、日期和实际情况已有记录；请使用“改正”而不是重复导入。")
                prepared_rows.append((payload, existing))

            created: list[dict] = []
            unchanged = 0
            for payload, existing in prepared_rows:
                if existing is not None:
                    unchanged += 1
                    continue
                created.append(self._present(attendance_repo.create(payload)))
            return {
                "imported": len(created),
                "unchanged": unchanged,
                "warnings": ([f"{unchanged} 条与现有记录完全一致，未重复新增。"] if unchanged else []),
                "rows": created,
                "impact_summary": {
                    "created": len(created),
                    "unchanged": unchanged,
                    "publication_id": int(publication["publication_id"]),
                    "version_id": int(publication["version_id"]),
                },
            }

    def list(self, cycle_id: int, include_revoked: bool = False) -> list[dict]:
        with self.db.session() as conn:
            repo = AttendanceRepository(conn)
            result: list[dict] = []
            for row in repo.list(cycle_id, include_revoked=include_revoked):
                item = self._present(row)
                item["events"] = repo.events(int(row["exception_id"]))
                result.append(item)
            return result

    def differences(
        self,
        cycle_id: int,
        employee_id: int | None = None,
        position_name: str = "",
        date_from: str = "",
        date_to: str = "",
    ) -> dict:
        """Return the single read-only contract used by review, filters, and export."""
        with self.db.session() as conn:
            schedule_repo = ScheduleRepository(conn)
            cycle = schedule_repo.get_cycle(cycle_id)
            attendance_repo = AttendanceRepository(conn)
            start_date = self._filter_date(date_from, cycle.start_date, "开始日期")
            end_date = self._filter_date(date_to, cycle.end_date, "结束日期")
            if start_date > end_date:
                raise ValueError("开始日期不能晚于结束日期。")

            active_rows = attendance_repo.list(cycle_id, include_revoked=False)
            all_items = [self._difference_row(row) for row in active_rows]
            selected_position = _text(position_name)
            rows = [
                item for item in all_items
                if start_date.isoformat() <= item["attendance_date"] <= end_date.isoformat()
                and (
                    employee_id is None
                    or employee_id in {
                        item["employee"]["employee_id"],
                        item["actual"]["employee"]["employee_id"],
                    }
                )
                and (
                    not selected_position
                    or selected_position in {
                        item["original_plan"]["position_name"],
                        item["actual"]["position_name"],
                    }
                )
            ]
            rows.sort(key=lambda item: (item["attendance_date"], item["exception_id"]), reverse=True)
            conclusion = self._difference_conclusion(rows)
            return {
                "cycle_id": cycle_id,
                "range": {
                    "date_from": start_date.isoformat(),
                    "date_to": end_date.isoformat(),
                    "employee_id": employee_id,
                    "position_name": selected_position,
                },
                "conclusion": conclusion,
                "rows": rows,
                "filter_options": self._difference_filter_options(all_items, cycle),
            }

    def difference_detail(self, cycle_id: int, exception_id: int) -> dict:
        with self.db.session() as conn:
            repo = AttendanceRepository(conn)
            current = repo.get(cycle_id, exception_id)
            if current is None or current.get("status") != "active":
                raise ValueError("找不到这条有效的出勤差异。")
            history: list[dict] = []
            for event in repo.events(exception_id):
                before = event.get("before") if isinstance(event.get("before"), dict) else {}
                after = event.get("after") if isinstance(event.get("after"), dict) else {}
                history.append({
                    "action": event["action"],
                    "action_label": {"recorded": "登记", "corrected": "改正", "revoked": "撤销"}.get(
                        _text(event.get("action")), "更新"
                    ),
                    "changed_at": event.get("created_at", ""),
                    "before": self._difference_snapshot(before) if before else None,
                    "after": self._difference_snapshot(after) if after else None,
                })
            return {"record": self._difference_row(current), "change_history": history}

    def correction_preview(self, cycle_id: int, exception_id: int, changes: dict) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            attendance_repo = AttendanceRepository(conn)
            current = self._active_exception(attendance_repo, cycle_id, exception_id)
            cycle = repo.get_cycle(cycle_id)
            publication = self._publication(repo, cycle_id, int(current["publication_id"]))
            context = self._context(repo, conn, cycle_id, int(publication["version_id"]))
            payload = self._prepare_row(
                cycle_id,
                self._correction_input(current, changes),
                str(current["source"]),
                cycle,
                publication,
                context,
            )
            conflict = attendance_repo.find_active(*self._business_key(payload))
            if conflict is not None and int(conflict["exception_id"]) != exception_id:
                raise ValueError("改正后的员工、日期和实际情况已有记录。")
            return {
                "ready": True,
                "before": self._present(current),
                "after": self._present(payload),
                "write_guard": self._record_guard(current, payload),
            }

    def correct(self, cycle_id: int, exception_id: int, changes: dict, write_guard: dict) -> dict:
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            attendance_repo = AttendanceRepository(conn)
            current = self._active_exception(attendance_repo, cycle_id, exception_id)
            cycle = repo.get_cycle(cycle_id)
            publication = self._publication(repo, cycle_id, int(current["publication_id"]))
            payload = self._prepare_row(
                cycle_id,
                self._correction_input(current, changes),
                str(current["source"]),
                cycle,
                publication,
                self._context(repo, conn, cycle_id, int(publication["version_id"])),
            )
            if write_guard != self._record_guard(current, payload):
                raise AttendanceStateChangedError("改正预览已过期：记录已经变化，未保存改正；请重新检查。")
            conflict = attendance_repo.find_active(*self._business_key(payload))
            if conflict is not None and int(conflict["exception_id"]) != exception_id:
                raise ValueError("改正后的员工、日期和实际情况已有记录。")
            return self._present(attendance_repo.correct(current, payload))

    def revoke_preview(self, cycle_id: int, exception_id: int) -> dict:
        with self.db.session() as conn:
            current = self._active_exception(AttendanceRepository(conn), cycle_id, exception_id)
            return {"ready": True, "record": self._present(current), "write_guard": self._revoke_guard(current)}

    def revoke(self, cycle_id: int, exception_id: int, write_guard: dict) -> dict:
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            attendance_repo = AttendanceRepository(conn)
            current = self._active_exception(attendance_repo, cycle_id, exception_id)
            if write_guard != self._revoke_guard(current):
                raise AttendanceStateChangedError("撤销预览已过期：记录已经变化，未执行撤销；请重新检查。")
            return self._present(attendance_repo.revoke(current))

    def _preview_rows_with_context(
        self,
        cycle_id: int,
        rows: list[dict],
        source: str,
        cycle,
        publication: dict,
        context: dict,
        attendance_repo: AttendanceRepository,
    ) -> dict:
        categories = {
            "unknown_employees": [],
            "unknown_positions": [],
            "unknown_shifts": [],
            "invalid_dates": [],
            "invalid_cells": [],
            "duplicate_records": [],
        }
        valid_rows: list[dict] = []
        error_rows: set[int] = set()
        warning_rows: set[int] = set()
        seen: dict[tuple, int] = {}
        for index, row in enumerate(rows, start=1):
            row_number = int(row.get("row_number") or index)
            try:
                payload = self._prepare_row(cycle_id, row, source, cycle, publication, context)
                key = self._business_key(payload)
                if key in seen:
                    categories["duplicate_records"].append(_issue(
                        row_number,
                        "",
                        "",
                        f"与第 {seen[key]} 行重复，重复行不会进入有效记录。",
                        "请保留一条记录后重新检查。",
                    ))
                    error_rows.add(row_number)
                    continue
                seen[key] = row_number
                existing = attendance_repo.find_active(*key)
                if existing is not None and not self._same_fact(existing, payload):
                    categories["duplicate_records"].append(_issue(
                        row_number,
                        "exception_type",
                        EXCEPTION_LABELS[payload["exception_type"]],
                        "同一员工、日期和实际情况已有不同记录。",
                        "请在出勤差异中使用“改正”，不要通过重复导入覆盖。",
                    ))
                    error_rows.add(row_number)
                    continue
                if existing is not None:
                    payload["import_action"] = "unchanged"
                    categories["duplicate_records"].append(_issue(
                        row_number,
                        "",
                        "",
                        "与现有记录完全一致，确认时不会重复新增。",
                        "可以保留；系统会按未变化处理。",
                    ))
                    warning_rows.add(row_number)
                else:
                    payload["import_action"] = "create"
                payload["row_number"] = row_number
                payload["write_guard"] = self._preview_guard(payload, publication)
                valid_rows.append(self._present(payload))
            except AttendanceValidationError as error:
                category = error.category if error.category in categories else "invalid_cells"
                categories[category].append(_issue(
                    row_number,
                    error.column,
                    row.get(error.column, "") if error.column else "",
                    str(error),
                    self._suggestion(category, error.column),
                ))
                error_rows.add(row_number)

        return {
            "import_type": "attendance_exception",
            "total_rows": len(rows),
            "valid_rows": len(valid_rows),
            "error_rows": len(error_rows),
            "warning_rows": len(warning_rows),
            "rows": valid_rows,
            **categories,
            "warnings": [],
            "recommended_fixes": self._recommended_fixes(categories),
            "ready": bool(valid_rows),
            "impact_summary": {
                "publication_id": int(publication["publication_id"]),
                "version_id": int(publication["version_id"]),
                "will_create": sum(1 for row in valid_rows if row.get("import_action") == "create"),
                "unchanged": sum(1 for row in valid_rows if row.get("import_action") == "unchanged"),
                "invalid_rows_excluded": len(error_rows),
            },
        }

    def _prepare_row(self, cycle_id: int, row: dict, source: str, cycle, publication: dict, context: dict) -> dict:
        attendance_date = self._date(row.get("attendance_date") or row.get("date"))
        if attendance_date < cycle.start_date or attendance_date > cycle.end_date:
            raise AttendanceValidationError("日期不在所选排班周期内。", "attendance_date", "invalid_dates")
        exception_type = EXCEPTION_ALIASES.get(_text(row.get("exception_type") or row.get("actual_status")))
        if exception_type not in EXCEPTION_LABELS:
            raise AttendanceValidationError(
                "实际情况只支持迟到、早退、缺勤、临时替班或计划外到岗。",
                "exception_type",
            )
        employee = self._employee(row, context["employees"], "employee")
        facts = list(publication.get("facts") or [])
        planned_fact = next((
            fact for fact in facts
            if int(fact.get("employee_id") or 0) == employee["id"]
            and _text(fact.get("schedule_date")) == attendance_date.isoformat()
        ), None)
        if exception_type == "unplanned_arrival":
            if planned_fact is not None:
                raise AttendanceValidationError(
                    "该员工当天已在正式班表中；如实际班次不同，请按对应异常改正，不要登记为计划外到岗。",
                    "employee",
                )
        elif planned_fact is None:
            raise AttendanceValidationError(
                "当时正式班表中没有该员工当天的原计划，无法登记这种实际情况。",
                "employee",
            )

        planned_assignment = self._planned_assignment(
            cycle_id,
            publication,
            employee,
            planned_fact,
            context["version_assignments"],
        )
        actual_at = ""
        if exception_type in {"late", "early_leave"}:
            if not _text(row.get("actual_time") or row.get("actual_at")):
                raise AttendanceValidationError(
                    f"{EXCEPTION_LABELS[exception_type]}需要填写实际时间。",
                    "actual_time",
                )
            actual_at = self._actual_datetime(
                attendance_date,
                row.get("actual_time") or row.get("actual_at"),
                planned_assignment,
                exception_type,
            )

        actual_employee = None
        if exception_type == "substitution":
            actual_employee = self._employee(row, context["employees"], "actual_employee")
            if actual_employee["id"] == employee["id"]:
                raise AttendanceValidationError("实际到岗员工不能与原计划员工相同。", "actual_employee")

        actual_position_name = ""
        if exception_type == "substitution" and actual_employee is not None:
            actual_position_name = _text(row.get("actual_position_name")) or _text(actual_employee.get("primary_position"))
        actual_shift = None
        if exception_type == "unplanned_arrival":
            actual_position_name = self._position(row.get("position_name") or row.get("actual_position_name"), context["positions"])
            actual_shift = self._shift(row, context["shifts"])
            shift_positions = {_text(item) for item in actual_shift.get("position_name", "").split("、") if _text(item)}
            if shift_positions and actual_position_name not in shift_positions:
                raise AttendanceValidationError("所选班次不适用于该岗位。", "shift_name", "unknown_shifts")

        return {
            "cycle_id": cycle_id,
            "publication_id": int(publication["publication_id"]),
            "version_id": int(publication["version_id"]),
            "publication_fingerprint": _text(publication.get("facts_fingerprint")),
            "employee_id": employee["id"],
            "employee_code": employee["employee_code"],
            "employee_name": employee["name"],
            "employee_alias": employee["alias"],
            "attendance_date": attendance_date.isoformat(),
            "exception_type": exception_type,
            "exception_type_label": EXCEPTION_LABELS[exception_type],
            "actual_at": actual_at,
            "actual_employee_id": actual_employee["id"] if actual_employee else None,
            "actual_employee_code": actual_employee["employee_code"] if actual_employee else "",
            "actual_employee_name": actual_employee["name"] if actual_employee else "",
            "actual_employee_alias": actual_employee["alias"] if actual_employee else "",
            "actual_position_name": actual_position_name,
            "actual_shift_id": actual_shift["id"] if actual_shift else None,
            "actual_shift_code": actual_shift["shift_code"] if actual_shift else "",
            "actual_shift_name": actual_shift["name"] if actual_shift else "",
            "reason": _text(row.get("reason")),
            "note": _text(row.get("note") or row.get("notes")),
            "source": source,
            "planned_assignment": planned_assignment,
        }

    def _current_publication(self, repo: ScheduleRepository, cycle_id: int) -> dict:
        publication = repo.current_schedule_publication(cycle_id)
        if publication is None:
            raise AttendanceValidationError("当前没有未撤回的正式班表，不能确认实际出勤异常。")
        return self._validated_publication(publication, cycle_id)

    def _publication(self, repo: ScheduleRepository, cycle_id: int, publication_id: int) -> dict:
        publication = repo.get_schedule_publication(cycle_id, publication_id)
        if publication is None or _text(publication.get("action")) == "withdraw":
            raise ValueError("找不到这条异常原来绑定的正式发布。")
        return self._validated_publication(publication, cycle_id)

    def _validated_publication(self, publication: dict, cycle_id: int) -> dict:
        facts = list(publication.get("facts") or [])
        expected = _fingerprint({"cycle_id": cycle_id, "version_id": int(publication["version_id"]), "facts": facts})
        if not publication.get("facts_fingerprint") or expected != publication["facts_fingerprint"]:
            raise AttendanceValidationError("正式班表冻结内容无法核对，不能确认实际出勤异常。")
        return publication

    def _context(self, repo: ScheduleRepository, conn, cycle_id: int, version_id: int) -> dict:
        aliases = AppRepository(conn).get_json("import_aliases", {}) or {}
        employee_aliases = aliases.get("employees") if isinstance(aliases.get("employees"), dict) else {}
        position_aliases = aliases.get("positions") if isinstance(aliases.get("positions"), dict) else {}
        shift_aliases = aliases.get("shifts") if isinstance(aliases.get("shifts"), dict) else {}
        employees: dict[str, dict] = {}
        for raw in repo.list_employee_rows(active_only=False):
            row = dict(raw)
            item = {
                "id": int(row["id"]),
                "employee_code": _text(row.get("employee_code")),
                "name": _text(row.get("name")),
                "alias": _text(row.get("alias")),
                "primary_position": _text(row.get("primary_position")),
            }
            for value in (item["id"], item["employee_code"], item["name"], item["alias"]):
                if _text(value):
                    employees[_text(value)] = item
                    employees[_text(value).lower()] = item
        for alias, canonical in employee_aliases.items():
            target = employees.get(_text(canonical)) or employees.get(_text(canonical).lower())
            if target:
                employees[_text(alias)] = target
                employees[_text(alias).lower()] = target

        positions: dict[str, str] = {}
        for raw in repo.list_position_rows():
            row = dict(raw)
            name = _text(row.get("position_name"))
            if name and int(row.get("is_active") if row.get("is_active") is not None else 1):
                positions[name] = name
                positions[name.lower()] = name
        for alias, canonical in position_aliases.items():
            target = positions.get(_text(canonical)) or positions.get(_text(canonical).lower())
            if target:
                positions[_text(alias)] = target
                positions[_text(alias).lower()] = target

        shifts: dict[str, dict] = {}
        for shift in repo.list_shifts(work_only=False):
            if not shift.is_work_shift:
                continue
            item = {
                "id": int(shift.id),
                "shift_code": shift.shift_code,
                "name": shift.name,
                "start_time": shift.start_time,
                "end_time": shift.end_time,
                "position_name": shift.position_name,
            }
            for value in (shift.id, shift.shift_code, shift.name):
                shifts[_text(value)] = item
                shifts[_text(value).lower()] = item
        for alias, canonical in shift_aliases.items():
            target = shifts.get(_text(canonical)) or shifts.get(_text(canonical).lower())
            if target:
                shifts[_text(alias)] = target
                shifts[_text(alias).lower()] = target
        return {
            "employees": employees,
            "positions": positions,
            "shifts": shifts,
            "version_assignments": repo.list_schedule_version_assignment_rows(cycle_id, version_id),
        }

    def _employee(self, row: dict, lookup: dict[str, dict], prefix: str) -> dict:
        fields = (
            ("employee_id", "employee_code", "employee_name", "employee", "name", "alias")
            if prefix == "employee"
            else ("actual_employee_id", "actual_employee_code", "actual_employee_name", "actual_employee")
        )
        value = next((_text(row.get(field)) for field in fields if _text(row.get(field))), "")
        if not value:
            label = "员工" if prefix == "employee" else "实际到岗员工"
            raise AttendanceValidationError(f"缺少必要信息：{label}。", prefix, "unknown_employees")
        employee = lookup.get(value) or lookup.get(value.lower())
        if employee is None:
            raise AttendanceValidationError("员工无法识别。", prefix, "unknown_employees")
        return employee

    def _position(self, value: object, lookup: dict[str, str]) -> str:
        text = _text(value)
        if not text:
            raise AttendanceValidationError("计划外到岗需要填写岗位。", "position_name", "unknown_positions")
        position = lookup.get(text) or lookup.get(text.lower())
        if not position:
            raise AttendanceValidationError("岗位无法识别。", "position_name", "unknown_positions")
        return position

    def _shift(self, row: dict, lookup: dict[str, dict]) -> dict:
        value = next((_text(row.get(field)) for field in ("shift_id", "shift_code", "shift_name", "actual_shift_id", "actual_shift_name") if _text(row.get(field))), "")
        if not value:
            raise AttendanceValidationError("计划外到岗需要填写班次。", "shift_name", "unknown_shifts")
        shift = lookup.get(value) or lookup.get(value.lower())
        if not shift:
            raise AttendanceValidationError("班次无法识别。", "shift_name", "unknown_shifts")
        return shift

    def _planned_assignment(self, cycle_id: int, publication: dict, employee: dict, fact: dict | None, assignments: list[dict]) -> dict:
        if fact is None:
            return {}
        assignment = next((
            row for row in assignments
            if int(row.get("employee_id") or 0) == employee["id"]
            and _text(row.get("schedule_date")) == _text(fact.get("schedule_date"))
        ), {})
        return {
            "employee_id": employee["id"],
            "employee_code": employee["employee_code"],
            "employee_name": employee["name"],
            "attendance_date": _text(fact.get("schedule_date")),
            "shift_id": _int(fact.get("shift_id")),
            "shift_code": _text(fact.get("shift_code")),
            "shift_name": _text(fact.get("shift_name")),
            "start_time": _text(fact.get("start_time")),
            "end_time": _text(fact.get("end_time")),
            "position_name": _text(assignment.get("position_name")),
            "publication_id": int(publication["publication_id"]),
            "version_id": int(publication["version_id"]),
        }

    def _actual_datetime(self, attendance_date: date, value: object, planned: dict, exception_type: str) -> str:
        text = _text(value)
        parsed_datetime: datetime | None = None
        try:
            if "T" in text or " " in text:
                parsed_datetime = datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            parsed_datetime = None
        if parsed_datetime is None:
            parsed_time: time | None = None
            for fmt in ("%H:%M", "%H:%M:%S"):
                try:
                    parsed_time = datetime.strptime(text, fmt).time()
                    break
                except ValueError:
                    continue
            if parsed_time is None:
                raise AttendanceValidationError("实际时间无法识别，请填写如 09:15。", "actual_time")
            start = datetime.combine(attendance_date, datetime.strptime(planned["start_time"][:5], "%H:%M").time())
            end = datetime.combine(attendance_date, datetime.strptime(planned["end_time"][:5], "%H:%M").time())
            if end <= start:
                end += timedelta(days=1)
            same_day = datetime.combine(attendance_date, parsed_time)
            next_day = same_day + timedelta(days=1)
            candidates = [candidate for candidate in (same_day, next_day) if start <= candidate <= end]
            if not candidates:
                raise AttendanceValidationError("实际时间不在原计划班次范围内。", "actual_time")
            parsed_datetime = min(candidates, key=lambda candidate: abs((candidate - (start if exception_type == "late" else end)).total_seconds()))
        start = datetime.combine(attendance_date, datetime.strptime(planned["start_time"][:5], "%H:%M").time())
        end = datetime.combine(attendance_date, datetime.strptime(planned["end_time"][:5], "%H:%M").time())
        if end <= start:
            end += timedelta(days=1)
        if exception_type == "late" and not (start < parsed_datetime <= end):
            raise AttendanceValidationError("迟到的实际时间必须晚于原计划上班时间。", "actual_time")
        if exception_type == "early_leave" and not (start <= parsed_datetime < end):
            raise AttendanceValidationError("早退的实际时间必须早于原计划下班时间。", "actual_time")
        return parsed_datetime.replace(microsecond=0).isoformat()

    def _date(self, value: object) -> date:
        text = _text(value)[:10]
        try:
            return date.fromisoformat(text)
        except ValueError as error:
            raise AttendanceValidationError("日期格式无法识别。", "attendance_date", "invalid_dates") from error

    def _source(self, source: str) -> str:
        normalized = _text(source).lower()
        if normalized not in {"manual", "excel"}:
            raise ValueError("异常来源只支持手工或 Excel。")
        return normalized

    def _business_key(self, payload: dict) -> tuple[int, int, str, str]:
        return (
            int(payload["publication_id"]),
            int(payload["employee_id"]),
            _text(payload["attendance_date"]),
            _text(payload["exception_type"]),
        )

    def _fact_payload(self, payload: dict) -> dict:
        keys = (
            "publication_id", "version_id", "publication_fingerprint", "employee_id",
            "attendance_date", "exception_type", "actual_at", "actual_employee_id",
            "actual_position_name", "actual_shift_id", "reason", "note", "planned_assignment",
        )
        return {key: payload.get(key) for key in keys}

    def _same_fact(self, existing: dict, payload: dict) -> bool:
        return _fingerprint(self._fact_payload(existing)) == _fingerprint(self._fact_payload(payload))

    def _preview_guard(self, payload: dict, publication: dict) -> dict:
        return {
            "cycle_id": int(payload["cycle_id"]),
            "publication_id": int(publication["publication_id"]),
            "version_id": int(publication["version_id"]),
            "publication_fingerprint": _text(publication.get("facts_fingerprint")),
            "row_fingerprint": _fingerprint(self._fact_payload(payload)),
        }

    def _assert_preview_guard(self, guard: object, payload: dict, publication: dict) -> None:
        if not isinstance(guard, dict) or guard != self._preview_guard(payload, publication):
            raise AttendanceStateChangedError("出勤检查已过期：正式班表或确认内容已经变化，未写入记录；请重新检查。")

    def _assert_publication_guard(self, guard: object, cycle_id: int, publication: dict) -> None:
        if not isinstance(guard, dict) or any((
            _int(guard.get("cycle_id")) != cycle_id,
            _int(guard.get("publication_id")) != int(publication["publication_id"]),
            _int(guard.get("version_id")) != int(publication["version_id"]),
            _text(guard.get("publication_fingerprint")) != _text(publication.get("facts_fingerprint")),
        )):
            raise AttendanceStateChangedError("出勤检查已过期：正式班表已经变化，未写入记录；请重新检查。")

    def _record_guard(self, current: dict, payload: dict) -> dict:
        return {
            "exception_id": int(current["exception_id"]),
            "revision": int(current["revision"]),
            "status": _text(current["status"]),
            "publication_id": int(current["publication_id"]),
            "publication_fingerprint": _text(current["publication_fingerprint"]),
            "row_fingerprint": _fingerprint(self._fact_payload(payload)),
        }

    def _revoke_guard(self, current: dict) -> dict:
        return {
            "exception_id": int(current["exception_id"]),
            "revision": int(current["revision"]),
            "status": _text(current["status"]),
            "publication_id": int(current["publication_id"]),
            "publication_fingerprint": _text(current["publication_fingerprint"]),
        }

    def _active_exception(self, repo: AttendanceRepository, cycle_id: int, exception_id: int) -> dict:
        current = repo.get(cycle_id, exception_id)
        if current is None:
            raise ValueError("找不到这条实际出勤异常。")
        if current.get("status") != "active":
            raise AttendanceStateChangedError("这条实际出勤异常已经撤销，不能再次修改。")
        return current

    def _correction_input(self, current: dict, changes: dict) -> dict:
        result = {
            "employee_id": current["employee_id"],
            "attendance_date": current["attendance_date"],
            "exception_type": current["exception_type"],
            "actual_at": current.get("actual_at", ""),
            "actual_employee_id": current.get("actual_employee_id"),
            "actual_position_name": current.get("actual_position_name", ""),
            "shift_id": current.get("actual_shift_id"),
            "reason": current.get("reason", ""),
            "note": current.get("note", ""),
        }
        result.update(changes)
        actual_employee_changed = (
            ("actual_employee_id" in changes and _int(changes.get("actual_employee_id")) != _int(current.get("actual_employee_id")))
            or any(key in changes for key in ("actual_employee_code", "actual_employee_name", "actual_employee"))
        )
        if actual_employee_changed:
            result["actual_position_name"] = ""
        return result

    def _filter_date(self, value: str, fallback: date, label: str) -> date:
        text = _text(value)
        if not text:
            return fallback
        try:
            return date.fromisoformat(text[:10])
        except ValueError as error:
            raise ValueError(f"{label}无法识别，请使用如 2026-07-01。") from error

    def _difference_row(self, row: dict) -> dict:
        planned = row.get("planned_assignment") if isinstance(row.get("planned_assignment"), dict) else {}
        exception_type = _text(row.get("exception_type"))
        employee = {
            "employee_id": _int(row.get("employee_id")),
            "employee_code": _text(planned.get("employee_code") or row.get("employee_code")),
            "employee_name": _text(planned.get("employee_name") or row.get("employee_name")),
            "employee_alias": _text(row.get("employee_alias")),
        }
        actual_employee = {
            "employee_id": _int(row.get("actual_employee_id")),
            "employee_code": _text(row.get("actual_employee_code")),
            "employee_name": _text(row.get("actual_employee_name")),
            "employee_alias": _text(row.get("actual_employee_alias")),
        }
        original_plan = {
            "shift_code": _text(planned.get("shift_code")),
            "shift_name": _text(planned.get("shift_name")),
            "start_time": _text(planned.get("start_time")),
            "end_time": _text(planned.get("end_time")),
            "position_name": _text(planned.get("position_name")),
        }
        actual = {
            "summary": self._actual_summary(row, exception_type),
            "actual_at": _text(row.get("actual_at")),
            "employee": actual_employee,
            "position_name": _text(row.get("actual_position_name")),
            "shift_id": _int(row.get("actual_shift_id")),
            "shift_code": _text(row.get("actual_shift_code")),
            "shift_name": _text(row.get("actual_shift_name")),
            "reason": _text(row.get("reason")),
            "note": _text(row.get("note")),
        }
        return {
            "exception_id": int(row["exception_id"]),
            "attendance_date": _text(row.get("attendance_date")),
            "exception_type": exception_type,
            "exception_type_label": EXCEPTION_LABELS.get(exception_type, ""),
            "employee": employee,
            "comparison_position_name": original_plan["position_name"] or actual["position_name"],
            "original_plan": original_plan,
            "actual": actual,
            "source_label": "Excel 导入" if row.get("source") == "excel" else "手工登记",
            "recorded_at": row.get("created_at", ""),
            "last_modified_at": row.get("updated_at", ""),
            "can_correct": True,
        }

    def _difference_snapshot(self, row: dict) -> dict | None:
        if not row or row.get("status") == "revoked":
            return None
        try:
            item = self._difference_row(row)
        except (KeyError, TypeError, ValueError):
            return None
        return {
            "attendance_date": item["attendance_date"],
            "exception_type_label": item["exception_type_label"],
            "employee": item["employee"],
            "original_plan": item["original_plan"],
            "actual": item["actual"],
        }

    def _actual_summary(self, row: dict, exception_type: str) -> str:
        if exception_type == "late":
            return f"{self._display_time(row.get('actual_at'))}实际到岗"
        if exception_type == "early_leave":
            return f"{self._display_time(row.get('actual_at'))}实际离岗"
        if exception_type == "absence":
            return "缺勤"
        if exception_type == "substitution":
            name = _text(row.get("actual_employee_name") or row.get("actual_employee_alias"))
            return f"{name}临时到岗" if name else "其他员工临时到岗"
        if exception_type == "unplanned_arrival":
            position = _text(row.get("actual_position_name"))
            shift = _text(row.get("actual_shift_name"))
            return " · ".join(value for value in (position, shift, "计划外到岗") if value)
        return EXCEPTION_LABELS.get(exception_type, "")

    def _display_time(self, value: object) -> str:
        text = _text(value)
        try:
            return datetime.fromisoformat(text).strftime("%m月%d日 %H:%M ")
        except ValueError:
            return f"{text} " if text else ""

    def _difference_conclusion(self, rows: list[dict]) -> dict:
        total = len(rows)
        date_counts = Counter(item["attendance_date"] for item in rows)
        position_counts = Counter(item["comparison_position_name"] for item in rows if item["comparison_position_name"])
        concentrated_dates = [
            {"date": value, "count": count}
            for value, count in sorted(date_counts.items())
            if count >= 2
        ]
        concentrated_positions = [
            {"position_name": value, "count": count}
            for value, count in sorted(position_counts.items())
            if count >= 2
        ]
        text = "目前没有出勤差异" if total == 0 else f"当前范围有 {total} 项已确认的出勤差异。"
        return {
            "total_differences": total,
            "text": text,
            "concentrated_dates": concentrated_dates,
            "concentrated_positions": concentrated_positions,
        }

    def _difference_filter_options(self, rows: list[dict], cycle) -> dict:
        employees: dict[int, dict] = {}
        positions: set[str] = set()
        for row in rows:
            for employee in (row["employee"], row["actual"]["employee"]):
                employee_id = employee.get("employee_id")
                if employee_id is not None:
                    employees[int(employee_id)] = employee
            positions.update(value for value in (
                row["original_plan"]["position_name"], row["actual"]["position_name"]
            ) if value)
        return {
            "employees": sorted(employees.values(), key=lambda item: (item["employee_name"], item["employee_code"])),
            "positions": sorted(positions),
            "date_from": cycle.start_date.isoformat(),
            "date_to": cycle.end_date.isoformat(),
        }

    def _present(self, payload: dict) -> dict:
        item = dict(payload)
        exception_type = _text(item.get("exception_type"))
        if exception_type in EXCEPTION_LABELS:
            item["exception_type_label"] = EXCEPTION_LABELS[exception_type]
        item["source_label"] = "Excel 导入" if item.get("source") == "excel" else "手工登记"
        item["status_label"] = "已撤销" if item.get("status") == "revoked" else "有效"
        return item

    def _suggestion(self, category: str, column: str) -> str:
        if category == "unknown_employees":
            return "请使用系统中的员工工号、姓名或花名。"
        if category == "unknown_positions":
            return "请填写岗位页已有的启用岗位。"
        if category == "unknown_shifts":
            return "请填写班次页已有并适用于该岗位的班次。"
        if category == "invalid_dates":
            return "请使用周期内日期，推荐格式 2026-07-01。"
        if column == "actual_time":
            return "迟到或早退请填写实际时间，例如 09:15。"
        return "请按提示补齐必要信息后重新检查。"

    def _recommended_fixes(self, categories: dict[str, list[dict]]) -> list[str]:
        fixes: list[str] = []
        if categories["unknown_employees"]:
            fixes.append("修正无法识别的员工或实际到岗员工。")
        if categories["invalid_dates"]:
            fixes.append("把日期改为所选周期内的有效日期。")
        if categories["unknown_positions"] or categories["unknown_shifts"]:
            fixes.append("计划外到岗需使用已维护的岗位和适用班次。")
        if categories["invalid_cells"]:
            fixes.append("补齐实际情况对应的必要信息；检查提示不会保存为异常记录。")
        if categories["duplicate_records"]:
            fixes.append("重复且相同的记录不会新增；已有不同内容请使用“改正”。")
        return fixes
