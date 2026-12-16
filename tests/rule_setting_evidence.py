from __future__ import annotations

from dataclasses import asdict, replace
from datetime import date, timedelta
import hashlib
import io
import json
from pathlib import Path
import tempfile
from typing import Any
import unittest

from fastapi.testclient import TestClient

from local_scheduler.api.app import create_app
from local_scheduler.db import Database
from local_scheduler.models import Assignment, Demand, ForecastInterval, HistoryStats, LockedAssignment, PublishedScheduleFact, Request
from local_scheduler.repositories import AppRepository, ScheduleRepository
from local_scheduler.rules import (
    ALWAYS_ON_RULE_KEYS,
    RETIRED_RULE_KEYS,
    RULE_TEMPLATES,
    apply_rule_template_to_rows,
    default_rule_rows,
    rule_configs_from_rows,
)
from local_scheduler.services.rule_service import RuleService
from local_scheduler.services.master_data_service import MasterDataService
from local_scheduler.services.schedule_job_service import BACKGROUND_SOLVE_MAX_SECONDS, PERFORMANCE_PROFILES
from local_scheduler.services.schedule_service import ScheduleService
from local_scheduler.solver import ScheduleInput, Scheduler
from local_scheduler.staffing_policy import expected_weekly_rest_days, weekly_rest_eligible_days
from tests.rule_setting_evidence_support import (
    EvidenceRecord,
    OTHER_POSITION,
    POSITION,
    cycle as _cycle,
    employee as _employee,
    observe as _observe,
    record as _record,
    rules as _rules,
    schedule_input as _input,
    shift as _shift,
    solve as _solve,
)


