from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = ROOT / "sample_data"
PRIMARY_POSITION = "客服-在线"
SUPPORT_POSITION = "客服-热线"


def main() -> int:
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    employees = pd.DataFrame(
        [
            {"工号": "E001", "姓名": "张晓", "花名": "晓晓", "主岗位": PRIMARY_POSITION, "Backup岗位1": SUPPORT_POSITION, "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E002", "姓名": "李安", "花名": "安安", "主岗位": PRIMARY_POSITION, "Backup岗位1": "", "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E003", "姓名": "王宁", "花名": "宁宁", "主岗位": PRIMARY_POSITION, "Backup岗位1": SUPPORT_POSITION, "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E004", "姓名": "赵敏", "花名": "敏敏", "主岗位": PRIMARY_POSITION, "Backup岗位1": "", "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E005", "姓名": "陈晨", "花名": "晨晨", "主岗位": PRIMARY_POSITION, "Backup岗位1": SUPPORT_POSITION, "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E006", "姓名": "周可", "花名": "可可", "主岗位": PRIMARY_POSITION, "Backup岗位1": "", "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E007", "姓名": "吴越", "花名": "越越", "主岗位": PRIMARY_POSITION, "Backup岗位1": "", "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
            {"工号": "E008", "姓名": "郑怡", "花名": "怡怡", "主岗位": PRIMARY_POSITION, "Backup岗位1": SUPPORT_POSITION, "Backup岗位2": "", "Backup岗位3": "", "状态": "在职", "备注": ""},
        ]
    )
    shifts = pd.DataFrame(
        [
            {"班次编号": "M", "班次名称": "早班", "开始时间": "09:00", "结束时间": "18:00", "是否晚班": "否", "适用岗位": PRIMARY_POSITION, "最小休息小时": 10, "工作小时": 8, "是否工作班": "是", "备注": ""},
            {"班次编号": "E", "班次名称": "晚班", "开始时间": "14:00", "结束时间": "23:00", "是否晚班": "是", "适用岗位": PRIMARY_POSITION, "最小休息小时": 10, "工作小时": 8, "是否工作班": "是", "备注": ""},
        ]
    )
    start = date(2026, 6, 1)
    demand_rows = []
    for i in range(7):
        day = start + timedelta(days=i)
        demand_rows.append({"日期": day.isoformat(), "班次": "早班", "岗位": PRIMARY_POSITION, "最低人数": 3})
        demand_rows.append({"日期": day.isoformat(), "班次": "晚班", "岗位": PRIMARY_POSITION, "最低人数": 2})
    demand = pd.DataFrame(demand_rows)
    request_rows = []
    names = list(employees["姓名"])
    for i in range(7):
        day = start + timedelta(days=i)
        row = {"日期": day.isoformat(), **{name: "" for name in names}, "备注": ""}
        if i == 0:
            row["张晓"] = "偏好:早班；避开:李安"
            row["李安"] = "避免:晚班"
        if i == 2:
            row["王宁"] = "请假"
            row["赵敏"] = "偏好:晚班"
        if i == 4:
            row["陈晨"] = "病假"
        if i == 5:
            row["周可"] = "避免:晚班"
        if i == 6:
            row["郑怡"] = "lastday"
            row["备注"] = "周末优先保证晚班"
        request_rows.append(row)
    requests = pd.DataFrame(request_rows)
    productivity = pd.DataFrame(
        [
            {"工号": "", "姓名": "", "岗位": PRIMARY_POSITION, "CPD": 80, "生效开始": start.isoformat(), "生效结束": "", "备注": "主岗位默认CPD"},
            {"工号": "E001", "姓名": "张晓", "岗位": PRIMARY_POSITION, "CPD": 82, "生效开始": start.isoformat(), "生效结束": "", "备注": "个人主岗CPD"},
            {"工号": "E001", "姓名": "张晓", "岗位": SUPPORT_POSITION, "CPD": 65, "生效开始": start.isoformat(), "生效结束": "", "备注": "个人Backup岗CPD"},
        ]
    )
    forecast_rows = []
    for i in range(7):
        day = start + timedelta(days=i)
        forecast_rows.append({"日期": day.isoformat(), "班次": "早班", "岗位": PRIMARY_POSITION, "流入量": 210, "最低人数": "", "小时": ""})
        forecast_rows.append({"日期": day.isoformat(), "班次": "晚班", "岗位": PRIMARY_POSITION, "流入量": 135, "最低人数": "", "小时": ""})
    forecast = pd.DataFrame(forecast_rows)

    employees.to_excel(SAMPLE_DIR / "employees.xlsx", index=False)
    shifts.to_excel(SAMPLE_DIR / "shifts.xlsx", index=False)
    demand.to_excel(SAMPLE_DIR / "demand.xlsx", index=False)
    productivity.to_excel(SAMPLE_DIR / "productivity.xlsx", index=False)
    forecast.to_excel(SAMPLE_DIR / "forecast.xlsx", index=False)
    requests.to_excel(SAMPLE_DIR / "request_matrix.xlsx", index=False)
    print(f"示例数据已生成：{SAMPLE_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
