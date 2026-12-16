from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service_errors import PublicationStateChangedError


class SchedulePublicationServiceMixin:
    def list_schedule_publications(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            result = []
            for publication in repo.list_schedule_publications(cycle_id):
                result.append({
                    **self._publication_view(publication),
                    "delivery_summary": repo.schedule_publication_delivery_summary(int(publication["publication_id"])),
                })
            return result

    def current_schedule_publication(self, cycle_id: int) -> dict | None:
        with self.db.session() as conn:
            return ScheduleRepository(conn).current_schedule_publication(cycle_id)

    def publication_status(self, cycle_id: int) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.get_cycle(cycle_id)
            return self._publication_status_from_repo(repo, cycle_id)

    def publication_preview(self, cycle_id: int, version_id: int | None = None) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            current = repo.current_schedule_version(cycle_id)
            if current is None:
                raise ValueError("当前还没有可发布的班表版本。")
            target_version_id = int(version_id or current["version_id"])
            if target_version_id != int(current["version_id"]):
                raise ValueError("只能发布当前工作版本；如需恢复旧版本，请先执行版本回滚。")
            latest = repo.latest_schedule_publication_event(cycle_id)
            if latest and latest.get("action") != "withdraw" and int(latest["version_id"]) == target_version_id:
                raise ValueError("当前工作版本已经发布，无需重复发布。")
            version = repo.get_schedule_version(cycle_id, target_version_id)
            if version is None:
                raise ValueError("找不到指定班表版本。")
            rows = repo.list_schedule_version_assignment_rows(cycle_id, target_version_id)
            summary = self._publication_summary(repo, version, rows, latest)
            delivery_count = len({int(row["employee_id"]) for row in rows})
            return {
                "cycle_id": cycle_id,
                "target_version": version,
                "current_publication": self._publication_view(repo.current_schedule_publication(cycle_id)),
                "summary": summary,
                "brief": self._publication_brief(cycle, version, latest, summary, delivery_count),
                "delivery_count": delivery_count,
                "write_guard": self._publication_write_guard(cycle_id, target_version_id, latest),
            }

    def publish_schedule_version(
        self,
        cycle_id: int,
        version_id: int,
        operator_name: str = "本机用户",
        note: str = "",
        write_guard: dict | None = None,
    ) -> dict:
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            version = repo.get_schedule_version(cycle_id, version_id)
            if not version:
                raise ValueError("找不到指定班表版本。")
            current = repo.current_schedule_version(cycle_id)
            if current is None or int(current["version_id"]) != int(version_id):
                raise PublicationStateChangedError(
                    "发布预览已过期：当前工作版本已经变化，未创建发布记录；请重新预览后再发布。"
                )
            latest = repo.latest_schedule_publication_event(cycle_id)
            if write_guard is not None:
                self._assert_publication_write_guard(cycle_id, version_id, latest, write_guard)
            rows = repo.list_schedule_version_assignment_rows(cycle_id, version_id)
            facts, fingerprint = self._publication_facts(repo, cycle_id, version_id)
            summary = self._publication_summary(repo, version, rows, latest)
            delivery_count = len({int(row["employee_id"]) for row in rows})
            published_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            brief = self._publication_brief(cycle, version, latest, summary, delivery_count, published_at)
            publication = repo.create_schedule_publication_event(
                cycle_id,
                version_id,
                "republish" if latest else "publish",
                int(latest["publication_id"]) if latest else None,
                facts,
                fingerprint,
                summary=summary,
                brief=brief,
                operator_name=operator_name,
                note=note,
                created_at=published_at,
            )
            self._create_publication_deliveries(repo, cycle, version, rows, facts, publication, operator_name)
            return {
                **self._publication_view(publication),
                "delivery_summary": repo.schedule_publication_delivery_summary(int(publication["publication_id"])),
                "publication_status": self._publication_status_from_repo(repo, cycle_id),
            }

    def withdraw_schedule_publication(
        self,
        cycle_id: int,
        operator_name: str = "本机用户",
        note: str = "",
        expected_publication_id: int | None = None,
    ) -> dict:
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            cycle = repo.get_cycle(cycle_id)
            current = repo.current_schedule_publication(cycle_id)
            if not current:
                raise ValueError("当前没有可撤回的主班表发布。")
            if expected_publication_id is not None and int(current["publication_id"]) != int(expected_publication_id):
                raise PublicationStateChangedError(
                    "撤回依据已过期：当前正式发布已经变化，未追加撤回记录；请刷新后重试。"
                )
            withdrawn_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            brief = {
                "title": f"{cycle.name}正式班表已撤回",
                "cycle_id": cycle_id,
                "version_id": int(current["version_id"]),
                "withdrawn_publication_id": int(current["publication_id"]),
                "withdrawn_at": withdrawn_at,
                "message": "该发布已停止作为员工当前执行口径；历史版本、摘要与交付记录均保留。",
            }
            publication = repo.create_schedule_publication_event(
                cycle_id,
                int(current["version_id"]),
                "withdraw",
                int(current["publication_id"]),
                list(current.get("facts") or []),
                str(current.get("facts_fingerprint") or ""),
                summary=dict(current.get("summary") or {}),
                brief=brief,
                operator_name=operator_name,
                note=note,
                created_at=withdrawn_at,
            )
            return {
                **self._publication_view(publication),
                "delivery_summary": {
                    "total": 0,
                    "pending": 0,
                    "delivered": 0,
                    "confirmed": 0,
                    "sent": 0,
                    "unconfirmed": 0,
                    "needs_reconfirmation": 0,
                },
                "publication_status": self._publication_status_from_repo(repo, cycle_id),
            }

    def list_publication_deliveries(self, cycle_id: int, publication_id: int) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            publication = repo.get_schedule_publication(cycle_id, publication_id)
            if publication is None:
                raise ValueError("找不到指定发布记录。")
            rows = repo.list_schedule_publication_deliveries(cycle_id, publication_id)
            return {
                "publication": self._publication_view(publication),
                "summary": repo.schedule_publication_delivery_summary(publication_id),
                "rows": rows,
            }

    def set_publication_delivery_status(
        self,
        cycle_id: int,
        publication_id: int,
        delivery_ids: list[int],
        status: str,
        operator_name: str = "本机用户",
        note: str = "",
    ) -> dict:
        if status not in {"pending", "delivered", "confirmed"}:
            raise ValueError("员工班表状态仅支持 pending、delivered 或 confirmed。")
        normalized_ids = sorted({int(value) for value in delivery_ids})
        if not normalized_ids:
            raise ValueError("请至少选择一份员工交付件。")
        normalized_note = str(note or "").strip()
        if len(normalized_note) > 500:
            raise ValueError("备注最多 500 个字。")
        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo = ScheduleRepository(conn)
            publication = repo.get_schedule_publication(cycle_id, publication_id)
            if publication is None:
                raise ValueError("找不到指定发布记录。")
            current = repo.current_schedule_publication(cycle_id)
            if current is None or int(current["publication_id"]) != int(publication_id):
                raise PublicationStateChangedError(
                    "这不是当前执行中的正式发布，不能新增交付状态；历史交付记录仍可查看。"
                )
            deliveries = []
            for delivery_id in normalized_ids:
                delivery = repo.get_schedule_publication_delivery(cycle_id, publication_id, delivery_id)
                if delivery is None:
                    raise ValueError("所选员工交付件与当前发布不匹配，未记录任何交付状态。")
                deliveries.append(delivery)
            allowed_next = {"pending": "delivered", "delivered": "confirmed", "confirmed": None}
            for delivery in deliveries:
                current_status = str(delivery.get("status") or "pending")
                if current_status == status:
                    continue
                if allowed_next.get(current_status) != status:
                    employee_name = str(delivery.get("employee_name") or "该员工")
                    if current_status == "pending":
                        reason = "请先标记班表已发送，再记录员工确认。"
                    elif current_status == "delivered":
                        reason = "下一步只能记录员工已确认收到。"
                    else:
                        reason = "员工已经确认收到，历史记录不能倒退修改。"
                    raise ValueError(f"{employee_name}：{reason}")
            updated = 0
            for delivery in deliveries:
                if delivery.get("status") == status:
                    continue
                repo.create_schedule_publication_delivery_event(
                    int(delivery["delivery_id"]),
                    status,
                    operator_name,
                    normalized_note,
                )
                updated += 1
            return {
                "publication_id": publication_id,
                "requested": len(normalized_ids),
                "updated": updated,
                "status": status,
                "delivery_summary": repo.schedule_publication_delivery_summary(publication_id),
                "rows": [
                    repo.get_schedule_publication_delivery(cycle_id, publication_id, delivery_id)
                    for delivery_id in normalized_ids
                ],
            }

    def _publication_status_from_repo(self, repo: ScheduleRepository, cycle_id: int) -> dict:
        current_version = repo.current_schedule_version(cycle_id)
        latest = repo.latest_schedule_publication_event(cycle_id)
        active = repo.current_schedule_publication(cycle_id)
        if latest is None:
            state = "draft"
        elif latest.get("action") == "withdraw":
            state = "withdrawn"
        elif current_version is not None and int(active["version_id"]) == int(current_version["version_id"]):
            state = "published"
        else:
            state = "changed_after_publication"
        labels = {
            "draft": "草稿",
            "published": "已发布",
            "changed_after_publication": "发布后有变更",
            "withdrawn": "已撤回",
        }
        execution_version = (
            repo.get_schedule_version(cycle_id, int(active["version_id"]))
            if active is not None
            else None
        )
        return {
            "cycle_id": cycle_id,
            "state": state,
            "state_label": labels[state],
            "current_version": current_version,
            "execution_publication": self._publication_view(active),
            "execution_version": execution_version,
            "latest_event": self._publication_view(latest),
            "has_unpublished_changes": state == "changed_after_publication",
            "can_publish": current_version is not None and state != "published",
            "can_withdraw": active is not None,
            "delivery_summary": (
                repo.schedule_publication_delivery_summary(int(active["publication_id"]))
                if active is not None
                else {
                    "total": 0,
                    "pending": 0,
                    "delivered": 0,
                    "confirmed": 0,
                    "sent": 0,
                    "unconfirmed": 0,
                    "needs_reconfirmation": 0,
                }
            ),
        }

    @staticmethod
    def _publication_view(publication: dict | None) -> dict | None:
        if publication is None:
            return None
        hidden = {"facts", "facts_json", "summary_json", "brief_json"}
        return {
            **{key: value for key, value in publication.items() if key not in hidden},
            "has_frozen_summary": bool(publication.get("summary")),
        }

    def _publication_write_guard(self, cycle_id: int, version_id: int, latest: dict | None) -> dict:
        basis = {
            "cycle_id": int(cycle_id),
            "version_id": int(version_id),
            "latest_publication_id": int(latest["publication_id"]) if latest else None,
            "latest_action": str(latest.get("action") or "") if latest else "",
        }
        return {**basis, "fingerprint": self._fingerprint_payload(basis)}

    def _assert_publication_write_guard(
        self,
        cycle_id: int,
        version_id: int,
        latest: dict | None,
        supplied: dict,
    ) -> None:
        expected = self._publication_write_guard(cycle_id, version_id, latest)
        if str(supplied.get("fingerprint") or "") != expected["fingerprint"]:
            raise PublicationStateChangedError(
                "发布预览已过期：当前工作版本或正式发布已经变化，未创建发布记录；请重新预览。"
            )

    def _publication_summary(
        self,
        repo: ScheduleRepository,
        version: dict,
        rows: list[dict],
        latest: dict | None,
    ) -> dict:
        previous_version = None
        previous_rows: list[dict] = []
        if latest is not None:
            previous_version = repo.get_schedule_version(int(version["cycle_id"]), int(latest["version_id"]))
            if previous_version is not None:
                previous_rows = repo.list_schedule_version_assignment_rows(
                    int(version["cycle_id"]),
                    int(previous_version["version_id"]),
                )
        if previous_version is None:
            changed_cells = 0
            added_assignments = len(rows)
            removed_assignments = 0
            affected_employee_ids = {int(row["employee_id"]) for row in rows}
            before_conflicts: list[dict] = []
        else:
            diff = self._version_diff(previous_version, version, previous_rows, rows)
            changed_cells = len(diff["changed_cells"])
            added_assignments = len(diff["added_assignments"])
            removed_assignments = len(diff["removed_assignments"])
            affected_employee_ids = {
                int(row["employee_id"])
                for row in diff["employee_level_diff"]
            }
            before_conflicts = list(previous_version.get("conflict_snapshot") or [])
        after_conflicts = list(version.get("conflict_snapshot") or [])
        previous_locked = {
            (self._version_row_key(row), self._payload_int(row.get("shift_id")))
            for row in previous_rows
            if bool(int(row.get("is_locked") or 0))
        }
        current_locked = {
            (self._version_row_key(row), self._payload_int(row.get("shift_id")))
            for row in rows
            if bool(int(row.get("is_locked") or 0))
        }

        def conflict_counts(items: list[dict]) -> dict:
            errors = self._hard_conflict_count(items)
            return {"total": len(items), "error": errors, "warning": len(items) - errors}

        return {
            "comparison_publication_id": int(latest["publication_id"]) if latest else None,
            "comparison_version_id": int(previous_version["version_id"]) if previous_version else None,
            "target_version_id": int(version["version_id"]),
            "affected_employee_count": len(affected_employee_ids),
            "target_employee_count": len({int(row["employee_id"]) for row in rows}),
            "target_assignment_count": len(rows),
            "changed_assignment_count": changed_cells + added_assignments + removed_assignments,
            "changed_cells": changed_cells,
            "added_assignments": added_assignments,
            "removed_assignments": removed_assignments,
            "locked_assignment_count": len(current_locked),
            "locked_preserved_count": len(previous_locked & current_locked),
            "locked_changed_count": len(previous_locked ^ current_locked),
            "conflicts_before": conflict_counts(before_conflicts),
            "conflicts_after": conflict_counts(after_conflicts),
            "conflict_delta": self._conflict_delta(before_conflicts, after_conflicts),
        }

    def _publication_brief(
        self,
        cycle,
        version: dict,
        latest: dict | None,
        summary: dict,
        delivery_count: int,
        published_at: str | None = None,
    ) -> dict:
        action_label = "重新发布" if latest else "发布"
        return {
            "title": f"{cycle.name}正式班表{action_label}",
            "cycle_id": int(cycle.id),
            "cycle_name": str(cycle.name),
            "cycle_start_date": cycle.start_date.isoformat(),
            "cycle_end_date": cycle.end_date.isoformat(),
            "version_id": int(version["version_id"]),
            "version_name": str(version.get("version_name") or ""),
            "published_at": published_at,
            "delivery_count": delivery_count,
            "summary_lines": [
                f"正式执行版本：{version.get('version_name') or '未命名版本'}（#{version['version_id']}）",
                f"涉及 {summary['affected_employee_count']} 人，班次变化 {summary['changed_assignment_count']} 项。",
                f"锁定班次保留 {summary['locked_preserved_count']} 项，当前共 {summary['locked_assignment_count']} 项。",
                f"冲突共 {summary['conflicts_after']['total']} 项，较上一正式口径变化 {summary['conflict_delta']['total']} 项。",
            ],
        }

    def _create_publication_deliveries(
        self,
        repo: ScheduleRepository,
        cycle,
        version: dict,
        rows: list[dict],
        facts: list[dict],
        publication: dict,
        operator_name: str,
    ) -> None:
        facts_by_key = {
            (str(item.get("schedule_date") or ""), int(item.get("employee_id") or 0), self._payload_int(item.get("shift_id"))): item
            for item in facts
        }
        employees = {employee.id: employee for employee in repo.list_employees(active_only=False)}
        previous_publication = next(
            (
                item
                for item in repo.list_schedule_publications(int(cycle.id))
                if int(item["publication_id"]) != int(publication["publication_id"])
                and item.get("action") != "withdraw"
            ),
            None,
        )
        previous_deliveries = (
            repo.list_schedule_publication_deliveries(
                int(cycle.id),
                int(previous_publication["publication_id"]),
            )
            if previous_publication is not None
            else []
        )
        previous_by_employee = {
            int(item["employee_id"]): item
            for item in previous_deliveries
        }
        rows_by_employee: dict[int, list[dict]] = {}
        for row in rows:
            rows_by_employee.setdefault(int(row["employee_id"]), []).append(row)
        for employee_id in sorted(rows_by_employee, key=lambda item: str(rows_by_employee[item][0].get("employee_code") or "")):
            employee_rows = rows_by_employee[employee_id]
            employee = employees.get(employee_id)
            first = employee_rows[0]
            identity = {
                "employee_id": employee_id,
                "employee_code": str(first.get("employee_code") or (employee.employee_code if employee else "")),
                "employee_name": str(first.get("employee_name") or (employee.name if employee else "")),
                "employee_alias": str(employee.alias if employee else ""),
            }
            assignments = []
            for row in employee_rows:
                key = (
                    str(row.get("schedule_date") or ""),
                    employee_id,
                    self._payload_int(row.get("shift_id")),
                )
                fact = facts_by_key.get(key, {})
                assignments.append({
                    "schedule_date": str(row.get("schedule_date") or ""),
                    "shift_id": self._payload_int(row.get("shift_id")),
                    "shift_code": str(row.get("shift_code") or ""),
                    "shift_name": str(row.get("shift_name") or ""),
                    "start_time": str(fact.get("start_time") or ""),
                    "end_time": str(fact.get("end_time") or ""),
                    "position_name": str(row.get("position_name") or ""),
                    "is_backup": bool(int(row.get("is_backup") or 0)),
                    "is_locked": bool(int(row.get("is_locked") or 0)),
                })
            assignments.sort(
                key=lambda item: (
                    str(item.get("schedule_date") or ""),
                    self._payload_int(item.get("shift_id")) or 0,
                    str(item.get("position_name") or ""),
                )
            )
            assignment_fingerprint = self._employee_assignment_fingerprint(assignments)
            previous_delivery = previous_by_employee.get(employee_id)
            previous_assignment_fingerprint = ""
            if previous_delivery is not None:
                previous_assignment_fingerprint = str(previous_delivery.get("assignment_fingerprint") or "")
                if not previous_assignment_fingerprint:
                    previous_assignment_fingerprint = self._employee_assignment_fingerprint(
                        list((previous_delivery.get("content") or {}).get("assignments") or [])
                    )
            assignments_changed = bool(
                previous_delivery is not None
                and previous_assignment_fingerprint != assignment_fingerprint
            )
            carries_previous_status = bool(
                previous_delivery is not None
                and not assignments_changed
            )
            content = {
                "artifact_type": "employee_schedule",
                "publication_id": int(publication["publication_id"]),
                "version_id": int(version["version_id"]),
                "published_at": str(publication["created_at"]),
                "cycle": {
                    "cycle_id": int(cycle.id),
                    "cycle_name": str(cycle.name),
                    "start_date": cycle.start_date.isoformat(),
                    "end_date": cycle.end_date.isoformat(),
                },
                "employee": identity,
                "assignments": assignments,
                "message": "请按本交付件所列正式版本执行；后续如收到新的发布版本，以新版本为准。",
            }
            repo.create_schedule_publication_delivery(
                int(publication["publication_id"]),
                int(cycle.id),
                int(version["version_id"]),
                employee_id,
                identity["employee_code"],
                identity["employee_name"],
                identity["employee_alias"],
                str(publication["created_at"]),
                content,
                self._fingerprint_payload(content),
                operator_name,
                previous_delivery_id=(
                    int(previous_delivery["delivery_id"])
                    if previous_delivery is not None
                    else None
                ),
                assignment_fingerprint=assignment_fingerprint,
                requires_reconfirmation=assignments_changed,
                initial_status=None if carries_previous_status else "pending",
            )

    def _employee_assignment_fingerprint(self, assignments: list[dict]) -> str:
        normalized = [
            {
                "schedule_date": str(item.get("schedule_date") or ""),
                "shift_id": self._payload_int(item.get("shift_id")),
                "shift_code": str(item.get("shift_code") or ""),
                "shift_name": str(item.get("shift_name") or ""),
                "start_time": str(item.get("start_time") or ""),
                "end_time": str(item.get("end_time") or ""),
                "position_name": str(item.get("position_name") or ""),
                "is_backup": bool(item.get("is_backup")),
            }
            for item in assignments
        ]
        normalized.sort(
            key=lambda item: (
                item["schedule_date"],
                item["shift_id"] or 0,
                item["position_name"],
            )
        )
        return self._fingerprint_payload(normalized)

    def _publication_facts(self, repo: ScheduleRepository, cycle_id: int, version_id: int) -> tuple[list[dict], str]:
        shifts = {shift.id: shift for shift in repo.list_shifts(work_only=False)}
        facts: list[dict] = []
        for row in repo.list_schedule_version_assignment_rows(cycle_id, version_id):
            shift_id = row.get("shift_id")
            if shift_id is None:
                continue
            shift = shifts.get(int(shift_id))
            if shift is None:
                raise ValueError("发布版本引用的班次已不存在，无法冻结精确上下班时间。")
            facts.append({
                "employee_id": int(row["employee_id"]),
                "schedule_date": str(row["schedule_date"]),
                "shift_id": int(shift.id),
                "shift_code": str(row.get("shift_code") or shift.shift_code),
                "shift_name": str(row.get("shift_name") or shift.name),
                "start_time": str(shift.start_time),
                "end_time": str(shift.end_time),
            })
        facts.sort(key=lambda item: (item["schedule_date"], item["employee_id"], item["shift_id"]))
        return facts, self._schedule_facts_fingerprint(cycle_id, version_id, facts)

    @staticmethod
    def _schedule_facts_fingerprint(cycle_id: int, version_id: int, facts: list[dict]) -> str:
        payload = {
            "cycle_id": cycle_id,
            "version_id": version_id,
            "facts": facts,
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()
