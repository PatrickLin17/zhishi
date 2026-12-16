from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.workbook.defined_name import DefinedName

from local_scheduler.db import Database
from local_scheduler.importers.standard_request_template import (
    EMPLOYEE_START_ROW,
    HEADER_ROW,
    IDENTITY_HEADERS,
    METADATA_SHEET_NAME,
    OPTIONS_SHEET_NAME,
    REMARK_HEADER,
    REQUEST_SHEET_NAME,
    STANDARD_REQUEST_TEMPLATE_KIND,
    STANDARD_REQUEST_TEMPLATE_VERSION,
)
from local_scheduler.repositories import ExcelTemplateRepository, ScheduleRepository

from .excel_export_values import (
    LOCK_MARKER,
    _clean_color_hex,
    _font_color_for_fill,
    _duty_date_labels,
    _strip_lock_marker,
    _fallback_shift_color,
)


class ExcelReportExportMixin:
    def export_final_schedule(
        self,
        cycle_id: int,
        path: Path | str,
        formats: Iterable[str] | None = None,
        version_id: int | None = None,
    ) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        selected = set(formats or {"detail", "date_employee", "employee_date", "change_log"})
        if "all" in selected:
            selected = {"detail", "date_employee", "employee_date", "change_log"}
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            rows = self._schedule_rows(repo, cycle_id, version_id)
            changes = [dict(row) for row in repo.list_change_log_rows(cycle_id, version_id if version_id else None)]
            shift_colors = self._shift_colors(repo)
            with pd.ExcelWriter(path, engine="openpyxl") as writer:
                if "detail" in selected:
                    self._detail_frame(rows).to_excel(writer, sheet_name="最终班表-明细", index=False)
                if "date_employee" in selected:
                    self._matrix_frame(repo, cycle_id, "date", version_id).to_excel(writer, sheet_name="最终班表-日期x员工", index=False)
                if "employee_date" in selected:
                    self._matrix_frame(repo, cycle_id, "employee", version_id).to_excel(writer, sheet_name="最终班表-员工x日期", index=False)
                if "change_log" in selected:
                    self._change_log_frame(changes).to_excel(writer, sheet_name="变更日志", index=False)
                if "detail" in selected:
                    self._style_frame_shift_columns(writer.sheets["最终班表-明细"], shift_colors, {"班次"})
                if "date_employee" in selected:
                    self._style_matrix_sheet(writer.sheets["最终班表-日期x员工"], shift_colors)
                if "employee_date" in selected:
                    self._style_matrix_sheet(writer.sheets["最终班表-员工x日期"], shift_colors)
                if "change_log" in selected:
                    self._style_frame_shift_columns(writer.sheets["变更日志"], shift_colors, {"原班次", "新班次"})
        return path

    def export_conflict_report(self, cycle_id: int, path: Path | str, version_id: int | None = None) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            if version_id:
                version = repo.get_schedule_version(cycle_id, version_id)
                if not version:
                    raise ValueError("找不到指定班表版本。")
                rows = list(version.get("conflict_snapshot") or [])
            else:
                rows = [dict(row) for row in repo.list_conflict_rows(cycle_id)]
        with pd.ExcelWriter(path, engine="openpyxl") as writer:
            self._conflict_frame(rows).to_excel(writer, sheet_name="冲突报告", index=False)
        return path

    def export_employee_template(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        columns = [
            "工号",
            "姓名",
            "花名",
            "主岗位",
            "Backup岗位1",
            "Backup岗位2",
            "Backup岗位3",
            "入职日期",
            "离职日期",
            "备注",
        ]
        rows = [
            {
                "工号": "E001",
                "姓名": "张三",
                "花名": "三三",
                "主岗位": "客服",
                "Backup岗位1": "",
                "Backup岗位2": "",
                "Backup岗位3": "",
                "入职日期": "",
                "离职日期": "",
                "备注": "",
            }
        ]
        with pd.ExcelWriter(path, engine="openpyxl") as writer:
            pd.DataFrame(rows, columns=columns).to_excel(writer, sheet_name="人员模板", index=False)
            self._autosize_sheet(writer.sheets["人员模板"])
        return path

    def export_schedule_bundle(self, cycle_id: int, path: Path | str, version_id: int | None = None) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        from local_scheduler.services.schedule_service import ScheduleService

        if version_id is None:
            ScheduleService(self.db).refresh_fairness_ledger(cycle_id)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            rows = self._schedule_rows(repo, cycle_id, version_id)
            changes = [dict(row) for row in repo.list_change_log_rows(cycle_id, version_id if version_id else None)]
            if version_id:
                version = repo.get_schedule_version(cycle_id, version_id)
                if not version:
                    raise ValueError("找不到指定班表版本。")
                conflicts = list(version.get("conflict_snapshot") or [])
                fairness_rows = ScheduleService(self.db).version_fairness_snapshot(cycle_id, version_id)
            else:
                conflicts = [dict(row) for row in repo.list_conflict_rows(cycle_id)]
                fairness_rows = [dict(row) for row in repo.list_fairness_ledger_rows(cycle_id)]
            shift_colors = self._shift_colors(repo)
            with pd.ExcelWriter(path, engine="openpyxl") as writer:
                detail = self._detail_frame(rows)
                detail.to_excel(writer, sheet_name="最终班表", index=False)
                detail.to_excel(writer, sheet_name="最终班表-明细", index=False)
                self._matrix_frame(repo, cycle_id, "date", version_id).to_excel(writer, sheet_name="最终班表-日期x员工", index=False)
                self._matrix_frame(repo, cycle_id, "employee", version_id).to_excel(writer, sheet_name="最终班表-员工x日期", index=False)
                self._change_log_frame(changes).to_excel(writer, sheet_name="变更日志", index=False)
                self._conflict_frame(conflicts).to_excel(writer, sheet_name="冲突报告", index=False)
                self._fairness_ledger_frame(fairness_rows).to_excel(writer, sheet_name="公平性统计", index=False)
                if version_id is None:
                    self._request_template_frame(repo, cycle_id).to_excel(writer, sheet_name="需求表模板", index=False)
                for sheet_name in ("最终班表", "最终班表-明细"):
                    self._style_frame_shift_columns(writer.sheets[sheet_name], shift_colors, {"班次"})
                for sheet_name in ("最终班表-日期x员工", "最终班表-员工x日期"):
                    self._style_matrix_sheet(writer.sheets[sheet_name], shift_colors)
                self._style_frame_shift_columns(writer.sheets["变更日志"], shift_colors, {"原班次", "新班次"})
        return path

    def export_fairness_ledger(self, cycle_id: int, path: Path | str, version_id: int | None = None) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        from local_scheduler.services.schedule_service import ScheduleService

        if version_id is not None:
            rows = ScheduleService(self.db).version_fairness_snapshot(cycle_id, version_id)
        else:
            ScheduleService(self.db).refresh_fairness_ledger(cycle_id)
            with self.db.session() as conn:
                rows = [dict(row) for row in ScheduleRepository(conn).list_fairness_ledger_rows(cycle_id)]
        with pd.ExcelWriter(path, engine="openpyxl") as writer:
            self._fairness_ledger_frame(rows).to_excel(writer, sheet_name="公平账本", index=False)
        return path

    def export_attendance_differences(
        self,
        cycle_id: int,
        path: Path | str,
        report: dict | None = None,
    ) -> Path:
        """Export the same read-only attendance-difference contract used by the page."""
        from local_scheduler.services.attendance_service import AttendanceService

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = report or AttendanceService(self.db).differences(cycle_id)
        conclusion = payload["conclusion"]
        selected_employee = next((
            item for item in payload["filter_options"]["employees"]
            if item["employee_id"] == payload["range"]["employee_id"]
        ), None)
        selected_employee_label = (
            f"{selected_employee['employee_name']}（{selected_employee['employee_code']}）"
            if selected_employee else "全部"
        )
        workbook = Workbook()
        summary = workbook.active
        summary.title = "范围结论"
        summary_rows = [
            ("当前结论", conclusion["text"]),
            ("开始日期", payload["range"]["date_from"]),
            ("结束日期", payload["range"]["date_to"]),
            ("员工筛选", selected_employee_label),
            ("岗位筛选", payload["range"]["position_name"] or "全部"),
            (
                "多项差异日期",
                "、".join(f"{item['date']}（{item['count']} 项）" for item in conclusion["concentrated_dates"]) or "无",
            ),
            (
                "多项差异岗位",
                "、".join(
                    f"{item['position_name']}（{item['count']} 项）"
                    for item in conclusion["concentrated_positions"]
                ) or "无",
            ),
        ]
        for row_index, values in enumerate(summary_rows, start=1):
            summary.cell(row_index, 1, values[0])
            summary.cell(row_index, 2, values[1])
        summary.column_dimensions["A"].width = 18
        summary.column_dimensions["B"].width = 54
        for cell in summary["A"]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="D9EAF7")
        summary.freeze_panes = "A1"

        detail = workbook.create_sheet("出勤差异")
        headers = (
            "日期", "原计划员工", "员工工号", "原计划岗位", "原计划班次", "原计划时间",
            "实际情况", "实际发生", "实际到岗员工", "实际员工工号", "实际岗位", "实际班次",
            "缺勤原因", "备注", "来源", "登记时间", "最近修改",
        )
        header_fill = "263D70"
        for column, label in enumerate(headers, start=1):
            cell = detail.cell(1, column, label)
            cell.fill = PatternFill("solid", fgColor=header_fill)
            cell.font = Font(color="FFFFFF", bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for row_index, item in enumerate(payload["rows"], start=2):
            planned = item["original_plan"]
            actual = item["actual"]
            planned_time = self._attendance_planned_time(planned)
            values = (
                item["attendance_date"],
                item["employee"]["employee_name"],
                item["employee"]["employee_code"],
                planned["position_name"],
                planned["shift_name"],
                planned_time,
                item["exception_type_label"],
                actual["summary"],
                actual["employee"]["employee_name"],
                actual["employee"]["employee_code"],
                actual["position_name"],
                actual["shift_name"],
                actual["reason"],
                actual["note"],
                item["source_label"],
                item["recorded_at"],
                item["last_modified_at"],
            )
            for column, value in enumerate(values, start=1):
                detail.cell(row_index, column, value).alignment = Alignment(vertical="top", wrap_text=True)
        detail.freeze_panes = "A2"
        detail.auto_filter.ref = detail.dimensions
        self._autosize_sheet(detail)
        workbook.save(path)
        return path

    @staticmethod
    def _attendance_planned_time(planned: dict) -> str:
        start = str(planned.get("start_time") or "")[:5]
        end = str(planned.get("end_time") or "")[:5]
        if not start and not end:
            return ""
        suffix = "次日" if start and end and end <= start else ""
        return f"{start}-{suffix}{end}"