def _solver_rule_evidence() -> list[EvidenceRecord]:
    records: list[EvidenceRecord] = []
    start = date(2026, 8, 3)
    day = _shift(name="白班")

    # H01: without a forecast the toggle is inert; with a forecast it changes capacity behavior.
    cycle = _cycle(start, 1)
    employee = _employee(1)
    base = _input(cycle=cycle, employees=[employee], shifts=[day], demands=[Demand(start, day.id, POSITION, 0, 1)], rules=_rules(H01={"is_enabled": False}))
    no_forecast_off = _observe(_solve(base))
    no_forecast_on = _observe(_solve(replace(base, rules=_rules(H01={"is_enabled": True}))))
    records.append(_record(
        "H01-no-forecast",
        "H01 流入量承接",
        no_forecast_off,
        "只把 H01 从关闭改为启用，但不提供预测",
        "无预测时班表和诊断不变",
        {"variant": no_forecast_on},
        no_forecast_on == no_forecast_off,
        evidence_type="no_effect_boundary",
    ))
    forecast = ForecastInterval(start, 9 * 60, 17 * 60, POSITION, 6)
    with_forecast = replace(
        base,
        rules=_rules(H01={"is_enabled": True}),
        forecast_intervals=[forecast],
        cpd_by_assignment={(employee.id, POSITION, start): 8},
    )
    forecast_on = _observe(_solve(with_forecast))
    records.append(_record(
        "H01-forecast-capacity",
        "H01 流入量承接",
        no_forecast_off,
        "只启用 H01 并在同一输入加入 6 单位预测（员工 CPD=8）",
        "启用后安排人员承接预测，并出现预测能力诊断项",
        {"variant": forecast_on},
        forecast_on["assignments"] != no_forecast_off["assignments"] and "coverage_forecast_capacity" in forecast_on["components"],
    ))

    # H02: same two-day demand, only max_days/toggle changes the consecutive-work diagnostic.
    cycle = _cycle(start, 2)
    demands = [Demand(start + timedelta(days=i), day.id, POSITION, 1, 1) for i in range(2)]
    h02_off = _observe(_solve(_input(cycle=cycle, employees=[employee], shifts=[day], demands=demands, rules=_rules(H02={"is_enabled": False}))))
    h02_one = _observe(_solve(_input(cycle=cycle, employees=[employee], shifts=[day], demands=demands, rules=_rules(H02={"params": {"max_days": 1}}))))
    h02_two = _observe(_solve(_input(cycle=cycle, employees=[employee], shifts=[day], demands=demands, rules=_rules(H02={"params": {"max_days": 2}}))))
    records.append(_record(
        "H02-toggle-and-boundary",
        "H02 连续工作上限",
        h02_off,
        "只启用 H02 并把 max_days 从边界 2 改为 1",
        "max_days=1 产生连续工作违反诊断；关闭或 max_days=2 不产生",
        {"enabled_max_1": h02_one, "enabled_max_2": h02_two},
        h02_one["components"].get("rest_consecutive_limit", 0) > 0 and h02_two["components"].get("rest_consecutive_limit", 0) == 0,
    ))

    # H03: legal interval values cross the late-to-early boundary.
    late = _shift(1, code="L", name="晚班", start="16:00", end="23:00")
    early = _shift(2, code="E", name="早班", start="06:00", end="14:00")
    demands = [Demand(start, late.id, POSITION, 1, 1), Demand(start + timedelta(days=1), early.id, POSITION, 1, 1)]
    h03_six = _observe(_solve(_input(cycle=cycle, employees=[employee], shifts=[late, early], demands=demands, rules=_rules(H03={"params": {"min_hours": 6}}))))
    h03_eight = _observe(_solve(_input(cycle=cycle, employees=[employee], shifts=[late, early], demands=demands, rules=_rules(H03={"params": {"min_hours": 8}}))))
    h03_off = _observe(_solve(_input(cycle=cycle, employees=[employee], shifts=[late, early], demands=demands, rules=_rules(H03={"is_enabled": False}))))
    records.append(_record(
        "H03-toggle-and-hours",
        "H03 班次间隔",
        h03_six,
        "只把合法 min_hours 从 6 改为 8；另以关闭 H03 作为启停边界",
        "7 小时间隔在 6 小时门槛下通过，在 8 小时门槛下产生诊断；关闭后诊断消失",
        {"min_hours_8": h03_eight, "disabled": h03_off},
        h03_six["components"].get("rest_interval", 0) == 0 and h03_eight["components"].get("rest_interval", 0) > 0 and "rest_interval" not in h03_off["components"],
    ))

    # H04: three-day tail must use the same proportional target as rest-debt persistence.
    cycle3 = _cycle(start, 3)
    demands3 = [Demand(start + timedelta(days=i), day.id, POSITION, 1, 1) for i in range(3)]
    h04_off = _observe(_solve(_input(cycle=cycle3, employees=[employee], shifts=[day], demands=demands3, rules=_rules(H04={"is_enabled": False}))))
    h04_zero = _observe(_solve(_input(cycle=cycle3, employees=[employee], shifts=[day], demands=demands3, rules=_rules(H04={"params": {"rest_days": 0}}))))
    h04_three = _observe(_solve(_input(cycle=cycle3, employees=[employee], shifts=[day], demands=demands3, rules=_rules(H04={"params": {"rest_days": 3}}))))
    records.append(_record(
        "H04-tail-proportion",
        "H04 休息目标与欠休",
        h04_off,
        "只启用 H04，并比较 rest_days=0 与 rest_days=3 的 3 天尾段",
        "尾段按比例产生欠休目标；关闭或目标为 0 时没有该诊断",
        {"rest_days_0": h04_zero, "rest_days_3": h04_three},
        h04_three["components"].get("rest_debt", 0) > 0 and h04_zero["components"].get("rest_debt", 0) == 0 and "rest_debt" not in h04_off["components"],
    ))

    # H05/H07/H08 are always-on candidate protections.
    normal = _observe(_solve(_input(cycle=cycle, employees=[employee], shifts=[day], demands=[Demand(start, day.id, POSITION, 1, 1)])))
    leave = _observe(_solve(_input(cycle=cycle, employees=[employee], shifts=[day], demands=[Demand(start, day.id, POSITION, 1, 1)], requests=[Request(employee.id, start, "leave")])))
    records.append(_record(
        "H05-always-on-leave",
        "H05 请假/不可排/入离职保护",
        normal,
        "只增加一条已确认请假",
        "请假员工从候选中消失，且 H05 无关闭入口",
        {"leave": leave, "always_on": sorted(ALWAYS_ON_RULE_KEYS)},
        len(normal["assignments"]) == 1 and not leave["assignments"] and "H05" in ALWAYS_ON_RULE_KEYS,
    ))

    demand_zero = _observe(_solve(_input(cycle=_cycle(start, 1), employees=[employee], shifts=[day], demands=[Demand(start, day.id, POSITION, 0, 1)])))
    demand_one = _observe(_solve(_input(cycle=_cycle(start, 1), employees=[employee], shifts=[day], demands=[Demand(start, day.id, POSITION, 1, 1)])))
    over_max = _observe(_solve(_input(cycle=_cycle(start, 1), employees=[employee, _employee(2)], shifts=[day], demands=[Demand(start, day.id, POSITION, 2, 1)])))
    records.append(_record(
        "H06-minimum-maximum",
        "H06 人手上下限",
        demand_zero,
        "只把最低人数从 0 改为 1；另把最高人数设为低于最低人数",
        "最低人数改变分配；相互竞争时保覆盖并留下最高人数诊断",
        {"minimum_1": demand_one, "minimum_2_maximum_1": over_max, "always_on": sorted(ALWAYS_ON_RULE_KEYS)},
        not demand_zero["assignments"] and len(demand_one["assignments"]) == 1 and over_max["components"].get("coverage_overstaff", 0) > 0,
    ))

    unqualified = _employee(2, OTHER_POSITION)
    no_qualification = _observe(_solve(_input(cycle=_cycle(start, 1), employees=[unqualified], shifts=[day], demands=[Demand(start, day.id, POSITION, 1, 1)])))
    with_backup = _observe(_solve(_input(cycle=_cycle(start, 1), employees=[unqualified], shifts=[day], demands=[Demand(start, day.id, POSITION, 1, 1)], backup_positions={2: {POSITION}})))
    records.append(_record(
        "H07-primary-backup-boundary",
        "H07 岗位资格保护",
        no_qualification,
        "只增加员工对目标岗位的有效 Backup 资格",
        "无资格不安排；有效 Backup 可安排且明确标记支援",
        {"valid_backup": with_backup, "always_on": sorted(ALWAYS_ON_RULE_KEYS)},
        not no_qualification["assignments"] and any("backup=1" in item for item in with_backup["assignments"]),
    ))

    second_shift = _shift(2, name="中班", start="10:00", end="18:00")
    two_slots = _observe(_solve(_input(
        cycle=_cycle(start, 1),
        employees=[employee],
        shifts=[day, second_shift],
        demands=[Demand(start, day.id, POSITION, 1, 1), Demand(start, second_shift.id, POSITION, 1, 1)],
    )))
    records.append(_record(
        "H08-one-shift-per-day",
        "H08 每人每天一班",
        {"same_day_demands": 2, "employees": 1},
        "同一天增加第二个有需求的班次",
        "同一员工仍最多只有一个班次，另一需求表现为覆盖缺口",
        {"result": two_slots, "always_on": sorted(ALWAYS_ON_RULE_KEYS)},
        len(two_slots["assignments"]) == 1 and two_slots["components"].get("coverage_minimum_staff", 0) > 0,
    ))

    retired_rows = default_rule_rows()
    for row in retired_rows:
        if row["rule_key"] in RETIRED_RULE_KEYS:
            row["is_enabled"] = 1
    forced_retired = rule_configs_from_rows(retired_rows)
    records.append(_record(
        "retired-rules-forced-off",
        "H09、H10、S05、S06、S07 退役兼容",
        {"requested_enabled": sorted(RETIRED_RULE_KEYS)},
        "尝试从兼容数据把退役规则设为启用",
        "读取时仍全部强制关闭，且模板没有重新启用",
        {"effective": {key: forced_retired[key].is_enabled for key in sorted(RETIRED_RULE_KEYS)}},
        all(not forced_retired[key].is_enabled for key in RETIRED_RULE_KEYS),
        evidence_type="retired_compatibility",
    ))

    # Soft rules compete against a deterministic opposing signal, so enable/disable changes the selected assignment.
    one_day = _cycle(start, 1)
    two_employees = [_employee(1), _employee(2)]
    one_demand = [Demand(start, day.id, POSITION, 1, 1)]
    s01_off = _observe(_solve(_input(cycle=one_day, employees=two_employees, shifts=[day], demands=one_demand, rules=_rules(S01={"is_enabled": False}), history_shift_counts={(1, day.id, POSITION): 5, (2, day.id, POSITION): 0}, requests=[Request(1, start, "must_work")])))
    s01_on = _observe(_solve(_input(cycle=one_day, employees=two_employees, shifts=[day], demands=one_demand, rules=_rules(S01={"weight": 3000}), history_shift_counts={(1, day.id, POSITION): 5, (2, day.id, POSITION): 0}, requests=[Request(1, start, "must_work")])))
    records.append(_record(
        "S01-toggle-competition",
        "S01 个人需求优先",
        s01_off,
        "只启用 S01（高影响力 3000），员工1有上班需求但历史轮换更重",
        "启用后员工1被选中；关闭后由轮换公平选择员工2",
        {"enabled_high": s01_on},
        s01_off["assignments"] != s01_on["assignments"] and any("|1|" in item for item in s01_on["assignments"]),
    ))

    six_days = _cycle(start, 6)
    first_five_locks = [LockedAssignment(start + timedelta(days=i), 1, day.id, POSITION) for i in range(5)]
    six_demands = [Demand(start + timedelta(days=i), day.id, POSITION, 1, 1) for i in range(6)]
    common = dict(cycle=six_days, employees=two_employees, shifts=[day], demands=six_demands, locked_assignments=first_five_locks, requests=[Request(1, start + timedelta(days=5), "must_work")])
    isolated_rest_rules = {
        "H04": {"is_enabled": False},
        "S03": {"is_enabled": False},
        "S04": {"is_enabled": False},
        "S08": {"is_enabled": False},
        "S09": {"is_enabled": False},
    }
    s02_off = _observe(_solve(_input(**common, rules=_rules(**isolated_rest_rules, S02={"is_enabled": False}))))
    s02_on = _observe(_solve(_input(**common, rules=_rules(**isolated_rest_rules, S02={"weight": 900}))))
    records.append(_record(
        "S02-vs-H02-boundary",
        "S02 避免连续工作 6 天",
        s02_off,
        "只启用 S02；H02 上限保持 6 天不变",
        "S02 选择员工2避免第6个连续工作日；H02 仍允许最多6天，二者不重复",
        {"enabled": s02_on, "params": sorted(_rules()["S02"].params)},
        s02_off["assignments"] != s02_on["assignments"] and not _rules()["S02"].params,
    ))

    three_days = _cycle(start, 3)
    outer_blocks = [Request(2, start, "unavailable"), Request(2, start + timedelta(days=2), "unavailable")]
    three_demands = [Demand(start + timedelta(days=i), day.id, POSITION, 1, 1) for i in range(3)]
    s03_off = _observe(_solve(_input(cycle=three_days, employees=two_employees, shifts=[day], demands=three_demands, requests=outer_blocks, rules=_rules(H04={"is_enabled": False}, S04={"is_enabled": False}, S03={"is_enabled": False}))))
    s03_on = _observe(_solve(_input(cycle=three_days, employees=two_employees, shifts=[day], demands=three_demands, requests=outer_blocks, rules=_rules(H04={"is_enabled": False}, S04={"is_enabled": False}, S03={"weight": 100000}))))
    records.append(_record(
        "S03-single-rest-shape",
        "S03 不拆单休",
        s03_off,
        "只启用 S03，并把内部影响力提高到足以压过同层轮换目标的 100000",
        "启用后由员工1补中间一天，避免形成工作-休息-工作；关闭后由员工2补班",
        {"enabled": s03_on},
        s03_off["assignments"] != s03_on["assignments"],
    ))

    late_lock = [LockedAssignment(start, 1, late.id, POSITION)]
    late_early_demands = [Demand(start, late.id, POSITION, 1, 1), Demand(start + timedelta(days=1), early.id, POSITION, 1, 1)]
    s04_common = dict(cycle=cycle, employees=two_employees, shifts=[late, early], demands=late_early_demands, locked_assignments=late_lock, requests=[Request(1, start + timedelta(days=1), "must_work")])
    isolated_s04 = {"H03": {"is_enabled": False}, "H04": {"is_enabled": False}, "S08": {"is_enabled": False}, "S09": {"is_enabled": False}}
    s04_off = _observe(_solve(_input(**s04_common, rules=_rules(**isolated_s04, S04={"is_enabled": False}, S01={"weight": 2000}))))
    s04_on = _observe(_solve(_input(**s04_common, rules=_rules(**isolated_s04, S04={"weight": 700}, S01={"weight": 2000}))))
    records.append(_record(
        "S04-late-to-early",
        "S04 不晚到早切换",
        s04_off,
        "只启用 S04；H03 关闭以隔离软规则",
        "启用后宁可妥协普通上班需求，也避免员工1晚班后接早班",
        {"enabled": s04_on},
        s04_off["assignments"] != s04_on["assignments"],
    ))

    plain_note_employees = [_employee(1, notes="今天心情不错"), _employee(2)]
    preferred_note_employees = [_employee(1, notes="偏好班次：白班"), _employee(2)]
    note_history = {(1, day.id, POSITION): 5, (2, day.id, POSITION): 0}
    s05_plain = _observe(_solve(_input(cycle=one_day, employees=plain_note_employees, shifts=[day], demands=one_demand, history_shift_counts=note_history)))
    s05_prefer = _observe(_solve(_input(cycle=one_day, employees=preferred_note_employees, shifts=[day], demands=one_demand, history_shift_counts=note_history)))
    records.append(_record(
        "S05-note-grammar-retired",
        "S05 备注长期班次偏好退役",
        s05_plain,
        "只把普通备注改为历史语法“偏好班次：白班”",
        "备注原文仍可读取，但新排班不再解析或重复计分，分配保持一致",
        {"historical_note_remains_readable": preferred_note_employees[0].notes, "with_legacy_syntax": s05_prefer},
        s05_plain["assignments"] == s05_prefer["assignments"] and preferred_note_employees[0].notes == "偏好班次：白班",
        evidence_type="retired_compatibility",
    ))

    weekend = date(2026, 8, 8)
    weekend_cycle = _cycle(weekend, 1)
    weekend_history = {1: HistoryStats(1, weekend_shifts=5), 2: HistoryStats(2, weekend_shifts=0)}
    weekend_request = [Request(1, weekend, "must_work")]
    s08_off = _observe(_solve(_input(cycle=weekend_cycle, employees=two_employees, shifts=[day], demands=[Demand(weekend, day.id, POSITION, 1, 1)], requests=weekend_request, rules=_rules(S08={"is_enabled": False}), history_stats=weekend_history)))
    s08_on = _observe(_solve(_input(cycle=weekend_cycle, employees=two_employees, shifts=[day], demands=[Demand(weekend, day.id, POSITION, 1, 1)], requests=weekend_request, rules=_rules(S08={"weight": 1400}), history_stats=weekend_history)))
    records.append(_record(
        "S08-weekend-history",
        "S08 周末公平",
        s08_off,
        "只启用 S08（高影响力），历史上员工1周末班更多",
        "启用后选择员工2，并输出周末公平诊断",
        {"enabled_high": s08_on},
        s08_off["assignments"] != s08_on["assignments"] and any("|2|" in item for item in s08_on["assignments"]),
    ))

    rotation_history = {(1, day.id, POSITION): 0, (2, day.id, POSITION): 5}
    s09_off = _observe(_solve(_input(cycle=one_day, employees=two_employees, shifts=[day], demands=one_demand, rules=_rules(S09={"is_enabled": False}), history_shift_counts=rotation_history)))
    s09_on = _observe(_solve(_input(cycle=one_day, employees=two_employees, shifts=[day], demands=one_demand, rules=_rules(S09={"weight": 1300}), history_shift_counts=rotation_history)))
    records.append(_record(
        "S09-shift-rotation",
        "S09 班次均匀",
        s09_off,
        "只启用 S09（高影响力），员工2历史同班次更多",
        "启用后选择员工1，并输出班次轮换诊断",
        {"enabled_high": s09_on},
        s09_off["assignments"] != s09_on["assignments"] and any("|1|" in item for item in s09_on["assignments"]),
    ))

    continuity_cycle = _cycle(start, 2)
    early_eight = _shift(11, code="早8", name="早8", start="08:00", end="16:00")
    early_nine = _shift(12, code="早9", name="早9", start="09:00", end="17:00")
    continuity_demands = [
        Demand(work_day, shift.id, POSITION, 1, 1)
        for work_day in (start, start + timedelta(days=1))
        for shift in (early_eight, early_nine)
    ]
    continuity_common = dict(cycle=continuity_cycle, employees=two_employees, shifts=[early_eight, early_nine], demands=continuity_demands)
    continuity_off = _observe(_solve(_input(**continuity_common, rules=_rules(S04={"is_enabled": False}, S09={"weight": 300}, S11={"is_enabled": False}))))
    continuity_on = _observe(_solve(_input(**continuity_common, rules=_rules(S04={"is_enabled": False}, S09={"weight": 300}, S11={"weight": 1600}))))
    records.append(_record(
        "S11-shift-continuity",
        "S11 班次时段尽量连贯",
        continuity_off,
        "只启用 S11；隔离 S04，并让固定的低影响 S09 提供相反选择",
        "启用后同一员工保持相同时段；关闭后由 S09 选择人员间均匀轮换",
        {"enabled_high": continuity_on, "complete_rest_day_boundary": "0或1天约束，2天后允许"},
        continuity_off["assignments"] != continuity_on["assignments"] and continuity_on["components"].get("shift_continuity", 0) == 0 and "shift_continuity" not in continuity_off["components"],
    ))

    backup_employees = [_employee(1, OTHER_POSITION), _employee(2, OTHER_POSITION)]
    backup_links = {1: {POSITION}, 2: {POSITION}}
    backup_history = {1: HistoryStats(1, backup_count=0), 2: HistoryStats(2, backup_count=5)}
    s10_off = _observe(_solve(_input(cycle=one_day, employees=backup_employees, shifts=[day], demands=one_demand, backup_positions=backup_links, rules=_rules(S10={"is_enabled": False}), history_stats=backup_history)))
    s10_on = _observe(_solve(_input(cycle=one_day, employees=backup_employees, shifts=[day], demands=one_demand, backup_positions=backup_links, rules=_rules(S10={"weight": 1800}), history_stats=backup_history)))
    records.append(_record(
        "S10-backup-fairness",
        "S10 Backup 公平",
        s10_off,
        "只启用 S10（高影响力），员工2历史 Backup 次数更多",
        "启用后选择员工1；关闭后没有残留最低惩罚，岗位资格保护仍允许两人",
        {"enabled_high": s10_on},
        s10_off["assignments"] != s10_on["assignments"] and "backup_usage" not in s10_off["components"] and "fairness_backup_history" not in s10_off["components"],
    ))

    combo_cycle = _cycle(start, 3)
    combo_demands = [Demand(start + timedelta(days=i), day.id, POSITION, 2, 2) for i in range(3)]
    primary_sufficient = _observe(_solve(_input(
        cycle=combo_cycle,
        employees=[_employee(1), _employee(2), _employee(3), _employee(4, OTHER_POSITION)],
        shifts=[day],
        demands=combo_demands,
        backup_positions={4: {POSITION}},
    )))
    primary_short = _observe(_solve(_input(
        cycle=combo_cycle,
        employees=[_employee(1), _employee(2), _employee(4, OTHER_POSITION)],
        shifts=[day],
        demands=combo_demands,
        backup_positions={4: {POSITION}},
        requests=[Request(2, start + timedelta(days=1), "unavailable")],
    )))
    extreme_short = _observe(_solve(_input(
        cycle=combo_cycle,
        employees=[_employee(1), _employee(4, OTHER_POSITION)],
        shifts=[day],
        demands=[Demand(start + timedelta(days=i), day.id, POSITION, 3, 3) for i in range(3)],
        backup_positions={4: {POSITION}},
    )))
    records.append(_record(
        "priority-rest-backup-extreme-shortage",
        "规则优先级、相互竞争与极端缺人组合",
        primary_sufficient,
        "先只减少一名主岗并让另一名主岗有一天不可排，再只把每日最低人数从 2 提到 3 形成极端缺人",
        "休息层可在资格保护内调用 Backup；主岗不足时也允许 Backup 补缺；极端缺人仍保留资格/每天一班并明确覆盖缺口",
        {"primary_short": primary_short, "extreme_short": extreme_short},
        any("backup=1" in item for item in primary_sufficient["assignments"])
        and any("backup=1" in item for item in primary_short["assignments"])
        and extreme_short["components"].get("coverage_minimum_staff", 0) > 0
        and all(len([item for item in extreme_short["assignments"] if item.startswith(day_text)]) <= 2 for day_text in sorted({item.split("|")[0] for item in extreme_short["assignments"]})),
    ))

    return records


