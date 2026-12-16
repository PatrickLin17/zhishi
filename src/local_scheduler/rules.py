from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any


@dataclass(frozen=True)
class RuleDefinition:
    rule_key: str
    rule_name: str
    category: str
    priority: int
    is_enabled: bool
    weight: int
    params: dict[str, Any]
    description: str


@dataclass(frozen=True)
class RuleTemplateDefinition:
    template_id: str
    template_name: str
    description: str
    rule_overrides: dict[str, dict[str, Any]]
    weight_overrides: dict[str, int]
    risk_note: str
    suitable_for: list[str]


DEFAULT_RULES: list[RuleDefinition] = [
    RuleDefinition("H01", "流入量承接", "hard", 1, True, 0, {}, "有流入量预测时，已排人员产能要覆盖预测量。"),
    RuleDefinition("H02", "连续工作上限", "hard", 2, True, 0, {"max_days": 6}, "连续工作不超过 6 天。"),
    RuleDefinition("H03", "班次间隔", "hard", 3, True, 0, {"min_hours": 11}, "两班之间至少隔 11 小时。"),
    RuleDefinition("H04", "休息目标与欠休", "hard", 4, True, 0, {"rest_days": 2}, "每个完整 7 天尽量休足 2 天；不足记欠休，后续补回。"),
    RuleDefinition("H05", "假期与不可排保护", "hard", 5, True, 0, {}, "请假、不可排、离职后日期不自动排班。"),
    RuleDefinition("H06", "人手上下限", "hard", 6, True, 0, {}, "各班次尽量满足已确认的最低/最高人数。"),
    RuleDefinition("H07", "岗位资格保护", "hard", 7, True, 0, {}, "人员岗位必须匹配班次岗位。"),
    RuleDefinition("H08", "每人每天一班", "hard", 8, True, 0, {}, "每人每天最多 1 个班次。"),
    RuleDefinition(
        "H09",
        "TL覆盖",
        "hard",
        9,
        False,
        0,
        {"tl_keywords": ["TL"], "early_shift_codes": [], "late_shift_codes": []},
        "识别到 TL 时，每天早班、晚班都要有 TL。",
    ),
    RuleDefinition(
        "H10",
        "二线升投中13",
        "hard",
        10,
        False,
        0,
        {"shengtou_keywords": ["升投"], "mid13_shift_codes": ["中13"]},
        "识别到升投人员时，每天至少 1 人覆盖中13。",
    ),
    RuleDefinition("S01", "排班需求优先", "soft", 11, True, 2000, {}, "尽量满足员工提交的排班、休息和上班需求。"),
    RuleDefinition("S02", "避免连续工作6天", "soft", 12, True, 900, {}, "尽量避免连续工作 6 天；硬上限由「连续工作上限」决定。"),
    RuleDefinition("S03", "不拆单休", "soft", 13, True, 750, {}, "尽量避免工作日之间只休一天。"),
    RuleDefinition("S04", "不晚到早切换", "soft", 14, True, 700, {}, "尽量避免晚班后接早班。"),
    RuleDefinition("S05", "备注中的长期班次偏好", "soft", 15, False, 0, {}, "历史规则：备注里的班次偏好不再解析。"),
    RuleDefinition("S06", "连休保障", "soft", 16, False, 0, {}, "历史规则：当前不再提供设置入口。"),
    RuleDefinition("S07", "升投中13均衡", "soft", 17, False, 500, {}, "历史规则：新排班统一用班次轮换公平。"),
    RuleDefinition("S08", "周末公平", "soft", 18, True, 450, {}, "周期内周末工作天数尽量公平。"),
    RuleDefinition("S09", "班次尽量均匀", "soft", 19, True, 360, {}, "各班次在够资格的人之间尽量均匀。"),
    RuleDefinition("S10", "BackUp公平", "soft", 20, True, 330, {}, "Backup 支援次数尽量均匀。"),
    RuleDefinition("S11", "班次时段尽量连贯", "soft", 21, True, 900, {}, "同一人短期再上班尽量同时段；休满 2 天可自然换班。"),
]

DEFAULT_RULE_MAP = {rule.rule_key: rule for rule in DEFAULT_RULES}
ALWAYS_ON_RULE_KEYS = frozenset({"H05", "H06", "H07", "H08"})
RETIRED_RULE_KEYS = frozenset({"H09", "H10", "S05", "S06", "S07"})
DEFAULT_RULE_TEMPLATE_ID = "balanced"
RULE_TEMPLATE_CONFIG_KEY = "rule_template"


RULE_WEIGHT_OPTIONS: list[dict[str, Any]] = [
    {"level": "lower", "label": "较低", "weight": 300, "description": "较容易让步。"},
    {"level": "medium", "label": "适中", "weight": 900, "description": "日常折中。"},
    {"level": "higher", "label": "较高", "weight": 1600, "description": "更倾向优先满足。"},
]

