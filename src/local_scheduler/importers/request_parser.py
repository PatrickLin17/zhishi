from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from local_scheduler.models import Request

from .values import column_index


@dataclass
class DemandSheetOptions:
    sheet_name: str | int = 0
    header_row: int = 1
    date_column: str | int = "日期"
    employee_start_column: str | int | None = None
    employee_end_column: str | int | None = None
    remark_column: str | int | None = None
    row_axis: str = "date"
    column_axis: str = "employee"
    row_key_column: str | int | None = None


@dataclass
class ParsedRequestSheet:
    requests: list[Request] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    preview_rows: list[dict] = field(default_factory=list)


def _as_date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def _lookup_key(value: str) -> str:
    return value.strip().lower()


class RequestMatrixParser:
    def parse_excel(
        self,
        path: Path | str,
        options: DemandSheetOptions,
        employee_name_to_id: dict[str, int],
        shift_name_to_id: dict[str, int],
    ) -> ParsedRequestSheet:
        df = pd.read_excel(path, sheet_name=options.sheet_name, header=options.header_row - 1, dtype=object)
        df = df.dropna(how="all")
        return self.parse_dataframe(df, options, employee_name_to_id, shift_name_to_id)

    def parse_dataframe(
        self,
        df: pd.DataFrame,
        options: DemandSheetOptions,
        employee_name_to_id: dict[str, int],
        shift_name_to_id: dict[str, int],
    ) -> ParsedRequestSheet:
        if options.row_axis == "employee" and options.column_axis == "date":
            return self._parse_employee_date_dataframe(df, options, employee_name_to_id, shift_name_to_id)
        if {options.row_axis, options.column_axis} != {"date", "employee"}:
            return ParsedRequestSheet(warnings=["员工请求矩阵只支持日期和员工两个轴互换。"])
        columns = [str(column).strip() for column in df.columns]
        date_idx = column_index(columns, options.date_column)
        if date_idx is None:
            return ParsedRequestSheet(warnings=["找不到日期列，请检查需求表解析设置。"])

        start_idx = column_index(columns, options.employee_start_column)
        end_idx = column_index(columns, options.employee_end_column)
        remark_idx = column_index(columns, options.remark_column)
        if start_idx is None:
            start_idx = date_idx + 1
        if end_idx is None:
            end_idx = remark_idx - 1 if remark_idx is not None else len(columns) - 1
        if end_idx < start_idx:
            return ParsedRequestSheet(warnings=["人员列范围不正确，请检查起始列和结束列。"])

        result = ParsedRequestSheet()
        shift_lookup = {_lookup_key(key): value for key, value in shift_name_to_id.items()}
        for row_number, (_, row) in enumerate(df.iterrows(), start=options.header_row + 1):
            request_date = _as_date(row.iloc[date_idx])
            if request_date is None:
                result.warnings.append(f"第 {row_number} 行日期无法识别，已跳过。")
                continue
            row_preview = {"日期": request_date.isoformat()}
            if remark_idx is not None:
                raw_remark = row.iloc[remark_idx]
                remark = "" if pd.isna(raw_remark) else str(raw_remark).strip()
                if remark:
                    result.requests.append(
                        Request(
                            employee_id=None,
                            request_date=request_date,
                            request_type="note",
                            raw_value=remark,
                            remarks=remark,
                            source="request_matrix",
                        )
                    )
                    row_preview["备注"] = remark
            for col_idx in range(start_idx, end_idx + 1):
                employee_name = columns[col_idx].strip()
                if not employee_name or employee_name.lower().startswith("unnamed"):
                    continue
                employee_id = employee_name_to_id.get(employee_name)
                if employee_id is None:
                    result.warnings.append(f"第 {row_number} 行列“{employee_name}”没有匹配到员工，已跳过该单元格。")
                    continue
                cell_value = "" if pd.isna(row.iloc[col_idx]) else str(row.iloc[col_idx]).strip()
                row_preview[employee_name] = cell_value
                result.requests.extend(
                    self._parse_cell(request_date, employee_id, cell_value, shift_lookup)
                )
            result.preview_rows.append(row_preview)
        return result

    def _parse_employee_date_dataframe(
        self,
        df: pd.DataFrame,
        options: DemandSheetOptions,
        employee_name_to_id: dict[str, int],
        shift_name_to_id: dict[str, int],
    ) -> ParsedRequestSheet:
        columns = [str(column).strip() for column in df.columns]
        employee_idx = column_index(columns, options.row_key_column)
        if employee_idx is None:
            employee_idx = 0
        start_idx = column_index(columns, options.employee_start_column)
        end_idx = column_index(columns, options.employee_end_column)
        if start_idx is None:
            start_idx = employee_idx + 1
        if end_idx is None:
            end_idx = len(columns) - 1
        if end_idx < start_idx:
            return ParsedRequestSheet(warnings=["日期列范围不正确，请检查起始列和结束列。"])

        result = ParsedRequestSheet()
        shift_lookup = {_lookup_key(key): value for key, value in shift_name_to_id.items()}
        for row_number, (_, row) in enumerate(df.iterrows(), start=options.header_row + 1):
            employee_key = "" if pd.isna(row.iloc[employee_idx]) else str(row.iloc[employee_idx]).strip()
            if not employee_key:
                continue
            employee_id = employee_name_to_id.get(employee_key)
            if employee_id is None:
                result.warnings.append(f"第 {row_number} 行员工“{employee_key}”没有匹配到员工，已跳过。")
                continue
            row_preview = {"员工": employee_key}
            for col_idx in range(start_idx, end_idx + 1):
                request_date = _as_date(columns[col_idx])
                if request_date is None:
                    result.warnings.append(f"列“{columns[col_idx]}”不是可识别日期，已跳过。")
                    continue
                cell_value = "" if pd.isna(row.iloc[col_idx]) else str(row.iloc[col_idx]).strip()
                row_preview[request_date.isoformat()] = cell_value
                result.requests.extend(self._parse_cell(request_date, employee_id, cell_value, shift_lookup))
            result.preview_rows.append(row_preview)
        return result

    def _parse_cell(
        self,
        request_date: date,
        employee_id: int,
        cell_value: str,
        shift_lookup: dict[str, int],
    ) -> list[Request]:
        if not cell_value:
            return []
        normalized = cell_value.replace("：", ":").strip()
        tokens = [item.strip() for item in re.split(r"[;；,，、\n]+", normalized) if item.strip()]
        requests: list[Request] = []
        for token in tokens:
            lower = token.lower()
            if lower in {"lastday", "last day"} or "最后一天" in token or "离职日" in token:
                requests.append(Request(employee_id, request_date, "lastday", raw_value=cell_value, source="request_matrix"))
            elif "培训" in token:
                requests.append(Request(employee_id, request_date, "training", leave_type="培训", raw_value=cell_value, source="request_matrix"))
            elif "不可排" in token or "不能排" in token:
                requests.append(Request(employee_id, request_date, "unavailable", raw_value=cell_value, source="request_matrix"))
            elif _is_rest_prefer_token(token):
                requests.append(
                    Request(
                        employee_id,
                        request_date,
                        "rest_prefer",
                        leave_type="休息",
                        raw_value=cell_value,
                        source="request_matrix",
                    )
                )
            elif _is_leave_token(token):
                requests.append(
                    Request(
                        employee_id,
                        request_date,
                        "leave",
                        leave_type=_leave_type(token),
                        raw_value=cell_value,
                        source="request_matrix",
                    )
                )
            elif token.startswith("偏好:") or token.startswith("喜欢:"):
                shift_name = token.split(":", 1)[1].strip()
                requests.append(
                    Request(
                        employee_id,
                        request_date,
                        "prefer",
                        target_shift_id=shift_lookup.get(_lookup_key(shift_name)),
                        target_shift_name=shift_name,
                        raw_value=cell_value,
                        source="request_matrix",
                    )
                )
            elif token.startswith("避免:") or token.startswith("不想:"):
                shift_name = token.split(":", 1)[1].strip()
                requests.append(
                    Request(
                        employee_id,
                        request_date,
                        "avoid",
                        target_shift_id=shift_lookup.get(_lookup_key(shift_name)),
                        target_shift_name=shift_name,
                        raw_value=cell_value,
                        source="request_matrix",
                    )
                )
            else:
                requests.append(
                    Request(
                        employee_id,
                        request_date,
                        "note",
                        raw_value=cell_value,
                        remarks=token,
                        source="request_matrix",
                    )
                )
        return requests


def _is_leave_token(token: str) -> bool:
    if token in {"请假", "假", "还休"}:
        return True
    return any(name in token for name in ("病假", "年假", "产假", "婚假", "丧假", "陪产假", "陪护假", "事假"))


def _is_rest_prefer_token(token: str) -> bool:
    return token in {"休", "休息", "OF", "of", "OFF", "off"}


def _leave_type(token: str) -> str:
    for leave_type in ("病假", "年假", "产假", "婚假", "丧假", "陪产假", "事假"):
        if leave_type in token:
            return leave_type
    if token == "还休":
        return "还休"
    return "请假"
