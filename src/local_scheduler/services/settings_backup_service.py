from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from local_scheduler.db import Database
from local_scheduler.repositories import AppRepository
from local_scheduler.rules import (
    ALWAYS_ON_RULE_KEYS,
    DEFAULT_RULE_MAP,
    RETIRED_RULE_KEYS,
    RULE_TEMPLATE_MAP,
    default_rule_rows,
)
from local_scheduler.services.rule_service import RuleService


SETTINGS_BACKUP_FORMAT = "local-scheduler-settings"
SETTINGS_BACKUP_VERSION = 3
SETTINGS_BACKUP_MAX_BYTES = 256 * 1024
SETTINGS_BACKUP_PREVIEW_TTL_SECONDS = 20 * 60

DATE_FORMATS = frozenset({"yyyy-mm-dd", "yyyy/m/d", "m月d日"})
IDENTITY_FIELDS = frozenset({"name", "alias", "employee_code"})
DEFAULT_DISPLAY_SETTINGS = {
    "date_format": "yyyy-mm-dd",
    "employee_label_fields": ["name", "employee_code"],
}
DEFAULT_LOCAL_PREFERENCES = {"theme": "light", "window_size": "1440x900"}
LOCAL_THEMES = frozenset({"light", "dark"})
WINDOW_SIZE_PRESETS = frozenset({"1440x900", "1920x1080"})

_DANGEROUS_KEY_PARTS = (
    "secret",
    "token",
    "password",
    "credential",
    "private_key",
    "api_key",
    "path",
    "command",
    "shell",
    "script",
    "executable",
    "environment",
    "database",
)


class SettingsBackupValidationError(ValueError):
    pass


class SettingsBackupStaleError(RuntimeError):
    pass


def normalize_display_settings(value: object, *, use_defaults: bool = True) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    date_format = source.get("date_format")
    if date_format in (None, "") and use_defaults:
        date_format = DEFAULT_DISPLAY_SETTINGS["date_format"]
    date_format = str(date_format or "")
    if date_format not in DATE_FORMATS:
        raise SettingsBackupValidationError("日期格式不受支持。")

    fields = source.get("employee_label_fields")
    if fields is None and use_defaults:
        fields = list(DEFAULT_DISPLAY_SETTINGS["employee_label_fields"])
    if not isinstance(fields, list):
        raise SettingsBackupValidationError("人员显示字段必须是列表。")
    cleaned = list(dict.fromkeys(str(item) for item in fields if str(item) in IDENTITY_FIELDS))
    if len(cleaned) != 2:
        raise SettingsBackupValidationError("人员显示必须从姓名、花名和工号中选择两项。")
    return {"date_format": date_format, "employee_label_fields": cleaned}


def normalize_local_preferences(value: object, *, use_defaults: bool = True) -> dict[str, str]:
    source = value if isinstance(value, dict) else {}
    theme = source.get("theme")
    window_size = source.get("window_size")
    if theme in (None, "") and use_defaults:
        theme = DEFAULT_LOCAL_PREFERENCES["theme"]
    if window_size in (None, "") and use_defaults:
        window_size = DEFAULT_LOCAL_PREFERENCES["window_size"]
    theme = str(theme or "")
    window_size = str(window_size or "")
    if theme not in LOCAL_THEMES:
        raise SettingsBackupValidationError("备份中的界面主题不受支持。")
    if window_size not in WINDOW_SIZE_PRESETS:
        raise SettingsBackupValidationError("备份中的窗口尺寸不受支持。")
    return {"theme": theme, "window_size": window_size}


