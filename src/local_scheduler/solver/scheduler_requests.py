from __future__ import annotations

from datetime import date

from local_scheduler.models import Employee, LockedAssignment, Request, Shift
from local_scheduler.rules import rule_params
from local_scheduler.solver.scheduler_contracts import ScheduleInput
from local_scheduler.solver.scheduler_values import (
    _employee_employment_reason,
    _positions_match,
    _shift_supports_position,
    _split_config_values,
    _time_minutes,
)


class SchedulerRequestIndexMixin:
    def _index_requests(self, requests: list[Request]) -> dict:
        blocked: dict[int, set[date]] = {}
        prefer: dict[tuple[int, date], set[int]] = {}
        avoid: dict[tuple[int, date], set[int]] = {}
        only: dict[tuple[int, date], set[int]] = {}
        rest_prefer: dict[int, set[date]] = {}
        must_work: dict[int, set[date]] = {}
        lastday: dict[int, date] = {}
        for req in requests:
            if req.employee_id is None:
                continue
            if req.request_type in {"leave", "training", "unavailable"}:
                blocked.setdefault(req.employee_id, set()).add(req.request_date)
            elif req.request_type == "rest_prefer":
                rest_prefer.setdefault(req.employee_id, set()).add(req.request_date)
            elif req.request_type == "must_work":
                must_work.setdefault(req.employee_id, set()).add(req.request_date)
            elif req.request_type == "prefer" and req.target_shift_id:
                prefer.setdefault((req.employee_id, req.request_date), set()).add(req.target_shift_id)
            elif req.request_type == "avoid" and req.target_shift_id:
                avoid.setdefault((req.employee_id, req.request_date), set()).add(req.target_shift_id)
            elif req.request_type == "only" and req.target_shift_id:
                only.setdefault((req.employee_id, req.request_date), set()).add(req.target_shift_id)
            elif req.request_type == "lastday":
                current = lastday.get(req.employee_id)
                if current is None or req.request_date < current:
                    lastday[req.employee_id] = req.request_date
        return {
            "blocked": blocked,
            "prefer": prefer,
            "avoid": avoid,
            "only": only,
            "rest_prefer": rest_prefer,
            "must_work": must_work,
            "lastday": lastday,
        }
    def _exclusion_reason(
        self,
        data: ScheduleInput,
        employee: Employee,
        day: date,
        shift: Shift,
        position_name: str,
        requests: dict,
        locked: dict[tuple[int, date], LockedAssignment],
        allow_backup: bool = True,
    ) -> str:
        employment_reason = _employee_employment_reason(employee, day)
        if employment_reason:
            return employment_reason
        lock = locked.get((employee.id, day))
        if lock is not None:
            if lock.shift_id != shift.id:
                return "已有锁定/同日占用"
            if lock.position_name and not _positions_match(position_name, lock.position_name):
                return "锁定岗位不匹配"
            return ""
        if day in requests["blocked"].get(employee.id, set()):
            return "请假/不可排"
        only_shifts = requests["only"].get((employee.id, day), set())
        if only_shifts and shift.id not in only_shifts:
            return "仅限指定班次"
        lastday = requests["lastday"].get(employee.id)
        if lastday and day > lastday:
            return "lastday后不可排"
        if not _shift_supports_position(shift, position_name):
            return "班次不适用岗位"
        primary_position = data.primary_position_at(employee, day)
        if position_name and not _positions_match(primary_position, position_name):
            if not allow_backup:
                return "非主岗位"
            if not any(_positions_match(backup, position_name) for backup in data.backup_positions.get(employee.id, set())):
                return "主岗位/Backup岗位不匹配"
        return ""
    def _is_hard_blocked(self, employee: Employee, day: date, requests: dict) -> bool:
        if _employee_employment_reason(employee, day):
            return True
        if day in requests["blocked"].get(employee.id, set()):
            return True
        lastday = requests["lastday"].get(employee.id)
        return bool(lastday and day > lastday)
    def _is_backup_assignment(self, data: ScheduleInput, employee: Employee, day: date, position_name: str) -> bool:
        return bool(
            position_name
            and not _positions_match(data.primary_position_at(employee, day), position_name)
            and any(_positions_match(backup, position_name) for backup in data.backup_positions.get(employee.id, set()))
        )
    def _keyword_employees(self, data: ScheduleInput, employees: list[Employee], keywords: list[str]) -> list[Employee]:
        cleaned = [keyword.lower() for keyword in keywords if keyword]
        if not cleaned:
            return []
        result = []
        for employee in employees:
            positions = [employee.primary_position, *[item.position_name for item in data.position_assignments.get(employee.id, [])], *sorted(data.backup_positions.get(employee.id, set()))]
            text = " ".join(str(item or "") for item in positions).lower()
            if any(keyword in text for keyword in cleaned):
                result.append(employee)
        return result
    def _early_late_shifts(self, data: ScheduleInput, shifts: list[Shift]) -> tuple[list[Shift], list[Shift]]:
        params = rule_params(data.rules, "H09")
        early_codes = _split_config_values(params.get("early_shift_codes"))
        late_codes = _split_config_values(params.get("late_shift_codes"))

        def by_codes(codes: list[str]) -> list[Shift]:
            keys = {code.lower() for code in codes}
            return [shift for shift in shifts if shift.shift_code.lower() in keys or shift.name.lower() in keys]

        early = by_codes(early_codes)
        late = by_codes(late_codes)
        if not early and shifts:
            earliest = min(_time_minutes(shift.start_time) for shift in shifts)
            early = [shift for shift in shifts if _time_minutes(shift.start_time) == earliest]
        if not late and shifts:
            latest = max(_time_minutes(shift.start_time) for shift in shifts)
            late = [shift for shift in shifts if _time_minutes(shift.start_time) == latest]
        return early, late
    def _mid13_shifts(self, data: ScheduleInput, shifts: list[Shift]) -> list[Shift]:
        params = rule_params(data.rules, "H10")
        codes = {code.lower() for code in _split_config_values(params.get("mid13_shift_codes") or ["中13"])}
        matched = [shift for shift in shifts if shift.shift_code.lower() in codes or shift.name.lower() in codes]
        if matched:
            return matched
        return [shift for shift in shifts if "中13" in shift.shift_code or "中13" in shift.name]
