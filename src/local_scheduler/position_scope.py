from __future__ import annotations

from collections.abc import Iterable


BACKUP_MODE_DISABLED = "disabled"
BACKUP_MODE_WITHIN_SCOPE = "within_scope"


def position_scope_contract(position_scope: Iterable[object], backup_mode: object | None = None) -> dict:
    scope: list[str] = []
    seen: set[str] = set()
    for raw in position_scope:
        name = str(raw or "").strip()
        if name and name not in seen:
            scope.append(name)
            seen.add(name)

    resolved_backup_mode = BACKUP_MODE_WITHIN_SCOPE if len(scope) > 1 else BACKUP_MODE_DISABLED
    if backup_mode in {BACKUP_MODE_DISABLED, BACKUP_MODE_WITHIN_SCOPE}:
        requested_mode = str(backup_mode)
        if requested_mode == resolved_backup_mode:
            resolved_backup_mode = requested_mode

    if not scope:
        return {
            "position_scope": [],
            "backup_mode": BACKUP_MODE_DISABLED,
            "scheduling_mode": "legacy_unscoped",
            "scheduling_mode_label": "历史全范围排班",
            "scheduling_mode_description": "该快照创建于岗位范围契约启用前。",
        }
    if len(scope) == 1:
        return {
            "position_scope": scope,
            "backup_mode": BACKUP_MODE_DISABLED,
            "scheduling_mode": "single_position",
            "scheduling_mode_label": "单岗位排班",
            "scheduling_mode_description": "仅安排本岗人员。",
        }
    return {
        "position_scope": scope,
        "backup_mode": BACKUP_MODE_WITHIN_SCOPE,
        "scheduling_mode": "multi_position",
        "scheduling_mode_label": "多岗位联合排班",
        "scheduling_mode_description": "可在已选岗位间跨岗支援。",
    }


def normalize_position_scope(
    value: object | None,
    active_position_names: Iterable[object],
    *,
    default_to_all: bool = False,
) -> dict:
    active_names = [str(item or "").strip() for item in active_position_names]
    active_names = [item for item in active_names if item]
    active_by_name = {item: item for item in active_names}

    if value is None and default_to_all:
        requested = active_names
    else:
        if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
            raise ValueError("岗位范围必须是一个或多个岗位名称。")
        requested = list(value)

    normalized: list[str] = []
    seen: set[str] = set()
    unknown: list[str] = []
    for raw in requested:
        name = str(raw or "").strip()
        if not name:
            continue
        canonical = active_by_name.get(name)
        if canonical is None:
            unknown.append(name)
            continue
        if canonical not in seen:
            normalized.append(canonical)
            seen.add(canonical)

    if unknown:
        raise ValueError(f"所选岗位不存在或未启用：{'、'.join(dict.fromkeys(unknown))}。")
    if not normalized:
        raise ValueError("请至少选择一个已启用岗位后再排班。")
    return position_scope_contract(normalized)
