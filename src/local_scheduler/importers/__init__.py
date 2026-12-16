from __future__ import annotations

import importlib


_EXPORTS = {
    "ExcelMappingImporter": "excel_mapping",
    "ImportValidationError": "excel_mapping",
    "DemandSheetOptions": "request_parser",
    "ParsedRequestSheet": "request_parser",
    "RequestMatrixParser": "request_parser",
    "ExcelTemplateProfile": "template_parser",
    "ExistingExcelTemplateParser": "template_parser",
    "ParsedTemplateRequests": "template_parser",
    "ParsedTemplateSchedule": "template_parser",
    "BASE_REQUEST_OPTIONS": "request_options",
    "EMPLOYEE_START_ROW": "request_options",
    "HEADER_ROW": "request_options",
    "IDENTITY_HEADERS": "request_options",
    "METADATA_SHEET_NAME": "request_options",
    "OPTIONS_SHEET_NAME": "request_options",
    "REMARK_HEADER": "request_options",
    "REQUEST_SHEET_NAME": "request_options",
    "STANDARD_REQUEST_TEMPLATE_FORMAT": "request_options",
    "STANDARD_REQUEST_TEMPLATE_KIND": "request_options",
    "STANDARD_REQUEST_TEMPLATE_VERSION": "request_options",
    "request_options_for_shifts": "request_options",
    "StandardRequestTemplateParser": "standard_request_template",
    "is_standard_request_workbook": "standard_request_template",
    "request_fields_for_option": "standard_request_template",
    "standard_request_workbook_metadata": "standard_request_template",
}

__all__ = [
    "DemandSheetOptions",
    "ExcelTemplateProfile",
    "ExcelMappingImporter",
    "ExistingExcelTemplateParser",
    "ImportValidationError",
    "ParsedRequestSheet",
    "ParsedTemplateRequests",
    "ParsedTemplateSchedule",
    "RequestMatrixParser",
    "BASE_REQUEST_OPTIONS",
    "EMPLOYEE_START_ROW",
    "HEADER_ROW",
    "IDENTITY_HEADERS",
    "METADATA_SHEET_NAME",
    "OPTIONS_SHEET_NAME",
    "REMARK_HEADER",
    "REQUEST_SHEET_NAME",
    "STANDARD_REQUEST_TEMPLATE_FORMAT",
    "STANDARD_REQUEST_TEMPLATE_KIND",
    "STANDARD_REQUEST_TEMPLATE_VERSION",
    "StandardRequestTemplateParser",
    "is_standard_request_workbook",
    "request_options_for_shifts",
    "request_fields_for_option",
    "standard_request_workbook_metadata",
]


def __getattr__(name: str):
    """Load an importer only when its public symbol is actually requested."""
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(f"{__name__}.{module_name}")
    value = getattr(module, name)
    globals()[name] = value
    return value