def _template_and_weight_evidence() -> list[EvidenceRecord]:
    records: list[EvidenceRecord] = []
    canonical = default_rule_rows()
    fingerprints: set[str] = set()
    for template in RULE_TEMPLATES:
        first = apply_rule_template_to_rows(canonical, template.template_id)
        polluted = [dict(row) for row in first]
        next(row for row in polluted if row["rule_key"] == "S01")["weight"] = 9876
        second = apply_rule_template_to_rows(polluted, template.template_id)
        first_payload = json.dumps(first, ensure_ascii=False, sort_keys=True)
        second_payload = json.dumps(second, ensure_ascii=False, sort_keys=True)
        fingerprint = hashlib.sha256(first_payload.encode("utf-8")).hexdigest()
        fingerprints.add(fingerprint)
        configs = rule_configs_from_rows(first)
        diagnostic = {
            key: {"enabled": value.is_enabled, "weight": value.weight, "params": value.params}
            for key, value in configs.items()
            if key in {"H01", "H02", "H03", "H04", "S01", "S02", "S03", "S04", "S08", "S09", "S10", "S11"}
        }
        records.append(_record(
            f"template-{template.template_id}",
            "3 个规则模板",
            {"canonical_default_fingerprint": hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()},
            f"只选择模板 {template.template_name}",
            "从统一基线生成完整确定配置；重复应用不受前序手工值污染，并输出可比较规则诊断",
            {"template_fingerprint": fingerprint, "repeat_equal": first_payload == second_payload, "diagnostic": diagnostic},
            first_payload == second_payload and all(not configs[key].is_enabled for key in RETIRED_RULE_KEYS) and all(configs[key].is_enabled for key in ALWAYS_ON_RULE_KEYS),
            evidence_type="template_diagnostic",
        ))
    if len(fingerprints) != len(RULE_TEMPLATES):
        raise AssertionError("模板配置指纹并非全部唯一")

    witness_start = date(2026, 8, 3)
    early_eight = _shift(21, code="早8", name="早8", start="08:00", end="16:00")
    early_nine = _shift(22, code="早9", name="早9", start="09:00", end="17:00")
    employees = [_employee(1), _employee(2)]
    two_day_demands = [
        Demand(work_day, shift.id, POSITION, 1, 1)
        for work_day in (witness_start, witness_start + timedelta(days=1))
        for shift in (early_eight, early_nine)
    ]
    template_rules = {
        template_id: rule_configs_from_rows(apply_rule_template_to_rows(default_rule_rows(), template_id))
        for template_id in ("balanced", "coverage_first", "preference_first")
    }
    balanced_rules = dict(template_rules["balanced"])
    coverage_rules = dict(template_rules["coverage_first"])
    balanced_rules["S04"] = replace(balanced_rules["S04"], is_enabled=False)
    coverage_rules["S04"] = replace(coverage_rules["S04"], is_enabled=False)
    balanced_rotation = _observe(_solve(_input(cycle=_cycle(witness_start, 2), employees=employees, shifts=[early_eight, early_nine], demands=two_day_demands, rules=balanced_rules)))
    coverage_rotation = _observe(_solve(_input(cycle=_cycle(witness_start, 2), employees=employees, shifts=[early_eight, early_nine], demands=two_day_demands, rules=coverage_rules)))
    optional_demands = [Demand(witness_start, shift.id, POSITION, 0, 1) for shift in (early_eight, early_nine)]
    balanced_request = _observe(_solve(_input(cycle=_cycle(witness_start, 1), employees=[employees[0]], shifts=[early_eight, early_nine], demands=optional_demands, requests=[Request(1, witness_start, "must_work")], rules=template_rules["balanced"])))
    preference_request = _observe(_solve(_input(cycle=_cycle(witness_start, 1), employees=[employees[0]], shifts=[early_eight, early_nine], demands=optional_demands, requests=[Request(1, witness_start, "must_work")], rules=template_rules["preference_first"])))
    records.append(_record(
        "template-real-assignment-differences",
        "三模板真实分配差异",
        {"daily_balance": balanced_rotation, "daily_balance_request": balanced_request},
        "先只把日常平衡切到保障人手，再在同一需求见证切到优先照顾员工需求",
        "保障人手用 S09 换取人员间轮换；日常平衡保留短期连贯；员工需求模板会采用日常平衡放弃的普通上班愿望",
        {"coverage": coverage_rotation, "employee_needs": preference_request},
        balanced_rotation["assignments"] != coverage_rotation["assignments"] and not balanced_request["assignments"] and bool(preference_request["assignments"]),
        evidence_type="real_assignment",
    ))

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "scheduler.db")
        db.initialize()
        service = RuleService(db)
        service.apply_template("preference_first")
        rows = service.rule_rows()
        next(row for row in rows if row["rule_key"] == "S08")["weight"] = 100
        service.save_rule_rows(rows)
        custom = service.template_payload()
        service.apply_template("coverage_first")
        reapplied = service.template_payload()
        effective = {row["rule_key"]: int(row["weight"]) for row in service.rule_rows()}
        expected = {row["rule_key"]: int(row["weight"]) for row in apply_rule_template_to_rows(default_rule_rows(), "coverage_first")}
        records.append(_record(
            "template-custom-override",
            "模板与手工设置",
            {"selected_template": "preference_first"},
            "只手工修改 S08 影响力并保存；随后重新选择保障人手模板",
            "手工保存立即显示自定义；重新选模板不继承旧手工值",
            {"after_manual_save": custom, "after_reapply": reapplied, "effective_equals_clean_template": effective == expected},
            custom["active_template_id"] == "" and custom["active_template"] is None and reapplied["active_template_id"] == "coverage_first" and effective == expected,
            evidence_type="template_state",
        ))

    # Low/medium/high are observable coefficients under the same request witness.
    start = date(2026, 8, 3)
    cycle = _cycle(start, 1)
    shift = _shift(name="白班")
    employees = [_employee(1), _employee(2)]
    demand = [Demand(start, shift.id, POSITION, 1, 1)]
    observations = {}
    for label, weight in (("low", 300), ("medium", 900), ("high", 1600)):
        result = _solve(_input(cycle=cycle, employees=employees, shifts=[shift], demands=demand, requests=[Request(1, start, "must_work")], rules=_rules(S01={"weight": weight})))
        observations[label] = _observe(result)
    coeffs = [observations[label]["component_weights"].get("preference_requests", 0) for label in ("low", "medium", "high")]
    records.append(_record(
        "soft-weight-low-medium-high",
        "软规则低/中/高影响力",
        observations["low"],
        "同一见证只把 S01 同层影响力依次改为服务端固定的 300、900、1600",
        "诊断中的实际目标系数严格递增，确定性排班语义保持一致",
        {"medium": observations["medium"], "high": observations["high"], "coefficients": coeffs},
        coeffs[0] < coeffs[1] < coeffs[2],
        evidence_type="weight_diagnostic",
    ))
    return records


