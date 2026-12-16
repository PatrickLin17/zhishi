from __future__ import annotations

import importlib


_EXPORTS = {
    "AppRepository": "app_repository",
    "AttendanceRepository": "attendance_repository",
    "ExcelTemplateRepository": "excel_template_repository",
    "PERSONAL_CPD_PERCENT_MAX": "schedule_repository",
    "PERSONAL_CPD_PERCENT_MIN": "schedule_repository",
    "ScheduleRepository": "schedule_repository",
    "valid_personal_cpd_percent": "schedule_repository",
}

__all__ = [
    "AppRepository",
    "AttendanceRepository",
    "ExcelTemplateRepository",
    "PERSONAL_CPD_PERCENT_MAX",
    "PERSONAL_CPD_PERCENT_MIN",
    "ScheduleRepository",
    "valid_personal_cpd_percent",
]


def __getattr__(name: str):
    """Import a repository on first use so the package does not pull Excel code."""
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(f"{__name__}.{module_name}")
    value = getattr(module, name)
    globals()[name] = value
    return value
