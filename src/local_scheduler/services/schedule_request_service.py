from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import replace
from datetime import date

from local_scheduler.models import Employee, Request
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.repositories.schedule_repository import HARD_REQUEST_TYPES, SOFT_REQUEST_TYPES, cycle_dates
from local_scheduler.services.schedule_service_errors import RequestDecisionChangedError
from local_scheduler.solver import ScheduleInput


class ScheduleRequestServiceMixin:
    def request_status_snapshot(
        self,
        cycle_id: int,
        position_scope: object | None,
        requests: list[Request] | None = None,
        unrecognized_employee_ids: set[int] | None = None,
        extra_unrecognized: int = 0,
    ) -> tuple[dict, list[dict]]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            scope_snapshot = self.position_scope_snapshot(repo, position_scope)
            base_data = self._load_input(repo, cycle_id)
            base_data = replace(base_data, requests=repo.list_requests(cycle_id, include_inactive=True))
            data = self._scope_input(base_data, scope_snapshot)
        if requests is not None:
            data = replace(data, requests=requests)
        counts, rows = self._request_status_contract(data)
        flagged = set(unrecognized_employee_ids or set())
        for row in rows:
            if int(row["employee_id"]) not in flagged or row["status"] == "unrecognized":
                continue
            counts[row["status"]] -= 1
            counts["unrecognized"] += 1
            row["status"] = "unrecognized"
            row["status_label"] = "需要处理"
        counts["unrecognized"] += max(0, int(extra_unrecognized))
        counts["total"] = counts["has_request"] + counts["no_request"] + counts["unrecognized"]
        return counts, rows

    def request_rows(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            return [
                dict(row)
                for row in ScheduleRepository(conn).list_request_rows(cycle_id, include_inactive=False)
            ]

    @staticmethod
    def _request_decision_guard(row: dict) -> str:
        payload = {
            "request_id": int(row.get("id") or row.get("request_id") or 0),
            "cycle_id": int(row.get("cycle_id") or 0),
            "decision_status": str(row.get("decision_status") or ""),
            "bound_version_id": row.get("bound_version_id"),
            "revision": int(row.get("revision") or 0),
            "updated_at": str(row.get("updated_at") or ""),
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _request_content(row: dict) -> str:
        request_type = str(row.get("request_type") or "")
        shift_name = str(row.get("target_shift_name") or "").strip()
        leave_type = str(row.get("leave_type") or "").strip()
        raw_value = str(row.get("raw_value") or "").strip()
        if request_type == "only":
            return f"当天安排{shift_name}" if shift_name else "当天只安排指定班次"
        if request_type == "prefer":
            return shift_name or "指定班次"
        if request_type == "avoid":
            return f"希望避免{shift_name}" if shift_name else "希望避免指定班次"
        if request_type == "leave":
            return leave_type or raw_value or "请假"
        labels = {
            "training": "培训",
            "unavailable": "不可排",
            "rest_prefer": "休息",
            "must_work": "上班",
            "lastday": "从这天后不再排班",
            "note": "备注",
        }
        return labels.get(request_type) or raw_value or request_type

    def _request_workflow_item(self, row: dict) -> dict:
        request_type = str(row.get("request_type") or "")
        status = str(row.get("decision_status") or "applied")
        status_labels = {
            "applied": "已用于排班",
            "pending": "待决定",
            "adopted": "已纳入排班",
            "rejected": "暂不采用",
            "cancelled": "已取消",
        }
        if request_type in HARD_REQUEST_TYPES:
            level = "must_follow"
            level_label = "必须遵守"
        elif request_type in SOFT_REQUEST_TYPES:
            level = "try_to_satisfy"
            level_label = "希望尽量满足"
        else:
            level = "note"
            level_label = "备注"
        request_id = int(row.get("id") or row.get("request_id") or 0)
        result = {
            "request_id": request_id,
            "employee_id": row.get("employee_id"),
            "employee_code": str(row.get("employee_code") or ""),
            "employee_name": str(row.get("employee_name") or ""),
            "alias": str(row.get("alias") or ""),
            "request_date": str(row.get("request_date") or ""),
            "requirement_level": level,
            "requirement_level_label": level_label,
            "request_content": self._request_content(row),
            "remarks": str(row.get("remarks") or ""),
            "decision_status": status,
            "decision_status_label": status_labels.get(status, "需要处理"),
            "applies_to_scheduling": status in {"applied", "adopted"},
            "allowed_decisions": (
                [
                    {"value": "adopted", "label": "纳入排班", "selected": status == "adopted"},
                    {"value": "rejected", "label": "暂不采用", "selected": status == "rejected"},
                ]
                if request_type in SOFT_REQUEST_TYPES else []
            ),
            "audit_summary": {
                "bound_version_id": row.get("bound_version_id"),
                "created_at": str(row.get("created_at") or ""),
                "updated_at": str(row.get("updated_at") or ""),
            },
        }
        result["write_guard"] = self._request_decision_guard(row)
        return result

    def request_workflow_items(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            rows = ScheduleRepository(conn).list_request_rows(cycle_id, include_inactive=True)
            return [self._request_workflow_item(dict(row)) for row in rows]

    def request_workflow_snapshot(self, cycle_id: int) -> dict:
        items = self.request_workflow_items(cycle_id)
        visible_items = [item for item in items if item["decision_status"] != "cancelled"]
        return {
            "summary": {
                "must_follow": sum(
                    1
                    for item in visible_items
                    if item["requirement_level"] == "must_follow" and item["applies_to_scheduling"]
                ),
                "pending_decision": sum(
                    1 for item in visible_items if item["decision_status"] == "pending"
                ),
                "total": len(visible_items),
            },
            "items": items,
        }

    def request_workflow_history(self, cycle_id: int, request_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            if repo.request_workflow_row(cycle_id, request_id) is None:
                raise ValueError("这条员工需求已不存在，请刷新后重试。")
            rows = repo.request_history_rows(cycle_id, request_id)
        action_labels = {
            "registered": "已登记",
            "modified": "已修改",
            "cancelled": "已取消",
            "decision_changed": "决定已更新",
            "superseded": "重复内容已合并",
            "migrated": "旧数据已接入",
        }
        result = []
        for row in rows:
            before = json.loads(str(row["before_json"] or "{}"))
            after = json.loads(str(row["after_json"] or "{}"))
            result.append(
                {
                    "event_id": int(row["event_id"]),
                    "action_label": action_labels.get(str(row["action"]), "已更新"),
                    "changed_at": str(row["created_at"] or ""),
                    "bound_version_id": row["bound_version_id"],
                    "before": self._request_history_snapshot(before),
                    "after": self._request_history_snapshot(after),
                }
            )
        return result

    def _request_history_snapshot(self, row: dict) -> dict:
        if not row:
            return {}
        status = str(row.get("decision_status") or "")
        return {
            "request_date": str(row.get("request_date") or ""),
            "requirement_level_label": (
                "必须遵守" if str(row.get("request_type") or "") in HARD_REQUEST_TYPES
                else "希望尽量满足" if str(row.get("request_type") or "") in SOFT_REQUEST_TYPES
                else "备注"
            ),
            "request_content": self._request_content(row),
            "remarks": str(row.get("remarks") or ""),
            "decision_status_label": {
                "applied": "已用于排班",
                "pending": "待决定",
                "adopted": "已纳入排班",
                "rejected": "暂不采用",
                "cancelled": "已取消",
            }.get(status, "需要处理"),
            "applies_to_scheduling": status in {"applied", "adopted"},
        }

    def decide_request(
        self,
        cycle_id: int,
        request_id: int,
        decision: object,
        write_guard: object,
    ) -> dict:
        decisions = {
            "pending": "pending",
            "待决定": "pending",
            "adopted": "adopted",
            "已纳入排班": "adopted",
            "rejected": "rejected",
            "暂不采用": "rejected",
            "cancelled": "cancelled",
            "已取消": "cancelled",
        }
        next_status = decisions.get(str(decision or "").strip())
        if next_status is None:
            raise ValueError("普通希望只能选择待决定、已纳入排班、暂不采用或已取消。")
        guard = str(write_guard or "").strip()
        if not guard:
            raise ValueError("请刷新员工需求后再决定。")
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            current_row = repo.request_workflow_row(cycle_id, request_id)
            if current_row is None:
                raise ValueError("这条员工需求已不存在，请刷新后重试。")
            current = dict(current_row)
            if str(current.get("request_type") or "") not in SOFT_REQUEST_TYPES:
                raise ValueError("必须遵守的事项在确认导入后直接生效，如需取消请重新导入明确的撤回内容。")
            if self._request_decision_guard(current) != guard:
                raise RequestDecisionChangedError("这条员工需求已发生变化，请刷新后再决定。")
            if str(current.get("decision_status") or "") == next_status:
                return self._request_workflow_item(current)
            updated = repo.update_request_decision(cycle_id, request_id, next_status)
            return self._request_workflow_item(dict(updated))

    def _request_status_contract(self, data: ScheduleInput) -> tuple[dict, list[dict]]:
        days = cycle_dates(data.cycle)
        known_request_types = {
            "leave", "training", "unavailable", "rest_prefer", "must_work",
            "prefer", "avoid", "only", "lastday", "note",
        }
        requests_by_employee: dict[int, list[Request]] = {}
        unmatched_requests = 0
        for request in data.requests:
            if request.source in {"position_scope_freeze", "local_reschedule_freeze"}:
                continue
            if request.employee_id is None:
                unmatched_requests += 1
            else:
                requests_by_employee.setdefault(int(request.employee_id), []).append(request)

        rows: list[dict] = []
        counts = {"has_request": 0, "no_request": 0, "unrecognized": unmatched_requests}
        for employee in data.employees:
            if employee.status != "active":
                continue
            employee_requests = requests_by_employee.get(employee.id, [])
            has_unrecognized = any(request.request_type not in known_request_types for request in employee_requests)
            if has_unrecognized:
                status = "unrecognized"
                status_label = "需要处理"
            elif employee_requests:
                status = "has_request"
                status_label = "有需求"
            else:
                status = "no_request"
                status_label = "无特殊需求"
            counts[status] += 1
            primary_positions = []
            for day in days:
                position_name = data.primary_position_at(employee, day)
                if position_name and position_name not in primary_positions:
                    primary_positions.append(position_name)
            rows.append(
                {
                    "employee_id": employee.id,
                    "employee_code": employee.employee_code,
                    "employee_name": employee.name,
                    "alias": employee.alias,
                    "primary_positions": primary_positions,
                    "status": status,
                    "status_label": status_label,
                    "request_count": len(employee_requests),
                }
            )
        counts["total"] = counts["has_request"] + counts["no_request"] + counts["unrecognized"]
        return counts, rows

    def _request_summary(self, requests: list[Request], active_employees: list[Employee], days: list[date], request_index: dict) -> dict:
        counts = Counter(req.request_type for req in requests)
        hard_blocked = 0
        for employee in active_employees:
            for day in days:
                if self._is_hard_blocked(employee, day, request_index):
                    hard_blocked += 1
        return {
            "total": len(requests),
            "leave": counts.get("leave", 0),
            "unavailable": counts.get("unavailable", 0),
            "must_work": counts.get("must_work", 0),
            "prefer": counts.get("prefer", 0),
            "avoid": counts.get("avoid", 0),
            "rest_prefer": counts.get("rest_prefer", 0),
            "lastday": counts.get("lastday", 0),
            "hard_blocked_employee_days": hard_blocked,
        }