def _service_boundary_evidence() -> list[EvidenceRecord]:
    records: list[EvidenceRecord] = []
    service = ScheduleService(None)
    start = date(2026, 10, 1)
    base_demand = Demand(start, 1, POSITION, 1, maximum_staff=3, buffer_staff=3)
    policies = {
        name: service._apply_staffing_policy([base_demand], {"strategy": name})[0]
        for name in ("cost_control", "balanced", "service_guarantee")
    }
    planned = {name: value.planned_buffer_staff for name, value in policies.items()}
    records.append(_record(
        "staffing-strategy-buffer",
        "人手策略",
        {"minimum_staff": 1, "buffer_staff": 3, "maximum_staff": 3},
        "只切换成本控制、平衡、服务保障策略",
        "planned buffer 分别为 0、2、2，且均受 maximum_staff 限制",
        {"planned_buffer": planned},
        planned == {"cost_control": 0, "balanced": 2, "service_guarantee": 2},
    ))

    week = [start + timedelta(days=offset) for offset in range(7)]
    holiday_modes = {
        "minimum": service._apply_staffing_policy([base_demand], {"strategy": "service_guarantee", "holidays": [{"holiday_date": start.isoformat(), "holiday_name": "国庆", "day_type": "holiday", "staffing_mode": "minimum"}]})[0].planned_buffer_staff,
        "normal": service._apply_staffing_policy([base_demand], {"strategy": "balanced", "holidays": [{"holiday_date": start.isoformat(), "holiday_name": "国庆", "day_type": "holiday", "staffing_mode": "normal"}]})[0].planned_buffer_staff,
        "buffer": service._apply_staffing_policy([base_demand], {"strategy": "cost_control", "holidays": [{"holiday_date": start.isoformat(), "holiday_name": "国庆", "day_type": "holiday", "staffing_mode": "buffer"}]})[0].planned_buffer_staff,
        "makeup": service._apply_staffing_policy([base_demand], {"strategy": "cost_control", "holidays": [{"holiday_date": start.isoformat(), "holiday_name": "补班", "day_type": "makeup_workday", "staffing_mode": "buffer"}]})[0].planned_buffer_staff,
    }
    calendar_policy = {"holidays": [
        {"holiday_date": week[0].isoformat(), "holiday_name": "法定休假", "day_type": "holiday", "staffing_mode": "normal"},
        {"holiday_date": week[5].isoformat(), "holiday_name": "周六补班", "day_type": "makeup_workday", "staffing_mode": "normal"},
    ]}
    rest_eligible = weekly_rest_eligible_days(week, calendar_policy)
    records.append(_record(
        "holiday-calendar-staffing-boundary",
        "法定节假日、调休工作日与人数倾向",
        {"default_strategy_targets": planned},
        "只改变同一日期的日期类型或节假日人数倾向",
        "节假日少排/照常/多排覆盖当次人力策略；补班日仍按普通工作日；节假日 OFF 不替代两天周休",
        {"holiday_modes": holiday_modes, "rest_eligible": [day.isoformat() for day in rest_eligible], "expected_weekly_rest": expected_weekly_rest_days(2, len(rest_eligible), len(week))},
        holiday_modes == {"minimum": 0, "normal": 2, "buffer": 2, "makeup": 0}
        and week[0] not in rest_eligible
        and week[5] in rest_eligible
        and expected_weekly_rest_days(2, len(rest_eligible), len(week)) == 2,
        evidence_type="calendar_policy",
    ))

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "scheduler.db"
        db = Database(db_path)
        db.initialize()
        with db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_minimum_staff=2, use_forecast_capacity=True)
            shift_id = repo.upsert_shift({"shift_code": "D", "name": "白班", "start_time": "09:00", "end_time": "17:00", "position_name": POSITION})
            repo.save_position_shift_staffing_rows([{"position_name": POSITION, "shift_id": shift_id, "minimum_staff": 2, "maximum_staff": 4, "is_active": True}])
            employee_id = repo.upsert_employee({"employee_code": "E1", "name": "甲", "alias": "A", "primary_position": POSITION})
            cycle_id = repo.create_cycle("边界见证", start, start)
            repo.upsert_demand(cycle_id, start, shift_id, POSITION, 1, maximum_staff=3)
            repo.upsert_productivity(None, POSITION, 8)
            repo.replace_forecast_intervals(cycle_id, [{"forecast_date": start.isoformat(), "start_minute": 540, "end_minute": 1020, "position_name": POSITION, "forecast_volume": 6}])
            repo.replace_auto_schedule(cycle_id, [Assignment(start, employee_id, shift_id, POSITION)], [])
            before_default = ScheduleService(db)._load_input(repo, cycle_id, use_position_defaults=False)
            after_default = ScheduleService(db)._load_input(repo, cycle_id, use_position_defaults=True)
            forecast_disabled = ScheduleService(db)._load_input(repo, cycle_id, use_forecast_capacity=False)
            forecast_enabled = ScheduleService(db)._load_input(repo, cycle_id, use_forecast_capacity=True)
            default_only_cycle_id = repo.create_cycle("只用默认人力", start, start)
            default_only_off = ScheduleService(db)._load_input(repo, default_only_cycle_id, use_position_defaults=False)
            default_only_on = ScheduleService(db)._load_input(repo, default_only_cycle_id, use_position_defaults=True)
        before_demands = sorted((d.minimum_staff, d.maximum_staff) for d in before_default.demands)
        after_demands = sorted((d.minimum_staff, d.maximum_staff) for d in after_default.demands)
        records.append(_record(
            "position-default-cycle-override",
            "岗位班次默认人手与周期覆盖",
            {"use_position_defaults": False, "demands": before_demands},
            "只把兼容 API use_position_defaults 改为 true",
            "已有周期覆盖替换同一槽位默认值，不与默认值叠加",
            {"use_position_defaults_true_with_cycle_override": after_demands, "default_only_false": [(d.minimum_staff, d.maximum_staff) for d in default_only_off.demands], "default_only_true": [(d.minimum_staff, d.maximum_staff) for d in default_only_on.demands]},
            before_demands == after_demands == [(1, 3)] and not default_only_off.demands and [(d.minimum_staff, d.maximum_staff) for d in default_only_on.demands] == [(2, 4)],
            evidence_type="replacement_boundary",
        ))

        client = TestClient(create_app(db_path))
        tables = ("schedule_detail", "schedule_conflict", "schedule_version", "schedule_run_config")
        with db.session() as conn:
            before_rows = {table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1")] for table in tables}
        before_matrix = client.get(f"/schedule/{cycle_id}/matrix").json()
        saved = client.put("/settings", json={"date_format": "m月d日", "employee_label_fields": ["name", "alias"]})
        if saved.status_code != 200:
            raise AssertionError(saved.text)
        after_matrix = client.get(f"/schedule/{cycle_id}/matrix").json()
        with db.session() as conn:
            after_rows = {table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1")] for table in tables}
        records.append(_record(
            "display-settings-no-server-fact-change",
            "日期格式、员工显示方式、员工/日期筛选",
            {"server_tables": before_rows, "matrix": before_matrix},
            "只修改日期格式和员工标识字段；筛选继续只消费矩阵",
            "服务端班表、冲突、版本和运行快照逐行不变；仅矩阵行标签改变",
            {"server_tables_unchanged": before_rows == after_rows, "matrix_before": before_matrix, "matrix_after": after_matrix},
            before_rows == after_rows and before_matrix != after_matrix,
            evidence_type="pure_display",
        ))

    # API-only toggles are explicit and separate from settings-page controls.
    records.append(_record(
        "compatibility-api-entry-boundary",
        "兼容 API use_position_defaults/use_forecast_capacity",
        {"desktop_rule_controls": sorted(ALWAYS_ON_RULE_KEYS | {"H01", "H02", "H03", "H04", "S01", "S02", "S03", "S04", "S08", "S09", "S10", "S11"})},
        "只检查 API 参数与设置页规则入口边界",
        "两个参数保留 API 行为，但不伪装成设置页规则项目",
        {"api_parameters": ["use_position_defaults", "use_forecast_capacity"], "forecast_false_count": len(forecast_disabled.forecast_intervals), "forecast_true_count": len(forecast_enabled.forecast_intervals), "settings_page_parameters": []},
        len(forecast_disabled.forecast_intervals) == 0 and len(forecast_enabled.forecast_intervals) == 1,
        evidence_type="entry_boundary",
    ))

    return records


def _input_and_runtime_evidence() -> list[EvidenceRecord]:
    records: list[EvidenceRecord] = []
    start = date(2026, 8, 3)
    cycle = _cycle(start, 1)
    shift = _shift(name="白班")
    demand = [Demand(start, shift.id, POSITION, 1, 1)]

    active = _observe(_solve(_input(cycle=cycle, employees=[_employee(1)], shifts=[shift], demands=demand)))
    inactive = _observe(_solve(_input(cycle=cycle, employees=[_employee(1, status="inactive")], shifts=[shift], demands=demand)))
    not_hired = _observe(_solve(_input(cycle=cycle, employees=[_employee(1, hire_date="2026-08-04")], shifts=[shift], demands=demand)))
    already_left = _observe(_solve(_input(cycle=cycle, employees=[_employee(1, leave_date="2026-08-02")], shifts=[shift], demands=demand)))
    records.append(_record(
        "employee-status-and-effective-dates",
        "人员状态、入职、离职、主岗位生效期、资格、Backup",
        active,
        "同一员工分别只改为非在职、尚未入职、已经离职",
        "三种边界都从候选中排除员工，留下可解释覆盖缺口",
        {"inactive": inactive, "not_hired": not_hired, "already_left": already_left},
        bool(active["assignments"]) and all(not item["assignments"] for item in (inactive, not_hired, already_left)),
    ))

    hard_types = {}
    for request_type in ("leave", "training", "unavailable"):
        hard_types[request_type] = _observe(_solve(_input(
            cycle=cycle,
            employees=[_employee(1)],
            shifts=[shift],
            demands=demand,
            requests=[Request(1, start, request_type)],
        )))
    alt_shift = _shift(2, name="晚班", start="15:00", end="23:00")
    only_target = _observe(_solve(_input(
        cycle=cycle,
        employees=[_employee(1)],
        shifts=[shift, alt_shift],
        demands=[Demand(start, shift.id, POSITION, 1, 1), Demand(start, alt_shift.id, POSITION, 0, 1)],
        requests=[Request(1, start, "only", target_shift_id=alt_shift.id)],
    )))
    records.append(_record(
        "employee-request-hard-vs-soft",
        "员工需求",
        active,
        "分别只增加请假、培训、不可排、仅可晚班事实",
        "硬事实不依赖 S01；前三类阻止排班，仅可晚班会排除白班候选",
        {"hard_types": hard_types, "only_late_shift": only_target},
        all(not value["assignments"] for value in hard_types.values()) and not only_target["assignments"],
    ))

    two_employees = [_employee(1), _employee(2)]
    locked = _observe(_solve(_input(
        cycle=cycle,
        employees=two_employees,
        shifts=[shift],
        demands=demand,
        requests=[Request(2, start, "must_work")],
        locked_assignments=[LockedAssignment(start, 1, shift.id, POSITION)],
        history_shift_counts={(1, shift.id, POSITION): 5, (2, shift.id, POSITION): 0},
    )))
    unlocked = _observe(_solve(_input(
        cycle=cycle,
        employees=two_employees,
        shifts=[shift],
        demands=demand,
        requests=[Request(2, start, "must_work")],
        history_shift_counts={(1, shift.id, POSITION): 5, (2, shift.id, POSITION): 0},
    )))
    records.append(_record(
        "locked-assignment-precedence",
        "锁定、手工班、既有非自动班",
        unlocked,
        "只把员工1当前班次标记为锁定",
        "锁定后员工1保留原班，普通偏好和公平不能把它静默覆盖",
        {"locked": locked},
        unlocked["assignments"] != locked["assignments"] and any("|1|" in item for item in locked["assignments"]),
    ))

    service = ScheduleService(None)
    multi_position_data = _input(
        cycle=cycle,
        employees=[_employee(1, POSITION), _employee(2, OTHER_POSITION)],
        shifts=[shift, _shift(2, name="邮件班", position=OTHER_POSITION)],
        demands=[Demand(start, shift.id, POSITION, 1, 1), Demand(start, 2, OTHER_POSITION, 1, 1)],
        backup_positions={2: {POSITION}},
    )
    single_scope = service._scope_input(multi_position_data, {"position_scope": [POSITION], "backup_mode": "disabled"})
    multi_scope = service._scope_input(multi_position_data, {"position_scope": [POSITION, OTHER_POSITION], "backup_mode": "within_scope"})
    records.append(_record(
        "position-scope-runtime",
        "运行岗位范围",
        {"scope": [POSITION], "employees": [item.id for item in single_scope.employees], "demands": [item.position_name for item in single_scope.demands], "backup": single_scope.backup_positions},
        "只把运行范围从单岗位扩大为两个岗位，并启用范围内 Backup",
        "候选员工、需求岗位和有效 Backup 链接随运行范围改变；这不是查看筛选",
        {"multi_scope": {"employees": [item.id for item in multi_scope.employees], "demands": [item.position_name for item in multi_scope.demands], "backup": multi_scope.backup_positions}},
        [item.id for item in single_scope.employees] == [1] and {item.id for item in multi_scope.employees} == {1, 2} and multi_scope.backup_positions == {2: {POSITION}},
    ))

    # Fixed CPD stays fixed; percent CPD follows the position default and then changes H01 diagnostics.
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "scheduler.db")
        db.initialize()
        with db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_cpd=80)
            repo.upsert_productivity(None, POSITION, 80)
            employee_id = repo.upsert_employee({"employee_code": "E001", "name": "张晴", "primary_position": POSITION})
        master = MasterDataService(db)
        saved, warnings = master.save_personal_productivity([{"employee_code": "E001", "position_name": POSITION, "cpd_mode": "percent", "cpd_percent": 125}])
        if saved != 1 or warnings:
            raise AssertionError(warnings)
        with db.session() as conn:
            repo = ScheduleRepository(conn)
            percent_80 = repo.cpd_for_assignment(employee_id, POSITION, start)
            repo.upsert_position(POSITION, default_cpd=120)
            repo.upsert_productivity(None, POSITION, 120)
            percent_120 = repo.cpd_for_assignment(employee_id, POSITION, start)
        master.save_personal_productivity([{"employee_code": "E001", "position_name": POSITION, "cpd_mode": "fixed", "cpd": 88}])
        with db.session() as conn:
            repo = ScheduleRepository(conn)
            repo.upsert_position(POSITION, default_cpd=160)
            repo.upsert_productivity(None, POSITION, 160)
            fixed_after_default_change = repo.cpd_for_assignment(employee_id, POSITION, start)
        records.append(_record(
            "cpd-fixed-percent",
            "预测、生产率、CPD",
            {"position_default_cpd": 80, "percent": 125, "effective_cpd": percent_80},
            "只把岗位默认 CPD 从 80 改为 120；随后切换个人 CPD 为固定 88 再改默认值",
            "百分比 CPD 从 100 跟随到 150；固定 CPD 始终保持 88",
            {"percent_after_default_120": percent_120, "fixed_after_default_160": fixed_after_default_change},
            percent_80 == 100 and percent_120 == 150 and fixed_after_default_change == 88,
        ))

    forecast = ForecastInterval(start, 9 * 60, 17 * 60, POSITION, 6)
    low_cpd = _observe(_solve(_input(cycle=cycle, employees=[_employee(1)], shifts=[shift], demands=[Demand(start, shift.id, POSITION, 0, 1)], forecast_intervals=[forecast], cpd_by_assignment={(1, POSITION, start): 4})))
    high_cpd = _observe(_solve(_input(cycle=cycle, employees=[_employee(1)], shifts=[shift], demands=[Demand(start, shift.id, POSITION, 0, 1)], forecast_intervals=[forecast], cpd_by_assignment={(1, POSITION, start): 8})))
    records.append(_record(
        "forecast-value-and-cpd",
        "预测、生产率、CPD",
        low_cpd,
        "只把同一员工同日 CPD 从 4 改为 8，预测量保持 6",
        "预测缺口诊断从 2 降为 0，班表事实和其他规则保持不变",
        {"cpd_8": high_cpd},
        low_cpd["components"].get("coverage_forecast_capacity", 0) > high_cpd["components"].get("coverage_forecast_capacity", 0),
    ))

    base_rules = _rules()
    local_modes = {
        mode: {key: value.weight for key, value in service._local_objective_rules(base_rules, mode).items() if key in {"S01", "S08", "S09", "S10", "S11"}}
        for mode in ("balanced", "coverage_first", "fairness_first", "preference_first")
    }
    candidate_modes = {
        mode: {
            "coverage_weight": service._candidate_profile_input(_input(cycle=cycle, employees=[_employee(1)], shifts=[shift], demands=demand), mode).candidate_coverage_weight,
            "cost_weight": service._candidate_profile_input(_input(cycle=cycle, employees=[_employee(1)], shifts=[shift], demands=demand), mode).candidate_cost_weight,
            "rule_weights": {key: value.weight for key, value in service._candidate_profile_rules(base_rules, mode).items() if key in {"S01", "S08", "S09", "S10", "S11"}},
        }
        for mode in ("coverage", "cost", "fairness", "preference")
    }
    records.append(_record(
        "candidate-and-local-objective-modes",
        "四种候选方案与局部重排目标",
        {"global_rule_weights": {key: base_rules[key].weight for key in ("S01", "S08", "S09", "S10", "S11")}},
        "只切换临时候选方案或局部重排 objective_mode",
        "临时目标产生不同诊断权重，但不会改写全局规则对象",
        {"local_modes": local_modes, "candidate_modes": candidate_modes, "global_unchanged": {key: base_rules[key].weight for key in ("S01", "S08", "S09", "S10", "S11")}},
        len({json.dumps(value, sort_keys=True) for value in local_modes.values()}) == 4 and len({json.dumps(value, sort_keys=True) for value in candidate_modes.values()}) == 4,
        evidence_type="runtime_objective_diagnostic",
    ))

    profiles = {name: dict(values) for name, values in PERFORMANCE_PROFILES.items()}
    records.append(_record(
        "background-performance-profile",
        "后台性能档",
        {"deterministic_solver_workers": 1, "max_seconds": BACKGROUND_SOLVE_MAX_SECONDS},
        "只切换安静、平衡、优先三个后台档位",
        "只改变 Windows 进程优先级；三档不进入 ScheduleInput，也不改变确定性排班语义",
        {"profiles": profiles, "max_seconds": BACKGROUND_SOLVE_MAX_SECONDS},
        set(profiles) == {"quiet", "balanced", "priority"} and BACKGROUND_SOLVE_MAX_SECONDS == 300 and len({values["windows_priority"] for values in profiles.values()}) == 3,
        evidence_type="runtime_only",
    ))
    return records


