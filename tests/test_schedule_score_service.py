from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import Database
from local_scheduler.models import Assignment, Conflict
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.rule_service import RuleService
from local_scheduler.services.schedule_service import ScheduleService


POSITION = "客服"


class ScheduleScoreServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "scheduler.db")
        self.db.initialize()
        self.start = date(2026, 6, 1)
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
            self.e1 = repo.upsert_employee({"employee_code": "E1", "name": "甲", "primary_position": POSITION})
            self.e2 = repo.upsert_employee({"employee_code": "E2", "name": "乙", "primary_position": POSITION})
            self.cycle_id = repo.create_cycle("评分测试", self.start, self.start + timedelta(days=6))
            for offset in range(7):
                repo.upsert_demand(self.cycle_id, self.start + timedelta(days=offset), self.day_shift, POSITION, 1)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _score(self) -> dict:
        return ScheduleService(self.db).scorecard(self.cycle_id)

    def _replace_schedule(self, assignments: list[Assignment], conflicts: list[Conflict] | None = None) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.replace_auto_schedule(self.cycle_id, assignments, conflicts or [])
            repo.replace_rest_debt_rows(self.cycle_id, [])

    def _balanced_week(self) -> list[Assignment]:
        rows: list[Assignment] = []
        for offset in range(7):
            rows.append(
                Assignment(
                    date=self.start + timedelta(days=offset),
                    employee_id=self.e1 if offset in {0, 2, 4, 5} else self.e2,
                    shift_id=self.day_shift,
                    position_name=POSITION,
                )
            )
        return rows

    def test_perfect_coverage_scores_100(self) -> None:
        self._replace_schedule(self._balanced_week())
        score = self._score()
        self.assertEqual(score["coverage_score"], 100)
        self.assertEqual(score["overall_score"], 100)
        self.assertEqual(score["staffing_gap_count"], 0)

    def test_hard_conflict_lowers_score(self) -> None:
        self._replace_schedule(
            self._balanced_week(),
            [Conflict(conflict_type="demand_shortage", severity="error", message="强冲突")],
        )
        score = self._score()
        self.assertEqual(score["hard_conflict_count"], 1)
        self.assertLess(score["overall_score"], 100)

    def test_soft_conflict_lowers_score(self) -> None:
        self._replace_schedule(
            self._balanced_week(),
            [Conflict(conflict_type="S08_soft_unmet", severity="warning", message="弱冲突")],
        )
        score = self._score()
        self.assertEqual(score["soft_conflict_count"], 1)
        self.assertLess(score["overall_score"], 100)

    def test_staffing_gap_is_counted(self) -> None:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_demand(self.cycle_id, self.start, self.day_shift, POSITION, 2)
        self._replace_schedule(self._balanced_week())
        score = self._score()
        self.assertGreaterEqual(score["staffing_gap_count"], 1)
        self.assertLess(score["coverage_score"], 100)

    def test_backup_overuse_lowers_score(self) -> None:
        rows = [
            Assignment(
                date=self.start + timedelta(days=offset),
                employee_id=self.e1,
                shift_id=self.day_shift,
                position_name=POSITION,
                is_backup=True,
            )
            for offset in range(5)
        ]
        self._replace_schedule(rows)
        score = self._score()
        self.assertEqual(score["backup_usage_count"], 5)
        self.assertLess(score["overall_score"], 100)
        self.assertEqual(score["backup_usage_by_employee"][0]["backup_count"], 5)

    def test_night_shift_unfairness_is_counted(self) -> None:
        rows = self._balanced_week()
        rows.extend(
            Assignment(
                date=self.start + timedelta(days=offset),
                employee_id=self.e1,
                shift_id=self.night_shift,
                position_name=POSITION,
            )
            for offset in range(3)
        )
        self._replace_schedule(rows)
        score = self._score()
        self.assertEqual(score["night_shift_fairness_gap"], 3)
        self.assertLess(score["overall_score"], 100)

    def test_weekend_unfairness_is_counted(self) -> None:
        rows = [
            Assignment(date=self.start + timedelta(days=offset), employee_id=self.e1, shift_id=self.day_shift, position_name=POSITION)
            for offset in range(7)
        ]
        self._replace_schedule(rows)
        score = self._score()
        self.assertEqual(score["weekend_fairness_gap"], 2)
        self.assertLess(score["overall_score"], 100)

    def test_short_term_shift_switch_is_explained_separately(self) -> None:
        rows = [
            Assignment(date=self.start, employee_id=self.e1, shift_id=self.day_shift, position_name=POSITION),
            Assignment(date=self.start + timedelta(days=1), employee_id=self.e1, shift_id=self.night_shift, position_name=POSITION),
        ]
        self._replace_schedule(rows)
        score = self._score()

        self.assertEqual(score["shift_continuity_switch_count"], 1)
        self.assertEqual(score["metrics"]["shift_continuity_switches"][0]["complete_rest_days"], 0)
        self.assertTrue(any(item["component"] == "shift_continuity" for item in score["score_breakdown"]))

    def test_scorecard_keeps_the_rule_explanation_frozen_at_generation_time(self) -> None:
        self._replace_schedule(self._balanced_week())
        service = ScheduleService(self.db)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            data = service._load_input(repo, self.cycle_id)
            frozen_template = dict(data.rule_template)
            frozen_template["risk_note"] = "请以排班规则页当前已保存值为准。"
            repo.replace_schedule_run_config(
                self.cycle_id,
                frozen_template,
                service._rule_snapshot(data.rules),
            )

        RuleService(self.db).apply_template("coverage_first")
        score = service.scorecard(self.cycle_id)

        self.assertEqual(score["rule_template"]["template_id"], "custom")
        self.assertEqual(
            score["rule_template"]["risk_note"],
            "本次评分按生成班表时保存的自定义规则计算。",
        )

        version = service.create_version_from_current(self.cycle_id, action="manual_save")
        with self.db.session() as conn:
            conn.execute(
                "UPDATE schedule_version SET rule_template_json = ?, score_snapshot_json = ? WHERE version_id = ?",
                (
                    json.dumps(frozen_template, ensure_ascii=False),
                    json.dumps({**score, "rule_template": frozen_template}, ensure_ascii=False),
                    version["version_id"],
                ),
            )
        listed_version = next(item for item in service.list_versions(self.cycle_id) if item["version_id"] == version["version_id"])
        self.assertEqual(
            listed_version["rule_template"]["risk_note"],
            "本次评分按生成班表时保存的自定义规则计算。",
        )
        self.assertEqual(
            listed_version["score_snapshot"]["rule_template"]["risk_note"],
            "本次评分按生成班表时保存的自定义规则计算。",
        )


if __name__ == "__main__":
    unittest.main()
