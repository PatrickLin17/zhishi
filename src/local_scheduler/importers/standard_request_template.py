from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook

from local_scheduler.importers.request_options import (
    BASE_REQUEST_OPTIONS,
    EMPLOYEE_START_ROW,
    HEADER_ROW,
    IDENTITY_HEADERS,
    LEAVE_OPTIONS,
    METADATA_SHEET_NAME,
    OPTIONS_SHEET_NAME,
    REMARK_HEADER,
    REQUEST_SHEET_NAME,
    STANDARD_REQUEST_TEMPLATE_FORMAT,
    STANDARD_REQUEST_TEMPLATE_KIND,
    STANDARD_REQUEST_TEMPLATE_VERSION,
    WITHDRAW_OPTION,
    request_options_for_shifts,
)


@dataclass
class StandardTemplateIssue:
    category: str
    row_number: int | None
    column: str
    value: str
    message: str
    suggestion: str
    employee_id: int | None = None

    def as_dict(self) -> dict:
        return {
            "row_number": self.row_number,
            "column": self.column,
            "value": self.value,
            "message": self.message,
            "suggestion": self.suggestion,
            "employee_id": self.employee_id,
        }


@dataclass
class ParsedStandardRequestTemplate:
    rows: list[dict] = field(default_factory=list)
    issues: list[StandardTemplateIssue] = field(default_factory=list)
    position_scope: list[str] = field(default_factory=list)
    template_version: str = ""
    employee_row_count: int = 0


def is_standard_request_workbook(path: Path | str) -> bool:
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        if METADATA_SHEET_NAME not in workbook.sheetnames:
            return False
        metadata = _metadata_values(workbook[METADATA_SHEET_NAME])
        return metadata.get("template_kind") == STANDARD_REQUEST_TEMPLATE_KIND
    finally:
        workbook.close()


def standard_request_workbook_metadata(path: Path | str) -> dict[str, object]:
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        if METADATA_SHEET_NAME not in workbook.sheetnames:
            return {}
        return _metadata_values(workbook[METADATA_SHEET_NAME])
    finally:
        workbook.close()