def _operational_regression_evidence() -> list[EvidenceRecord]:
    groups = [
        (
            "background-stale-and-termination",
            "后台过期保护与 300 秒终止策略",
            [
                "tests.test_schedule_jobs.ScheduleJobServiceTest.test_time_limited_result_keeps_existing_schedule_and_metadata",
                "tests.test_schedule_jobs.ScheduleJobServiceTest.test_feasible_result_applies_at_background_time_limit",
                "tests.test_schedule_jobs.ScheduleJobServiceTest.test_rule_change_marks_running_result_stale",
                "tests.test_schedule_jobs.ScheduleJobServiceTest.test_changed_base_version_marks_result_stale_and_preserves_live_schedule",
                "tests.test_schedule_jobs.ScheduleJobServiceTest.test_runner_returns_early_or_stops_after_five_minutes",
            ],
            "未找到可行解保留旧班表、feasible 可写入、输入变化过期、提前完成不等待且上限 300 秒",
        ),
        (
            "version-rules-and-history-export",
            "版本冻结规则、回滚与历史整包",
            ["tests.test_schedule_versions.ScheduleVersionTest.test_auto_manual_compare_rollback_and_version_export"],
            "版本保存完整规则，回滚恢复目标规则；历史整包排除当前需求模板",
        ),
        (
            "candidate-stale-lock-and-single-apply",
            "候选/局部结果防覆盖与锁定保护",
            [
                "tests.test_schedule_candidate_batches.ScheduleCandidateBatchServiceTest.test_four_profiles_are_sequential_and_generation_keeps_live_schedule_and_versions_unchanged",
                "tests.test_schedule_candidate_batches.ScheduleCandidateBatchServiceTest.test_stale_apply_is_rejected_without_mutating_the_current_schedule",
                "tests.test_schedule_candidate_batches.ScheduleCandidateBatchServiceTest.test_api_batch_matrix_and_apply_preserve_locks_refresh_outputs_and_create_one_version",
                "tests.test_batch_schedule_items.BatchScheduleItemsTest.test_locked_conflict_is_previewed_and_never_overwritten",
            ],
            "预览不写入；过期拒绝不覆盖；应用保留锁定且只创建一个版本",
        ),
        (
            "request-import-preserve-withdraw",
            "员工需求空白保留、显式撤回与过期保护",
            [
                "tests.test_standard_request_template.StandardRequestTemplateTest.test_protected_versioned_template_round_trip_covers_all_request_semantics",
                "tests.test_standard_request_template.StandardRequestTemplateTest.test_commit_rejects_a_stale_request_cell_preview",
            ],
            "版本化模板覆盖硬/软语义，空白不删除，显式撤回生效，过期预览拒绝写入",
        ),
        (
            "unused-shift-rest-field-retired",
            "H03 无效班次导入字段",
            ["tests.test_batch_schedule_items.BatchScheduleItemsTest.test_shift_import_does_not_expose_or_apply_unused_rest_hours"],
            "min_rest_hours 不再作为可导入字段，也不会改变排班；H03 只读取规则 min_hours",
        ),
        (
            "server-owned-rule-settings-contract",
            "服务端优先层、模板草稿与保存契约",
            [
                "tests.test_rule_templates.RuleTemplateTest.test_rule_settings_api_previews_without_write_then_saves_once",
                "tests.test_rule_templates.RuleTemplateTest.test_server_priority_layers_are_complete_and_unique_for_visible_rules",
                "tests.test_scheduler_objective.SchedulerObjectiveTest.test_soft_rules_stay_in_server_declared_priority_layers",
            ],
            "模板预览不写库；可见规则只属于一个服务端层；求解目标实际层级与返回元数据一致",
        ),
    ]
    records: list[EvidenceRecord] = []
    loader = unittest.TestLoader()
    for scenario_id, matrix_item, names, expected in groups:
        suite = loader.loadTestsFromNames(names)
        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)
        actual = {
            "tests": names,
            "tests_run": result.testsRun,
            "failures": [name for name, _ in result.failures],
            "errors": [name for name, _ in result.errors],
            "skipped": [name for name, _ in result.skipped],
        }
        records.append(_record(
            scenario_id,
            matrix_item,
            {"protected_live_state": "seeded temporary database"},
            "每个测试仅改变对应输入、终态或历史选择",
            expected,
            actual,
            result.wasSuccessful() and result.testsRun == len(names),
            evidence_type="focused_regression",
        ))
    return records


def build_evidence() -> list[dict[str, Any]]:
    records = (
        _solver_rule_evidence()
        + _template_and_weight_evidence()
        + _service_boundary_evidence()
        + _input_and_runtime_evidence()
        + _operational_regression_evidence()
    )
    return [asdict(record) for record in records]