RULE_PRIORITY_LAYERS: list[dict[str, Any]] = [
    {
        "layer_id": "absolute_protection",
        "order": 1,
        "title": "资格与不可排保护",
        "protects": "请假、不可排、离职后日期、岗位资格、同日重复排班。",
        "tries": "始终生效，不能关闭。",
        "conflict": "下层不能推翻。",
        "rule_keys": ["H05", "H07", "H08"],
    },
    {
        "layer_id": "staffing",
        "order": 2,
        "title": "保障人手",
        "protects": "已确认的最低/最高人数和流入量承接。",
        "tries": "缺人时先暴露覆盖缺口，再让低层在可行人员里取舍。",
        "conflict": "高于个人偏好、公平和连贯。",
        "rule_keys": ["H01", "H06"],
    },
    {
        "layer_id": "rest_safety",
        "order": 3,
        "title": "休息与疲劳风险",
        "protects": "连续工作天数、班次间隔和休息目标。",
        "tries": "能覆盖人手时，避免连上 6 天和晚班接早班。",
        "conflict": "高于公平、个人需求和连贯。",
        "rule_keys": ["H02", "H03", "H04", "S02", "S04"],
    },
    {
        "layer_id": "fairness",
        "order": 4,
        "title": "团队公平",
        "protects": "周末工作和跨岗支援负担。",
        "tries": "只在更高层目标可接受时比较人员差异。",
        "conflict": "同层才比影响力。",
        "rule_keys": ["S08", "S10"],
    },
    {
        "layer_id": "employee_needs",
        "order": 5,
        "title": "员工明确需求",
        "protects": "已采用的请休、上班和指定班次需求。",
        "tries": "确认请假等已在最高层；普通愿望这里尽量满足。",
        "conflict": "普通愿望不能推翻覆盖和休息。",
        "rule_keys": ["S01"],
    },
    {
        "layer_id": "experience",
        "order": 6,
        "title": "班表体验",
        "protects": "休息形态、班次均匀和短期连贯。",
        "tries": "先比较人员分布，再让同一人短期班次连贯。",
        "conflict": "最低层；休满 2 天或明确需求可覆盖连贯性。",
        "rule_keys": ["S03", "S09", "S11"],
    },
]


RULE_TEMPLATES: list[RuleTemplateDefinition] = [
    RuleTemplateDefinition(
        template_id="balanced",
        template_name="日常平衡",
        description="覆盖、需求、休息的日常折中。",
        rule_overrides={
            "H02": {"is_enabled": True, "params": {"max_days": 6}},
            "H03": {"is_enabled": True, "params": {"min_hours": 11}},
            "H04": {"is_enabled": True, "params": {"rest_days": 2}},
            "S01": {"is_enabled": True},
            "S08": {"is_enabled": True},
            "S09": {"is_enabled": True},
            "S10": {"is_enabled": True},
            "S11": {"is_enabled": True},
        },
        weight_overrides={"S01": 900, "S02": 900, "S03": 900, "S04": 900, "S08": 300, "S09": 300, "S10": 300, "S11": 900},
        risk_note="极端缺人时，覆盖和偏好可能同时让步。",
        suitable_for=["日常排班", "需求与人力稳定"],
    ),
    RuleTemplateDefinition(
        template_id="coverage_first",
        template_name="保障人手",
        description="优先保覆盖和轮换，必要时牺牲个人愿望。",
        rule_overrides={
            "H01": {"is_enabled": True},
            "H06": {"is_enabled": True},
            "S01": {"is_enabled": False},
            "S09": {"is_enabled": True},
            "S11": {"is_enabled": True},
        },
        weight_overrides={"S01": 300, "S02": 300, "S03": 300, "S04": 300, "S08": 300, "S09": 1600, "S10": 300, "S11": 300},
        risk_note="更容易牺牲普通愿望；强规则不会被绕过。",
        suitable_for=["大促或高流入量", "临时缺人"],
    ),
    RuleTemplateDefinition(
        template_id="preference_first",
        template_name="优先照顾员工需求",
        description="覆盖允许时，尽量满足已采用的需求。",
        rule_overrides={
            "S01": {"is_enabled": True},
            "S11": {"is_enabled": True},
        },
        weight_overrides={"S01": 1600, "S02": 900, "S03": 900, "S04": 900, "S08": 300, "S09": 300, "S10": 300, "S11": 1600},
        risk_note="普通愿望仍不能推翻人手和休息。",
        suitable_for=["需求集中", "提高满足率"],
    ),
]

RULE_TEMPLATE_MAP = {template.template_id: template for template in RULE_TEMPLATES}


@dataclass(frozen=True)
class RuleConfig:
    rule_key: str
    is_enabled: bool
    weight: int
    params: dict[str, Any]


def rule_template_to_dict(template: RuleTemplateDefinition) -> dict[str, Any]:
    return {
        "template_id": template.template_id,
        "template_name": template.template_name,
        "description": template.description,
        "rule_overrides": template.rule_overrides,
        "weight_overrides": template.weight_overrides,
        "risk_note": template.risk_note,
        "suitable_for": template.suitable_for,
    }


