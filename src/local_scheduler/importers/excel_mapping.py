from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import pandas as pd


class ImportValidationError(ValueError):
    pass


EMPLOYEE_FIELDS = {
    "employee_id": ["员工ID", "员工id", "employee_id", "id"],
    "employee_code": ["员工编号", "工号", "编号", "employee_code", "code", "员工ID", "员工id"],
    "name": ["姓名", "员工姓名", "name", "员工"],
    "alias": ["花名", "昵称", "别名", "nickname", "alias", "employee_alias"],
    "english_name": ["英文名", "英文姓名", "english_name", "english name"],
    "primary_position": ["主岗位", "岗位", "primary_position", "position", "职位"],
    "status": ["状态", "在职状态", "status", "是否在职"],
    "hire_date": ["入职日期", "入职时间", "hire_date"],
    "leave_date": ["离职日期", "离职时间", "leave_date"],
    "backup_position_1": ["Backup岗位1", "Backup1", "backup_position_1", "backup1"],
    "backup_position_2": ["Backup岗位2", "Backup2", "backup_position_2", "backup2"],
    "backup_position_3": ["Backup岗位3", "Backup3", "backup_position_3", "backup3"],
    "notes": ["备注", "说明", "notes"],
}


SHIFT_FIELDS = {
    "shift_code": ["班次编号", "班次编码", "shift_code", "code"],
    "name": ["班次名称", "班次", "name"],
    "start_time": ["开始时间", "上班时间", "start_time", "开始"],
    "end_time": ["结束时间", "下班时间", "end_time", "结束"],
    "is_night": ["是否晚班", "晚班", "is_night"],
    "position_name": ["适用岗位", "岗位", "position_name", "主岗位"],
    "paid_hours": ["工作小时", "计薪小时", "paid_hours", "工时"],
    "is_work_shift": ["是否工作班", "工作班", "is_work_shift"],
    "color_hex": ["颜色", "班次颜色", "color", "color_hex", "颜色值"],
    "notes": ["备注", "说明", "notes"],
}


DEMAND_FIELDS = {
    "demand_date": ["日期", "排班日期", "date", "demand_date"],
    "shift_name": ["班次", "班次名称", "shift", "shift_name"],
    "position_name": ["岗位", "position", "position_name", "主岗位"],
    "minimum_staff": ["最低人数", "需求人数", "人数", "minimum_staff", "min_staff"],
    "maximum_staff": ["最高人数", "maximum_staff", "max_staff"],
}


FORECAST_FIELDS = {
    "forecast_date": ["日期", "预测日期", "date", "forecast_date"],
    "forecast_hour": ["小时", "时间", "hour", "forecast_hour"],
    "shift_name": ["班次", "班次名称", "shift", "shift_name"],
    "position_name": ["岗位", "position", "position_name", "主岗位"],
    "forecast_volume": ["流入量", "预测量", "预测流入", "forecast_volume", "volume"],
    "minimum_staff": ["最低人数", "需求人数", "人数", "minimum_staff", "min_staff"],
}


PRODUCTIVITY_FIELDS = {
    "employee_id": ["员工ID", "员工id", "employee_id", "id"],
    "employee_code": ["员工编号", "工号", "编号", "employee_code", "code"],
    "name": ["姓名", "员工姓名", "name", "员工"],
    "alias": ["花名", "昵称", "nickname", "alias", "employee_alias"],
    "english_name": ["英文名", "英文姓名", "english_name", "english name"],
    "position_name": ["岗位", "position", "position_name", "主岗位"],
    "cpd": ["CPD", "cpd", "产能", "个人CPD", "默认CPD"],
    "cpd_mode": ["CPD设置方式", "设置方式", "cpd_mode", "模式"],
    "cpd_percent": ["岗位默认CPD百分比", "CPD百分比", "cpd_percent", "百分比"],
    "effective_from": ["生效开始", "开始日期", "effective_from"],
    "effective_to": ["生效结束", "结束日期", "effective_to"],
    "notes": ["备注", "说明", "notes"],
}


