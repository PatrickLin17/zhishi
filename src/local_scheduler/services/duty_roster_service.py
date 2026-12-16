from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta

from local_scheduler.db import Database
from local_scheduler.repositories.duty_roster_repository import DutyRosterRepository
from local_scheduler.repositories.schedule_repository import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


BLOCKING_REQUEST_TYPES = {"leave", "training", "unavailable", "lastday"}
DATE_FORMATS = {"compact", "month_day", "weekday", "month_day_weekday"}
DEFAULT_DISPLAY_OPTIONS = {"date_format": "compact", "date_colors": {}}


def _minute(value: object) -> int:
    try:
        hour, minute = str(value or "").strip().split(":", 1)
        result = int(hour) * 60 + int(minute)
    except (TypeError, ValueError):
        raise ValueError("值班时段必须使用 HH:MM 格式。") from None
    if not 0 <= result < 1440:
        raise ValueError("值班时段必须在 00:00 到 23:59 之间。")
    return result


def _interval(start: object, end: object) -> tuple[int, int]:
    left, right = _minute(start), _minute(end)
    return left, right + (1440 if right <= left else 0)


def _dates(start_text: str, end_text: str) -> list[str]:
    start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
    return [(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)]


class DutyRosterService:
    """Creates contact rosters from a frozen formal schedule without changing it."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def list_plans(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = DutyRosterRepository(conn)
            current = ScheduleRepository(conn).current_schedule_version(cycle_id)
            return [self._summary(plan, current) for plan in repo.list_plans(cycle_id)]

    def create_plan(self, cycle_id: int, body: dict | None = None) -> dict:
        values = self._values(body or {})
        with self.db.session() as conn:
            if not ScheduleRepository(conn).get_cycle(cycle_id):
                raise ValueError("找不到当前周期。")
            plan = DutyRosterRepository(conn).create_plan(cycle_id, values)
            return self._detail(conn, plan)

    def get_plan(self, cycle_id: int, plan_id: int) -> dict:
        with self.db.session() as conn:
            plan = DutyRosterRepository(conn).get_plan(cycle_id, plan_id)
            if not plan:
                raise ValueError("找不到指定值班方案。")
            return self._detail(conn, plan)

    def update_plan(self, cycle_id: int, plan_id: int, body: dict) -> dict:
        values = self._values(body)
        exclusions = self._exclusions(body.get("exclusions") or [])
        with self.db.session() as conn:
            repo = DutyRosterRepository(conn)
            repo.update_plan(cycle_id, plan_id, values)
            repo.replace_exclusions(plan_id, exclusions)
            return self._detail(conn, repo.get_plan(cycle_id, plan_id) or {})

    def preview(self, cycle_id: int, plan_id: int) -> dict:
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plans = DutyRosterRepository(conn)
            plan = plans.get_plan(cycle_id, plan_id)
            if not plan:
                raise ValueError("找不到指定值班方案。")
            schedule = ScheduleRepository(conn)
            current = schedule.current_schedule_version(cycle_id)
            if current is None:
                current = ScheduleService(self.db)._ensure_baseline_version(schedule, cycle_id)
            if current is None:
                raise ValueError("正式班表尚未生成，无法创建值班预览。")
            assignments, gaps = self._build_preview(schedule, plans, plan, int(current["version_id"]))
            plans.replace_preview_assignments(plan_id, assignments, int(current["version_id"]))
            detail = self._detail(conn, plans.get_plan(cycle_id, plan_id) or {})
            detail["preview_gaps"] = gaps
            return detail

    def publish(self, cycle_id: int, plan_id: int) -> dict:
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plans = DutyRosterRepository(conn)
            plan = plans.get_plan(cycle_id, plan_id)
            if not plan:
                raise ValueError("找不到指定值班方案。")
            current = ScheduleRepository(conn).current_schedule_version(cycle_id)
            if not plan.get("base_version_id") or not plan.get("assignment_count"):
                raise ValueError("请先生成值班预览，再发布。")
            if self._is_stale(plan, current):
                raise ValueError("正式班表版本已经变化，请重新预览后再发布。")
            plans.set_published(plan_id)
            return self._detail(conn, plans.get_plan(cycle_id, plan_id) or {})

    def set_lock(self, cycle_id: int, plan_id: int, slot_id: int, duty_date: str, employee_id: int, locked: bool, expected_base_version_id: int | None = None) -> dict:
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plans = DutyRosterRepository(conn)
            plan = plans.get_plan(cycle_id, plan_id)
            if not plan:
                raise ValueError("找不到指定值班方案。")
            self._require_current_preview(plan, ScheduleRepository(conn).current_schedule_version(cycle_id), expected_base_version_id)
            plans.set_assignment_lock(plan_id, slot_id, duty_date, employee_id, locked)
            return self._detail(conn, plans.get_plan(cycle_id, plan_id) or {})

    def edit_assignment(self, cycle_id: int, plan_id: int, body: dict) -> dict:
        action = str(body.get("action") or "").strip().lower()
        if action not in {"add", "remove", "replace"}:
            raise ValueError("单格编辑只支持增员、减员或替换。")
        try:
            slot_id = int(body.get("slot_id"))
            employee_id = int(body.get("employee_id"))
            expected_version = int(body.get("base_version_id"))
        except (TypeError, ValueError):
            raise ValueError("单格编辑缺少值班行、人员或正式版本信息。") from None
        replacement_employee_id = None
        if action == "replace":
            try:
                replacement_employee_id = int(body.get("replacement_employee_id"))
            except (TypeError, ValueError):
                raise ValueError("请选择替换后的值班人员。") from None
        duty_date = str(body.get("duty_date") or "").strip()

        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plans = DutyRosterRepository(conn)
            schedule = ScheduleRepository(conn)
            plan = plans.get_plan(cycle_id, plan_id)
            if not plan:
                raise ValueError("找不到指定值班方案。")
            self._require_current_preview(plan, schedule.current_schedule_version(cycle_id), expected_version)
            cycle = schedule.get_cycle(cycle_id)
            try:
                parsed_date = date.fromisoformat(duty_date)
            except ValueError:
                raise ValueError("值班日期无效。") from None
            if parsed_date < cycle.start_date or parsed_date > cycle.end_date:
                raise ValueError("值班日期不在当前周期内。")
            slot = next((item for item in plans.list_slots(plan_id) if int(item["id"]) == slot_id), None)
            if slot is None:
                raise ValueError("找不到指定值班行。")

            rows = plans.list_assignments(plan_id)
            current = next((row for row in rows if int(row["slot_id"]) == slot_id and row["duty_date"] == duty_date and int(row["employee_id"]) == employee_id), None)
            if action in {"remove", "replace"}:
                if current is None:
                    raise ValueError("找不到要编辑的值班人员。")
                if int(current["is_locked"]):
                    raise ValueError("该值班人员已锁定，请先解锁再编辑。")

            rows_after_remove = [
                row for row in rows
                if not (action == "replace" and int(row["slot_id"]) == slot_id and row["duty_date"] == duty_date and int(row["employee_id"]) == employee_id)
            ]
            _, _, employees, pools, _, duty_hours = self._candidate_pool(schedule, plans, plan, expected_version)
            if action == "add":
                target = self._validate_manual_target(slot, duty_date, employee_id, rows, employees, pools)
                plans.add_manual_assignment(plan_id, slot, duty_date, employee_id, target.name, duty_hours[slot_id])
            elif action == "remove":
                plans.remove_manual_assignment(plan_id, slot, duty_date, employee_id, str(current["employee_name"]))
            else:
                assert replacement_employee_id is not None
                if replacement_employee_id == employee_id:
                    raise ValueError("替换前后不能是同一位人员。")
                target = self._validate_manual_target(slot, duty_date, replacement_employee_id, rows_after_remove, employees, pools)
                plans.replace_manual_assignment(
                    plan_id,
                    slot,
                    duty_date,
                    employee_id,
                    str(current["employee_name"]),
                    replacement_employee_id,
                    target.name,
                    duty_hours[slot_id],
                )
            return self._detail(conn, plans.get_plan(cycle_id, plan_id) or {})

    def _detail(self, conn, plan: dict) -> dict:
        plans = DutyRosterRepository(conn)
        schedule = ScheduleRepository(conn)
        cycle = schedule.get_cycle(int(plan["cycle_id"]))
        if cycle is None:
            raise ValueError("找不到当前周期。")
        rows = plans.list_assignments(int(plan["id"]))
        slots = plans.list_slots(int(plan["id"]))
        by_slot_date: dict[tuple[int, str], list[dict]] = defaultdict(list)
        employee_stats: dict[int, dict] = {}
        for row in rows:
            by_slot_date[(int(row["slot_id"]), row["duty_date"])].append(row)
            stat = employee_stats.setdefault(int(row["employee_id"]), {"employee_id": int(row["employee_id"]), "employee_name": row["employee_name"], "duty_count": 0, "duty_hours": 0.0, "roles": set()})
            stat["duty_count"] += 1
            stat["duty_hours"] += float(row["duty_hours"] or 0)
            stat["roles"].add(row["role_name"])
        current_version = schedule.current_schedule_version(int(plan["cycle_id"]))
        candidate_rows: dict[tuple[int, str], tuple[list[dict], str]] = {}
        if plan.get("base_version_id") and not self._is_stale(plan, current_version):
            _, _, employees, pools, rejected, _ = self._candidate_pool(
                schedule, plans, plan, int(plan["base_version_id"]), slots=slots,
            )
            assigned_by_date = {(int(row["employee_id"]), row["duty_date"]) for row in rows}
            working_dates: dict[int, set[str]] = defaultdict(set)
            for row in rows:
                working_dates[int(row["employee_id"])].add(row["duty_date"])
            for slot in slots:
                slot_id = int(slot["id"])
                for duty_date in _dates(cycle.start_date.isoformat(), cycle.end_date.isoformat()):
                    available = []
                    skipped = Counter()
                    for employee_id in pools[(slot_id, duty_date)]:
                        if (employee_id, duty_date) in assigned_by_date:
                            skipped["已在当天值班"] += 1
                            continue
                        prospective_days = set(working_dates[employee_id])
                        prospective_days.add(duty_date)
                        if int(slot["max_consecutive_days"]) and self._consecutive_run(prospective_days, duty_date) > int(slot["max_consecutive_days"]):
                            skipped["连续天数上限"] += 1
                            continue
                        employee = employees[employee_id]
                        stat = employee_stats.get(employee_id, {"duty_count": 0, "duty_hours": 0.0})
                        available.append({
                            "employee_id": employee_id,
                            "employee_name": employee.name,
                            "employee_code": employee.employee_code,
                            "duty_count": int(stat["duty_count"]),
                            "duty_hours": float(stat["duty_hours"]),
                        })
                    available.sort(key=lambda item: (item["duty_count"], item["duty_hours"], item["employee_code"], item["employee_id"]))
                    reasons = rejected[(slot_id, duty_date)] + skipped
                    note = "" if available else self._candidate_note(reasons)
                    candidate_rows[(slot_id, duty_date)] = (available, note)

        matrix = []
        for slot in slots:
            cells = []
            for duty_date in _dates(cycle.start_date.isoformat(), cycle.end_date.isoformat()):
                assignments = by_slot_date.get((int(slot["id"]), duty_date), [])
                candidates, candidate_note = candidate_rows.get(
                    (int(slot["id"]), duty_date),
                    ([], "正式班表已变化，请重新生成值班表。" if self._is_stale(plan, current_version) else "请先生成值班表。"),
                )
                cells.append({
                    "date": duty_date,
                    "names": str(slot["name_separator"]).join(row["employee_name"] for row in assignments[:int(slot["max_people_per_cell"])]),
                    "assignments": assignments,
                    "candidates": candidates,
                    "candidate_note": candidate_note,
                    "gap": max(0, int(slot["max_people_per_cell"]) - len(assignments)),
                })
            matrix.append({**slot, "cells": cells})
        detail = self._summary(plan, current_version)
        detail.update({
            "exclusions": plans.list_exclusions(int(plan["id"])),
            "assignments": rows,
            "slots": slots,
            "matrix": matrix,
            "employee_stats": [{**row, "roles": sorted(row["roles"])} for row in sorted(employee_stats.values(), key=lambda item: (item["duty_count"], item["employee_name"]))],
        })
        return detail

    def _build_preview(self, schedule: ScheduleRepository, plans: DutyRosterRepository, plan: dict, version_id: int) -> tuple[list[dict], list[dict]]:
        cycle, slots, employees, pools, base_rejected, duty_hours_by_slot = self._candidate_pool(schedule, plans, plan, version_id)
        existing = plans.list_assignments(int(plan["id"]))
        locked_by_slot_date: dict[tuple[int, str], list[dict]] = defaultdict(list)
        count = Counter()
        hours = Counter()
        working_dates: dict[int, set[str]] = defaultdict(set)
        for row in existing:
            if int(row["is_locked"]):
                locked_by_slot_date[(int(row["slot_id"]), row["duty_date"])].append(row)
                count[int(row["employee_id"])] += 1
                hours[int(row["employee_id"])] += float(row["duty_hours"] or 0)
                working_dates[int(row["employee_id"])].add(row["duty_date"])
        generated: list[dict] = []
        gaps: list[dict] = []
        for slot in slots:
            slot_id = int(slot["id"])
            duty_hours = duty_hours_by_slot[slot_id]
            for duty_date in _dates(cycle.start_date.isoformat(), cycle.end_date.isoformat()):
                locked = locked_by_slot_date[(slot_id, duty_date)]
                for row in locked:
                    generated.append({"slot_id": slot_id, "duty_date": duty_date, "employee_id": int(row["employee_id"]), "role_name": slot["role_name"], "duty_hours": duty_hours, "explanation": "保留已锁定的值班人员"})
                needed = max(0, int(slot["max_people_per_cell"]) - len(locked))
                choices = []
                rejected = Counter(base_rejected[(slot_id, duty_date)])
                for employee_id in pools[(slot_id, duty_date)]:
                    if any(int(item["employee_id"]) == employee_id for item in locked) or any(item["employee_id"] == employee_id and item["duty_date"] == duty_date for item in generated):
                        rejected["已在当天值班"] += 1
                        continue
                    consecutive = self._consecutive_before(working_dates[employee_id], duty_date)
                    if int(slot["max_consecutive_days"]) and consecutive >= int(slot["max_consecutive_days"]): rejected["连续天数上限"] += 1; continue
                    choices.append((count[employee_id], hours[employee_id], employees[employee_id].employee_code, employee_id, consecutive))
                choices.sort(key=None if plan["prefer_even"] else lambda item: (item[2], item[3]))
                for _, _, _, employee_id, consecutive in choices[:needed]:
                    generated.append({"slot_id": slot_id, "duty_date": duty_date, "employee_id": employee_id, "role_name": slot["role_name"], "duty_hours": duty_hours, "explanation": f"均分参考：此前 {count[employee_id]} 次、{hours[employee_id]:g} 小时；安排后连续 {consecutive + 1} 天"})
                    count[employee_id] += 1; hours[employee_id] += duty_hours; working_dates[employee_id].add(duty_date)
                missing = needed - min(needed, len(choices))
                if missing: gaps.append({"slot_id": slot_id, "date": duty_date, "gap": missing, "reason": self._candidate_note(rejected)})
        return generated, gaps

    def _candidate_pool(
        self,
        schedule: ScheduleRepository,
        plans: DutyRosterRepository,
        plan: dict,
        version_id: int,
        *,
        slots: list[dict] | None = None,
    ) -> tuple[object, list[dict], dict[int, object], dict[tuple[int, str], list[int]], dict[tuple[int, str], Counter], dict[int, float]]:
        cycle = schedule.get_cycle(int(plan["cycle_id"]))
        slot_rows = slots if slots is not None else plans.list_slots(int(plan["id"]))
        shifts = {shift.id: shift for shift in schedule.list_shifts(work_only=True)}
        employees = {employee.id: employee for employee in schedule.list_employees(active_only=True)}
        excluded = {
            (int(row["employee_id"]), day)
            for row in plans.list_exclusions(int(plan["id"]))
            for day in _dates(row["start_date"], row["end_date"])
        }
        blocking = {
            (int(row.employee_id), row.request_date.isoformat())
            for row in schedule.list_requests(int(plan["cycle_id"]))
            if row.employee_id and row.request_type in BLOCKING_REQUEST_TYPES
        }
        formal_rows = schedule.list_schedule_version_assignment_rows(int(plan["cycle_id"]), version_id)
        pools: dict[tuple[int, str], list[int]] = defaultdict(list)
        rejected: dict[tuple[int, str], Counter] = defaultdict(Counter)
        duty_hours: dict[int, float] = {}
        all_dates = _dates(cycle.start_date.isoformat(), cycle.end_date.isoformat())
        for slot in slot_rows:
            slot_id = int(slot["id"])
            duty_start, duty_end = _interval(slot["window_start"], slot["window_end"])
            duty_hours[slot_id] = round((duty_end - duty_start) / 60, 2)
            eligible_positions = set(slot["eligible_positions"])
            covering_by_date: dict[str, set[int]] = defaultdict(set)
            for row in formal_rows:
                employee_id = int(row["employee_id"])
                if row.get("shift_id") is None or employee_id not in employees or (eligible_positions and row.get("position_name") not in eligible_positions):
                    continue
                shift = shifts.get(int(row["shift_id"]))
                if shift and _interval(shift.start_time, shift.end_time)[0] <= duty_start and _interval(shift.start_time, shift.end_time)[1] >= duty_end:
                    covering_by_date[str(row["schedule_date"])].add(employee_id)
            for duty_date in all_dates:
                key = (slot_id, duty_date)
                for employee_id in sorted(covering_by_date[duty_date], key=lambda item: (employees[item].employee_code, item)):
                    if (employee_id, duty_date) in blocking:
                        rejected[key]["请假或不可排"] += 1
                    elif (employee_id, duty_date) in excluded:
                        rejected[key]["方案排除"] += 1
                    else:
                        pools[key].append(employee_id)
        return cycle, slot_rows, employees, pools, rejected, duty_hours

    @staticmethod
    def _candidate_note(rejected: Counter) -> str:
        if rejected:
            return "；".join(f"{reason} {count} 人" for reason, count in rejected.items())
        return "没有覆盖该时段且岗位匹配的正式上班人员"

    @staticmethod
    def _consecutive_run(days: set[str], duty_date: str) -> int:
        cursor = date.fromisoformat(duty_date)
        count = 1 if duty_date in days else 0
        before = cursor - timedelta(days=1)
        while before.isoformat() in days:
            count += 1
            before -= timedelta(days=1)
        after = cursor + timedelta(days=1)
        while after.isoformat() in days:
            count += 1
            after += timedelta(days=1)
        return count

    @staticmethod
    def _require_current_preview(plan: dict, current: dict | None, expected_base_version_id: int | None) -> None:
        base_version_id = plan.get("base_version_id")
        if base_version_id is None:
            raise ValueError("请先生成值班表，再编辑单格。")
        if expected_base_version_id is not None and int(base_version_id) != int(expected_base_version_id):
            raise ValueError("值班表已被重新生成，请刷新后再编辑。")
        if current is None or int(base_version_id) != int(current["version_id"]):
            raise ValueError("正式班表版本已经变化，请重新生成值班表后再编辑。")

    def _validate_manual_target(
        self,
        slot: dict,
        duty_date: str,
        employee_id: int,
        rows: list[dict],
        employees: dict[int, object],
        pools: dict[tuple[int, str], list[int]],
    ):
        slot_id = int(slot["id"])
        employee = employees.get(employee_id)
        if employee is None or employee_id not in pools[(slot_id, duty_date)]:
            raise ValueError("该人员当天不符合此值班行的正式班次、岗位、请假或排除条件。")
        if any(int(row["employee_id"]) == employee_id and row["duty_date"] == duty_date for row in rows):
            raise ValueError("该人员当天已经在值班表中，不能重复安排。")
        cell_rows = [row for row in rows if int(row["slot_id"]) == slot_id and row["duty_date"] == duty_date]
        if len(cell_rows) >= int(slot["max_people_per_cell"]):
            raise ValueError("该单格已达到人数上限，请改用替换。")
        working_dates = {row["duty_date"] for row in rows if int(row["employee_id"]) == employee_id}
        working_dates.add(duty_date)
        if int(slot["max_consecutive_days"]) and self._consecutive_run(working_dates, duty_date) > int(slot["max_consecutive_days"]):
            raise ValueError("该人员会超过此值班行允许的连续值班天数。")
        return employee

    @staticmethod
    def _consecutive_before(days: set[str], duty_date: str) -> int:
        cursor = date.fromisoformat(duty_date) - timedelta(days=1)
        count = 0
        while cursor.isoformat() in days:
            count += 1
            cursor -= timedelta(days=1)
        return count

    @staticmethod
    def _is_stale(plan: dict, current: dict | None) -> bool:
        return bool(plan.get("base_version_id")) and (current is None or int(plan["base_version_id"]) != int(current["version_id"]))

    def _summary(self, plan: dict, current: dict | None) -> dict:
        result = dict(plan)
        result["is_stale"] = self._is_stale(plan, current)
        result["status_label"] = "需重新预览" if result["is_stale"] else {"draft": "预览待发布", "published": "已发布"}.get(result.get("status"), "草稿")
        return result

    @staticmethod
    def _values(body: dict) -> dict:
        slots = body.get("slots") or [{"task_group_name": "日间值班", "eligible_positions": body.get("task_groups") or [], "window_start": body.get("window_start") or "09:00", "window_end": body.get("window_end") or "18:00", "role_name": body.get("role_name") or "值班", "max_people_per_cell": body.get("max_people_per_cell") or 1, "name_separator": body.get("name_separator") if body.get("name_separator") is not None else " / ", "max_consecutive_days": body.get("max_consecutive_days") or 0}]
        if not isinstance(slots, list) or not slots:
            raise ValueError("至少需要一条值班行。")
        normalized_slots = []
        for slot in slots:
            start, end = _interval(slot.get("window_start"), slot.get("window_end"))
            maximum = int(slot.get("max_people_per_cell") or 1)
            consecutive = int(slot.get("max_consecutive_days") or 0)
            if not str(slot.get("task_group_name") or "").strip() or not str(slot.get("role_name") or "").strip() or maximum < 1 or consecutive < 0 or end - start > 1440:
                raise ValueError("每条值班行都需要名称、表中身份、有效时段、人数上限和非负连续天数。")
            normalized_slot = {"task_group_name": str(slot["task_group_name"]).strip(), "eligible_positions": [str(item).strip() for item in slot.get("eligible_positions") or [] if str(item).strip()], "window_start": str(slot["window_start"]), "window_end": str(slot["window_end"]), "role_name": str(slot["role_name"]).strip(), "max_people_per_cell": maximum, "name_separator": str(slot.get("name_separator") if slot.get("name_separator") is not None else " / "), "max_consecutive_days": consecutive}
            if slot.get("id") not in (None, ""):
                normalized_slot["id"] = int(slot["id"])
            normalized_slots.append(normalized_slot)
        values = {
            "name": str(body.get("name") or "值班方案").strip(),
            "task_groups": [], "window_start": normalized_slots[0]["window_start"], "window_end": normalized_slots[0]["window_end"], "max_people_per_cell": normalized_slots[0]["max_people_per_cell"], "name_separator": normalized_slots[0]["name_separator"], "role_name": normalized_slots[0]["role_name"],
            "prefer_even": bool(body.get("prefer_even", True)),
            "max_consecutive_days": normalized_slots[0]["max_consecutive_days"], "slots": normalized_slots,
            "display_options": DutyRosterService._display_options(body.get("display_options")),
        }
        if not values["name"] or not values["role_name"]:
            raise ValueError("方案名称和角色名称不能为空。")
        if values["max_people_per_cell"] < 1:
            raise ValueError("每格最多人数至少为 1。")
        if values["max_consecutive_days"] < 0:
            raise ValueError("连续天数容忍不能小于 0。")
        return values

    @staticmethod
    def _display_options(raw: object) -> dict:
        source = raw if isinstance(raw, dict) else {}
        date_format = str(source.get("date_format") or DEFAULT_DISPLAY_OPTIONS["date_format"])
        if date_format not in DATE_FORMATS:
            date_format = DEFAULT_DISPLAY_OPTIONS["date_format"]
        colors: dict[str, str] = {}
        color_source = source.get("date_colors") if isinstance(source.get("date_colors"), dict) else {}
        for date_text, color in color_source.items():
            text = str(color or "").strip().upper()
            try:
                date.fromisoformat(str(date_text))
            except ValueError:
                continue
            if len(text) == 7 and text.startswith("#") and all(char in "0123456789ABCDEF" for char in text[1:]):
                colors[str(date_text)] = text
        return {"date_format": date_format, "date_colors": colors}

    @staticmethod
    def _exclusions(rows: list[dict]) -> list[dict]:
        result = []
        for row in rows:
            if not row.get("employee_id") or not row.get("start_date") or not row.get("end_date"):
                continue
            if str(row["end_date"]) < str(row["start_date"]):
                raise ValueError("不可值班结束日期不能早于开始日期。")
            result.append({"employee_id": int(row["employee_id"]), "start_date": str(row["start_date"]), "end_date": str(row["end_date"]), "reason": str(row.get("reason") or "")})
        return result
