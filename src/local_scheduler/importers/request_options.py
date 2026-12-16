from __future__ import annotations


STANDARD_REQUEST_TEMPLATE_KIND = "standard_request_collection"
STANDARD_REQUEST_TEMPLATE_VERSION = "2.0"
STANDARD_REQUEST_TEMPLATE_FORMAT = "standard_request_collection_v2"
REQUEST_SHEET_NAME = "个人需求"
METADATA_SHEET_NAME = "_模板信息"
OPTIONS_SHEET_NAME = "_下拉选项"
HEADER_ROW = 4
EMPLOYEE_START_ROW = 5
IDENTITY_HEADERS = ("员工ID", "工号", "姓名", "花名", "主岗")
REMARK_HEADER = "备注"
WITHDRAW_OPTION = "撤回已提交需求"

LEAVE_OPTIONS = (
    "年假",
    "病假",
    "产假",
    "产检假",
    "育儿假",
    "陪产假",
    "陪护假",
    "婚假",
    "丧假",
    "事假",
    "还休",
)
BASE_REQUEST_OPTIONS = (
    "休息",
    "上班",
    "年假",
    "其他假期",
)


def request_options_for_shifts(shift_names: list[str]) -> list[str]:
    options = list(BASE_REQUEST_OPTIONS)
    for shift_name in dict.fromkeys(str(item or "").strip() for item in shift_names):
        if not shift_name:
            continue
        options.append(shift_name)
    return options