class StandardRequestTemplateParser:
    def parse(
        self,
        path: Path | str,
        context: dict,
        expected_version: str = STANDARD_REQUEST_TEMPLATE_VERSION,
    ) -> ParsedStandardRequestTemplate:
        workbook = load_workbook(path, data_only=False)
        result = ParsedStandardRequestTemplate()
        try:
            if METADATA_SHEET_NAME not in workbook.sheetnames or REQUEST_SHEET_NAME not in workbook.sheetnames:
                result.issues.append(
                    self._issue(
                        "template",
                        None,
                        "模板",
                        "",
                        "这不是软件生成的标准个人需求收集表。",
                        "请重新从当前周期下载标准模板后填写。",
                    )
                )
                return result

            metadata = _metadata_values(workbook[METADATA_SHEET_NAME])
            result.template_version = metadata.get("template_version", "")
            result.position_scope = _json_list(metadata.get("position_scope"))
            self._validate_metadata(metadata, context, expected_version, result)
            self._parse_request_sheet(workbook[REQUEST_SHEET_NAME], context, result)
            return result
        finally:
            workbook.close()

    def _validate_metadata(
        self,
        metadata: dict[str, object],
        context: dict,
        expected_version: str,
        result: ParsedStandardRequestTemplate,
    ) -> None:
        if metadata.get("template_kind") != STANDARD_REQUEST_TEMPLATE_KIND:
            result.issues.append(
                self._issue("template", None, "模板类型", metadata.get("template_kind"), "模板类型不符。", "请重新下载标准模板。")
            )
        if str(metadata.get("template_version") or "") != expected_version:
            result.issues.append(
                self._issue(
                    "template",
                    None,
                    "模板版本",
                    metadata.get("template_version"),
                    "模板版本与当前软件不符。",
                    "请用当前软件重新下载标准模板后再导入。",
                )
            )
        if str(metadata.get("cycle_id") or "") != str(context["cycle_id"]):
            result.issues.append(
                self._issue("template", None, "周期", metadata.get("cycle_id"), "模板所属周期不符。", "请为当前周期重新下载模板。")
            )
        for key, label in (("cycle_start", "周期开始日期"), ("cycle_end", "周期结束日期")):
            actual = _native_date(metadata.get(key))
            expected = date.fromisoformat(str(context[key]))
            if actual != expected:
                result.issues.append(
                    self._issue("date", None, label, metadata.get(key), f"{label}与当前周期不符。", "请重新下载当前周期模板。")
                )
        if result.position_scope != list(context["position_scope"]):
            result.issues.append(
                self._issue(
                    "template",
                    None,
                    "岗位范围",
                    "、".join(result.position_scope),
                    "模板岗位范围与本次导入范围不符。",
                    "请保持原岗位范围，或按新的岗位范围重新下载模板。",
                )
            )

    def _parse_request_sheet(self, sheet, context: dict, result: ParsedStandardRequestTemplate) -> None:
        dates = [date.fromisoformat(item) for item in context["dates"]]
        expected_headers = [*IDENTITY_HEADERS, *dates, REMARK_HEADER]
        for column, expected in enumerate(expected_headers, start=1):
            value = sheet.cell(HEADER_ROW, column).value
            if isinstance(expected, date):
                if _native_date(value) != expected or isinstance(value, str):
                    result.issues.append(
                        self._issue(
                            "date",
                            HEADER_ROW,
                            sheet.cell(HEADER_ROW, column).coordinate,
                            value,
                            "日期列必须保持软件生成的原生日期且不得修改。",
                            "请重新下载模板，不要复制或改写日期表头。",
                        )
                    )
            elif str(value or "").strip() != expected:
                result.issues.append(
                    self._issue(
                        "identity",
                        HEADER_ROW,
                        sheet.cell(HEADER_ROW, column).coordinate,
                        value,
                        f"固定列“{expected}”被修改。",
                        "请重新下载模板并只填写日期格和备注。",
                    )
                )

        employees = {int(item["employee_id"]): item for item in context["employees"]}
        seen_employee_ids: set[int] = set()
        last_column = len(expected_headers)
        for row_number in range(EMPLOYEE_START_ROW, sheet.max_row + 1):
            values = [sheet.cell(row_number, column).value for column in range(1, last_column + 1)]
            if not any(value not in (None, "") for value in values):
                continue
            result.employee_row_count += 1
            employee_id = _integer(values[0])
            if employee_id is None or employee_id not in employees:
                result.issues.append(
                    self._issue(
                        "employee",
                        row_number,
                        "员工ID",
                        values[0],
                        "模板中出现无法识别的员工。",
                        "请不要新增、复制或修改人员行；需要新增人员时先在人员页维护后重新下载模板。",
                        employee_id,
                    )
                )
                continue
            employee = employees[employee_id]
            if employee_id in seen_employee_ids:
                result.issues.append(
                    self._issue("identity", row_number, "员工ID", employee_id, "同一员工在模板中重复出现。", "请保留软件生成的一行。", employee_id)
                )
                continue
            seen_employee_ids.add(employee_id)
            identity_values = (employee["employee_code"], employee["name"], employee["alias"], employee["primary_position"])
            mismatches = []
            for offset, (label, expected) in enumerate(zip(IDENTITY_HEADERS[1:], identity_values), start=2):
                actual = str(values[offset - 1] or "").strip()
                if actual != str(expected or "").strip():
                    mismatches.append(label)
            if mismatches:
                result.issues.append(
                    self._issue(
                        "identity",
                        row_number,
                        "、".join(mismatches),
                        "",
                        f"{employee['name']} 的身份列被修改或已与人员页不一致。",
                        "请勿在 Excel 修改人员资料；如人员页已更新，请重新下载模板。",
                        employee_id,
                    )
                )
                continue

            for date_index, request_date in enumerate(dates):
                column = len(IDENTITY_HEADERS) + 1 + date_index
                raw_value = str(sheet.cell(row_number, column).value or "").strip()
                if not raw_value:
                    continue
                day_text = request_date.isoformat()
                allowed = list(employee["options_by_date"].get(day_text) or BASE_REQUEST_OPTIONS)
                if raw_value not in allowed:
                    result.issues.append(
                        self._issue(
                            "option",
                            row_number,
                            sheet.cell(row_number, column).coordinate,
                            raw_value,
                            "日期格包含未知选项或不属于该岗位的班次。",
                            "请只使用该单元格的下拉选项。",
                            employee_id,
                        )
                    )
                    continue
                result.rows.append(
                    {
                        "template_format": STANDARD_REQUEST_TEMPLATE_FORMAT,
                        "template_version": result.template_version,
                        "position_scope": list(result.position_scope),
                        "row_number": row_number,
                        "cell": sheet.cell(row_number, column).coordinate,
                        "cell_kind": "request",
                        "employee_id": employee_id,
                        "employee_code": employee["employee_code"],
                        "employee_name": employee["name"],
                        "alias": employee["alias"],
                        "primary_position": employee["primary_position"],
                        "request_date": day_text,
                        "raw_value": raw_value,
                        **request_fields_for_option(raw_value, employee["shift_ids_by_date"].get(day_text, {})),
                    }
                )

            remark_column = len(IDENTITY_HEADERS) + len(dates) + 1
            remark = str(sheet.cell(row_number, remark_column).value or "").strip()
            if remark:
                result.rows.append(
                    {
                        "template_format": STANDARD_REQUEST_TEMPLATE_FORMAT,
                        "template_version": result.template_version,
                        "position_scope": list(result.position_scope),
                        "row_number": row_number,
                        "cell": sheet.cell(row_number, remark_column).coordinate,
                        "cell_kind": "remark",
                        "employee_id": employee_id,
                        "employee_code": employee["employee_code"],
                        "employee_name": employee["name"],
                        "alias": employee["alias"],
                        "primary_position": employee["primary_position"],
                        "request_date": context["cycle_start"],
                        "request_type": "note",
                        "target_shift_id": None,
                        "target_shift_name": "",
                        "leave_type": "",
                        "raw_value": remark,
                        "remarks": remark,
                    }
                )

    @staticmethod
    def _issue(
        category: str,
        row_number: int | None,
        column: str,
        value: object,
        message: str,
        suggestion: str,
        employee_id: int | None = None,
    ) -> StandardTemplateIssue:
        return StandardTemplateIssue(
            category=category,
            row_number=row_number,
            column=column,
            value=str(value or "").strip(),
            message=message,
            suggestion=suggestion,
            employee_id=employee_id,
        )