class SettingsBackupService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._previews: dict[str, dict[str, Any]] = {}
        self._preview_lock = threading.RLock()

    @staticmethod
    def _canonical_bytes(value: object) -> bytes:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")

    @classmethod
    def _digest(cls, value: object) -> str:
        return hashlib.sha256(cls._canonical_bytes(value)).hexdigest()

    @staticmethod
    def _clean_unknown_keys(value: dict[str, Any], allowed: set[str], location: str, warnings: list[str]) -> None:
        for raw_key in value:
            key = str(raw_key)
            normalized = key.lower().replace("-", "_").replace(" ", "_")
            if any(part in normalized for part in _DANGEROUS_KEY_PARTS):
                raise SettingsBackupValidationError(f"备份包含不允许的字段：{location}.{key}。")
            if key not in allowed:
                warnings.append(f"已跳过未知或已删除字段：{location}.{key}。")

    @classmethod
    def _validate_shape(cls, value: object, *, depth: int = 0) -> None:
        if depth > 7:
            raise SettingsBackupValidationError("备份内容嵌套层级过深。")
        if isinstance(value, dict):
            if len(value) > 128:
                raise SettingsBackupValidationError("备份对象字段过多。")
            for key, item in value.items():
                if not isinstance(key, str) or len(key) > 80:
                    raise SettingsBackupValidationError("备份包含无效字段名。")
                cls._validate_shape(item, depth=depth + 1)
            return
        if isinstance(value, list):
            if len(value) > 2000:
                raise SettingsBackupValidationError("备份列表项目过多。")
            for item in value:
                cls._validate_shape(item, depth=depth + 1)
            return
        if isinstance(value, str) and len(value) > 4096:
            raise SettingsBackupValidationError("备份文本字段过长。")
        if value is not None and not isinstance(value, (str, int, float, bool)):
            raise SettingsBackupValidationError("备份包含不支持的数据类型。")

    @staticmethod
    def _normalized_rule_rows(rows: object, warnings: list[str]) -> list[dict[str, Any]]:
        defaults = {
            str(row["rule_key"]): deepcopy(row)
            for row in default_rule_rows()
            if str(row["rule_key"]) not in RETIRED_RULE_KEYS
        }
        if rows is None:
            warnings.append("备份缺少规则明细，已按当前版本默认规则补齐。")
            return list(defaults.values())
        if not isinstance(rows, list):
            raise SettingsBackupValidationError("排班规则必须是列表。")
        if len(rows) > len(DEFAULT_RULE_MAP) + 64:
            raise SettingsBackupValidationError("排班规则项目过多。")

        seen: set[str] = set()
        for index, raw in enumerate(rows, start=1):
            if not isinstance(raw, dict):
                raise SettingsBackupValidationError(f"第 {index} 条排班规则必须是对象。")
            SettingsBackupService._clean_unknown_keys(
                raw,
                {"rule_key", "key", "is_enabled", "enabled", "weight", "params", "params_json"},
                f"规则[{index}]",
                warnings,
            )
            key = str(raw.get("rule_key") or raw.get("key") or "").strip()
            if not key:
                raise SettingsBackupValidationError(f"第 {index} 条排班规则缺少标识。")
            if key in seen:
                raise SettingsBackupValidationError(f"排班规则 {key} 重复。")
            seen.add(key)
            if key in RETIRED_RULE_KEYS:
                warnings.append(f"已跳过已删除规则：{key}。")
                continue
            if key not in defaults:
                warnings.append(f"已跳过未知规则：{key}。")
                continue

            row = defaults[key]
            enabled_raw = raw.get("is_enabled", raw.get("enabled"))
            if enabled_raw is not None:
                if enabled_raw not in (0, 1, False, True, "0", "1"):
                    raise SettingsBackupValidationError(f"规则 {key} 的启用状态无效。")
                row["is_enabled"] = 1 if str(enabled_raw).lower() in {"1", "true"} else 0
            if key in ALWAYS_ON_RULE_KEYS:
                row["is_enabled"] = 1

            if raw.get("weight") is not None:
                try:
                    weight = int(float(raw["weight"]))
                except (TypeError, ValueError) as exc:
                    raise SettingsBackupValidationError(f"规则 {key} 的影响力必须是数字。") from exc
                if weight < 0 or weight > 100000:
                    raise SettingsBackupValidationError(f"规则 {key} 的影响力超出允许范围。")
                row["weight"] = weight

            params_raw = raw.get("params")
            if params_raw is None and "params_json" in raw:
                try:
                    params_raw = json.loads(str(raw.get("params_json") or "{}"))
                except json.JSONDecodeError as exc:
                    raise SettingsBackupValidationError(f"规则 {key} 的参数格式无效。") from exc
            if params_raw is not None:
                if not isinstance(params_raw, dict):
                    raise SettingsBackupValidationError(f"规则 {key} 的参数必须是对象。")
                allowed_params = set(DEFAULT_RULE_MAP[key].params)
                SettingsBackupService._clean_unknown_keys(params_raw, allowed_params, f"规则[{key}].params", warnings)
                params = {
                    name: value
                    for name, value in params_raw.items()
                    if name in allowed_params
                }
                row["params_json"] = json.dumps(params, ensure_ascii=False)
            defaults[key] = row

        missing = sorted(set(defaults) - seen)
        if missing:
            warnings.append(f"已按当前默认值补齐 {len(missing)} 条新规则。")
        result = [defaults[key] for key in sorted(defaults)]
        RuleService._validate_rows(result)
        return result

    @staticmethod
    def _normalized_staffing(value: object, warnings: list[str]) -> dict[str, Any]:
        source = value if isinstance(value, dict) else {}
        if value is None:
            warnings.append("备份缺少节假日与调休工作日，已使用当前版本默认值。")
        elif not isinstance(value, dict):
            raise SettingsBackupValidationError("节假日与调休工作日分区必须是对象。")
        SettingsBackupService._clean_unknown_keys(source, {"uniform_hourly_cost", "holidays"}, "server.staffing_policy", warnings)
        if source.get("uniform_hourly_cost") not in (None, ""):
            warnings.append("旧版统一小时成本已移除；导入时不会恢复或影响排班。")

        raw_holidays = source.get("holidays", [])
        if not isinstance(raw_holidays, list):
            raise SettingsBackupValidationError("法定节假日必须是列表。")
        if len(raw_holidays) > 1000:
            raise SettingsBackupValidationError("法定节假日数量超出允许范围。")
        holidays: list[dict[str, Any]] = []
        dates: set[str] = set()
        for index, raw in enumerate(raw_holidays, start=1):
            if not isinstance(raw, dict):
                raise SettingsBackupValidationError(f"第 {index} 条节假日必须是对象。")
            SettingsBackupService._clean_unknown_keys(raw, {"holiday_date", "holiday_name", "day_type", "staffing_mode", "multiplier"}, f"日期规则[{index}]", warnings)
            date_text = str(raw.get("holiday_date") or "").strip()
            try:
                datetime.strptime(date_text, "%Y-%m-%d")
            except ValueError as exc:
                raise SettingsBackupValidationError(f"第 {index} 条节假日日期无效。") from exc
            if date_text in dates:
                raise SettingsBackupValidationError("法定节假日日期不能重复。")
            dates.add(date_text)
            name = str(raw.get("holiday_name") or "").strip()
            if not name:
                raise SettingsBackupValidationError(f"第 {index} 条日期规则缺少名称。")
            if len(name) > 80:
                raise SettingsBackupValidationError(f"第 {index} 条节假日名称过长。")
            day_type = str(raw.get("day_type") or "holiday")
            if day_type not in {"holiday", "makeup_workday"}:
                raise SettingsBackupValidationError(f"第 {index} 条日期规则类型无效。")
            staffing_mode = str(raw.get("staffing_mode") or "normal")
            if staffing_mode not in {"minimum", "normal", "buffer"}:
                raise SettingsBackupValidationError(f"第 {index} 条节假日人数倾向无效。")
            if day_type == "makeup_workday":
                staffing_mode = "normal"
            if "multiplier" in raw:
                warnings.append("旧版节假日成本倍率已移除；日期已保留并按“平时安排”迁移。")
            holidays.append({"holiday_date": date_text, "holiday_name": name, "day_type": day_type, "staffing_mode": staffing_mode})
        holidays.sort(key=lambda item: item["holiday_date"])
        return {"holidays": holidays}

    @staticmethod
    def _rule_export_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        exported: list[dict[str, Any]] = []
        for row in sorted(rows, key=lambda item: str(item.get("rule_key") or "")):
            key = str(row.get("rule_key") or "")
            if key in RETIRED_RULE_KEYS or key not in DEFAULT_RULE_MAP:
                continue
            try:
                params = json.loads(str(row.get("params_json") or "{}"))
            except json.JSONDecodeError:
                params = {}
            exported.append(
                {
                    "rule_key": key,
                    "is_enabled": bool(int(row.get("is_enabled") or 0)),
                    "weight": int(float(row.get("weight") or 0)),
                    "params": params if isinstance(params, dict) else {},
                }
            )
        return exported

    def _server_snapshot_from_conn(self, conn) -> dict[str, Any]:
        app_repo = AppRepository(conn)
        display = normalize_display_settings(app_repo.get_json("ui_settings", {}) or {})
        staffing = self._normalized_staffing(app_repo.staffing_policy(), [])
        rules_payload = RuleService(self.db).settings_payload_from_conn(conn)
        normalized_rows = self._normalized_rule_rows(
            self._rule_export_rows(list(rules_payload.get("rows") or [])),
            [],
        )
        template_hint = RuleService(self.db).resolve_template_id(
            normalized_rows,
            str(rules_payload.get("active_template_id") or ""),
        )
        return {
            "display": display,
            "staffing_policy": staffing,
            "scheduling_rules": {
                "template_hint": template_hint,
                "rules": self._rule_export_rows(normalized_rows),
            },
        }

    @classmethod
    def _baseline_version(cls, server: dict[str, Any], local: dict[str, str]) -> str:
        return cls._digest({"server": server, "local": local})

    @staticmethod
    def _migrate_package(raw: dict[str, Any], warnings: list[str]) -> tuple[dict[str, Any], int | None]:
        raw_format = str(raw.get("format") or "")
        raw_version = raw.get("version", raw.get("format_version"))
        try:
            version = int(raw_version)
        except (TypeError, ValueError) as exc:
            raise SettingsBackupValidationError("设置备份缺少有效版本号。") from exc
        if raw_format != SETTINGS_BACKUP_FORMAT:
            raise SettingsBackupValidationError("所选文件不是本应用的设置备份。")
        if version == SETTINGS_BACKUP_VERSION:
            return raw, None
        if version == 2:
            migrated = deepcopy(raw)
            migrated["version"] = SETTINGS_BACKUP_VERSION
            warnings.append("已将第 2 版设置备份转换为当前格式；旧成本字段不会恢复。")
            return migrated, 2
        if version != 1:
            raise SettingsBackupValidationError(f"暂不支持设置备份版本 {version}。")

        SettingsBackupService._clean_unknown_keys(
            raw,
            {"format", "version", "format_version", "created_at", "settings", "ui_settings", "staffing_policy", "rule_settings", "local", "local_preferences"},
            "root",
            warnings,
        )
        flat = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
        SettingsBackupService._clean_unknown_keys(
            flat,
            {
                "date_format",
                "employee_label_fields",
                "uniform_hourly_cost",
                "holidays",
                "template_id",
                "template_hint",
                "rules",
                "theme",
                "window_size",
            },
            "legacy.settings",
            warnings,
        )
        display = raw.get("ui_settings") if isinstance(raw.get("ui_settings"), dict) else {
            "date_format": flat.get("date_format"),
            "employee_label_fields": flat.get("employee_label_fields"),
        }
        staffing = raw.get("staffing_policy") if isinstance(raw.get("staffing_policy"), dict) else {
            "uniform_hourly_cost": flat.get("uniform_hourly_cost"),
            "holidays": flat.get("holidays", []),
        }
        rules = raw.get("rule_settings") if isinstance(raw.get("rule_settings"), dict) else {
            "template_hint": flat.get("template_id", flat.get("template_hint", "")),
            "rules": flat.get("rules"),
        }
        local = raw.get("local_preferences") if isinstance(raw.get("local_preferences"), dict) else raw.get("local")
        if not isinstance(local, dict):
            local = {"theme": flat.get("theme"), "window_size": flat.get("window_size")}
        warnings.append("已将旧版设置备份转换为当前格式。")
        return {
            "format": SETTINGS_BACKUP_FORMAT,
            "version": SETTINGS_BACKUP_VERSION,
            "created_at": raw.get("created_at"),
            "sections": {"server": {"display": display, "staffing_policy": staffing, "scheduling_rules": rules}, "local": local},
        }, 1

    def _normalize_package(self, raw: object) -> tuple[dict[str, Any], list[str], int | None]:
        if not isinstance(raw, dict):
            raise SettingsBackupValidationError("设置备份顶层必须是对象。")
        self._validate_shape(raw)
        warnings: list[str] = []
        migrated, migrated_from = self._migrate_package(raw, warnings)
        self._clean_unknown_keys(migrated, {"format", "version", "created_at", "sections"}, "root", warnings)
        sections = migrated.get("sections")
        if not isinstance(sections, dict):
            raise SettingsBackupValidationError("设置备份缺少分区内容。")
        self._clean_unknown_keys(sections, {"server", "local"}, "sections", warnings)
        server = sections.get("server")
        local = sections.get("local")
        if not isinstance(server, dict):
            raise SettingsBackupValidationError("设置备份缺少服务端设置分区。")
        self._clean_unknown_keys(server, {"display", "staffing_policy", "scheduling_rules"}, "sections.server", warnings)
        if local is not None and not isinstance(local, dict):
            raise SettingsBackupValidationError("本机偏好分区必须是对象。")
        local_source = local if isinstance(local, dict) else {}
        self._clean_unknown_keys(local_source, {"theme", "window_size"}, "sections.local", warnings)

        display_raw = server.get("display")
        if display_raw is not None and not isinstance(display_raw, dict):
            raise SettingsBackupValidationError("显示设置分区必须是对象。")
        display_source = display_raw if isinstance(display_raw, dict) else {}
        self._clean_unknown_keys(display_source, {"date_format", "employee_label_fields"}, "server.display", warnings)
        if display_raw is None:
            warnings.append("备份缺少显示设置，已使用当前版本默认值。")
        display = normalize_display_settings(display_source)

        scheduling = server.get("scheduling_rules")
        if scheduling is not None and not isinstance(scheduling, dict):
            raise SettingsBackupValidationError("排班规则分区必须是对象。")
        scheduling_source = scheduling if isinstance(scheduling, dict) else {}
        self._clean_unknown_keys(scheduling_source, {"template_hint", "template_id", "rules"}, "server.scheduling_rules", warnings)
        template_hint = str(scheduling_source.get("template_hint", scheduling_source.get("template_id", "")) or "").strip()
        if len(template_hint) > 80:
            raise SettingsBackupValidationError("模板提示过长。")
        rows = self._normalized_rule_rows(scheduling_source.get("rules"), warnings)
        if template_hint and template_hint not in RULE_TEMPLATE_MAP:
            warnings.append(f"原模板「{template_hint}」已不存在；实际规则将恢复为自定义。")
            template_hint = ""
        resolved_template = RuleService(self.db).resolve_template_id(rows, template_hint)
        if template_hint and not resolved_template:
            warnings.append("备份中的实际规则已偏离模板；将按自定义规则恢复。")

        normalized = {
            "server": {
                "display": display,
                "staffing_policy": self._normalized_staffing(server.get("staffing_policy"), warnings),
                "scheduling_rules": {
                    "template_hint": resolved_template,
                    "rules": self._rule_export_rows(rows),
                },
            },
            "local": normalize_local_preferences(local_source),
        }
        return normalized, list(dict.fromkeys(warnings)), migrated_from

    @staticmethod
    def _changes(current: dict[str, Any], target: dict[str, Any]) -> list[dict[str, Any]]:
        changes: list[dict[str, Any]] = []
        current_server = current["server"]
        target_server = target["server"]
        display_count = sum(
            current_server["display"].get(key) != target_server["display"].get(key)
            for key in ("date_format", "employee_label_fields")
        )
        if display_count:
            changes.append({"section": "display", "title": "显示偏好", "summary": f"将更新 {display_count} 项显示设置", "changed_count": display_count})

        current_policy = current_server["staffing_policy"]
        target_policy = target_server["staffing_policy"]
        if current_policy != target_policy:
            summary = f"日期规则 {len(current_policy.get('holidays') or [])} → {len(target_policy.get('holidays') or [])} 条"
            changes.append({"section": "staffing", "title": "节假日与调休工作日", "summary": summary, "changed_count": 1})

        current_rules = current_server["scheduling_rules"]
        target_rules = target_server["scheduling_rules"]
        current_by_key = {item["rule_key"]: item for item in current_rules.get("rules") or []}
        target_by_key = {item["rule_key"]: item for item in target_rules.get("rules") or []}
        changed_rules = sum(current_by_key.get(key) != target_by_key.get(key) for key in set(current_by_key) | set(target_by_key))
        template_changed = current_rules.get("template_hint") != target_rules.get("template_hint")
        if changed_rules or template_changed:
            template_label = target_rules.get("template_hint") or "自定义"
            changes.append({"section": "rules", "title": "排班规则", "summary": f"{changed_rules} 条规则变化；恢复为「{template_label}」", "changed_count": changed_rules + int(template_changed)})

        local_count = sum(current["local"].get(key) != target["local"].get(key) for key in ("theme", "window_size"))
        if local_count:
            changes.append({"section": "local", "title": "本机偏好", "summary": f"将更新 {local_count} 项主题或窗口设置", "changed_count": local_count})
        return changes

    @staticmethod
    def _validate_path(path: Path, *, must_exist: bool) -> Path:
        resolved = path.expanduser().resolve()
        if resolved.suffix.lower() != ".json":
            raise SettingsBackupValidationError("设置备份只支持 JSON 文件。")
        if must_exist:
            if not resolved.is_file():
                raise SettingsBackupValidationError("找不到所选设置备份文件。")
        elif not resolved.parent.is_dir():
            raise SettingsBackupValidationError("保存目录不存在。")
        return resolved

    def export_file(self, path: Path, local_preferences: object) -> dict[str, Any]:
        target = self._validate_path(path, must_exist=False)
        local = normalize_local_preferences(local_preferences)
        with self.db.session() as conn:
            server = self._server_snapshot_from_conn(conn)
        package = {
            "format": SETTINGS_BACKUP_FORMAT,
            "version": SETTINGS_BACKUP_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "sections": {"server": server, "local": local},
        }
        encoded = json.dumps(package, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
        if len(encoded) > SETTINGS_BACKUP_MAX_BYTES:
            raise SettingsBackupValidationError("设置备份内容超过大小限制。")
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_bytes(encoded)
            os.replace(temporary, target)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        return {"path": str(target), "format_version": SETTINGS_BACKUP_VERSION, "content_digest": self._digest(package["sections"])}

    def _read_file(self, path: Path) -> object:
        source = self._validate_path(path, must_exist=True)
        size = source.stat().st_size
        if size <= 0:
            raise SettingsBackupValidationError("设置备份文件为空。")
        if size > SETTINGS_BACKUP_MAX_BYTES:
            raise SettingsBackupValidationError("设置备份文件超过 256 KB 大小限制。")
        try:
            return json.loads(source.read_text(encoding="utf-8"))
        except UnicodeDecodeError as exc:
            raise SettingsBackupValidationError("设置备份必须使用 UTF-8 编码。") from exc
        except json.JSONDecodeError as exc:
            raise SettingsBackupValidationError("设置备份 JSON 已损坏。") from exc

    def _purge_previews(self) -> None:
        cutoff = time.monotonic() - SETTINGS_BACKUP_PREVIEW_TTL_SECONDS
        expired = [key for key, item in self._previews.items() if float(item.get("created_monotonic") or 0) < cutoff]
        for key in expired:
            self._previews.pop(key, None)
        if len(self._previews) > 32:
            oldest = sorted(self._previews.items(), key=lambda item: float(item[1].get("created_monotonic") or 0))
            for key, _item in oldest[:-32]:
                self._previews.pop(key, None)

    def preview_file(self, path: Path, current_local_preferences: object) -> dict[str, Any]:
        current_local = normalize_local_preferences(current_local_preferences)
        target, warnings, migrated_from = self._normalize_package(self._read_file(path))
        with self.db.session() as conn:
            current_server = self._server_snapshot_from_conn(conn)
        current = {"server": current_server, "local": current_local}
        baseline_version = self._baseline_version(current_server, current_local)
        content_digest = self._digest(target)
        preview_id = uuid.uuid4().hex
        record = {
            "created_monotonic": time.monotonic(),
            "target": target,
            "baseline_version": baseline_version,
            "content_digest": content_digest,
            "warnings": warnings,
            "migrated_from_version": migrated_from,
        }
        with self._preview_lock:
            self._purge_previews()
            self._previews[preview_id] = record
        changes = self._changes(current, target)
        return {
            "preview_id": preview_id,
            "content_digest": content_digest,
            "baseline_version": baseline_version,
            "format_version": SETTINGS_BACKUP_VERSION,
            "migrated_from_version": migrated_from,
            "ready": True,
            "has_changes": bool(changes),
            "changes": changes,
            "warnings": warnings,
        }

    def apply_preview(
        self,
        preview_id: str,
        content_digest: str,
        baseline_version: str,
        current_local_preferences: object,
    ) -> dict[str, Any]:
        current_local = normalize_local_preferences(current_local_preferences)
        with self._preview_lock:
            self._purge_previews()
            record = self._previews.get(preview_id)
            if record is None:
                raise SettingsBackupStaleError("导入预览已过期，请重新选择备份文件。")
            target = deepcopy(record["target"])
            if content_digest != record["content_digest"] or baseline_version != record["baseline_version"]:
                raise SettingsBackupStaleError("导入预览内容不一致，请重新预览。")

        with self.db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current_server = self._server_snapshot_from_conn(conn)
            current_baseline = self._baseline_version(current_server, current_local)
            if current_baseline != baseline_version:
                raise SettingsBackupStaleError("设置已在预览后发生变化；当前设置未被覆盖，请重新预览。")

            target_server = target["server"]
            app_repo = AppRepository(conn)
            app_repo.set_json("ui_settings", target_server["display"])
            target_policy = target_server["staffing_policy"]
            app_repo.save_staffing_policy(target_policy["holidays"])
            target_rules = target_server["scheduling_rules"]
            rows = self._normalized_rule_rows(target_rules["rules"], [])
            rules_payload = RuleService(self.db).save_settings_with_conn(
                conn,
                rows,
                str(target_rules.get("template_hint") or ""),
            )
            saved_server = self._server_snapshot_from_conn(conn)

        with self._preview_lock:
            self._previews.pop(preview_id, None)
        schedule_input_changed = (
            current_server["staffing_policy"] != target["server"]["staffing_policy"]
            or current_server["scheduling_rules"] != target["server"]["scheduling_rules"]
        )
        return {
            "applied": True,
            "content_digest": content_digest,
            "server": saved_server,
            "local_preferences": target["local"],
            "rule_settings": rules_payload,
            "schedule_input_changed": schedule_input_changed,
            "warnings": list(record.get("warnings") or []),
        }
