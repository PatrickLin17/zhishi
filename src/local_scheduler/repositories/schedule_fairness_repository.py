from __future__ import annotations

import json
import sqlite3
from typing import Iterable


class ScheduleFairnessRepositoryMixin:
    def replace_rest_debt_rows(self, cycle_id: int, rows: Iterable[dict]) -> None:
        """Reconcile H04 summaries without deleting dated repayment evidence.

        A rest-debt summary has a stable natural key.  Keeping that row in place
        lets its child day records survive ordinary schedule recalculation.
        """
        rows = list(rows)
        computed_keys = {
            (
                int(row["employee_id"]),
                str(row["segment_start"]),
                str(row["segment_end"]),
            )
            for row in rows
        }
        for row in rows:
            self.conn.execute(
                """
                INSERT INTO rest_debt(
                    cycle_id, employee_id, segment_start, segment_end, segment_type,
                    expected_rest_days, actual_rest_days, owed_rest_days,
                    used_comp_rest_days, status, notes, updated_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(cycle_id, employee_id, segment_start, segment_end) DO UPDATE SET
                    segment_type = excluded.segment_type,
                    expected_rest_days = excluded.expected_rest_days,
                    actual_rest_days = excluded.actual_rest_days,
                    owed_rest_days = excluded.owed_rest_days,
                    used_comp_rest_days = excluded.used_comp_rest_days,
                    status = excluded.status,
                    notes = excluded.notes,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    cycle_id,
                    int(row["employee_id"]),
                    str(row["segment_start"]),
                    str(row["segment_end"]),
                    str(row.get("segment_type") or "tail"),
                    int(row.get("expected_rest_days") or 0),
                    int(row.get("actual_rest_days") or 0),
                    int(row.get("owed_rest_days") or 0),
                    int(row.get("used_comp_rest_days") or 0),
                    str(row.get("status") or "open"),
                    str(row.get("notes") or ""),
                ),
            )

            # Fresh H04 calculations provide the exact days that exceeded the
            # permitted work count.  Keep paid history, but remove obsolete open
            # candidates when the current schedule changes.
            if "debt_dates" not in row:
                continue
            parent = self.conn.execute(
                """
                SELECT id
                FROM rest_debt
                WHERE cycle_id = ? AND employee_id = ? AND segment_start = ? AND segment_end = ?
                """,
                (cycle_id, int(row["employee_id"]), str(row["segment_start"]), str(row["segment_end"])),
            ).fetchone()
            if parent is None:
                continue
            parent_id = int(parent["id"])
            debt_dates = [str(value) for value in row.get("debt_dates") or [] if str(value).strip()]
            for debt_date in debt_dates:
                self.conn.execute(
                    """
                    INSERT INTO rest_debt_detail(rest_debt_id, debt_date, legacy_sequence, status, notes, updated_at)
                    VALUES(?, ?, 0, 'open', ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(rest_debt_id, debt_date, legacy_sequence) DO UPDATE SET
                        status = CASE
                            WHEN rest_debt_detail.repayment_date IS NOT NULL THEN 'settled'
                            ELSE 'open'
                        END,
                        notes = excluded.notes,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (parent_id, debt_date, str(row.get("notes") or "")),
                )
            if debt_dates:
                placeholders = ", ".join("?" for _ in debt_dates)
                self.conn.execute(
                    f"""
                    DELETE FROM rest_debt_detail
                    WHERE rest_debt_id = ?
                      AND status = 'open'
                      AND debt_date IS NOT NULL
                      AND debt_date NOT IN ({placeholders})
                    """,
                    (parent_id, *debt_dates),
                )
                self.conn.execute(
                    """
                    DELETE FROM rest_debt_detail
                    WHERE rest_debt_id = ?
                      AND status IN ('open', 'legacy_open')
                      AND debt_date IS NULL
                    """,
                    (parent_id,),
                )
                self.conn.execute(
                    f"""
                    UPDATE rest_debt_detail
                    SET status = 'superseded',
                        notes = TRIM(COALESCE(notes, '') || ' 当前排班重算后不再构成欠休，保留已还休凭证。'),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE rest_debt_id = ?
                      AND repayment_date IS NOT NULL
                      AND debt_date IS NOT NULL
                      AND debt_date NOT IN ({placeholders})
                      AND status != 'superseded'
                    """,
                    (parent_id, *debt_dates),
                )
            else:
                self.conn.execute(
                    """
                    DELETE FROM rest_debt_detail
                    WHERE rest_debt_id = ?
                      AND status = 'open'
                      AND debt_date IS NOT NULL
                    """,
                    (parent_id,),
                )
                self.conn.execute(
                    """
                    DELETE FROM rest_debt_detail
                    WHERE rest_debt_id = ?
                      AND status IN ('open', 'legacy_open')
                      AND debt_date IS NULL
                    """,
                    (parent_id,),
                )
                self.conn.execute(
                    """
                    UPDATE rest_debt_detail
                    SET status = 'superseded',
                        notes = TRIM(COALESCE(notes, '') || ' 当前排班重算后不再构成欠休，保留已还休凭证。'),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE rest_debt_id = ?
                      AND repayment_date IS NOT NULL
                      AND debt_date IS NOT NULL
                      AND status != 'superseded'
                    """,
                    (parent_id,),
                )

        self._remove_uncomputed_rest_debt_rows(cycle_id, computed_keys)

    def _remove_uncomputed_rest_debt_rows(
        self,
        cycle_id: int,
        computed_keys: set[tuple[int, str, str]],
    ) -> None:
        """Drop obsolete open H04 rows while retaining completed audit evidence."""
        rows = self.conn.execute(
            """
            SELECT id, employee_id, segment_start, segment_end, notes
            FROM rest_debt
            WHERE cycle_id = ?
            """,
            (cycle_id,),
        ).fetchall()
        for row in rows:
            key = (int(row["employee_id"]), str(row["segment_start"]), str(row["segment_end"]))
            if key in computed_keys:
                continue
            rest_debt_id = int(row["id"])
            self.conn.execute(
                "DELETE FROM rest_debt_detail WHERE rest_debt_id = ? AND status = 'open'",
                (rest_debt_id,),
            )
            retained = self.conn.execute(
                """
                SELECT COUNT(*) AS count
                FROM rest_debt_detail
                WHERE rest_debt_id = ?
                  AND (repayment_date IS NOT NULL OR status IN ('legacy_unverified', 'legacy_open'))
                """,
                (rest_debt_id,),
            ).fetchone()
            if not retained or not int(retained["count"] or 0):
                self.conn.execute("DELETE FROM rest_debt WHERE id = ?", (rest_debt_id,))
                continue
            legacy_open = self.conn.execute(
                """
                SELECT 1
                FROM rest_debt_detail
                WHERE rest_debt_id = ? AND status = 'legacy_open'
                LIMIT 1
                """,
                (rest_debt_id,),
            ).fetchone()
            if legacy_open:
                continue
            self.conn.execute(
                """
                UPDATE rest_debt_detail
                SET status = CASE WHEN repayment_date IS NOT NULL THEN 'superseded' ELSE status END,
                    notes = CASE
                        WHEN repayment_date IS NOT NULL AND status != 'superseded'
                            THEN TRIM(COALESCE(notes, '') || ' 当前排班重算后不再构成欠休，保留已还休凭证。')
                        ELSE notes
                    END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE rest_debt_id = ?
                """,
                (rest_debt_id,),
            )
            self.conn.execute(
                """
                UPDATE rest_debt
                SET expected_rest_days = 0,
                    actual_rest_days = 0,
                    owed_rest_days = 0,
                    status = 'settled',
                    notes = CASE
                        WHEN INSTR(notes, '当前排班重算后不再构成欠休') = 0
                            THEN TRIM(COALESCE(notes, '') || ' 当前排班重算后不再构成欠休，保留历史凭证。')
                        ELSE notes
                    END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (rest_debt_id,),
            )

    def list_rest_debt_rows(self, cycle_id: int | None = None) -> list[sqlite3.Row]:
        where = "WHERE rd.cycle_id = ?" if cycle_id is not None else ""
        params = (cycle_id,) if cycle_id is not None else ()
        return self.conn.execute(
            f"""
            SELECT rd.*,
                   e.employee_code,
                   e.name AS employee_name,
                   sc.name AS cycle_name
            FROM rest_debt rd
            JOIN employee e ON e.id = rd.employee_id
            JOIN schedule_cycle sc ON sc.id = rd.cycle_id
            {where}
            ORDER BY rd.status, rd.segment_start, e.employee_code
            """,
            params,
        ).fetchall()

    def backfill_rest_debt_details(self, through_cycle_id: int | None = None) -> None:
        """Retain pre-detail aggregate debt as explicitly marked legacy rows."""
        clauses: list[str] = []
        params: list[object] = []
        if through_cycle_id is not None:
            clauses.append(
                """
                sc.end_date <= (
                    SELECT end_date
                    FROM schedule_cycle
                    WHERE id = ?
                )
                """
            )
            params.append(through_cycle_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        parents = self.conn.execute(
            f"""
            SELECT rd.id, rd.owed_rest_days, rd.used_comp_rest_days, rd.notes
            FROM rest_debt rd
            JOIN schedule_cycle sc ON sc.id = rd.cycle_id
            {where}
            """,
            tuple(params),
        ).fetchall()
        for parent in parents:
            parent_id = int(parent["id"])
            owed = max(0, int(parent["owed_rest_days"] or 0))
            if not owed:
                continue
            details = self.conn.execute(
                """
                SELECT id, repayment_date, status
                FROM rest_debt_detail
                WHERE rest_debt_id = ?
                ORDER BY id
                """,
                (parent_id,),
            ).fetchall()
            missing = max(0, owed - len(details))
            used = max(0, int(parent["used_comp_rest_days"] or 0))
            settled = sum(1 for detail in details if detail["repayment_date"] or detail["status"] == "legacy_unverified")
            legacy_used = max(0, used - settled)
            next_sequence = int(
                self.conn.execute(
                    "SELECT COALESCE(MAX(legacy_sequence), 0) FROM rest_debt_detail WHERE rest_debt_id = ?",
                    (parent_id,),
                ).fetchone()[0]
            )
            for _ in range(missing):
                next_sequence += 1
                status = "legacy_unverified" if legacy_used else "legacy_open"
                if legacy_used:
                    legacy_used -= 1
                note = "历史聚合记录未保存具体欠休日期；该条保留为待核对明细。"
                if parent["notes"]:
                    note = f"{parent['notes']} {note}"
                self.conn.execute(
                    """
                    INSERT INTO rest_debt_detail(rest_debt_id, debt_date, legacy_sequence, status, notes, updated_at)
                    VALUES(?, NULL, ?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (parent_id, next_sequence, status, note),
                )

    def list_open_rest_debt_details(self, through_cycle_id: int | None = None) -> list[sqlite3.Row]:
        clauses = ["detail.status = 'open'", "detail.repayment_date IS NULL"]
        params: list[object] = []
        if through_cycle_id is not None:
            clauses.append(
                """
                cycle.end_date <= (
                    SELECT end_date
                    FROM schedule_cycle
                    WHERE id = ?
                )
                """
            )
            params.append(through_cycle_id)
        return self.conn.execute(
            f"""
            SELECT detail.*, debt.employee_id, debt.segment_end
            FROM rest_debt_detail detail
            JOIN rest_debt debt ON debt.id = detail.rest_debt_id
            JOIN schedule_cycle cycle ON cycle.id = debt.cycle_id
            WHERE {' AND '.join(clauses)}
            ORDER BY debt.employee_id,
                     COALESCE(NULLIF(detail.debt_date, ''), debt.segment_end),
                     detail.id
            """,
            tuple(params),
        ).fetchall()

    def list_comp_rest_request_rows(self, through_cycle_id: int | None = None) -> list[sqlite3.Row]:
        clauses = [
            "request.employee_id IS NOT NULL",
            "request.request_type = 'leave'",
            "(request.leave_type LIKE '%还休%' OR request.raw_value LIKE '%还休%')",
            """
            NOT EXISTS(
                SELECT 1
                FROM schedule_detail schedule
                WHERE schedule.cycle_id = request.cycle_id
                  AND schedule.employee_id = request.employee_id
                  AND schedule.schedule_date = request.request_date
                  AND schedule.shift_id IS NOT NULL
            )
            """,
        ]
        params: list[object] = []
        if through_cycle_id is not None:
            clauses.append(
                """
                cycle.end_date <= (
                    SELECT end_date
                    FROM schedule_cycle
                    WHERE id = ?
                )
                """
            )
            params.append(through_cycle_id)
        return self.conn.execute(
            f"""
            SELECT request.id, request.cycle_id, request.employee_id, request.request_date, request.remarks
            FROM schedule_request request
            JOIN schedule_cycle cycle ON cycle.id = request.cycle_id
            WHERE {' AND '.join(clauses)}
            ORDER BY request.employee_id, request.request_date, request.id
            """,
            tuple(params),
        ).fetchall()

    def matched_repayment_request_ids(self, through_cycle_id: int | None = None) -> set[int]:
        clauses = ["detail.repayment_request_id IS NOT NULL"]
        params: list[object] = []
        if through_cycle_id is not None:
            clauses.append(
                """
                repayment_cycle.end_date <= (
                    SELECT end_date
                    FROM schedule_cycle
                    WHERE id = ?
                )
                """
            )
            params.append(through_cycle_id)
        return {
            int(row["repayment_request_id"])
            for row in self.conn.execute(
                f"""
                SELECT detail.repayment_request_id
                FROM rest_debt_detail detail
                LEFT JOIN schedule_cycle repayment_cycle ON repayment_cycle.id = detail.repayment_cycle_id
                WHERE {' AND '.join(clauses)}
                """,
                tuple(params),
            ).fetchall()
        }

    def matched_repayment_days(self, through_cycle_id: int | None = None) -> set[tuple[int, str]]:
        clauses = ["detail.repayment_date IS NOT NULL"]
        params: list[object] = []
        if through_cycle_id is not None:
            clauses.append(
                """
                repayment_cycle.end_date <= (
                    SELECT end_date
                    FROM schedule_cycle
                    WHERE id = ?
                )
                """
            )
            params.append(through_cycle_id)
        return {
            (int(row["employee_id"]), str(row["repayment_date"]))
            for row in self.conn.execute(
                f"""
                SELECT debt.employee_id, detail.repayment_date
                FROM rest_debt_detail detail
                JOIN rest_debt debt ON debt.id = detail.rest_debt_id
                LEFT JOIN schedule_cycle repayment_cycle ON repayment_cycle.id = detail.repayment_cycle_id
                WHERE {' AND '.join(clauses)}
                """,
                tuple(params),
            ).fetchall()
        }

    def reopen_invalid_repayments(self, through_cycle_id: int | None = None) -> None:
        """Reopen a repayment if its request disappeared or its rest day was overwritten."""
        clauses = [
            "detail.repayment_date IS NOT NULL",
            "detail.status IN ('settled', 'superseded')",
            """
            (
                request.id IS NULL
                OR EXISTS(
                    SELECT 1
                    FROM schedule_detail schedule
                    WHERE schedule.cycle_id = request.cycle_id
                      AND schedule.employee_id = request.employee_id
                      AND schedule.schedule_date = request.request_date
                      AND schedule.shift_id IS NOT NULL
                )
            )
            """,
        ]
        params: list[object] = []
        if through_cycle_id is not None:
            clauses.append(
                """
                repayment_cycle.end_date <= (
                    SELECT end_date
                    FROM schedule_cycle
                    WHERE id = ?
                )
                """
            )
            params.append(through_cycle_id)
        rows = self.conn.execute(
            f"""
            SELECT detail.id, detail.notes, detail.status, request.id AS request_id
            FROM rest_debt_detail detail
            LEFT JOIN schedule_request request ON request.id = detail.repayment_request_id
            LEFT JOIN schedule_cycle repayment_cycle ON repayment_cycle.id = detail.repayment_cycle_id
            WHERE {' AND '.join(clauses)}
            """,
            tuple(params),
        ).fetchall()
        for row in rows:
            if row["status"] == "superseded":
                self.conn.execute("DELETE FROM rest_debt_detail WHERE id = ?", (int(row["id"]),))
                continue
            reason = "还休申请已删除或重导入，已恢复为未还休。" if row["request_id"] is None else "还休日后被排班，已恢复为未还休。"
            note = f"{str(row['notes'] or '')} {reason}".strip()
            self.conn.execute(
                """
                UPDATE rest_debt_detail
                SET repayment_request_id = NULL,
                    repayment_cycle_id = NULL,
                    repayment_date = NULL,
                    status = 'open',
                    notes = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (note, int(row["id"])),
            )

    def reopen_repayments_for_request_sources(self, cycle_id: int, sources: Iterable[str]) -> int:
        """Clear payment evidence before request replacement changes request IDs."""
        source_values = [str(source).strip() for source in sources if str(source).strip()]
        if not source_values:
            return 0
        placeholders = ", ".join("?" for _ in source_values)
        discarded = self.conn.execute(
            f"""
            DELETE FROM rest_debt_detail
            WHERE status = 'superseded'
              AND repayment_request_id IN (
                  SELECT id
                  FROM schedule_request
                  WHERE cycle_id = ? AND source IN ({placeholders})
              )
            """,
            (cycle_id, *source_values),
        )
        cursor = self.conn.execute(
            f"""
            UPDATE rest_debt_detail
            SET repayment_request_id = NULL,
                repayment_cycle_id = NULL,
                repayment_date = NULL,
                status = 'open',
                notes = TRIM(COALESCE(notes, '') || ' 还休申请已删除或重导入，已恢复为未还休。'),
                updated_at = CURRENT_TIMESTAMP
            WHERE repayment_request_id IN (
                SELECT id
                FROM schedule_request
                WHERE cycle_id = ? AND source IN ({placeholders})
            )
              AND status = 'settled'
            """,
            (cycle_id, *source_values),
        )
        if discarded.rowcount or cursor.rowcount:
            self.sync_rest_debt_usage()
        return discarded.rowcount + cursor.rowcount

    def reopen_repayments_for_request_ids(self, request_ids: Iterable[int]) -> int:
        """Reopen rest debt before replacing or withdrawing individual request cells."""
        ids = sorted({int(value) for value in request_ids})
        if not ids:
            return 0
        placeholders = ", ".join("?" for _ in ids)
        discarded = self.conn.execute(
            f"DELETE FROM rest_debt_detail WHERE status = 'superseded' AND repayment_request_id IN ({placeholders})",
            tuple(ids),
        )
        cursor = self.conn.execute(
            f"""
            UPDATE rest_debt_detail
            SET repayment_request_id = NULL,
                repayment_cycle_id = NULL,
                repayment_date = NULL,
                status = 'open',
                notes = TRIM(COALESCE(notes, '') || ' 还休申请已撤回或修改，已恢复为未还休。'),
                updated_at = CURRENT_TIMESTAMP
            WHERE repayment_request_id IN ({placeholders}) AND status = 'settled'
            """,
            tuple(ids),
        )
        if discarded.rowcount or cursor.rowcount:
            self.sync_rest_debt_usage()
        return discarded.rowcount + cursor.rowcount

    def apply_rest_debt_repayment(
        self,
        detail_id: int,
        request_id: int,
        repayment_cycle_id: int,
        repayment_date: str,
        request_notes: str = "",
    ) -> None:
        detail = self.conn.execute(
            "SELECT notes FROM rest_debt_detail WHERE id = ?",
            (detail_id,),
        ).fetchone()
        notes = str(detail["notes"] or "") if detail else ""
        if request_notes:
            notes = f"{notes} 还休备注：{request_notes}".strip()
        self.conn.execute(
            """
            UPDATE rest_debt_detail
            SET repayment_request_id = ?, repayment_cycle_id = ?, repayment_date = ?, status = 'settled', notes = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = 'open' AND repayment_date IS NULL
            """,
            (request_id, repayment_cycle_id, repayment_date, notes, detail_id),
        )

    def sync_rest_debt_usage(self) -> None:
        self.conn.execute(
            """
            UPDATE rest_debt
            SET used_comp_rest_days = (
                    SELECT COUNT(*)
                    FROM rest_debt_detail detail
                    WHERE detail.rest_debt_id = rest_debt.id
                      AND (detail.repayment_date IS NOT NULL OR detail.status = 'legacy_unverified')
                ),
                status = CASE
                    WHEN owed_rest_days <= (
                        SELECT COUNT(*)
                        FROM rest_debt_detail detail
                        WHERE detail.rest_debt_id = rest_debt.id
                          AND (detail.repayment_date IS NOT NULL OR detail.status = 'legacy_unverified')
                    ) THEN 'settled'
                    ELSE 'open'
                END,
                updated_at = CURRENT_TIMESTAMP
            """
        )

    def list_rest_debt_detail_rows(self, through_cycle_id: int | None = None) -> list[sqlite3.Row]:
        clauses: list[str] = []
        params: list[object] = []
        if through_cycle_id is not None:
            clauses.append(
                """
                cycle.end_date <= (
                    SELECT end_date
                    FROM schedule_cycle
                    WHERE id = ?
                )
                """
            )
            params.append(through_cycle_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return self.conn.execute(
            f"""
            SELECT detail.id AS detail_id,
                   detail.debt_date,
                   detail.legacy_sequence,
                   detail.repayment_request_id,
                   detail.repayment_cycle_id,
                   detail.repayment_date,
                   detail.status AS detail_status,
                   detail.notes AS detail_notes,
                   debt.id AS rest_debt_id,
                   debt.employee_id,
                   debt.segment_start,
                   debt.segment_end,
                   debt.owed_rest_days,
                   debt.used_comp_rest_days,
                   debt.notes AS rest_debt_notes,
                   debt.cycle_id,
                   employee.name AS employee_name,
                   employee.alias AS alias,
                   employee.employee_code,
                   cycle.name AS cycle_name,
                   cycle.end_date AS cycle_end_date,
                   repayment_cycle.end_date AS repayment_cycle_end_date
            FROM rest_debt_detail detail
            JOIN rest_debt debt ON debt.id = detail.rest_debt_id
            JOIN employee ON employee.id = debt.employee_id
            JOIN schedule_cycle cycle ON cycle.id = debt.cycle_id
            LEFT JOIN schedule_cycle repayment_cycle ON repayment_cycle.id = detail.repayment_cycle_id
            {where}
            ORDER BY CASE WHEN detail.repayment_date IS NULL AND detail.status = 'open' THEN 0 ELSE 1 END,
                     COALESCE(NULLIF(detail.debt_date, ''), debt.segment_end),
                     detail.id
            """,
            tuple(params),
        ).fetchall()

    def rest_debt_detail_deltas(self, cycle_id: int) -> dict[int, int]:
        """Return debt incurred minus repayment made in one accounting cycle.

        New dated repayments reduce the cycle in which the employee actually
        took the compensation rest.  Legacy aggregate repayments have no date,
        so they retain their original source-cycle treatment.
        """
        rows = self.conn.execute(
            """
            SELECT debt.employee_id,
                   debt.cycle_id AS debt_cycle_id,
                   debt.owed_rest_days,
                   debt.used_comp_rest_days,
                   COUNT(detail.id) AS detail_count,
                   SUM(CASE WHEN detail.repayment_cycle_id = ? AND detail.status = 'settled' THEN 1 ELSE 0 END) AS actual_repaid,
                   SUM(CASE WHEN debt.cycle_id = ? AND detail.status = 'legacy_unverified' THEN 1 ELSE 0 END) AS legacy_repaid
            FROM rest_debt debt
            LEFT JOIN rest_debt_detail detail ON detail.rest_debt_id = debt.id
            WHERE debt.cycle_id = ? OR detail.repayment_cycle_id = ?
            GROUP BY debt.id
            """,
            (cycle_id, cycle_id, cycle_id, cycle_id),
        ).fetchall()
        deltas: dict[int, int] = {}
        for row in rows:
            employee_id = int(row["employee_id"])
            if int(row["debt_cycle_id"]) == cycle_id:
                if int(row["detail_count"] or 0):
                    delta = int(row["owed_rest_days"] or 0) - int(row["legacy_repaid"] or 0)
                else:
                    delta = int(row["owed_rest_days"] or 0) - int(row["used_comp_rest_days"] or 0)
            else:
                delta = 0
            delta -= int(row["actual_repaid"] or 0)
            deltas[employee_id] = deltas.get(employee_id, 0) + delta
        return deltas

    def open_rest_debt_detail_counts(self, through_cycle_id: int) -> dict[int, int]:
        rows = self.conn.execute(
            """
            SELECT debt.employee_id, COUNT(*) AS count
            FROM rest_debt_detail detail
            JOIN rest_debt debt ON debt.id = detail.rest_debt_id
            JOIN schedule_cycle debt_cycle ON debt_cycle.id = debt.cycle_id
            WHERE debt_cycle.end_date <= (
                    SELECT end_date
                    FROM schedule_cycle
                    WHERE id = ?
                )
              AND detail.status != 'legacy_unverified'
              AND (
                    detail.repayment_date IS NULL
                    OR detail.repayment_date > (
                        SELECT end_date
                        FROM schedule_cycle
                        WHERE id = ?
                    )
                )
            GROUP BY debt.employee_id
            """,
            (through_cycle_id, through_cycle_id),
        ).fetchall()
        return {int(row["employee_id"]): int(row["count"] or 0) for row in rows}

    def replace_fairness_ledger_rows(self, cycle_id: int, rows: Iterable[dict]) -> None:
        self.conn.execute("DELETE FROM fairness_ledger WHERE cycle_id = ?", (cycle_id,))
        for row in rows:
            notes = row.get("fairness_notes") or []
            notes_json = notes if isinstance(notes, str) else json.dumps(notes, ensure_ascii=False, default=str)
            self.conn.execute(
                """
                INSERT INTO fairness_ledger(
                    cycle_id, employee_id, employee_code, employee_name, employee_status,
                    total_work_days, weekend_work_days, night_shift_count,
                    backup_assignment_count, single_rest_count, consecutive_work_max,
                    request_total, request_satisfied, request_satisfaction_rate,
                    rest_debt_delta, rest_debt_cumulative, burden_score,
                    fairness_score, fairness_notes, generated_at, updated_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """,
                (
                    cycle_id,
                    int(row["employee_id"]),
                    str(row.get("employee_code") or ""),
                    str(row.get("employee_name") or ""),
                    str(row.get("employee_status") or ""),
                    int(row.get("total_work_days") or 0),
                    int(row.get("weekend_work_days") or 0),
                    int(row.get("night_shift_count") or 0),
                    int(row.get("backup_assignment_count") or 0),
                    int(row.get("single_rest_count") or 0),
                    int(row.get("consecutive_work_max") or 0),
                    int(row.get("request_total") or 0),
                    int(row.get("request_satisfied") or 0),
                    float(row.get("request_satisfaction_rate") or 0),
                    int(row.get("rest_debt_delta") or 0),
                    int(row.get("rest_debt_cumulative") or 0),
                    float(row.get("burden_score") or 0),
                    int(row.get("fairness_score") or 0),
                    notes_json,
                ),
            )

    def list_fairness_ledger_rows(
        self,
        cycle_id: int | None = None,
        through_cycle_id: int | None = None,
        include_inactive: bool = True,
    ) -> list[sqlite3.Row]:
        clauses: list[str] = []
        params: list[object] = []
        if cycle_id is not None:
            clauses.append("fl.cycle_id = ?")
            params.append(cycle_id)
        if through_cycle_id is not None:
            clauses.append(
                """
                sc.end_date <= (
                    SELECT end_date
                    FROM schedule_cycle
                    WHERE id = ?
                )
                """
            )
            params.append(through_cycle_id)
        if not include_inactive:
            clauses.append("COALESCE(e.status, fl.employee_status) = 'active'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return self.conn.execute(
            f"""
            SELECT fl.*,
                   sc.name AS cycle_name,
                   sc.start_date AS cycle_start_date,
                   sc.end_date AS cycle_end_date,
                   COALESCE(e.status, fl.employee_status) AS current_employee_status
            FROM fairness_ledger fl
            JOIN schedule_cycle sc ON sc.id = fl.cycle_id
            LEFT JOIN employee e ON e.id = fl.employee_id
            {where}
            ORDER BY sc.end_date, sc.id, fl.employee_code
            """,
            tuple(params),
        ).fetchall()

    def replace_scorecard(self, cycle_id: int, scorecard: dict) -> dict:
        payload = dict(scorecard)
        payload.pop("generated_at", None)
        self.conn.execute(
            """
            INSERT INTO schedule_scorecard(cycle_id, scorecard_json, generated_at)
            VALUES(?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(cycle_id) DO UPDATE SET
                scorecard_json = excluded.scorecard_json,
                generated_at = CURRENT_TIMESTAMP
            """,
            (cycle_id, json.dumps(payload, ensure_ascii=False, default=str)),
        )
        return self.get_scorecard(cycle_id) or payload

    def get_scorecard(self, cycle_id: int) -> dict | None:
        row = self.conn.execute(
            """
            SELECT scorecard_json, generated_at
            FROM schedule_scorecard
            WHERE cycle_id = ?
            """,
            (cycle_id,),
        ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row["scorecard_json"])
        except json.JSONDecodeError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        payload["generated_at"] = row["generated_at"]
        return payload
