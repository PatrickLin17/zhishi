from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from openpyxl import load_workbook
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.exports.excel_exporter import ExcelExporter
from local_scheduler.models import Assignment, Request
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.schedule_service import ScheduleService


POSITION = "客服"


class FairnessLedgerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            self.day_shift = repo.upsert_shift(
                {
                    "shift_code": "D",
                    "name": "白班",
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "is_night": 0,
                    "position_name": POSITION,
                }
            )
            self.night_shift = repo.upsert_shift(
                {
                    "shift_code": "N",
                    "name": "晚班",
                    "start_time": "18:00",
                    "end_time": "23:00",
                    "is_night": 1,
                    "position_name": POSITION,
                }
            )
            self.alice = repo.upsert_employee({"employee_code": "E1", "name": "甲", "primary_position": POSITION})
            self.bob = repo.upsert_employee({"employee_code": "E2", "name": "乙", "primary_position": POSITION})
            self.cycle1 = repo.create_cycle("周期1", date(2026, 6, 1), date(2026, 6, 7))
            self.cycle2 = repo.create_cycle("周期2", date(2026, 6, 8), date(2026, 6, 14))
            repo.replace_auto_schedule(
                self.cycle1,
                [
                    Assignment(date(2026, 6, 1), self.alice, self.day_shift, POSITION),
                    Assignment(date(2026, 6, 2), self.alice, self.night_shift, POSITION),
                    Assignment(date(2026, 6, 4), self.alice, self.day_shift, POSITION, is_backup=True),
                    Assignment(date(2026, 6, 6), self.alice, self.day_shift, POSITION),
                    Assignment(date(2026, 6, 7), self.bob, self.night_shift, POSITION),
                ],
                [],
            )
            repo.replace_rest_debt_rows(
                self.cycle1,
                [
                    {
                        "employee_id": self.alice,
                        "segment_start": "2026-06-01",
                        "segment_end": "2026-06-07",
                        "segment_type": "full_week",
                        "expected_rest_days": 2,
                        "actual_rest_days": 1,
                        "owed_rest_days": 1,
                        "used_comp_rest_days": 0,
                        "status": "open",
                    }
                ],
            )
            repo.add_requests(
                self.cycle1,
                [
                    Request(employee_id=self.alice, request_date=date(2026, 6, 2), request_type="prefer", target_shift_id=self.night_shift),
                    Request(employee_id=self.alice, request_date=date(2026, 6, 4), request_type="leave", leave_type="年假"),
                ],
            )
            repo.replace_auto_schedule(
                self.cycle2,
                [
                    Assignment(date(2026, 6, 8), self.alice, self.night_shift, POSITION),
                    Assignment(date(2026, 6, 13), self.alice, self.day_shift, POSITION, is_backup=True),
                    Assignment(date(2026, 6, 14), self.bob, self.day_shift, POSITION),
                ],
                [],
            )
            repo.replace_rest_debt_rows(
                self.cycle2,
                [
                    {
                        "employee_id": self.alice,
                        "segment_start": "2026-06-08",
                        "segment_end": "2026-06-14",
                        "segment_type": "full_week",
                        "expected_rest_days": 2,
                        "actual_rest_days": 1,
                        "owed_rest_days": 2,
                        "used_comp_rest_days": 1,
                        "status": "open",
                    }
                ],
            )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_multi_cycle_ledger_accumulates_core_metrics(self) -> None:
        service = ScheduleService(self.db)
        rows = service.fairness_ledger_rows(self.cycle2)
        alice_current = next(row for row in rows if int(row["employee_id"]) == self.alice)

        self.assertEqual(alice_current["night_shift_count"], 1)
        self.assertEqual(alice_current["weekend_work_days"], 1)
        self.assertEqual(alice_current["backup_assignment_count"], 1)
        self.assertEqual(alice_current["rest_debt_delta"], 1)
        self.assertEqual(alice_current["rest_debt_cumulative"], 2)

        ranking = service.fairness_ranking(self.cycle2, include_inactive=True)["rows"]
        alice_total = next(row for row in ranking if int(row["employee_id"]) == self.alice)
        self.assertEqual(alice_total["night_shift_count"], 2)
        self.assertEqual(alice_total["weekend_work_days"], 2)
        self.assertEqual(alice_total["backup_assignment_count"], 2)
        self.assertEqual(alice_total["rest_debt_cumulative"], 2)

    def test_refresh_is_idempotent_for_business_metrics(self) -> None:
        service = ScheduleService(self.db)

        def normalize(rows: list[dict]) -> list[tuple]:
            return [
                (
                    int(row["employee_id"]),
                    int(row["total_work_days"]),
                    int(row["weekend_work_days"]),
                    int(row["night_shift_count"]),
                    int(row["backup_assignment_count"]),
                    int(row["single_rest_count"]),
                    int(row["consecutive_work_max"]),
                    int(row["request_total"]),
                    int(row["request_satisfied"]),
                    int(row["rest_debt_delta"]),
                    int(row["rest_debt_cumulative"]),
                    int(row["fairness_score"]),
                )
                for row in sorted(rows, key=lambda item: int(item["employee_id"]))
            ]

        first = normalize(service.refresh_fairness_ledger(self.cycle2))
        second = normalize(service.refresh_fairness_ledger(self.cycle2))

        self.assertEqual(first, second)

    def test_history_stats_fills_missing_ledger_cycles_without_duplicate_debt(self) -> None:
        service = ScheduleService(self.db)
        service.fairness_ledger_rows(self.cycle2)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            conn.execute("DELETE FROM fairness_ledger WHERE cycle_id = ?", (self.cycle1,))
            cycle3 = repo.create_cycle("周期3", date(2026, 6, 15), date(2026, 6, 21))
            stats = service._history_stats(repo, repo.get_cycle(cycle3))

        alice = stats[self.alice]
        self.assertEqual(alice.work_days, 6)
        self.assertEqual(alice.night_shifts, 2)
        self.assertEqual(alice.weekend_shifts, 2)
        self.assertEqual(alice.backup_count, 2)
        self.assertEqual(alice.rest_debt_cumulative, 2)

    def test_request_single_rest_and_consecutive_metrics(self) -> None:
        service = ScheduleService(self.db)
        cycle1_rows = service.fairness_ledger_rows(self.cycle1)
        alice = next(row for row in cycle1_rows if int(row["employee_id"]) == self.alice)

        self.assertEqual(alice["request_total"], 2)
        self.assertEqual(alice["request_satisfied"], 1)
        self.assertEqual(alice["request_satisfaction_rate"], 50.0)
        self.assertEqual(alice["single_rest_count"], 2)
        self.assertEqual(alice["consecutive_work_max"], 2)

    def test_inactive_employee_history_is_kept_but_default_ranking_excludes(self) -> None:
        service = ScheduleService(self.db)
        service.fairness_ledger_rows(self.cycle1)
        with self.db.session() as conn:
            conn.execute("UPDATE employee SET status = 'inactive' WHERE id = ?", (self.bob,))

        service.fairness_ledger_rows(self.cycle2)
        default_ranking = service.fairness_ranking(self.cycle2)["rows"]
        self.assertNotIn(self.bob, {int(row["employee_id"]) for row in default_ranking})

        detail = service.employee_fairness_detail(self.bob, self.cycle2)
        self.assertTrue(detail["rows"])

    def test_scorecard_api_and_export_read_ledger(self) -> None:
        app = create_app(self.db_path)
        with TestClient(app) as client:
            refresh = client.post(f"/schedule/{self.cycle2}/fairness-ledger/refresh")
            self.assertEqual(refresh.status_code, 200)
            ranking = client.get(f"/fairness-ledger/ranking?through_cycle_id={self.cycle2}")
            self.assertEqual(ranking.status_code, 200)
            self.assertTrue(ranking.json()["rows"])

        score = ScheduleService(self.db).scorecard(self.cycle2)
        self.assertIn("fairness_ledger_rows", score["metrics"])
        self.assertTrue(score["metrics"]["fairness_ledger_rows"])

        path = Path(self.tmp.name) / "fairness.xlsx"
        ExcelExporter(self.db).export_fairness_ledger(self.cycle2, path)
        workbook = load_workbook(path)
        self.assertIn("公平账本", workbook.sheetnames)

    def test_legacy_aggregate_rows_are_retained_as_marked_detail_records(self) -> None:
        rows = ScheduleService(self.db).rest_debt_detail_rows(self.cycle2)
        alice_rows = [row for row in rows if int(row["employee_id"]) == self.alice and int(row["cycle_id"]) == self.cycle2]

        self.assertEqual(len(alice_rows), 2)
        self.assertTrue(all(row["debt_date"] == "" for row in alice_rows))
        self.assertTrue(any(row["repayment_display"] == "历史待核对" for row in alice_rows))
        self.assertTrue(all("历史聚合记录" in row["notes"] for row in alice_rows))


class RestDebtDetailTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=0)
            self.shift_id = repo.upsert_shift(
                {
                    "shift_code": "D",
                    "name": "白班",
                    "start_time": "09:00",
                    "end_time": "18:00",
                    "position_name": POSITION,
                }
            )
            self.alice = repo.upsert_employee({"employee_code": "E1", "name": "甲", "alias": "阿甲", "primary_position": POSITION})
            self.bob = repo.upsert_employee({"employee_code": "E2", "name": "乙", "alias": "阿乙", "primary_position": POSITION})
            self.debt_cycle = repo.create_cycle("欠休周期", date(2026, 7, 6), date(2026, 7, 12))
            self.comp_cycle = repo.create_cycle("还休周期", date(2026, 7, 13), date(2026, 7, 19))
            assignments = [
                Assignment(date(2026, 7, 6) + timedelta(days=offset), employee_id, self.shift_id, POSITION)
                for employee_id in (self.alice, self.bob)
                for offset in range(7)
            ]
            repo.replace_auto_schedule(self.debt_cycle, assignments, [])
            repo.add_requests(
                self.comp_cycle,
                [
                    Request(employee_id=self.alice, request_date=date(2026, 7, 13), request_type="leave", leave_type="还休", raw_value="还休", remarks="第一次还休", source="request_matrix"),
                    Request(employee_id=self.alice, request_date=date(2026, 7, 13), request_type="leave", leave_type="还休", raw_value="还休", remarks="重复导入", source="request_matrix"),
                    Request(employee_id=self.alice, request_date=date(2026, 7, 14), request_type="leave", leave_type="还休", raw_value="还休", remarks="第二次还休", source="request_matrix"),
                ],
            )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_daily_debt_records_match_repayments_fifo_and_refresh_idempotently(self) -> None:
        service = ScheduleService(self.db)
        service.refresh_fairness_ledger(self.debt_cycle)
        service.refresh_fairness_ledger(self.comp_cycle)

        first = service.rest_debt_detail_rows(self.comp_cycle)
        alice_rows = [row for row in first if int(row["employee_id"]) == self.alice]
        bob_rows = [row for row in first if int(row["employee_id"]) == self.bob]

        self.assertEqual([row["debt_date"] for row in alice_rows], ["2026-07-11", "2026-07-12"])
        self.assertEqual([row["repayment_date"] for row in alice_rows], ["2026-07-13", "2026-07-14"])
        self.assertTrue(all(row["repayment_display"].startswith("✅ ") for row in alice_rows))
        self.assertEqual([row["debt_date"] for row in bob_rows], ["2026-07-11", "2026-07-12"])
        self.assertTrue(all(row["repayment_display"] == "未还休" for row in bob_rows))

        historical_view = [
            row
            for row in service.rest_debt_detail_rows(self.debt_cycle)
            if int(row["employee_id"]) == self.alice
        ]
        self.assertTrue(all(row["repayment_display"] == "未还休" for row in historical_view))

        second = service.rest_debt_detail_rows(self.comp_cycle)
        self.assertEqual(
            [(row["detail_id"], row["debt_date"], row["repayment_date"]) for row in first],
            [(row["detail_id"], row["debt_date"], row["repayment_date"]) for row in second],
        )
        self.assertEqual([int(row["employee_id"]) for row in second[:2]], [self.bob, self.bob])

        with TestClient(create_app(self.db_path)) as client:
            response = client.get(f"/rest-debts?detail=true&through_cycle_id={self.comp_cycle}")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([int(row["employee_id"]) for row in payload[:2]], [self.bob, self.bob])

        debt_ledger = next(row for row in service.fairness_ledger_rows(self.debt_cycle) if int(row["employee_id"]) == self.alice)
        comp_ledger = next(row for row in service.fairness_ledger_rows(self.comp_cycle) if int(row["employee_id"]) == self.alice)
        self.assertEqual(debt_ledger["rest_debt_delta"], 2)
        self.assertEqual(comp_ledger["rest_debt_delta"], -2)
        self.assertEqual(comp_ledger["rest_debt_cumulative"], 0)

    def test_reading_an_earlier_cycle_does_not_apply_future_repayment(self) -> None:
        service = ScheduleService(self.db)
        service.refresh_fairness_ledger(self.debt_cycle)

        with TestClient(create_app(self.db_path)) as client:
            response = client.get(f"/rest-debts?detail=true&through_cycle_id={self.debt_cycle}")
        self.assertEqual(response.status_code, 200)
        historical_rows = [row for row in response.json() if int(row["employee_id"]) == self.alice]
        self.assertTrue(all(row["repayment_display"] == "未还休" for row in historical_rows))

        with self.db.session() as conn:
            raw_rows = ScheduleRepository(conn).list_rest_debt_detail_rows(self.debt_cycle)
        self.assertTrue(all(row["repayment_date"] is None for row in raw_rows if int(row["employee_id"]) == self.alice))

        service.refresh_fairness_ledger(self.comp_cycle)
        later_rows = [
            row
            for row in service.rest_debt_detail_rows(self.comp_cycle)
            if int(row["employee_id"]) == self.alice
        ]
        self.assertEqual([row["repayment_date"] for row in later_rows], ["2026-07-13", "2026-07-14"])

    def test_request_reimport_reopens_details_then_rematches_by_new_dates(self) -> None:
        service = ScheduleService(self.db)
        service.refresh_fairness_ledger(self.debt_cycle)
        service.refresh_fairness_ledger(self.comp_cycle)

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.add_requests(self.comp_cycle, [], clear_source="request_matrix")

        reopened = [
            row
            for row in service.rest_debt_detail_rows(self.comp_cycle)
            if int(row["employee_id"]) == self.alice
        ]
        self.assertTrue(all(row["repayment_display"] == "未还休" for row in reopened))
        self.assertTrue(all("重导入" in row["notes"] for row in reopened))

        with self.db.session() as conn:
            ScheduleRepository(conn).add_requests(
                self.comp_cycle,
                [
                    Request(employee_id=self.alice, request_date=date(2026, 7, 15), request_type="leave", leave_type="还休", raw_value="还休", source="request_matrix"),
                    Request(employee_id=self.alice, request_date=date(2026, 7, 16), request_type="leave", leave_type="还休", raw_value="还休", source="request_matrix"),
                ],
            )
        service.refresh_fairness_ledger(self.comp_cycle)
        rematched = [
            row
            for row in service.rest_debt_detail_rows(self.comp_cycle)
            if int(row["employee_id"]) == self.alice
        ]
        self.assertEqual([row["repayment_date"] for row in rematched], ["2026-07-15", "2026-07-16"])

    def test_disabling_h04_removes_obsolete_open_detail_rows(self) -> None:
        service = ScheduleService(self.db)
        service.refresh_fairness_ledger(self.debt_cycle)
        self.assertTrue(service.rest_debt_detail_rows(self.debt_cycle))

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            rule_rows = repo.list_rule_rows()
            next(row for row in rule_rows if row["rule_key"] == "H04")["is_enabled"] = 0
            repo.save_rule_rows(rule_rows)
        service.validate_cycle(self.debt_cycle)

        remaining = service.rest_debt_detail_rows(self.debt_cycle)
        self.assertFalse([row for row in remaining if int(row["employee_id"]) in {self.alice, self.bob}])

    def test_manual_adjust_keeps_paid_detail_history_without_duplicates(self) -> None:
        service = ScheduleService(self.db)
        service.refresh_fairness_ledger(self.debt_cycle)
        service.refresh_fairness_ledger(self.comp_cycle)
        before = [
            row
            for row in service.rest_debt_detail_rows(self.comp_cycle)
            if int(row["employee_id"]) == self.alice
        ]

        service.manual_adjust(self.debt_cycle, date(2026, 7, 12), self.alice, None, reason="测试调整")
        after = [
            row
            for row in service.rest_debt_detail_rows(self.comp_cycle)
            if int(row["employee_id"]) == self.alice
        ]

        self.assertEqual(
            [(row["detail_id"], row["repayment_date"]) for row in before],
            [(row["detail_id"], row["repayment_date"]) for row in after],
        )

    def test_local_reschedule_keeps_paid_detail_history_without_duplicates(self) -> None:
        service = ScheduleService(self.db)
        service.refresh_fairness_ledger(self.debt_cycle)
        service.refresh_fairness_ledger(self.comp_cycle)
        before = [
            row
            for row in service.rest_debt_detail_rows(self.comp_cycle)
            if int(row["employee_id"]) == self.alice
        ]

        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.add_requests(
                self.debt_cycle,
                [Request(employee_id=self.alice, request_date=date(2026, 7, 12), request_type="leave", leave_type="事假", raw_value="事假")],
            )
            repo.upsert_demand(self.debt_cycle, date(2026, 7, 12), self.shift_id, POSITION, 1)

        result = service.apply_local_reschedule(
            self.debt_cycle,
            {
                "date_range": {"start_date": "2026-07-12", "end_date": "2026-07-12"},
                "positions": [POSITION],
                "employee_ids": [self.alice, self.bob],
                "preserve_manual_adjustments": True,
                "objective_mode": "balanced",
            },
        )
        self.assertTrue(result["applied"])
        after = [
            row
            for row in service.rest_debt_detail_rows(self.comp_cycle)
            if int(row["employee_id"]) == self.alice
        ]

        self.assertEqual(
            [(row["detail_id"], row["debt_date"], row["repayment_date"]) for row in before if row["repayment_date"]],
            [(row["detail_id"], row["debt_date"], row["repayment_date"]) for row in after if row["repayment_date"]],
        )
        self.assertEqual(len(after), len({int(row["detail_id"]) for row in after}))


if __name__ == "__main__":
    unittest.main()
