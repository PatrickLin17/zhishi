from __future__ import annotations

from datetime import date

from local_scheduler.repositories import ScheduleRepository
from local_scheduler.repositories.schedule_repository import cycle_dates
from local_scheduler.services.schedule_preview_repository import _PreviewScheduleRepository
from local_scheduler.services.schedule_service_errors import AdjustmentRequestChangedError
from local_scheduler.services.schedule_service_values import (
    payload_bool as _payload_bool,
    positions_match as _positions_match,
)
from local_scheduler.solver import ScheduleInput


class ScheduleAdjustmentServiceMixin:
    def register_adjustment_request(self, cycle_id: int, body: dict) -> dict:
        request_kind = str(body.get("request_kind") or body.get("kind") or "").strip().lower()
        if request_kind not in {"fill", "swap"}:
            raise ValueError("登记类型仅支持补班或换班。")
        note = str(body.get("note") or "").strip()
        if len(note) > 500:
            raise ValueError("备注不能超过 500 个字。")

        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            publication = repo.current_schedule_publication(cycle_id)
            current_version = repo.current_schedule_version(cycle_id)
            if publication is None:
                raise AdjustmentRequestChangedError("当前没有正在执行的正式班表，暂不能登记补班或换班。")
            if current_version is None or int(publication["version_id"]) != int(current_version["version_id"]):
                raise AdjustmentRequestChangedError("当前工作班表已经变化，请先重新发布，再登记补班或换班。")

            data = self._load_input(repo, cycle_id)
            employees = {employee.id: employee for employee in data.employees}
            shifts = {shift.id: shift for shift in data.shifts}
            execution_rows = repo.list_schedule_version_assignment_rows(
                cycle_id,
                int(publication["version_id"]),
            )
            target_date = self._adjustment_request_date(body.get("target_date") or body.get("schedule_date"), cycle, "目标日期")
            target_shift_id = self._payload_int(body.get("target_shift_id") or body.get("shift_id"))
            if target_shift_id is None or target_shift_id not in shifts:
                raise ValueError("请选择有效的目标班次。")
            employee_a_id = self._payload_int(body.get("employee_a_id") or body.get("employee_id"))
            if employee_a_id is None or employee_a_id not in employees:
                raise ValueError("请选择有效的员工。")

            payload = {
                "cycle_id": cycle_id,
                "request_kind": request_kind,
                "publication_id": int(publication["publication_id"]),
                "execution_version_id": int(publication["version_id"]),
                "base_version_id": int(current_version["version_id"]),
                "employee_a_id": employee_a_id,
                "employee_b_id": None,
                "origin_date": None,
                "origin_shift_id": None,
                "origin_position_name": "",
                "target_date": target_date.isoformat(),
                "target_shift_id": target_shift_id,
                "target_position_name": str(body.get("target_position_name") or body.get("position_name") or "").strip(),
                "communication_confirmed": False,
                "note": note,
            }

            if request_kind == "fill":
                gap_options = self._adjustment_fill_gap_options(
                    data,
                    execution_rows,
                    target_date,
                    target_shift_id,
                )
                requested_position = str(payload["target_position_name"])
                if requested_position:
                    matching = [item for item in gap_options if _positions_match(str(item["position_name"]), requested_position)]
                    if not matching:
                        raise AdjustmentRequestChangedError("这个目标空班已经不存在，请重新查看正式班表。")
                    payload["target_position_name"] = str(matching[0]["position_name"])
                elif len(gap_options) == 1:
                    payload["target_position_name"] = str(gap_options[0]["position_name"])
                elif not gap_options:
                    raise AdjustmentRequestChangedError("这个目标空班已经不存在，请重新查看正式班表。")
                else:
                    raise ValueError("这个班次有多个岗位缺口，请选择具体岗位。")
            else:
                employee_b_id = self._payload_int(body.get("employee_b_id") or body.get("target_employee_id"))
                if employee_b_id is None or employee_b_id not in employees:
                    raise ValueError("请选择有效的另一位员工。")
                if employee_b_id == employee_a_id:
                    raise ValueError("换班双方不能是同一位员工。")
                if not _payload_bool(body.get("communication_confirmed"), False):
                    raise ValueError("请先确认双方已经沟通，再登记换班。")
                origin_date = self._adjustment_request_date(body.get("origin_date"), cycle, "原班日期")
                origin_shift_id = self._payload_int(body.get("origin_shift_id"))
                if origin_shift_id is None or origin_shift_id not in shifts:
                    raise ValueError("请选择有效的原班次。")
                execution_by_key = {
                    (int(row["employee_id"]), str(row["schedule_date"])): row
                    for row in execution_rows
                }
                origin_row = execution_by_key.get((employee_a_id, origin_date.isoformat()))
                target_row = execution_by_key.get((employee_b_id, target_date.isoformat()))
                if (
                    origin_row is None
                    or target_row is None
                    or self._payload_int(origin_row.get("shift_id")) != origin_shift_id
                    or self._payload_int(target_row.get("shift_id")) != target_shift_id
                ):
                    raise AdjustmentRequestChangedError("双方班次与当前正式班表不一致，请重新查看后再登记。")
                payload.update(
                    {
                        "employee_b_id": employee_b_id,
                        "origin_date": origin_date.isoformat(),
                        "origin_shift_id": origin_shift_id,
                        "origin_position_name": str(origin_row.get("position_name") or ""),
                        "target_position_name": str(target_row.get("position_name") or ""),
                        "communication_confirmed": True,
                    }
                )

            payload["facts_fingerprint"] = self._fingerprint_payload(
                {key: value for key, value in payload.items() if key not in {"note", "facts_fingerprint"}}
            )
            item = repo.create_schedule_adjustment_request(payload)
            return self._adjustment_request_view(repo, item)

    def list_adjustment_requests(
        self,
        cycle_id: int,
        schedule_date: date | str | None = None,
        shift_id: int | None = None,
        employee_id: int | None = None,
    ) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.get_cycle(cycle_id)
            return [
                self._adjustment_request_view(repo, item)
                for item in repo.list_schedule_adjustment_requests(cycle_id, schedule_date, shift_id, employee_id)
            ]

    def get_adjustment_request(self, cycle_id: int, request_id: int) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            item = repo.get_schedule_adjustment_request(cycle_id, request_id)
            if item is None:
                raise ValueError("找不到这条补班/换班登记。")
            return self._adjustment_request_view(repo, item)

    def decide_adjustment_request(self, cycle_id: int, request_id: int, action: str) -> dict:
        normalized_action = str(action or "").strip().lower()
        if normalized_action not in {"not_adopted", "cancelled"}:
            raise ValueError("登记处理仅支持暂不采用或取消登记。")
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            item = repo.get_schedule_adjustment_request(cycle_id, request_id)
            if item is None:
                raise ValueError("找不到这条补班/换班登记。")
            view = self._adjustment_request_view(repo, item)
            if view["status"] == normalized_action:
                return {"updated": 0, "request": view}
            if view["status"] != "recorded":
                raise AdjustmentRequestChangedError("这条登记已经处理或过期，不能重复操作。")
            repo.create_schedule_adjustment_request_event(request_id, normalized_action)
            updated = repo.get_schedule_adjustment_request(cycle_id, request_id)
            return {"updated": 1, "request": self._adjustment_request_view(repo, updated)}

    def preview_adjustment_request(self, cycle_id: int, request_id: int) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            item = repo.get_schedule_adjustment_request(cycle_id, request_id)
            if item is None:
                raise ValueError("找不到这条补班/换班登记。")
            self._assert_adjustment_request_recorded(repo, item)
            return self._build_adjustment_request_preview(repo, item)

    def apply_adjustment_request(self, cycle_id: int, request_id: int, body: dict) -> dict:
        supplied_fingerprint = str(body.get("preview_fingerprint") or "").strip()
        if not supplied_fingerprint:
            raise ValueError("请先查看调整结果，再确认应用。")
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            item = repo.get_schedule_adjustment_request(cycle_id, request_id)
            if item is None:
                raise ValueError("找不到这条补班/换班登记。")
            self._assert_adjustment_request_recorded(repo, item)
            preview = self._build_adjustment_request_preview(repo, item)
            if supplied_fingerprint != str(preview["preview_fingerprint"]):
                raise AdjustmentRequestChangedError("调整结果已经过期，当前班表未改动；请重新查看。")
            if not preview["can_apply"]:
                raise ValueError(f"当前登记不能应用：{preview['short_conclusion']}")

            change_log_ids: list[int] = []
            reason = f"线下{'补班' if item['request_kind'] == 'fill' else '换班'}登记 #{request_id}"
            remove_keys, assignments = self._adjustment_request_plan(item)
            for employee_id, day_text in remove_keys:
                if repo.get_schedule_row(cycle_id, day_text, employee_id) is not None:
                    repo.manual_adjust(
                        cycle_id,
                        day_text,
                        employee_id,
                        None,
                        False,
                        reason,
                        "",
                        change_log_ids=change_log_ids,
                    )
            for assignment in assignments:
                repo.manual_adjust(
                    cycle_id,
                    assignment["date"],
                    int(assignment["employee_id"]),
                    int(assignment["shift_id"]),
                    False,
                    reason,
                    "",
                    position_name=str(assignment["position_name"]),
                    change_log_ids=change_log_ids,
                )

            conflicts = self._validate_current_schedule(repo, cycle_id)
            repo.replace_conflicts(cycle_id, conflicts)
            self._refresh_rest_debt(repo, cycle_id)
            scorecard = self._refresh_scorecard(repo, cycle_id)
            version = self._create_version_from_current(
                repo,
                cycle_id,
                "manual_adjust",
                base_version_id=int(item["base_version_id"]),
                note=reason,
                change_log_ids=change_log_ids,
                scorecard_override=scorecard,
            )
            repo.create_schedule_adjustment_request_event(
                request_id,
                "applied",
                int(version["version_id"]),
            )
            updated = repo.get_schedule_adjustment_request(cycle_id, request_id)
            affected_employee_ids = sorted(
                {int(cell["employee_id"]) for cell in preview["changed_cells"]}
            )
            return {
                "applied": True,
                "request": self._adjustment_request_view(repo, updated),
                "preview": preview,
                "version": version,
                "conflicts": [self._conflict_to_dict(item) for item in conflicts],
                "scorecard": scorecard,
                "publication_status": self._publication_status_from_repo(repo, cycle_id),
                "affected_employee_ids": affected_employee_ids,
                "requires_republication": True,
                "next_action": "调整已保存为一个新工作版本；请检查后重新发布，相关员工需要再次确认。",
            }

    def _adjustment_request_date(self, value: object, cycle, label: str) -> date:
        if value in (None, ""):
            raise ValueError(f"请选择{label}。")
        try:
            result = value if isinstance(value, date) else date.fromisoformat(str(value))
        except ValueError as exc:
            raise ValueError(f"{label}格式无效。") from exc
        if result < cycle.start_date or result > cycle.end_date:
            raise ValueError(f"{label}必须位于当前排班周期内。")
        return result

    def _adjustment_fill_gap_options(
        self,
        data: ScheduleInput,
        schedule_rows: list[dict],
        target_date: date,
        target_shift_id: int,
    ) -> list[dict]:
        required_by_position: dict[str, int] = {}
        for demand in data.demands:
            if demand.date == target_date and demand.shift_id == target_shift_id:
                position_name = str(demand.position_name or "")
                required_by_position[position_name] = required_by_position.get(position_name, 0) + max(0, int(demand.minimum_staff or 0))
        result = []
        for position_name, required in required_by_position.items():
            assigned = sum(
                1
                for row in schedule_rows
                if str(row.get("schedule_date") or "") == target_date.isoformat()
                and self._payload_int(row.get("shift_id")) == target_shift_id
                and _positions_match(str(row.get("position_name") or ""), position_name)
            )
            if required > assigned:
                result.append(
                    {
                        "position_name": position_name,
                        "required": required,
                        "assigned": assigned,
                        "gap": required - assigned,
                    }
                )
        return result

    def _adjustment_request_view(self, repo: ScheduleRepository, item: dict | None) -> dict:
        if item is None:
            raise ValueError("找不到这条补班/换班登记。")
        events = list(item.get("events") or [])
        latest_action = str(events[-1].get("action") or "recorded") if events else "recorded"
        if latest_action == "recorded" and not self._adjustment_request_is_current(repo, item):
            status = "expired"
        else:
            status = latest_action
        labels = {
            "recorded": "已登记",
            "not_adopted": "暂不采用",
            "cancelled": "已取消",
            "applied": "已应用",
            "expired": "已过期",
        }
        return {
            **item,
            "status": status,
            "status_label": labels[status],
            "is_expired": status == "expired",
            "can_preview": status == "recorded",
            "can_decide": status == "recorded",
        }

    def _adjustment_request_is_current(self, repo: ScheduleRepository, item: dict) -> bool:
        publication = repo.current_schedule_publication(int(item["cycle_id"]))
        version = repo.current_schedule_version(int(item["cycle_id"]))
        return bool(
            publication is not None
            and version is not None
            and int(publication["publication_id"]) == int(item["publication_id"])
            and int(publication["version_id"]) == int(item["execution_version_id"])
            and int(version["version_id"]) == int(item["base_version_id"])
        )

    def _assert_adjustment_request_recorded(self, repo: ScheduleRepository, item: dict) -> None:
        view = self._adjustment_request_view(repo, item)
        if view["status"] == "expired":
            raise AdjustmentRequestChangedError("班表已变化，请重新查看；这条登记没有改动班表。")
        if view["status"] != "recorded":
            raise AdjustmentRequestChangedError("这条登记已经处理，不能再次查看或应用调整。")

    def _adjustment_request_plan(self, item: dict) -> tuple[list[tuple[int, str]], list[dict]]:
        if item["request_kind"] == "fill":
            return [], [
                {
                    "employee_id": int(item["employee_a_id"]),
                    "date": str(item["target_date"]),
                    "shift_id": int(item["target_shift_id"]),
                    "position_name": str(item["target_position_name"]),
                }
            ]
        return [
            (int(item["employee_a_id"]), str(item["origin_date"])),
            (int(item["employee_b_id"]), str(item["target_date"])),
        ], [
            {
                "employee_id": int(item["employee_a_id"]),
                "date": str(item["target_date"]),
                "shift_id": int(item["target_shift_id"]),
                "position_name": str(item["target_position_name"]),
            },
            {
                "employee_id": int(item["employee_b_id"]),
                "date": str(item["origin_date"]),
                "shift_id": int(item["origin_shift_id"]),
                "position_name": str(item["origin_position_name"]),
            },
        ]

    def _simulate_adjustment_request_rows(
        self,
        data: ScheduleInput,
        schedule_rows: list[dict],
        remove_keys: list[tuple[int, str]],
        assignments: list[dict],
        reason: str,
    ) -> list[dict]:
        rows_by_key = {
            (int(row["employee_id"]), str(row["schedule_date"])): dict(row)
            for row in schedule_rows
        }
        for key in remove_keys:
            rows_by_key.pop(key, None)
        employees = {employee.id: employee for employee in data.employees}
        shifts = {shift.id: shift for shift in data.shifts}
        for assignment in assignments:
            employee = employees.get(int(assignment["employee_id"]))
            shift = shifts.get(int(assignment["shift_id"]))
            if employee is None or shift is None:
                raise ValueError("登记中的员工或班次已经不存在。")
            day_text = str(assignment["date"])
            day = date.fromisoformat(day_text)
            position_name = self._resolve_assignment_position(
                data,
                employee,
                shift,
                str(assignment.get("position_name") or ""),
                day,
            )
            key = (employee.id, day_text)
            previous = rows_by_key.get(key, {})
            rows_by_key[key] = {
                **previous,
                "cycle_id": data.cycle.id,
                "schedule_date": day_text,
                "employee_id": employee.id,
                "employee_code": employee.employee_code,
                "employee_name": employee.name,
                "shift_id": shift.id,
                "shift_code": shift.shift_code,
                "shift_name": shift.name,
                "position_name": position_name,
                "is_backup": 1 if position_name and not _positions_match(data.primary_position_at(employee, day), position_name) else 0,
                "source": "manual",
                "is_locked": 0,
                "status": "draft",
                "explanation": reason,
            }
        return sorted(
            rows_by_key.values(),
            key=lambda row: (str(row.get("schedule_date") or ""), str(row.get("shift_code") or ""), str(row.get("employee_code") or "")),
        )

    def _adjustment_changed_cells(self, before_rows: list[dict], after_rows: list[dict]) -> list[dict]:
        before = {(int(row["employee_id"]), str(row["schedule_date"])): row for row in before_rows}
        after = {(int(row["employee_id"]), str(row["schedule_date"])): row for row in after_rows}
        result = []
        for employee_id, day_text in sorted(set(before) | set(after), key=lambda key: (key[1], key[0])):
            old = before.get((employee_id, day_text), {})
            new = after.get((employee_id, day_text), {})
            old_fact = (
                self._payload_int(old.get("shift_id")),
                str(old.get("position_name") or ""),
                bool(int(old.get("is_locked") or 0)),
            )
            new_fact = (
                self._payload_int(new.get("shift_id")),
                str(new.get("position_name") or ""),
                bool(int(new.get("is_locked") or 0)),
            )
            if old_fact == new_fact:
                continue
            result.append(
                {
                    "date": day_text,
                    "employee_id": employee_id,
                    "employee_name": str(old.get("employee_name") or new.get("employee_name") or ""),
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

    def _adjustment_candidate_blocker_code(self, message: str) -> str:
        if "岗位" in message:
            return "position_ineligible"
        if any(token in message for token in ("请假", "不可排", "不在职", "LastDay")):
            return "employee_unavailable"
        if "锁定" in message:
            return "locked"
        return "unavailable"

    def _build_adjustment_request_preview(self, repo: ScheduleRepository, item: dict) -> dict:
        cycle_id = int(item["cycle_id"])
        data = self._load_input(repo, cycle_id)
        schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        conflict_rows = [dict(row) for row in repo.list_conflict_rows(cycle_id)]
        remove_keys, assignments = self._adjustment_request_plan(item)
        remove_key_set = set(remove_keys)
        blockers: list[dict] = []
        risk_messages: list[str] = []
        locked_warnings: list[str] = []
        row_by_key = {
            (int(row["employee_id"]), str(row["schedule_date"])): row
            for row in schedule_rows
        }

        if item["request_kind"] == "fill":
            gap_options = self._adjustment_fill_gap_options(
                data,
                schedule_rows,
                date.fromisoformat(str(item["target_date"])),
                int(item["target_shift_id"]),
            )
            matching_gap = next(
                (
                    gap
                    for gap in gap_options
                    if _positions_match(str(gap["position_name"]), str(item["target_position_name"]))
                ),
                None,
            )
            if matching_gap is None:
                blockers.append({"code": "gap_filled", "message": "目标空班已不存在或已经补足。"})

        for employee_id, day_text in remove_keys:
            current = row_by_key.get((employee_id, day_text))
            expected_shift_id = (
                int(item["origin_shift_id"])
                if employee_id == int(item["employee_a_id"])
                else int(item["target_shift_id"])
            )
            if current is None or self._payload_int(current.get("shift_id")) != expected_shift_id:
                blockers.append({"code": "assignment_changed", "message": "双方原班次已经变化。"})
            elif int(current.get("is_locked") or 0):
                message = f"{day_text} {current.get('employee_name') or employee_id} 的班次已锁定。"
                blockers.append({"code": "locked", "message": message})
                locked_warnings.append(message)

        for assignment in assignments:
            key = (int(assignment["employee_id"]), str(assignment["date"]))
            existing = row_by_key.get(key)
            if existing is not None and key not in remove_key_set:
                message = f"{assignment['date']} {existing.get('employee_name') or assignment['employee_id']} 当天已有班次。"
                blockers.append({"code": "same_day_assignment", "message": message})
                if int(existing.get("is_locked") or 0):
                    locked_message = f"{message[:-1]}且已锁定。"
                    blockers.append({"code": "locked", "message": locked_message})
                    locked_warnings.append(locked_message)

        candidate_base_rows = [
            row
            for row in schedule_rows
            if (int(row["employee_id"]), str(row["schedule_date"])) not in remove_key_set
        ]
        row_by_employee_day = self._row_by_employee_day(candidate_base_rows)
        request_index = self._index_requests(data.requests)
        active_employees = [employee for employee in data.employees if employee.status == "active"]
        fairness_context = self._candidate_fairness_context(
            active_employees,
            data.shifts,
            cycle_dates(data.cycle),
            row_by_employee_day,
        )
        employees = {employee.id: employee for employee in data.employees}
        shifts = {shift.id: shift for shift in data.shifts}
        candidate_checks = []
        for assignment in assignments:
            employee = employees.get(int(assignment["employee_id"]))
            shift = shifts.get(int(assignment["shift_id"]))
            if employee is None or shift is None:
                blockers.append({"code": "missing_fact", "message": "登记中的员工或班次已经不存在。"})
                continue
            candidate = self._assignment_candidate(
                data,
                employee,
                date.fromisoformat(str(assignment["date"])),
                shift,
                str(assignment["position_name"]),
                request_index,
                row_by_employee_day,
                fairness_context,
                conflict_rows,
                None,
                False,
                True,
            )
            candidate_checks.append(candidate)
            risk_messages.extend(str(message) for message in candidate.get("risks") or [])
            if candidate.get("candidate_status") == "unavailable":
                for message in candidate.get("risks") or ["这位员工当前不能安排到该班次。"]:
                    blockers.append(
                        {
                            "code": self._adjustment_candidate_blocker_code(str(message)),
                            "message": str(message),
                        }
                    )

        reason = f"线下{'补班' if item['request_kind'] == 'fill' else '换班'}登记 #{item['request_id']}"
        after_rows = self._simulate_adjustment_request_rows(data, schedule_rows, remove_keys, assignments, reason)
        before_conflicts = self._validate_current_schedule(repo, cycle_id)
        before_conflict_rows = [self._conflict_to_dict(conflict) for conflict in before_conflicts]
        before_rest_debt = self._compute_rest_debt_rows(repo, cycle_id)
        before_score = self.score_service.build(
            _PreviewScheduleRepository(repo, schedule_rows, before_conflict_rows, before_rest_debt),
            data,
            cycle_id,
        )
        after_repo = _PreviewScheduleRepository(repo, after_rows)
        after_conflicts = self._validate_current_schedule(after_repo, cycle_id)
        after_conflict_rows = [self._conflict_to_dict(conflict) for conflict in after_conflicts]
        after_rest_debt = self._compute_rest_debt_rows(after_repo, cycle_id)
        after_score = self.score_service.build(
            _PreviewScheduleRepository(repo, after_rows, after_conflict_rows, after_rest_debt),
            self._load_input(after_repo, cycle_id),
            cycle_id,
        )
        changed_cells = self._adjustment_changed_cells(schedule_rows, after_rows)
        diff = self._adjust_diff(
            {"force": False},
            changed_cells,
            before_conflict_rows,
            after_conflict_rows,
            before_score,
            after_score,
            before_rest_debt,
            after_rest_debt,
            locked_warnings,
        )

        unique_blockers = []
        blocker_keys = set()
        for blocker in blockers:
            key = (str(blocker["code"]), str(blocker["message"]))
            if key not in blocker_keys:
                blocker_keys.add(key)
                unique_blockers.append(blocker)
        unique_risks = list(dict.fromkeys(risk_messages))
        can_apply = not unique_blockers and bool(changed_cells)
        blocker_codes = {str(blocker["code"]) for blocker in unique_blockers}
        if "position_ineligible" in blocker_codes:
            short_conclusion = "该岗位不能安排"
        elif "employee_unavailable" in blocker_codes:
            short_conclusion = "员工当天请假或不可排"
        elif "locked" in blocker_codes:
            short_conclusion = "班次已锁定，不能调整"
        elif "same_day_assignment" in blocker_codes:
            short_conclusion = "员工当天已有班次"
        elif "gap_filled" in blocker_codes:
            short_conclusion = "目标空班已不存在"
        elif unique_blockers:
            short_conclusion = str(unique_blockers[0]["message"])
        elif any("间隔" in message or "连续工作" in message for message in unique_risks):
            short_conclusion = "休息时间不足"
        elif diff["new_conflicts"]:
            short_conclusion = "调整后会出现新问题"
        else:
            short_conclusion = "可以调整"

        guard = {
            "request_id": int(item["request_id"]),
            "publication_id": int(item["publication_id"]),
            "base_version_id": int(item["base_version_id"]),
            "facts_fingerprint": str(item.get("facts_fingerprint") or ""),
            "schedule_write_guard": self._current_write_guard(repo, cycle_id, data.upstream_schedule),
        }
        preview_basis = {
            "guard": guard,
            "can_apply": can_apply,
            "changed_cells": changed_cells,
            "blockers": unique_blockers,
            "new_conflicts": [self._conflict_key(conflict) for conflict in diff["new_conflicts"]],
        }
        return {
            "request": self._adjustment_request_view(repo, item),
            "short_conclusion": short_conclusion,
            "can_apply": can_apply,
            "conclusion_tone": "blocked" if unique_blockers else "warning" if short_conclusion != "可以调整" else "ready",
            "summary": {
                "changed_assignment_count": len(changed_cells),
                "affected_employee_count": len({int(cell["employee_id"]) for cell in changed_cells}),
                "new_problem_count": len(diff["new_conflicts"]),
                "staffing_gap_before": int(before_score.get("staffing_gap_count") or 0),
                "staffing_gap_after": int(after_score.get("staffing_gap_count") or 0),
            },
            "blockers": unique_blockers,
            "risk_messages": unique_risks,
            "candidate_checks": candidate_checks,
            "locked_warnings": locked_warnings,
            **diff,
            "write_guard": guard,
            "preview_fingerprint": self._fingerprint_payload(preview_basis),
        }
