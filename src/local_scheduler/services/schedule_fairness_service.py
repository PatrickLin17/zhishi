from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

from local_scheduler.models import Request
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.repositories.schedule_repository import cycle_dates
from local_scheduler.rules import rule_enabled, rule_params
from local_scheduler.staffing_policy import expected_weekly_rest_days, weekly_rest_eligible_days
from local_scheduler.solver import ScheduleInput


class ScheduleFairnessServiceMixin:
    @staticmethod
    def _normalize_rule_template_snapshot(template: dict | None) -> dict:
        normalized = dict(template or {})
        if normalized.get("risk_note") in {
            "请以高级规则页当前值为准。",
            "请以排班规则页当前已保存值为准。",
        }:
            normalized["risk_note"] = "本次评分按生成班表时保存的自定义规则计算。"
        return normalized

    def scorecard(self, cycle_id: int) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            return self._refresh_scorecard(repo, cycle_id)

    def refresh_fairness_ledger(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            self._refresh_rest_debt(repo, cycle_id)
            rows = self._refresh_fairness_ledger(repo, cycle_id)
            self._refresh_scorecard(repo, cycle_id, refresh_ledger=False)
            return [self._fairness_ledger_row_to_dict(row) for row in repo.list_fairness_ledger_rows(cycle_id)]

    def rest_debt_detail_rows(self, through_cycle_id: int | None = None) -> list[dict]:
        """Return the dated, auditable H04 detail records through a cycle."""
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            # Detail reads may lazily mark old aggregate rows for review, but
            # never apply a future compensation request as a side effect.
            repo.backfill_rest_debt_details(through_cycle_id)
            cutoff_date = repo.get_cycle(through_cycle_id).end_date if through_cycle_id is not None else None
            return [
                self._rest_debt_detail_row_to_dict(dict(row), cutoff_date)
                for row in repo.list_rest_debt_detail_rows(through_cycle_id)
            ]

    def _refresh_rest_debt(self, repo: ScheduleRepository, cycle_id: int, data: ScheduleInput | None = None) -> None:
        # Preserve old aggregate-only rows as explicit migration markers before
        # a recalculation can decide whether dated H04 details supersede them.
        repo.backfill_rest_debt_details(cycle_id)
        repo.replace_rest_debt_rows(cycle_id, self._compute_rest_debt_rows(repo, cycle_id, data=data))
        self._reconcile_rest_debt_details(repo, through_cycle_id=cycle_id)

    def _reconcile_rest_debt_details(self, repo: ScheduleRepository, through_cycle_id: int | None = None) -> None:
        """Apply dated, first-owed-first-repaid matching without touching previews.

        Historical aggregate rows are retained as explicitly marked legacy items.
        New H04 rows carry exact debt dates and can therefore be matched directly.
        """
        repo.backfill_rest_debt_details(through_cycle_id)
        repo.reopen_invalid_repayments(through_cycle_id)
        matched_request_ids = repo.matched_repayment_request_ids(through_cycle_id)
        matched_repayment_days = repo.matched_repayment_days(through_cycle_id)
        open_by_employee: dict[int, list[dict]] = {}
        for row in repo.list_open_rest_debt_details(through_cycle_id):
            item = dict(row)
            open_by_employee.setdefault(int(item["employee_id"]), []).append(item)
        for request in repo.list_comp_rest_request_rows(through_cycle_id):
            request_id = int(request["id"])
            if request_id in matched_request_ids:
                continue
            employee_id = int(request["employee_id"])
            repayment_date = date.fromisoformat(str(request["request_date"])[:10])
            if (employee_id, repayment_date.isoformat()) in matched_repayment_days:
                continue
            candidates = open_by_employee.get(employee_id, [])
            match_index = next(
                (
                    index
                    for index, detail in enumerate(candidates)
                    if date.fromisoformat(str(detail.get("debt_date") or detail["segment_end"])[:10]) < repayment_date
                ),
                None,
            )
            if match_index is None:
                continue
            detail = candidates.pop(match_index)
            repo.apply_rest_debt_repayment(
                int(detail["id"]),
                request_id,
                int(request["cycle_id"]),
                repayment_date.isoformat(),
                str(request["remarks"] or ""),
            )
            matched_request_ids.add(request_id)
            matched_repayment_days.add((employee_id, repayment_date.isoformat()))
        repo.sync_rest_debt_usage()

    def _rest_debt_detail_row_to_dict(self, row: dict, cutoff_date: date | None = None) -> dict:
        status = str(row.get("detail_status") or "open")
        stored_repayment_date = str(row.get("repayment_date") or "")
        repayment_date = stored_repayment_date
        if repayment_date and cutoff_date and date.fromisoformat(repayment_date[:10]) > cutoff_date:
            repayment_date = ""
        debt_date = str(row.get("debt_date") or "")
        if repayment_date:
            repayment_display = f"✅ {repayment_date}"
        elif status in {"legacy_unverified", "legacy_open"}:
            repayment_display = "历史待核对"
        else:
            repayment_display = "未还休"
        return {
            **row,
            "debt_date": debt_date,
            "debt_date_display": debt_date or "历史待核对",
            "repayment_display": repayment_display,
            "is_repaid": bool(repayment_date),
            "is_legacy_unverified": status in {"legacy_unverified", "legacy_open"},
            "notes": str(row.get("detail_notes") or row.get("rest_debt_notes") or ""),
        }

    def fairness_ledger_rows(self, cycle_id: int) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            rows = [dict(row) for row in repo.list_fairness_ledger_rows(cycle_id)]
            if not rows:
                self._refresh_fairness_ledger(repo, cycle_id)
                rows = [dict(row) for row in repo.list_fairness_ledger_rows(cycle_id)]
            return [self._fairness_ledger_row_to_dict(row) for row in rows]

    def fairness_ranking(self, through_cycle_id: int | None = None, include_inactive: bool = False) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            if through_cycle_id is None:
                cycles = repo.list_cycles()
                if not cycles:
                    return {"through_cycle_id": None, "rows": []}
                through_cycle_id = sorted(cycles, key=lambda item: (item.end_date, item.id))[-1].id
            rows = [dict(row) for row in repo.list_fairness_ledger_rows(through_cycle_id=through_cycle_id, include_inactive=include_inactive)]
            if not rows:
                self._refresh_fairness_ledger(repo, through_cycle_id)
                rows = [dict(row) for row in repo.list_fairness_ledger_rows(through_cycle_id=through_cycle_id, include_inactive=include_inactive)]
            return {
                "through_cycle_id": through_cycle_id,
                "include_inactive": include_inactive,
                "rows": self._aggregate_fairness_rows(rows),
            }

    def employee_fairness_detail(self, employee_id: int, through_cycle_id: int | None = None) -> dict:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            if through_cycle_id is None:
                cycles = repo.list_cycles()
                through_cycle_id = sorted(cycles, key=lambda item: (item.end_date, item.id))[-1].id if cycles else None
            rows = [
                dict(row)
                for row in repo.list_fairness_ledger_rows(through_cycle_id=through_cycle_id, include_inactive=True)
                if int(row["employee_id"]) == int(employee_id)
            ]
            if through_cycle_id is not None and not rows:
                self._refresh_fairness_ledger(repo, through_cycle_id)
                rows = [
                    dict(row)
                    for row in repo.list_fairness_ledger_rows(through_cycle_id=through_cycle_id, include_inactive=True)
                    if int(row["employee_id"]) == int(employee_id)
                ]
            detail_rows = [self._fairness_ledger_row_to_dict(row) for row in rows]
            return {
                "employee_id": employee_id,
                "through_cycle_id": through_cycle_id,
                "rows": detail_rows,
                "summary": self._aggregate_fairness_rows(rows)[0] if rows else {},
            }

    def _fairness_ledger_row_to_dict(self, row: dict) -> dict:
        item = dict(row)
        raw_notes = item.get("fairness_notes")
        if isinstance(raw_notes, list):
            notes = raw_notes
        else:
            try:
                parsed = json.loads(str(raw_notes or "[]"))
            except json.JSONDecodeError:
                parsed = []
            notes = parsed if isinstance(parsed, list) else []
        item["fairness_notes"] = [str(note) for note in notes]
        return item

    def _aggregate_fairness_rows(self, rows: list[dict]) -> list[dict]:
        grouped: dict[int, dict] = {}
        sorted_rows = sorted(rows, key=lambda item: (str(item.get("cycle_end_date") or ""), int(item.get("cycle_id") or 0)))
        for row in sorted_rows:
            employee_id = int(row["employee_id"])
            item = grouped.setdefault(
                employee_id,
                {
                    "employee_id": employee_id,
                    "employee_code": str(row.get("employee_code") or ""),
                    "employee_name": str(row.get("employee_name") or ""),
                    "employee_status": str(row.get("current_employee_status") or row.get("employee_status") or ""),
                    "cycle_count": 0,
                    "total_work_days": 0,
                    "weekend_work_days": 0,
                    "night_shift_count": 0,
                    "backup_assignment_count": 0,
                    "single_rest_count": 0,
                    "consecutive_work_max": 0,
                    "request_total": 0,
                    "request_satisfied": 0,
                    "request_satisfaction_rate": 100.0,
                    "rest_debt_delta": 0,
                    "rest_debt_cumulative": 0,
                    "burden_score": 0.0,
                    "fairness_score": 100,
                    "fairness_notes": [],
                },
            )
            item["employee_status"] = str(row.get("current_employee_status") or row.get("employee_status") or item["employee_status"])
            item["cycle_count"] += 1
            for key in (
                "total_work_days",
                "weekend_work_days",
                "night_shift_count",
                "backup_assignment_count",
                "single_rest_count",
                "request_total",
                "request_satisfied",
                "rest_debt_delta",
            ):
                item[key] += int(row.get(key) or 0)
            item["consecutive_work_max"] = max(int(item["consecutive_work_max"]), int(row.get("consecutive_work_max") or 0))
            item["rest_debt_cumulative"] = int(row.get("rest_debt_cumulative") or item["rest_debt_cumulative"])
            item["burden_score"] = round(float(item["burden_score"]) + float(row.get("burden_score") or 0), 2)
            for note in self._fairness_ledger_row_to_dict(row).get("fairness_notes", []):
                if note not in item["fairness_notes"]:
                    item["fairness_notes"].append(note)
        for item in grouped.values():
            total = int(item["request_total"])
            satisfied = int(item["request_satisfied"])
            item["request_satisfaction_rate"] = round(satisfied / total * 100, 1) if total else 100.0
            average_burden = float(item["burden_score"]) / max(1, int(item["cycle_count"]))
            item["fairness_score"] = max(0, min(100, int(round(100 - average_burden))))
            item["fairness_notes"] = item["fairness_notes"][:8]
        return sorted(grouped.values(), key=lambda item: (-float(item["burden_score"]), str(item["employee_name"])))

    def _refresh_fairness_ledger(self, repo: ScheduleRepository, cycle_id: int) -> list[dict]:
        target = repo.get_cycle(cycle_id)
        cycles = sorted(repo.list_cycles(), key=lambda item: (item.end_date, item.id))
        existing_cycle_ids = {
            int(row["cycle_id"])
            for row in repo.list_fairness_ledger_rows()
        }
        cumulative_by_employee: dict[int, int] = {}
        target_rows: list[dict] = []
        for cycle in cycles:
            should_refresh = (
                cycle.id == cycle_id
                or cycle.id in existing_cycle_ids
                or cycle.end_date <= target.end_date and self._cycle_has_fairness_source(repo, cycle.id)
            )
            if not should_refresh:
                continue
            rows = self._compute_fairness_ledger_rows(repo, cycle.id, cumulative_by_employee)
            repo.replace_fairness_ledger_rows(cycle.id, rows)
            for row in rows:
                cumulative_by_employee[int(row["employee_id"])] = int(row.get("rest_debt_cumulative") or 0)
            if cycle.id == cycle_id:
                target_rows = rows
        return target_rows

    def _cycle_has_fairness_source(self, repo: ScheduleRepository, cycle_id: int) -> bool:
        return bool(
            repo.list_schedule_rows(cycle_id)
            or repo.list_request_rows(cycle_id)
            or repo.list_rest_debt_rows(cycle_id)
        )

    def _compute_fairness_ledger_rows(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        previous_cumulative: dict[int, int],
    ) -> list[dict]:
        data = self._load_input(repo, cycle_id)
        days = cycle_dates(data.cycle)
        schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        shift_by_id = {shift.id: shift for shift in data.shifts}
        employees_by_id = {employee.id: employee for employee in data.employees}
        rows_by_employee: dict[int, list[dict]] = {}
        work_days_by_employee: dict[int, set[date]] = {}
        for row in schedule_rows:
            employee_id = int(row["employee_id"])
            rows_by_employee.setdefault(employee_id, []).append(row)
            if row.get("shift_id") is not None:
                work_days_by_employee.setdefault(employee_id, set()).add(date.fromisoformat(str(row["schedule_date"])[:10]))
        request_stats = self._ledger_request_stats_by_employee(data, schedule_rows)
        rest_delta = repo.rest_debt_detail_deltas(cycle_id)
        employee_ids = {employee.id for employee in data.employees if employee.status == "active"}
        employee_ids.update(rows_by_employee)
        employee_ids.update(request_stats)
        employee_ids.update(rest_delta)

        rows: list[dict] = []
        for employee_id in sorted(employee_ids, key=lambda item: employees_by_id.get(item).employee_code if item in employees_by_id else str(item)):
            employee = employees_by_id.get(employee_id)
            if employee is None:
                continue
            employee_rows = rows_by_employee.get(employee_id, [])
            work_days = work_days_by_employee.get(employee_id, set())
            work_flags = [1 if day in work_days else 0 for day in days]
            request_total, request_satisfied = request_stats.get(employee_id, (0, 0))
            delta = int(rest_delta.get(employee_id, 0))
            cumulative = max(0, int(previous_cumulative.get(employee_id, 0)) + delta)
            rows.append(
                {
                    "employee_id": employee_id,
                    "employee_code": employee.employee_code,
                    "employee_name": employee.name,
                    "employee_status": employee.status,
                    "total_work_days": len(work_days),
                    "weekend_work_days": sum(1 for day in work_days if day.weekday() >= 5),
                    "night_shift_count": sum(
                        1
                        for row in employee_rows
                        if row.get("shift_id") is not None and (shift := shift_by_id.get(int(row["shift_id"]))) and shift.is_night
                    ),
                    "backup_assignment_count": sum(1 for row in employee_rows if int(row.get("is_backup") or 0)),
                    "single_rest_count": sum(
                        1
                        for index in range(1, max(1, len(work_flags) - 1))
                        if index < len(work_flags) - 1 and work_flags[index - 1] and not work_flags[index] and work_flags[index + 1]
                    ),
                    "consecutive_work_max": self._ledger_max_consecutive(work_flags),
                    "request_total": request_total,
                    "request_satisfied": request_satisfied,
                    "request_satisfaction_rate": round(request_satisfied / request_total * 100, 1) if request_total else 100.0,
                    "rest_debt_delta": delta,
                    "rest_debt_cumulative": cumulative,
                    "burden_score": 0.0,
                    "fairness_score": 100,
                    "fairness_notes": [],
                }
            )
        self._score_fairness_ledger_rows(rows)
        return rows

    def _ledger_request_stats_by_employee(self, data: ScheduleInput, schedule_rows: list[dict]) -> dict[int, tuple[int, int]]:
        assigned = self.score_service._assigned_index(schedule_rows)
        rows_by_employee: dict[int, list[dict]] = {}
        employees_by_id = {employee.id: employee for employee in data.employees}
        for row in schedule_rows:
            if row.get("shift_id") is not None:
                rows_by_employee.setdefault(int(row["employee_id"]), []).append(row)
        stats: dict[int, list[int]] = {}
        for request in data.requests:
            if request.employee_id is None or request.employee_id not in employees_by_id:
                continue
            counted, satisfied = self._ledger_request_satisfied(request, assigned, rows_by_employee)
            if not counted:
                continue
            item = stats.setdefault(request.employee_id, [0, 0])
            item[0] += 1
            item[1] += 1 if satisfied else 0
        return {employee_id: (values[0], values[1]) for employee_id, values in stats.items()}

    def _ledger_request_satisfied(
        self,
        request: Request,
        assigned: dict[tuple[int, date], dict],
        rows_by_employee: dict[int, list[dict]],
    ) -> tuple[bool, bool]:
        if request.employee_id is None:
            return False, False
        row = assigned.get((request.employee_id, request.request_date))
        if request.request_type in {"leave", "training", "unavailable", "rest_prefer"}:
            return True, row is None
        if request.request_type == "must_work":
            return True, row is not None
        if request.request_type == "prefer" and request.target_shift_id:
            return True, bool(row and int(row["shift_id"]) == int(request.target_shift_id))
        if request.request_type == "avoid" and request.target_shift_id:
            return True, not (row and int(row["shift_id"]) == int(request.target_shift_id))
        if request.request_type == "lastday":
            return True, not any(
                date.fromisoformat(str(item["schedule_date"])[:10]) > request.request_date
                for item in rows_by_employee.get(request.employee_id, [])
            )
        return False, False

    def _ledger_max_consecutive(self, work_flags: list[int]) -> int:
        best = 0
        current = 0
        for flag in work_flags:
            if flag:
                current += 1
                best = max(best, current)
            else:
                current = 0
        return best

    def _score_fairness_ledger_rows(self, rows: list[dict]) -> None:
        active_rows = [row for row in rows if row.get("employee_status") == "active"] or rows

        def average(key: str) -> float:
            return sum(float(row.get(key) or 0) for row in active_rows) / max(1, len(active_rows))

        averages = {
            "total_work_days": average("total_work_days"),
            "weekend_work_days": average("weekend_work_days"),
            "night_shift_count": average("night_shift_count"),
            "backup_assignment_count": average("backup_assignment_count"),
        }
        for row in rows:
            unmet_requests = max(0, int(row.get("request_total") or 0) - int(row.get("request_satisfied") or 0))
            burden = 0.0
            notes: list[str] = []
            for key, label, weight in (
                ("total_work_days", "总工作天数高于团队均值", 1.5),
                ("weekend_work_days", "周末班高于团队均值", 4.0),
                ("night_shift_count", "晚班高于团队均值", 3.0),
                ("backup_assignment_count", "Backup支援高于团队均值", 3.0),
            ):
                value = float(row.get(key) or 0)
                excess = max(0.0, value - averages[key])
                if excess > 0.49:
                    notes.append(f"{label}（{value:g} / 均值 {averages[key]:.1f}）。")
                burden += excess * weight
            single_rest = int(row.get("single_rest_count") or 0)
            if single_rest:
                notes.append(f"出现 {single_rest} 次单休被拆分。")
                burden += single_rest * 2
            consecutive = int(row.get("consecutive_work_max") or 0)
            if consecutive > 5:
                notes.append(f"最长连续工作 {consecutive} 天。")
                burden += (consecutive - 5) * 2
            if unmet_requests:
                notes.append(f"有 {unmet_requests} 条个人需求未满足。")
                burden += unmet_requests * 2
            cumulative = int(row.get("rest_debt_cumulative") or 0)
            if cumulative:
                notes.append(f"累计欠休 {cumulative} 天。")
                burden += cumulative * 4
            row["burden_score"] = round(burden, 2)
            row["fairness_score"] = max(0, min(100, int(round(100 - burden))))
            row["fairness_notes"] = notes

    def _refresh_scorecard(self, repo: ScheduleRepository, cycle_id: int, refresh_ledger: bool = True) -> dict:
        if refresh_ledger:
            self._refresh_fairness_ledger(repo, cycle_id)
        run_config = repo.get_schedule_run_config(cycle_id)
        data = self._load_input(repo, cycle_id)
        if run_config and run_config.get("template"):
            template_snapshot = self._normalize_rule_template_snapshot(run_config["template"])
            data = replace(
                data,
                rules=self._rules_from_snapshot(data.rules, run_config.get("rule_snapshot") or {}),
                rule_template=template_snapshot,
            )
        scorecard = self.score_service.build(repo, data, cycle_id)
        return repo.replace_scorecard(cycle_id, scorecard)

    def _compute_rest_debt_rows(
        self,
        repo: ScheduleRepository,
        cycle_id: int,
        data: ScheduleInput | None = None,
    ) -> list[dict]:
        data = data or self._load_input(repo, cycle_id)
        days = cycle_dates(data.cycle)
        requests = self._index_requests(data.requests)
        schedule_rows = [dict(row) for row in repo.list_schedule_rows(cycle_id)]
        scheduled = {
            (int(row["employee_id"]), date.fromisoformat(str(row["schedule_date"])))
            for row in schedule_rows
            if row.get("shift_id") is not None
        }
        rows: list[dict] = []
        for chunk_start in range(0, len(days), 7):
            chunk = days[chunk_start : chunk_start + 7]
            segment_type = "full_week" if len(chunk) == 7 else "tail"
            if not chunk:
                continue
            for employee in [item for item in data.employees if item.status == "active"]:
                available = [day for day in chunk if not self._is_hard_blocked(employee, day, requests)]
                rest_eligible = weekly_rest_eligible_days(available, data.staffing_policy)
                rest_days = int(rule_params(data.rules, "H04").get("rest_days", 2)) if rule_enabled(data.rules, "H04") else 0
                expected_rest = expected_weekly_rest_days(rest_days, len(rest_eligible), len(chunk))
                actual_rest = sum(1 for day in rest_eligible if (employee.id, day) not in scheduled)
                owed = max(0, expected_rest - actual_rest)
                scheduled_dates = sorted(day for day in rest_eligible if (employee.id, day) in scheduled)
                allowed_work_days = max(0, len(rest_eligible) - expected_rest)
                debt_dates = [day.isoformat() for day in scheduled_dates[allowed_work_days:]]
                if expected_rest == 0 and owed == 0:
                    continue
                rows.append(
                    {
                        "employee_id": employee.id,
                        "segment_start": chunk[0].isoformat(),
                        "segment_end": chunk[-1].isoformat(),
                        "segment_type": segment_type,
                        "expected_rest_days": expected_rest,
                        "actual_rest_days": actual_rest,
                        "owed_rest_days": owed,
                        "used_comp_rest_days": 0,
                        "status": "open" if owed else "settled",
                        "debt_dates": debt_dates,
                        "notes": "法定节假日OFF单独计算，不抵扣每周休息目标；后续提交还休需求时硬保护。" if segment_type == "full_week" else "周期尾段按普通工作日比例记录欠休；法定节假日OFF不抵扣每周休息。",
                    }
                )
        return rows
