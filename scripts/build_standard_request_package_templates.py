from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Protection
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from local_scheduler.importers.standard_request_template import (
    BASE_REQUEST_OPTIONS,
    METADATA_SHEET_NAME,
    OPTIONS_SHEET_NAME,
    REQUEST_SHEET_NAME,
    STANDARD_REQUEST_TEMPLATE_FORMAT,
    STANDARD_REQUEST_TEMPLATE_KIND,
    STANDARD_REQUEST_TEMPLATE_VERSION,
)


IDENTITY_HEADERS = ("员工ID", "工号", "姓名", "花名", "主岗")


def dates_between(start: str, end: str) -> list[date]:
    first = date.fromisoformat(start)
    last = date.fromisoformat(end)
    return [first + timedelta(days=index) for index in range((last - first).days + 1)]


def write_template(output: Path, spec: dict, scenario: dict) -> None:
    current = next(item for item in scenario["cycles"] if item["key"] == "current")
    days = dates_between(current["start"], current["end"])
    scope = list((scenario.get("run") or {}).get("position_scope") or ["在线"])
    all_shifts = spec["common"]["shifts"]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = REQUEST_SHEET_NAME
    metadata = workbook.create_sheet(METADATA_SHEET_NAME)
    options_sheet = workbook.create_sheet(OPTIONS_SHEET_NAME)

    last_column = len(IDENTITY_HEADERS) + len(days) + 1
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_column)
    sheet.cell(1, 1, f"{current['name']} 个人需求收集表")
    sheet.cell(1, 1).font = Font(bold=True, color="FFFFFF", size=14)
    sheet.cell(1, 1).fill = PatternFill("solid", fgColor="1F4E78")
    sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=last_column)
    sheet.cell(2, 1, f"岗位：{'、'.join(scope)}；日期格只填写下拉选项，班次名表示想上该班次。")
    for column, label in enumerate(IDENTITY_HEADERS, start=1):
        cell = sheet.cell(4, column, label)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="D9EAF7")
    for offset, day in enumerate(days, start=len(IDENTITY_HEADERS) + 1):
        cell = sheet.cell(4, offset, day)
        cell.number_format = "m月d日"
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    remark_column = len(IDENTITY_HEADERS) + len(days) + 1
    sheet.cell(4, remark_column, "备注")
    sheet.cell(4, remark_column).font = Font(bold=True)
    sheet.cell(4, remark_column).fill = PatternFill("solid", fgColor="FFF2CC")

    employees = spec["common"]["employees"]
    request_rows = {(item["employee"], item["date"]): item["value"] for item in scenario.get("requests") or []}
    for row_number, employee in enumerate(employees, start=5):
        values = [row_number - 4, employee["code"], employee["name"], employee.get("alias", ""), employee["position"]]
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row_number, column, value)
            cell.fill = PatternFill("solid", fgColor="D9EAF7")
        for index, day in enumerate(days):
            cell = sheet.cell(row_number, len(IDENTITY_HEADERS) + 1 + index)
            cell.fill = PatternFill("solid", fgColor="FFF2CC")
            cell.protection = Protection(locked=False)
            positions = {employee["position"], employee.get("backup1", ""), employee.get("backup2", ""), employee.get("backup3", "")}
            shift_names = [item["name"] for item in all_shifts if not item.get("position") or item.get("position") in positions]
            employee_options = [*BASE_REQUEST_OPTIONS, *dict.fromkeys(shift_names)]
            option_column = row_number - 4
            for option_index, value in enumerate(employee_options, start=1):
                options_sheet.cell(option_index, option_column, value)
            validation = DataValidation(
                type="list",
                formula1=f"'{OPTIONS_SHEET_NAME}'!${chr(64 + option_column)}$1:${chr(64 + option_column)}${len(employee_options)}",
                allow_blank=True,
            )
            sheet.add_data_validation(validation)
            validation.add(cell)
            cell.value = request_rows.get((employee["code"], day.isoformat()))
        sheet.cell(row_number, remark_column).protection = Protection(locked=False)
    sheet.column_dimensions["A"].hidden = True
    sheet.freeze_panes = "F5"
    sheet.protection.sheet = True
    sheet.protection.password = "scheduler"
    sheet.protection.selectLockedCells = False
    sheet.protection.selectUnlockedCells = True
    sheet.sheet_view.showGridLines = False
    for column in range(1, last_column + 1):
        sheet.column_dimensions[chr(64 + column) if column <= 26 else "A"].width = 14
    sheet.column_dimensions["A"].width = 10
    sheet.column_dimensions["B"].width = 14
    sheet.column_dimensions["C"].width = 14
    sheet.column_dimensions["D"].width = 12
    sheet.column_dimensions["E"].width = 16

    metadata_rows = [
        ("template_kind", STANDARD_REQUEST_TEMPLATE_KIND),
        ("template_format", STANDARD_REQUEST_TEMPLATE_FORMAT),
        ("template_version", STANDARD_REQUEST_TEMPLATE_VERSION),
        ("profile_id", 1),
        ("cycle_id", 1),
        ("cycle_start", datetime.fromisoformat(current["start"])),
        ("cycle_end", datetime.fromisoformat(current["end"])),
        ("position_scope", json.dumps(scope, ensure_ascii=False)),
    ]
    for row, (key, value) in enumerate(metadata_rows, start=1):
        metadata.cell(row, 1, key)
        metadata.cell(row, 2, value)
    metadata.sheet_state = "veryHidden"
    options_sheet.sheet_state = "veryHidden"
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--spec", type=Path, default=Path("scripts/manual_schedule_test_package_spec.json"))
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    for scenario in spec["scenarios"]:
        if not scenario.get("requests"):
            raise SystemExit(f"场景 {scenario['id']} 缺少员工需求样例")
        output = args.package / scenario["folder"] / f"04-个人需求-场景{scenario['id']}专用.xlsx"
        write_template(output, spec, scenario)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
