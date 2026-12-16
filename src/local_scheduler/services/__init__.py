__all__ = [
    "CycleService",
    "ExcelTemplateService",
    "ImportService",
    "MasterDataService",
    "RuleService",
    "ScheduleService",
]


def __getattr__(name: str):
    if name == "CycleService":
        from .cycle_service import CycleService

        return CycleService
    if name == "ImportService":
        from .import_service import ImportService

        return ImportService
    if name == "ExcelTemplateService":
        from .excel_template_service import ExcelTemplateService

        return ExcelTemplateService
    if name == "MasterDataService":
        from .master_data_service import MasterDataService

        return MasterDataService
    if name == "ScheduleService":
        from .schedule_service import ScheduleService

        return ScheduleService
    if name == "RuleService":
        from .rule_service import RuleService

        return RuleService
    raise AttributeError(name)