def request_fields_for_option(value: str, shift_ids: dict[str, int]) -> dict:
    if value == WITHDRAW_OPTION:
        return {
            "operation": "withdraw",
            "request_type": "",
            "target_shift_id": None,
            "target_shift_name": "",
            "leave_type": "",
            "remarks": "",
        }
    if value in {"休息", "希望休息"}:
        return {"operation": "upsert", "request_type": "rest_prefer", "target_shift_id": None, "target_shift_name": "", "leave_type": "", "remarks": ""}
    if value in {"上班", "希望上班"}:
        return {"operation": "upsert", "request_type": "must_work", "target_shift_id": None, "target_shift_name": "", "leave_type": "", "remarks": ""}
    if value in {"年假", "其他假期"}:
        return {"operation": "upsert", "request_type": "leave", "target_shift_id": None, "target_shift_name": "", "leave_type": value, "remarks": ""}
    if value in shift_ids:
        return {
            "operation": "upsert",
            "request_type": "prefer",
            "target_shift_id": shift_ids[value],
            "target_shift_name": value,
            "leave_type": "",
            "remarks": "",
        }
    # Keep legacy values parseable only when an explicitly supplied old workbook
    # reaches this function; version validation rejects old standard templates.
    for prefix, request_type in (("希望：", "prefer"), ("避免：", "avoid"), ("只能：", "only")):
        if value.startswith(prefix):
            shift_name = value[len(prefix) :].strip()
            return {"operation": "upsert", "request_type": request_type, "target_shift_id": shift_ids.get(shift_name), "target_shift_name": shift_name, "leave_type": "", "remarks": ""}
    raise ValueError(f"未知个人需求选项：{value}")


def _metadata_values(sheet) -> dict[str, object]:
    result: dict[str, object] = {}
    for row in sheet.iter_rows(min_col=1, max_col=2, values_only=True):
        key = str(row[0] or "").strip()
        if key:
            result[key] = row[1]
    return result


def _json_list(value: object) -> list[str]:
    try:
        parsed = json.loads(str(value or "[]"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if str(item).strip()]


def _native_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _integer(value: object) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