ATTENDANCE_EXCEPTION_FIELDS = {
    "employee_id": ["员工ID", "员工id", "employee_id", "id"],
    "employee_code": ["员工编号", "工号", "编号", "employee_code", "code"],
    "employee_name": ["员工", "姓名", "员工姓名", "employee_name", "name"],
    "attendance_date": ["日期", "出勤日期", "实际日期", "attendance_date", "date"],
    "exception_type": ["实际情况", "出勤情况", "异常类型", "exception_type", "type"],
    "actual_time": ["实际时间", "到岗时间", "离岗时间", "actual_time", "time"],
    "actual_employee_id": ["实际到岗员工ID", "替班员工ID", "actual_employee_id"],
    "actual_employee_code": ["实际到岗员工工号", "替班员工工号", "actual_employee_code"],
    "actual_employee_name": ["实际到岗员工", "替班员工", "actual_employee_name"],
    "position_name": ["实际岗位", "岗位", "position_name", "position"],
    "shift_id": ["实际班次ID", "班次ID", "shift_id"],
    "shift_code": ["实际班次编号", "班次编号", "shift_code"],
    "shift_name": ["实际班次", "班次", "shift_name", "shift"],
    "reason": ["缺勤原因", "原因", "reason"],
    "note": ["备注", "说明", "note", "notes"],
}


TARGET_FIELDS = {
    "employee": EMPLOYEE_FIELDS,
    "shift": SHIFT_FIELDS,
    "demand": DEMAND_FIELDS,
    "forecast": FORECAST_FIELDS,
    "productivity": PRODUCTIVITY_FIELDS,
    "attendance_exception": ATTENDANCE_EXCEPTION_FIELDS,
}


REQUIRED_FIELDS = {
    "employee": ["employee_code", "name"],
    "shift": ["name", "start_time", "end_time"],
    "demand": ["demand_date", "shift_name", "minimum_staff"],
    "forecast": ["forecast_date", "forecast_volume"],
    "productivity": [],
    "attendance_exception": ["attendance_date", "exception_type"],
}


@dataclass
class ExcelPreview:
    path: Path
    sheet_name: str
    header_row: int
    columns: list[str]
    rows: list[dict]


def normalize_header(value: object) -> str:
    return str(value or "").strip().replace("\n", "").replace(" ", "")


def normalize_cell(value: object) -> object:
    if pd.isna(value):
        return ""
    if hasattr(value, "date") and not isinstance(value, str):
        try:
            return value.date().isoformat()
        except Exception:
            return str(value)
    return value


class ExcelMappingImporter:
    def list_sheets(self, path: Path | str) -> list[str]:
        workbook = pd.ExcelFile(path)
        return list(workbook.sheet_names)

    def read_preview(self, path: Path | str, sheet_name: str | int = 0, header_row: int = 1, limit: int = 30) -> ExcelPreview:
        df = pd.read_excel(path, sheet_name=sheet_name, header=header_row - 1, dtype=object)
        df = df.where(pd.notna(df), "")
        columns = [str(column).strip() for column in df.columns]
        rows = df.head(limit).to_dict(orient="records")
        return ExcelPreview(Path(path), str(sheet_name), header_row, columns, rows)

    def guess_mapping(self, columns: Iterable[str], import_type: str, saved_mapping: dict[str, str] | None = None) -> dict[str, str]:
        if import_type not in TARGET_FIELDS:
            raise ImportValidationError(f"未知导入类型：{import_type}")
        saved_mapping = saved_mapping or {}
        aliases = TARGET_FIELDS[import_type]
        result: dict[str, str] = {}
        used_targets: set[str] = set()
        for column in columns:
            if column in saved_mapping and saved_mapping[column] in aliases:
                result[column] = saved_mapping[column]
                used_targets.add(saved_mapping[column])
                continue
            normalized = normalize_header(column).lower()
            match = ""
            for target, names in aliases.items():
                if target in used_targets:
                    continue
                normalized_aliases = {normalize_header(name).lower() for name in names}
                if normalized in normalized_aliases:
                    match = target
                    used_targets.add(target)
                    break
            result[column] = match
        return result

    def read_mapped_dataframe(
        self,
        path: Path | str,
        import_type: str,
        mapping: dict[str, str],
        sheet_name: str | int = 0,
        header_row: int = 1,
    ) -> pd.DataFrame:
        if import_type not in TARGET_FIELDS:
            raise ImportValidationError(f"未知导入类型：{import_type}")
        missing = [field for field in REQUIRED_FIELDS[import_type] if field not in set(mapping.values())]
        if missing:
            readable = "、".join(missing)
            raise ImportValidationError(f"导入缺少必要字段：{readable}")

        raw = pd.read_excel(path, sheet_name=sheet_name, header=header_row - 1, dtype=object)
        raw = raw.dropna(how="all")
        selected: dict[str, pd.Series] = {}
        valid_targets = set(TARGET_FIELDS[import_type])
        for source_field, target_field in mapping.items():
            if not target_field or target_field not in valid_targets or source_field not in raw.columns:
                continue
            selected[target_field] = raw[source_field].map(normalize_cell)
        df = pd.DataFrame(selected)
        df = df.where(pd.notna(df), "")
        return df
