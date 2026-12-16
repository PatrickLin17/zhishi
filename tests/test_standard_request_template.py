from __future__ import annotations

import tempfile
import unittest
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.importers.standard_request_template import (
    BASE_REQUEST_OPTIONS,
    HEADER_ROW,
    LEAVE_OPTIONS,
    METADATA_SHEET_NAME,
    OPTIONS_SHEET_NAME,
    REQUEST_SHEET_NAME,
    WITHDRAW_OPTION,
)
from local_scheduler.models import Request
from local_scheduler.repositories import ScheduleRepository
from local_scheduler.services.cycle_service import CycleService
from local_scheduler.services.schedule_service import ScheduleService
from local_scheduler.solver import Scheduler


ONLINE = "在线"
HOTLINE = "热线"


class StandardRequestTemplateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "scheduler.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.start = date(2026, 9, 1)
        self.end = self.start + timedelta(days=15)
        self.cycle_id = CycleService(self.db).create_cycle("个人需求往返", self.start, self.end)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(ONLINE, default_minimum_staff=0)
            repo.upsert_position(HOTLINE, default_minimum_staff=0)
            self.online_early = repo.upsert_shift(
                {"shift_code": "ON-E", "name": "在线早班", "start_time": "08:00", "end_time": "17:00", "position_name": ONLINE}
            )
            self.online_late = repo.upsert_shift(
                {"shift_code": "ON-L", "name": "在线晚班", "start_time": "14:00", "end_time": "23:00", "position_name": ONLINE}
            )
            self.hotline_day = repo.upsert_shift(
                {"shift_code": "HL-D", "name": "热线白班", "start_time": "09:00", "end_time": "18:00", "position_name": HOTLINE}
            )
            self.alice = repo.upsert_employee(
                {"employee_code": "E001", "name": "张一", "alias": "小一", "primary_position": ONLINE, "status": "active"}
            )
            self.bob = repo.upsert_employee(
                {"employee_code": "E002", "name": "李二", "alias": "小二", "primary_position": HOTLINE, "status": "active"}
            )
            self.blank = repo.upsert_employee(
                {"employee_code": "E003", "name": "王三", "alias": "小三", "primary_position": HOTLINE, "status": "active"}
            )
            only_day = self.start + timedelta(days=14)
            repo.upsert_demand(self.cycle_id, only_day, self.online_early, ONLINE, 1)
            repo.upsert_demand(self.cycle_id, only_day, self.online_late, ONLINE, 1)
        self.client = TestClient(
            create_app(self.db_path, token="request-template"),
            headers={"x-scheduler-token": "request-template"},
        )

    def tearDown(self) -> None:
        self.client.close()
        self.tmp.cleanup()

    def _export(self, name: str, scope: list[str]) -> Path:
        path = self.root / name
        response = self.client.post(
            "/exports/request_template",
            json={"cycle_id": self.cycle_id, "path": str(path), "position_scope": scope},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return path

    def _fill(self, path: Path, values: dict[tuple[str, date], str], remarks: dict[str, str] | None = None) -> None:
        workbook = load_workbook(path)
        sheet = workbook[REQUEST_SHEET_NAME]
        date_columns = {}
        for column in range(6, sheet.max_column):
            value = sheet.cell(HEADER_ROW, column).value
            if isinstance(value, datetime):
                value = value.date()
            if isinstance(value, date):
                date_columns[value] = column
        rows_by_code = {
            str(sheet.cell(row, 2).value or ""): row
            for row in range(5, sheet.max_row + 1)
            if sheet.cell(row, 2).value
        }
        for (employee_code, request_date), value in values.items():
            sheet.cell(rows_by_code[employee_code], date_columns[request_date], value)
        for employee_code, remark in (remarks or {}).items():
            sheet.cell(rows_by_code[employee_code], sheet.max_column, remark)
        workbook.save(path)

    def _validate(self, path: Path, scope: list[str]) -> dict:
        response = self.client.post(
            "/imports/requests/validate",
            json={"cycle_id": self.cycle_id, "path": str(path), "position_scope": scope},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _commit(self, report: dict, scope: list[str]) -> dict:
        response = self.client.post(
            "/imports/requests/commit",
            json={"cycle_id": self.cycle_id, "rows": report["rows"], "position_scope": scope},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _request_rows(self) -> list[dict]:
        with self.db.session() as conn:
            return [dict(row) for row in ScheduleRepository(conn).list_request_rows(self.cycle_id)]

    def test_protected_versioned_template_round_trip_covers_all_request_semantics(self) -> None:
        path = self._export("all_positions.xlsx", [ONLINE, HOTLINE])
        workbook = load_workbook(path)
        sheet = workbook[REQUEST_SHEET_NAME]
        self.assertTrue(sheet.protection.sheet)
        self.assertFalse(sheet.protection.selectUnlockedCells)
        self.assertTrue(sheet.protection.selectLockedCells)
        selection = next(item for item in sheet.sheet_view.selection if item.pane == "bottomRight")
        self.assertEqual((selection.activeCell, selection.sqref), ("F5", "F5"))
        self.assertTrue(sheet.column_dimensions["A"].hidden)
        self.assertEqual(workbook[METADATA_SHEET_NAME].sheet_state, "veryHidden")
        self.assertEqual(workbook[OPTIONS_SHEET_NAME].sheet_state, "veryHidden")
        self.assertIsInstance(sheet.cell(HEADER_ROW, 6).value, (date, datetime))
        self.assertTrue(sheet.cell(5, 1).protection.locked)
        self.assertFalse(sheet.cell(5, 6).protection.locked)
        for row in range(5, sheet.max_row + 1):
            for column in range(1, sheet.max_column + 1):
                self.assertEqual(sheet.cell(row, column).protection.locked, column <= 5)
        self.assertTrue(all(cell.protection.locked for cell in sheet[HEADER_ROW]))
        option_values = {
            str(cell.value)
            for row in workbook[OPTIONS_SHEET_NAME].iter_rows()
            for cell in row
            if cell.value
        }
        self.assertIn("在线早班", option_values)
        self.assertIn("热线白班", option_values)
        self.assertNotIn("只能：在线早班", option_values)
        self.assertTrue(set(BASE_REQUEST_OPTIONS).issubset(option_values))
        workbook.close()

        values: dict[tuple[str, date], str] = {}
        values.update(
            {
                ("E001", self.start): "年假",
                ("E001", self.start + timedelta(days=1)): "其他假期",
                ("E001", self.start + timedelta(days=2)): "休息",
                ("E001", self.start + timedelta(days=3)): "在线晚班",
                ("E001", self.start + timedelta(days=4)): "在线早班",
            }
        )
        values.update(
            {
                ("E002", self.start): "上班",
                ("E002", self.start + timedelta(days=1)): "热线白班",
                ("E002", self.start + timedelta(days=2)): "其他假期",
            }
        )
        self._fill(path, values, {"E001": "优先连续休息"})
        report = self._validate(path, [ONLINE, HOTLINE])
        self.assertTrue(report["ready"], report)
        self.assertEqual(report["impact_summary"]["added"], len(values) + 1)
        self.assertEqual(
            report["impact_summary"]["request_status_summary"],
            {"has_request": 2, "no_request": 1, "unrecognized": 0, "total": 3},
        )
        request_types = {row["request_type"] for row in report["rows"]}
        self.assertTrue({"leave", "rest_prefer", "prefer", "must_work", "note"}.issubset(request_types))
        result = self._commit(report, [ONLINE, HOTLINE])
        self.assertEqual(result["imported"], len(values) + 1)
        rows = self._request_rows()
        self.assertEqual({row["leave_type"] for row in rows if row["request_type"] == "leave"}, {"年假", "其他假期"})
        self.assertFalse(any(int(row["employee_id"]) == self.blank for row in rows))

        service = ScheduleService(self.db)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            scope = service.position_scope_snapshot(repo, [ONLINE])
            data = service._scope_input(service._load_input(repo, self.cycle_id), scope)
        plan = Scheduler()._prepare_candidate_plan(data, allow_backup=False)
        preferred_day = self.start + timedelta(days=3)
        alice_candidates = {
            shift_id
            for employee_id, day, shift_id, _position in plan.eligible_keys
            if employee_id == self.alice and day == preferred_day
        }
        self.assertEqual(alice_candidates, {self.online_early, self.online_late})

    def test_new_exports_refresh_shift_dropdown_options_for_each_position(self) -> None:
        def options_for_first_employee(path: Path) -> list[str]:
            workbook = load_workbook(path)
            try:
                sheet = workbook[REQUEST_SHEET_NAME]
                validation = next(item for item in sheet.data_validations.dataValidation if "F5" in item)
                defined_name = workbook.defined_names[validation.formula1.removeprefix("=")]
                values = []
                for sheet_name, cell_range in defined_name.destinations:
                    values.extend(cell.value for row in workbook[sheet_name][cell_range] for cell in row)
                return values
            finally:
                workbook.close()

        original = self._export("original_options.xlsx", [ONLINE])
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            added_shift = repo.upsert_shift({"shift_code": "ON-NEW", "name": "在线新增班", "position_name": ONLINE})
            repo.upsert_shift({"shift_code": "ON-OFF", "name": "在线停用班", "position_name": ONLINE, "is_work_shift": False})

        current = self._export("current_options.xlsx", [ONLINE])
        options = options_for_first_employee(current)
        self.assertIn("在线新增班", options)
        self.assertNotIn("在线停用班", options)
        self.assertNotIn("热线白班", options)
        self.assertNotIn("在线新增班", options_for_first_employee(original))
        self._fill(current, {("E001", self.start): "在线新增班"})
        report = self._validate(current, [ONLINE])
        self.assertTrue(report["ready"], report)
        self.assertEqual(report["rows"][0]["target_shift_id"], added_shift)
        self._commit(report, [ONLINE])

        with self.db.session() as conn:
            conn.execute("UPDATE shift SET is_work_shift = 0 WHERE id = ?", (added_shift,))
        disabled = self._export("disabled_options.xlsx", [ONLINE])
        self.assertNotIn("在线新增班", options_for_first_employee(disabled))
        with self.db.session() as conn:
            conn.execute("UPDATE shift SET is_work_shift = 1 WHERE id = ?", (added_shift,))
        enabled = self._export("enabled_options.xlsx", [ONLINE])
        self.assertIn("在线新增班", options_for_first_employee(enabled))

    def test_partial_position_import_blank_cells_and_explicit_withdrawal_preserve_other_requests(self) -> None:
        online_path = self._export("online.xlsx", [ONLINE])
        self._fill(online_path, {("E001", self.start): "休息"})
        online_report = self._validate(online_path, [ONLINE])
        self._commit(online_report, [ONLINE])

        hotline_path = self._export("hotline.xlsx", [HOTLINE])
        self._fill(hotline_path, {("E002", self.start + timedelta(days=1)): "其他假期"})
        hotline_report = self._validate(hotline_path, [HOTLINE])
        self._commit(hotline_report, [HOTLINE])

        revision = self._export("online_revision.xlsx", [ONLINE])
        self._fill(revision, {("E001", self.start + timedelta(days=2)): "在线早班"})
        revision_report = self._validate(revision, [ONLINE])
        self.assertEqual(revision_report["impact_summary"]["added"], 1)
        self._commit(revision_report, [ONLINE])
        rows = self._request_rows()
        keys = {(int(row["employee_id"]), row["request_date"], row["request_type"]) for row in rows}
        self.assertIn((self.alice, self.start.isoformat(), "rest_prefer"), keys)
        self.assertIn((self.alice, (self.start + timedelta(days=2)).isoformat(), "prefer"), keys)
        self.assertIn((self.bob, (self.start + timedelta(days=1)).isoformat(), "leave"), keys)

        blank = self._export("online_blank.xlsx", [ONLINE])
        blank_report = self._validate(blank, [ONLINE])
        self.assertEqual(blank_report["impact_summary"]["withdrawn"], 0)
        rows = self._request_rows()
        keys = {(int(row["employee_id"]), row["request_date"], row["request_type"]) for row in rows}
        self.assertIn((self.alice, self.start.isoformat(), "rest_prefer"), keys)
        self.assertTrue(any(row["decision_status"] != "cancelled" for row in rows if int(row["employee_id"]) == self.alice and row["request_date"] == self.start.isoformat()))
        self.assertIn((self.alice, (self.start + timedelta(days=2)).isoformat(), "prefer"), keys)
        self.assertIn((self.bob, (self.start + timedelta(days=1)).isoformat(), "leave"), keys)

    def test_confirmed_hard_request_applies_while_ordinary_request_waits_for_a_decision(self) -> None:
        with self.db.session() as conn:
            version = ScheduleRepository(conn).create_schedule_version(
                self.cycle_id,
                "工作版本 1",
                "baseline",
                None,
                {},
                {},
                {},
                [],
                [],
            )
        version_id = int(version["version_id"])
        empty_workflow = self.client.get(f"/requests/{self.cycle_id}/workflow").json()
        self.assertEqual(empty_workflow["summary"], {"must_follow": 0, "pending_decision": 0, "total": 0})
        self.assertEqual(empty_workflow["items"], [])

        hard_path = self._export("decision_flow_hard.xlsx", [ONLINE])
        self._fill(
            hard_path,
            {("E001", self.start): "年假"},
        )
        report = self._validate(hard_path, [ONLINE])
        self.assertTrue(report["ready"], report)
        self._commit(report, [ONLINE])
        hard_only_workflow = self.client.get(f"/requests/{self.cycle_id}/workflow").json()
        self.assertEqual(hard_only_workflow["summary"]["must_follow"], 1)
        self.assertEqual(hard_only_workflow["summary"]["pending_decision"], 0)

        ordinary_path = self._export("decision_flow_ordinary.xlsx", [ONLINE])
        self._fill(
            ordinary_path,
            {("E001", self.start + timedelta(days=1)): "在线晚班"},
        )
        report = self._validate(ordinary_path, [ONLINE])
        self.assertTrue(report["ready"], report)
        self._commit(report, [ONLINE])

        items_response = self.client.get(f"/requests/{self.cycle_id}/workflow")
        self.assertEqual(items_response.status_code, 200, items_response.text)
        workflow = items_response.json()
        self.assertEqual(workflow["summary"]["must_follow"], 1)
        self.assertEqual(workflow["summary"]["pending_decision"], 1)
        items = workflow["items"]
        hard = next(item for item in items if item["request_date"] == self.start.isoformat())
        ordinary = next(item for item in items if item["request_date"] == (self.start + timedelta(days=1)).isoformat())
        self.assertEqual(hard["requirement_level_label"], "必须遵守")
        self.assertTrue(hard["applies_to_scheduling"])
        self.assertEqual(hard["request_content"], "年假")
        self.assertEqual(ordinary["requirement_level_label"], "希望尽量满足")
        self.assertEqual(ordinary["decision_status_label"], "待决定")
        self.assertFalse(ordinary["applies_to_scheduling"])
        self.assertEqual(ordinary["audit_summary"]["bound_version_id"], version_id)

        with self.db.session() as conn:
            active_types = {request.request_type for request in ScheduleRepository(conn).list_requests(self.cycle_id)}
            schedule_rows = ScheduleRepository(conn).list_schedule_rows(self.cycle_id)
        self.assertIn("leave", active_types)
        self.assertNotIn("prefer", active_types)
        self.assertEqual(schedule_rows, [])

        adopted_response = self.client.patch(
            f"/requests/{self.cycle_id}/{ordinary['request_id']}/decision",
            json={"decision": "已纳入排班", "write_guard": ordinary["write_guard"]},
        )
        self.assertEqual(adopted_response.status_code, 200, adopted_response.text)
        adopted = adopted_response.json()
        self.assertTrue(adopted["applies_to_scheduling"])
        with self.db.session() as conn:
            self.assertIn("prefer", {request.request_type for request in ScheduleRepository(conn).list_requests(self.cycle_id)})

        undo_response = self.client.patch(
            f"/requests/{self.cycle_id}/{ordinary['request_id']}/decision",
            json={"decision": "待决定", "write_guard": adopted["write_guard"]},
        )
        self.assertEqual(undo_response.status_code, 200, undo_response.text)
        self.assertEqual(undo_response.json()["decision_status_label"], "待决定")
        adopted_response = self.client.patch(
            f"/requests/{self.cycle_id}/{ordinary['request_id']}/decision",
            json={"decision": "已纳入排班", "write_guard": undo_response.json()["write_guard"]},
        )
        self.assertEqual(adopted_response.status_code, 200, adopted_response.text)
        adopted = adopted_response.json()

        stale_response = self.client.patch(
            f"/requests/{self.cycle_id}/{ordinary['request_id']}/decision",
            json={"decision": "暂不采用", "write_guard": ordinary["write_guard"]},
        )
        self.assertEqual(stale_response.status_code, 409, stale_response.text)

        rejected_response = self.client.patch(
            f"/requests/{self.cycle_id}/{ordinary['request_id']}/decision",
            json={"decision": "暂不采用", "write_guard": adopted["write_guard"]},
        )
        self.assertEqual(rejected_response.status_code, 200, rejected_response.text)
        rejected = rejected_response.json()
        self.assertFalse(rejected["applies_to_scheduling"])
        cancelled_response = self.client.patch(
            f"/requests/{self.cycle_id}/{ordinary['request_id']}/decision",
            json={"decision": "已取消", "write_guard": rejected["write_guard"]},
        )
        self.assertEqual(cancelled_response.status_code, 200, cancelled_response.text)
        self.assertEqual(cancelled_response.json()["decision_status_label"], "已取消")

        history_response = self.client.get(
            f"/requests/{self.cycle_id}/{ordinary['request_id']}/history"
        )
        self.assertEqual(history_response.status_code, 200, history_response.text)
        history = history_response.json()
        self.assertGreaterEqual(len(history), 4)
        self.assertTrue(any(item["before"] and item["after"] for item in history))
        self.assertTrue(all(item["bound_version_id"] == version_id for item in history))
        self.assertFalse(any("operator" in str(item).lower() for item in history))

    def test_modification_resets_an_adopted_wish_and_duplicate_import_keeps_it_unchanged(self) -> None:
        initial = self._export("initial_wish.xlsx", [ONLINE])
        self._fill(initial, {("E001", self.start): "在线早班"})
        self._commit(self._validate(initial, [ONLINE]), [ONLINE])
        item = self.client.get(f"/requests/{self.cycle_id}/workflow").json()["items"][0]
        adopted = self.client.patch(
            f"/requests/{self.cycle_id}/{item['request_id']}/decision",
            json={"decision": "已纳入排班", "write_guard": item["write_guard"]},
        ).json()
        self.assertEqual(adopted["decision_status_label"], "已纳入排班")

        revision = self._export("modified_wish.xlsx", [ONLINE])
        self._fill(revision, {("E001", self.start): "在线晚班"})
        revision_report = self._validate(revision, [ONLINE])
        self.assertEqual(revision_report["impact_summary"]["modified"], 1)
        self._commit(revision_report, [ONLINE])
        modified = self.client.get(f"/requests/{self.cycle_id}/workflow").json()["items"][0]
        self.assertEqual(modified["decision_status_label"], "待决定")
        self.assertEqual(modified["request_content"], "在线晚班")

        duplicate = self._export("duplicate_wish.xlsx", [ONLINE])
        self._fill(duplicate, {("E001", self.start): "在线晚班"})
        duplicate_report = self._validate(duplicate, [ONLINE])
        self.assertEqual(duplicate_report["impact_summary"]["unchanged"], 1)
        duplicate_result = self._commit(duplicate_report, [ONLINE])
        self.assertEqual(duplicate_result["imported"], 0)
        after_duplicate = self.client.get(f"/requests/{self.cycle_id}/workflow").json()["items"][0]
        self.assertEqual(after_duplicate["write_guard"], modified["write_guard"])

    def test_commit_rejects_a_stale_request_cell_preview(self) -> None:
        path = self._export("stale.xlsx", [ONLINE])
        self._fill(path, {("E001", self.start): "休息"})
        report = self._validate(path, [ONLINE])
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.add_requests(
                self.cycle_id,
                [Request(self.alice, self.start, "must_work", raw_value="上班", source="manual")],
            )
        response = self.client.post(
            "/imports/requests/commit",
            json={"cycle_id": self.cycle_id, "rows": report["rows"], "position_scope": [ONLINE]},
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("已变化", response.text)
        rows = self._request_rows()
        self.assertTrue(any(row["request_type"] == "must_work" for row in rows))

    def test_unknown_option_identity_native_date_and_version_changes_need_handling(self) -> None:
        path = self._export("invalid.xlsx", [ONLINE])
        workbook = load_workbook(path)
        workbook[REQUEST_SHEET_NAME].cell(5, 6, "自定义休息")
        workbook.save(path)
        unknown = self._validate(path, [ONLINE])
        self.assertFalse(unknown["ready"])
        self.assertTrue(unknown["invalid_cells"])
        self.assertEqual(unknown["impact_summary"]["request_status_summary"]["unrecognized"], 1)

        path = self._export("identity.xlsx", [ONLINE])
        workbook = load_workbook(path)
        workbook[REQUEST_SHEET_NAME].cell(5, 3, "被改姓名")
        workbook.save(path)
        identity = self._validate(path, [ONLINE])
        self.assertFalse(identity["ready"])
        self.assertTrue(any("身份列" in item["message"] for item in identity["invalid_cells"]))

        path = self._export("date.xlsx", [ONLINE])
        workbook = load_workbook(path)
        workbook[REQUEST_SHEET_NAME].cell(HEADER_ROW, 6, self.start.isoformat())
        workbook.save(path)
        invalid_date = self._validate(path, [ONLINE])
        self.assertFalse(invalid_date["ready"])
        self.assertTrue(invalid_date["invalid_dates"])

        path = self._export("version.xlsx", [ONLINE])
        workbook = load_workbook(path)
        workbook[METADATA_SHEET_NAME].cell(2, 2, "0.9")
        workbook.save(path)
        invalid_version = self._validate(path, [ONLINE])
        self.assertFalse(invalid_version["ready"])
        self.assertTrue(any("模板版本" in item["message"] for item in invalid_version["invalid_cells"]))


class RequestWorkflowMigrationTest(unittest.TestCase):
    def test_old_requests_keep_their_previous_effect_and_gain_automatic_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE schedule_cycle (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(name, start_date, end_date)
                );
                INSERT INTO schedule_cycle(id, name, start_date, end_date)
                VALUES(1, '旧周期', '2026-09-01', '2026-09-30');
                CREATE TABLE schedule_request (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cycle_id INTEGER NOT NULL,
                    employee_id INTEGER,
                    request_date TEXT NOT NULL,
                    request_type TEXT NOT NULL,
                    target_shift_id INTEGER,
                    target_shift_name TEXT NOT NULL DEFAULT '',
                    raw_value TEXT NOT NULL DEFAULT '',
                    remarks TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'manual',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                INSERT INTO schedule_request(cycle_id, request_date, request_type, source)
                VALUES(1, '2026-09-01', 'prefer', 'standard_request_template');
                INSERT INTO schedule_request(cycle_id, request_date, request_type, source)
                VALUES(1, '2026-09-02', 'unavailable', 'standard_request_template');
                """
            )
            conn.commit()
            conn.close()

            Database(db_path).initialize()
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT decision_status, revision, updated_at FROM schedule_request ORDER BY id"
            ).fetchall()
            self.assertEqual([row["decision_status"] for row in rows], ["adopted", "applied"])
            self.assertTrue(all(int(row["revision"]) == 1 and row["updated_at"] for row in rows))
            events = conn.execute(
                "SELECT action, before_json, after_json FROM schedule_request_event ORDER BY event_id"
            ).fetchall()
            self.assertEqual([row["action"] for row in events], ["migrated", "migrated"])
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(schedule_request_event)").fetchall()
            }
            self.assertFalse({"submitter", "handler", "approver", "owner"} & columns)
            conn.close()


if __name__ == "__main__":
    unittest.main()