def rule_weight_level(weight: int) -> str:
    options = sorted(RULE_WEIGHT_OPTIONS, key=lambda item: int(item["weight"]))
    return min(options, key=lambda item: abs(int(item["weight"]) - int(weight or 0)))["level"]


def rule_rows_with_metadata(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    layer_by_rule = {
        rule_key: str(layer["layer_id"])
        for layer in RULE_PRIORITY_LAYERS
        for rule_key in layer["rule_keys"]
    }
    visible: list[dict[str, Any]] = []
    for raw in rows:
        key = str(raw.get("rule_key") or "")
        if key in RETIRED_RULE_KEYS:
            continue
        row = dict(raw)
        row["layer_id"] = layer_by_rule.get(key, "")
        row["can_disable"] = key not in ALWAYS_ON_RULE_KEYS
        row["can_adjust_weight"] = row.get("category") == "soft"
        row["weight_level"] = rule_weight_level(int(row.get("weight") or 0)) if row["can_adjust_weight"] else ""
        visible.append(row)
    return visible


def get_rule_template(template_id: str | None) -> RuleTemplateDefinition:
    return RULE_TEMPLATE_MAP.get(str(template_id or "").strip()) or RULE_TEMPLATE_MAP[DEFAULT_RULE_TEMPLATE_ID]


def apply_rule_template_to_rows(rows: list[dict[str, Any]], template_id: str) -> list[dict[str, Any]]:
    template = get_rule_template(template_id)
    next_rows: list[dict[str, Any]] = []
    for default in default_rule_rows():
        # A template is a complete, deterministic configuration.  Starting
        # from the canonical defaults prevents a previous template or manual
        # edit from silently leaking into the next selection.
        row = dict(default)
        override = template.rule_overrides.get(default["rule_key"], {})
        if "is_enabled" in override:
            row["is_enabled"] = 1 if bool(override["is_enabled"]) else 0
        if default["rule_key"] in template.weight_overrides:
            row["weight"] = int(template.weight_overrides[default["rule_key"]])
        if "params" in override:
            params = {}
            try:
                loaded = json.loads(str(row.get("params_json") or "{}"))
                if isinstance(loaded, dict):
                    params.update(loaded)
            except json.JSONDecodeError:
                pass
            params.update(override["params"] if isinstance(override["params"], dict) else {})
            row["params_json"] = json.dumps(params, ensure_ascii=False)
        if default["rule_key"] in RETIRED_RULE_KEYS:
            row["is_enabled"] = 0
        elif default["rule_key"] in ALWAYS_ON_RULE_KEYS:
            row["is_enabled"] = 1
        next_rows.append(row)
    return next_rows


def default_rule_rows() -> list[dict[str, Any]]:
    return [
        {
            "rule_key": rule.rule_key,
            "rule_name": rule.rule_name,
            "category": rule.category,
            "priority": rule.priority,
            "is_enabled": 1 if rule.is_enabled else 0,
            "weight": rule.weight,
            "params_json": json.dumps(rule.params, ensure_ascii=False),
            "description": rule.description,
        }
        for rule in DEFAULT_RULES
    ]


def rule_configs_from_rows(rows: list[dict[str, Any]]) -> dict[str, RuleConfig]:
    result: dict[str, RuleConfig] = {}
    for definition in DEFAULT_RULES:
        result[definition.rule_key] = RuleConfig(
            rule_key=definition.rule_key,
            is_enabled=definition.is_enabled,
            weight=definition.weight,
            params=dict(definition.params),
        )
    for row in rows:
        key = str(row.get("rule_key") or "").strip()
        if not key:
            continue
        params_raw = row.get("params_json") or "{}"
        try:
            params = json.loads(str(params_raw))
        except json.JSONDecodeError:
            params = {}
        definition = DEFAULT_RULE_MAP.get(key)
        if key in RETIRED_RULE_KEYS:
            enabled = False
        elif key in ALWAYS_ON_RULE_KEYS:
            enabled = True
        else:
            enabled = bool(int(row.get("is_enabled") or 0))
        allowed_params = set((definition.params if definition else {}).keys())
        result[key] = RuleConfig(
            rule_key=key,
            is_enabled=enabled,
            weight=int(row.get("weight") or 0),
            params={name: value for name, value in params.items() if name in allowed_params} if isinstance(params, dict) else {},
        )
    return result


def rule_enabled(rules: dict[str, RuleConfig], key: str) -> bool:
    config = rules.get(key)
    return bool(config and config.is_enabled)


def rule_weight(rules: dict[str, RuleConfig], key: str, default: int = 0) -> int:
    config = rules.get(key)
    if not config or not config.is_enabled:
        return 0
    return int(config.weight or default)


def rule_params(rules: dict[str, RuleConfig], key: str) -> dict[str, Any]:
    config = rules.get(key)
    if not config:
        definition = DEFAULT_RULE_MAP.get(key)
        return dict(definition.params) if definition else {}
    return dict(config.params)
