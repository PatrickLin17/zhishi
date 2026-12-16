from __future__ import annotations

import json
import sqlite3

from local_scheduler.repositories.schedule_repository_values import (
    int_or_none as _int_or_none,
    json_array as _json_array,
    json_object as _json_object,
)


class SchedulePublicationRepositoryMixin:
    def _publication_row_to_dict(self, row: sqlite3.Row | dict) -> dict:
        item = dict(row)
        item["publication_id"] = int(item["publication_id"])
        item["cycle_id"] = int(item["cycle_id"])
        item["version_id"] = int(item["version_id"])
        item["previous_publication_id"] = _int_or_none(item.get("previous_publication_id"))
        item["facts"] = _json_array(item.get("facts_json"))
        item["facts_fingerprint"] = str(item.get("facts_fingerprint") or "")
        item["summary"] = _json_object(item.get("summary_json"))
        item["brief"] = _json_object(item.get("brief_json"))
        return item

    def list_schedule_publications(self, cycle_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM schedule_publication WHERE cycle_id = ? ORDER BY publication_id DESC",
            (cycle_id,),
        ).fetchall()
        return [self._publication_row_to_dict(row) for row in rows]

    def latest_schedule_publication_event(self, cycle_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM schedule_publication WHERE cycle_id = ? ORDER BY publication_id DESC LIMIT 1",
            (cycle_id,),
        ).fetchone()
        return self._publication_row_to_dict(row) if row else None

    def get_schedule_publication(self, cycle_id: int, publication_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM schedule_publication WHERE cycle_id = ? AND publication_id = ?",
            (cycle_id, publication_id),
        ).fetchone()
        return self._publication_row_to_dict(row) if row else None

    def current_schedule_publication(self, cycle_id: int) -> dict | None:
        latest = self.latest_schedule_publication_event(cycle_id)
        return latest if latest and latest.get("action") != "withdraw" else None

    def create_schedule_publication_event(
        self,
        cycle_id: int,
        version_id: int,
        action: str,
        previous_publication_id: int | None,
        facts: list[dict],
        facts_fingerprint: str,
        summary: dict | None = None,
        brief: dict | None = None,
        operator_name: str = "本机用户",
        note: str = "",
        created_at: str | None = None,
    ) -> dict:
        if action not in {"publish", "republish", "withdraw"}:
            raise ValueError("发布动作仅支持发布、重新发布或撤回。")
        if not self.get_schedule_version(cycle_id, version_id):
            raise ValueError("找不到指定班表版本。")
        cursor = self.conn.execute(
            """
            INSERT INTO schedule_publication(
                cycle_id, version_id, action, previous_publication_id,
                facts_json, facts_fingerprint, summary_json, brief_json,
                operator_name, note, created_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
            """,
            (
                cycle_id,
                version_id,
                action,
                previous_publication_id,
                json.dumps(facts, ensure_ascii=False, default=str),
                facts_fingerprint,
                json.dumps(summary or {}, ensure_ascii=False, default=str),
                json.dumps(brief or {}, ensure_ascii=False, default=str),
                operator_name,
                note,
                created_at,
            ),
        )
        row = self.conn.execute(
            "SELECT * FROM schedule_publication WHERE publication_id = ?",
            (int(cursor.lastrowid),),
        ).fetchone()
        if row is None:
            raise ValueError("发布记录创建失败。")
        return self._publication_row_to_dict(row)

    @staticmethod
    def _publication_delivery_row_to_dict(row: sqlite3.Row | dict) -> dict:
        item = dict(row)
        item["delivery_id"] = int(item["delivery_id"])
        item["publication_id"] = int(item["publication_id"])
        item["previous_delivery_id"] = _int_or_none(item.get("previous_delivery_id"))
        item["cycle_id"] = int(item["cycle_id"])
        item["version_id"] = int(item["version_id"])
        item["employee_id"] = int(item["employee_id"])
        item["content"] = _json_object(item.get("content_json"))
        item["assignment_fingerprint"] = str(item.get("assignment_fingerprint") or "")
        item["requires_reconfirmation"] = bool(int(item.get("requires_reconfirmation") or 0))
        item["status"] = str(item.get("latest_action") or "pending")
        item["status_event_id"] = _int_or_none(item.get("latest_event_id"))
        item["status_at"] = item.get("latest_event_at") or item.get("created_at")
        item["delivered_at"] = item["status_at"] if item["status"] == "delivered" else None
        item["confirmed_at"] = item["status_at"] if item["status"] == "confirmed" else None
        item["needs_reconfirmation"] = item["requires_reconfirmation"] and item["status"] != "confirmed"
        return item

    def create_schedule_publication_delivery(
        self,
        publication_id: int,
        cycle_id: int,
        version_id: int,
        employee_id: int,
        employee_code: str,
        employee_name: str,
        employee_alias: str,
        published_at: str,
        content: dict,
        content_fingerprint: str,
        operator_name: str,
        previous_delivery_id: int | None = None,
        assignment_fingerprint: str = "",
        requires_reconfirmation: bool = False,
        initial_status: str | None = "pending",
    ) -> dict:
        cursor = self.conn.execute(
            """
            INSERT INTO schedule_publication_delivery(
                publication_id, previous_delivery_id, cycle_id, version_id, employee_id,
                employee_code, employee_name, employee_alias, published_at,
                content_json, content_fingerprint, assignment_fingerprint, requires_reconfirmation
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                publication_id,
                previous_delivery_id,
                cycle_id,
                version_id,
                employee_id,
                employee_code,
                employee_name,
                employee_alias,
                published_at,
                json.dumps(content, ensure_ascii=False, default=str),
                content_fingerprint,
                assignment_fingerprint,
                1 if requires_reconfirmation else 0,
            ),
        )
        delivery_id = int(cursor.lastrowid)
        if initial_status is not None:
            self.create_schedule_publication_delivery_event(delivery_id, initial_status, operator_name)
        delivery = self.get_schedule_publication_delivery(cycle_id, publication_id, delivery_id)
        if delivery is None:
            raise ValueError("员工交付件创建失败。")
        return delivery

    def _publication_delivery_select(self) -> str:
        return """
            SELECT d.*,
                   event.event_id AS latest_event_id,
                   event.action AS latest_action,
                   event.created_at AS latest_event_at
            FROM schedule_publication_delivery d
            LEFT JOIN schedule_publication_delivery_event event
              ON event.event_id = (
                  SELECT MAX(candidate.event_id)
                  FROM schedule_publication_delivery_event candidate
                  WHERE candidate.delivery_id = d.delivery_id
              )
        """

    def list_schedule_publication_deliveries(self, cycle_id: int, publication_id: int) -> list[dict]:
        rows = self.conn.execute(
            self._publication_delivery_select()
            + " WHERE d.cycle_id = ? AND d.publication_id = ? ORDER BY d.employee_code, d.delivery_id",
            (cycle_id, publication_id),
        ).fetchall()
        deliveries = [self._publication_delivery_row_to_dict(row) for row in rows]
        return self._hydrate_publication_delivery_history(cycle_id, deliveries)

    def _hydrate_publication_delivery_history(self, cycle_id: int, deliveries: list[dict]) -> list[dict]:
        if not deliveries:
            return []
        all_delivery_rows = self.conn.execute(
            self._publication_delivery_select() + " WHERE d.cycle_id = ?",
            (cycle_id,),
        ).fetchall()
        all_deliveries = {
            int(item["delivery_id"]): self._publication_delivery_row_to_dict(item)
            for item in all_delivery_rows
        }
        event_rows = self.conn.execute(
            """
            SELECT event.event_id, event.delivery_id, event.action,
                   event.operator_name, event.note, event.created_at
            FROM schedule_publication_delivery_event event
            JOIN schedule_publication_delivery delivery ON delivery.delivery_id = event.delivery_id
            WHERE delivery.cycle_id = ?
            ORDER BY event.event_id
            """,
            (cycle_id,),
        ).fetchall()
        events_by_delivery: dict[int, list[dict]] = {}
        for event_row in event_rows:
            event = dict(event_row)
            events_by_delivery.setdefault(int(event["delivery_id"]), []).append(event)

        hydrated: list[dict] = []
        for delivery in deliveries:
            root_id = int(delivery["delivery_id"])
            chain: list[int] = []
            seen: set[int] = set()
            current_id: int | None = root_id
            while current_id is not None and current_id not in seen:
                seen.add(current_id)
                chain.append(current_id)
                current = all_deliveries.get(current_id)
                current_id = _int_or_none(current.get("previous_delivery_id")) if current else None

            effective_event: dict | None = None
            for source_id in chain:
                source_events = events_by_delivery.get(source_id, [])
                if source_events:
                    effective_event = {**source_events[-1], "source_delivery_id": source_id}
                    break

            history: list[dict] = []
            for source_id in reversed(chain):
                for source_event in events_by_delivery.get(source_id, []):
                    history.append({
                        **source_event,
                        "source_delivery_id": source_id,
                        "is_inherited": source_id != root_id,
                    })

            if effective_event is not None:
                delivery["status"] = str(effective_event["action"])
                delivery["status_event_id"] = int(effective_event["event_id"])
                delivery["status_at"] = effective_event["created_at"]
                delivery["status_inherited"] = int(effective_event["source_delivery_id"]) != root_id
            else:
                delivery["status"] = "pending"
                delivery["status_event_id"] = None
                delivery["status_inherited"] = False

            effective_source_events = (
                events_by_delivery.get(int(effective_event["source_delivery_id"]), [])
                if effective_event is not None
                else []
            )
            delivered_event = next(
                (event for event in effective_source_events if event["action"] == "delivered"),
                None,
            )
            confirmed_event = next(
                (event for event in effective_source_events if event["action"] == "confirmed"),
                None,
            )
            delivery["delivered_at"] = delivered_event["created_at"] if delivered_event else None
            delivery["confirmed_at"] = confirmed_event["created_at"] if confirmed_event else None
            delivery["needs_reconfirmation"] = (
                bool(delivery.get("requires_reconfirmation")) and delivery["status"] != "confirmed"
            )
            delivery["events"] = history
            hydrated.append(delivery)
        return hydrated

    def get_schedule_publication_delivery(
        self,
        cycle_id: int,
        publication_id: int,
        delivery_id: int,
    ) -> dict | None:
        return next(
            (
                row
                for row in self.list_schedule_publication_deliveries(cycle_id, publication_id)
                if int(row["delivery_id"]) == int(delivery_id)
            ),
            None,
        )

    def list_schedule_publication_delivery_events(self, delivery_id: int) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT event_id, delivery_id, action, operator_name, note, created_at
            FROM schedule_publication_delivery_event
            WHERE delivery_id = ?
            ORDER BY event_id
            """,
            (delivery_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def create_schedule_publication_delivery_event(
        self,
        delivery_id: int,
        action: str,
        operator_name: str = "本机用户",
        note: str = "",
    ) -> dict:
        if action not in {"pending", "delivered", "confirmed"}:
            raise ValueError("员工班表状态仅支持未发送、已发送或已确认。")
        cursor = self.conn.execute(
            """
            INSERT INTO schedule_publication_delivery_event(delivery_id, action, operator_name, note)
            VALUES(?, ?, ?, ?)
            """,
            (delivery_id, action, operator_name, note),
        )
        row = self.conn.execute(
            "SELECT * FROM schedule_publication_delivery_event WHERE event_id = ?",
            (int(cursor.lastrowid),),
        ).fetchone()
        if row is None:
            raise ValueError("交付状态记录失败。")
        return dict(row)

    def schedule_publication_delivery_summary(self, publication_id: int) -> dict:
        publication = self.conn.execute(
            "SELECT cycle_id FROM schedule_publication WHERE publication_id = ?",
            (publication_id,),
        ).fetchone()
        if publication is None:
            return {
                "total": 0,
                "pending": 0,
                "delivered": 0,
                "confirmed": 0,
                "sent": 0,
                "unconfirmed": 0,
                "needs_reconfirmation": 0,
            }
        rows = self.list_schedule_publication_deliveries(int(publication["cycle_id"]), publication_id)
        counts: dict[str, int] = {}
        for row in rows:
            status = str(row.get("status") or "pending")
            counts[status] = counts.get(status, 0) + 1
        pending = counts.get("pending", 0)
        delivered = counts.get("delivered", 0)
        confirmed = counts.get("confirmed", 0)
        return {
            "total": pending + delivered + confirmed,
            "pending": pending,
            "delivered": delivered,
            "confirmed": confirmed,
            "sent": delivered + confirmed,
            "unconfirmed": pending + delivered,
            "needs_reconfirmation": sum(1 for row in rows if row.get("needs_reconfirmation")),
        }
