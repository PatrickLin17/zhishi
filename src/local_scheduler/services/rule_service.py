from __future__ import annotations

from local_scheduler.db import Database
from local_scheduler.repositories import AppRepository, ScheduleRepository
from local_scheduler.rules import (
    DEFAULT_RULE_MAP,
    DEFAULT_RULE_TEMPLATE_ID,
    RULE_TEMPLATE_MAP,
    RULE_TEMPLATES,
    RULE_TEMPLATE_CONFIG_KEY,
    RULE_PRIORITY_LAYERS,
    RULE_WEIGHT_OPTIONS,
    apply_rule_template_to_rows,
    get_rule_template,
    rule_rows_with_metadata,
    rule_template_to_dict,
)


class RuleService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def rule_rows(self) -> list[dict]:
        with self.db.session() as conn:
            return ScheduleRepository(conn).list_rule_rows()

    @staticmethod
    def _template_from_id(template_id: str) -> dict | None:
        template = RULE_TEMPLATE_MAP.get(template_id)
        return rule_template_to_dict(template) if template else None

    def settings_payload_from_conn(self, conn) -> dict:
        app_repo = AppRepository(conn)
        selected = app_repo.get_json(RULE_TEMPLATE_CONFIG_KEY, {}) or {}
        active_template_id = str(selected.get("template_id") or "")
        active_template = self._template_from_id(active_template_id)
        return {
            "rows": rule_rows_with_metadata(ScheduleRepository(conn).list_rule_rows()),
            "active_template_id": active_template_id if active_template else "",
            "active_template": active_template,
            "templates": [rule_template_to_dict(template) for template in RULE_TEMPLATES],
            "priority_layers": RULE_PRIORITY_LAYERS,
            "weight_options": RULE_WEIGHT_OPTIONS,
        }

    def settings_payload(self) -> dict:
        with self.db.session() as conn:
            return self.settings_payload_from_conn(conn)

    def template_payload(self) -> dict:
        with self.db.session() as conn:
            app_repo = AppRepository(conn)
            selected = app_repo.get_json(RULE_TEMPLATE_CONFIG_KEY, {}) or {}
            active_template_id = str(selected.get("template_id") or "")
            active_template = self._template_from_id(active_template_id)
            return {
                "active_template_id": active_template["template_id"] if active_template else "",
                "active_template": active_template,
                "templates": [rule_template_to_dict(template) for template in RULE_TEMPLATES],
            }

    def preview_template(self, template_id: str) -> dict:
        if template_id not in RULE_TEMPLATE_MAP:
            raise ValueError(f"Unsupported rule template: {template_id}")
        with self.db.session() as conn:
            rows = apply_rule_template_to_rows(ScheduleRepository(conn).list_rule_rows(), template_id)
        return {
            "template": rule_template_to_dict(RULE_TEMPLATE_MAP[template_id]),
            "rows": rule_rows_with_metadata(rows),
        }

    @staticmethod
    def _row_signature(row: dict) -> tuple:
        import json

        try:
            params = json.loads(str(row.get("params_json") or "{}"))
        except json.JSONDecodeError:
            params = {}
        return (
            str(row.get("rule_key") or ""),
            bool(int(row.get("is_enabled") or 0)),
            int(float(row.get("weight") or 0)),
            json.dumps(params if isinstance(params, dict) else {}, ensure_ascii=False, sort_keys=True),
        )

    def resolve_template_id(self, rows: list[dict], template_id: str = "") -> str:
        self._validate_rows(rows)
        selected_template_id = template_id if template_id in RULE_TEMPLATE_MAP else ""
        if selected_template_id:
            expected = rule_rows_with_metadata(apply_rule_template_to_rows([], selected_template_id))
            expected_by_key = {row["rule_key"]: self._row_signature(row) for row in expected}
            provided_by_key = {row["rule_key"]: self._row_signature(row) for row in rows}
            visible_keys = set(provided_by_key)
            if visible_keys != set(expected_by_key) or any(provided_by_key[key] != expected_by_key[key] for key in visible_keys):
                selected_template_id = ""
        return selected_template_id

    def save_settings_with_conn(self, conn, rows: list[dict], template_id: str = "") -> dict:
        selected_template_id = self.resolve_template_id(rows, template_id)
        ScheduleRepository(conn).save_rule_rows(rows)
        AppRepository(conn).set_json(RULE_TEMPLATE_CONFIG_KEY, {"template_id": selected_template_id})
        return self.settings_payload_from_conn(conn)

    def save_settings(self, rows: list[dict], template_id: str = "") -> dict:
        with self.db.session() as conn:
            return self.save_settings_with_conn(conn, rows, template_id)

    def save_rule_rows(self, rows: list[dict]) -> int:
        self._validate_rows(rows)
        with self.db.session() as conn:
            saved = ScheduleRepository(conn).save_rule_rows(rows)
            AppRepository(conn).set_json(RULE_TEMPLATE_CONFIG_KEY, {"template_id": ""})
            return saved

    @staticmethod
    def _validate_rows(rows: list[dict]) -> None:
        for row in rows:
            key = str(row.get("rule_key") or "")
            if key not in DEFAULT_RULE_MAP:
                continue
            try:
                weight = int(float(row.get("weight") or 0))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 的影响力必须是数字。") from exc
            if weight < 0:
                raise ValueError(f"{key} 的影响力不能小于 0。")
            import json
            try:
                params = json.loads(str(row.get("params_json") or "{}"))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{key} 的参数格式无效。") from exc
            if not isinstance(params, dict):
                raise ValueError(f"{key} 的参数格式无效。")
            allowed = set(DEFAULT_RULE_MAP[key].params)
            params = {name: value for name, value in params.items() if name in allowed}
            if key == "H02" and int(params.get("max_days", 6)) < 1:
                raise ValueError("连续工作上限必须至少为 1 天。")
            if key == "H03" and float(params.get("min_hours", 11)) < 1:
                raise ValueError("班次间隔必须至少为 1 小时。")
            if key == "H04" and not 0 <= int(params.get("rest_days", 2)) <= 7:
                raise ValueError("完整 7 天的休息目标必须在 0 到 7 天之间。")
            row["params_json"] = json.dumps(params, ensure_ascii=False)

    def reset_rule_rows(self) -> int:
        with self.db.session() as conn:
            saved = ScheduleRepository(conn).reset_rule_rows_to_defaults()
            AppRepository(conn).set_json(RULE_TEMPLATE_CONFIG_KEY, {"template_id": DEFAULT_RULE_TEMPLATE_ID})
            return saved

    def apply_template(self, template_id: str) -> dict:
        if template_id not in RULE_TEMPLATE_MAP:
            raise ValueError(f"Unsupported rule template: {template_id}")
        template = rule_template_to_dict(get_rule_template(template_id))
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            rows = apply_rule_template_to_rows(repo.list_rule_rows(), template["template_id"])
            saved = repo.save_rule_rows(rows)
            AppRepository(conn).set_json(RULE_TEMPLATE_CONFIG_KEY, {"template_id": template["template_id"]})
            return {"saved": saved, "active_template_id": template["template_id"], "active_template": template}

    def rest_debt_rows(self, cycle_id: int | None = None) -> list[dict]:
        with self.db.session() as conn:
            return [dict(row) for row in ScheduleRepository(conn).list_rest_debt_rows(cycle_id)]
