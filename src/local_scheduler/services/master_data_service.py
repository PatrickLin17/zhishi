from __future__ import annotations

import re
from datetime import datetime, timedelta

from local_scheduler.db import Database
from local_scheduler.repositories import ScheduleRepository, valid_personal_cpd_percent

from .master_data_values import next_shift_code


class MasterDataInUseError(ValueError):
    """Raised when deleting a master-data record would remove referenced history."""


def _safe_float(value: object) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _truthy(value: object, default: bool = True) -> bool:
    text = str(value or "").strip()
    if text in {"", "None"}:
        return default
    if text in {"1", "是", "启用", "Y", "y", "true", "True", "yes", "Yes"}:
        return True
    if text in {"0", "否", "停用", "禁用", "N", "n", "false", "False", "no", "No"}:
        return False
    return default


def _split_positions(value: object) -> list[str]:
    raw = str(value or "")
    for separator in (",", "，", ";", "；", "\n"):
        raw = raw.replace(separator, "、")
    return [part.strip() for part in raw.split("、") if part.strip()]


def _normalize_positions(value: object) -> str:
    return "、".join(dict.fromkeys(_split_positions(value)))


def _clean_text(value: object) -> str:
    return str(value or "").strip()


def _clean_color(value: object) -> str:
    text = _clean_text(value)
    if not text:
        return ""
    if not text.startswith("#"):
        text = f"#{text}"
    return text.upper() if re.fullmatch(r"#[0-9A-Fa-f]{6}", text) else ""


SHIFT_COLOR_PALETTE = [
    "#1677FF",
    "#13C2C2",
    "#52C41A",
    "#FAAD14",
    "#F759AB",
    "#722ED1",
    "#FA541C",
    "#2F54EB",
    "#A0D911",
    "#EB2F96",
    "#08979C",
    "#D48806",
]


def _next_shift_color(existing_colors: set[str], seed: str) -> str:
    for color in SHIFT_COLOR_PALETTE:
        if color not in existing_colors:
            existing_colors.add(color)
            return color
    base = sum(ord(char) for char in seed or "shift")
    for offset in range(360):
        hue = (base * 37 + offset * 29) % 360
        color = _hsl_to_hex(hue, 66, 54)
        if color not in existing_colors:
            existing_colors.add(color)
            return color
    return "#1677FF"


def _hsl_to_hex(hue: int, saturation: int, lightness: int) -> str:
    s = saturation / 100
    l = lightness / 100
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((hue / 60) % 2 - 1))
    m = l - c / 2
    if hue < 60:
        r, g, b = c, x, 0
    elif hue < 120:
        r, g, b = x, c, 0
    elif hue < 180:
        r, g, b = 0, c, x
    elif hue < 240:
        r, g, b = 0, x, c
    elif hue < 300:
        r, g, b = x, 0, c
    else:
        r, g, b = c, 0, x
    return f"#{round((r + m) * 255):02X}{round((g + m) * 255):02X}{round((b + m) * 255):02X}"


def _normalize_time(value: object, default: str) -> str:
    text = str(value or "").strip()
    for fmt in ("%H:%M", "%H:%M:%S", "%H%M"):
        try:
            return datetime.strptime(text, fmt).strftime("%H:%M")
        except ValueError:
            pass
    return default


def _work_hours(start_time: str, end_time: str, fallback: object) -> float:
    explicit = _safe_float(fallback)
    if explicit is not None and explicit > 0:
        return explicit
    start = datetime.strptime(start_time, "%H:%M")
    end = datetime.strptime(end_time, "%H:%M")
    minutes = int((end - start).total_seconds() // 60)
    if minutes <= 0:
        minutes += 24 * 60
    return round(minutes / 60, 2)


def _end_time_from_hours(start_time: str, paid_hours: object, fallback: str) -> str:
    hours = _safe_float(paid_hours)
    if hours is None or hours <= 0:
        return _normalize_time(fallback, "18:00")
    start = datetime.strptime(start_time, "%H:%M")
    minutes = int(round(hours * 60))
    return (start + timedelta(minutes=minutes)).strftime("%H:%M")


_SHIFT_NAME_TIME_PATTERN = re.compile(
    r"^(?P<period>[早中晚])(?:班)?(?P<hour>\d{1,2}|[〇零一二两三四五六七八九十两]{1,3})(?:点|时)?(?:班)?$"
)


def _chinese_hour(value: str) -> int | None:
    if value.isdigit():
        hour = int(value)
        return hour if 0 <= hour <= 23 else None
    digits = {"〇": 0, "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if value == "十":
        return 10
    if "十" in value:
        left, right = value.split("十", 1)
        tens = digits.get(left, 1) if left else 1
        ones = digits.get(right, 0) if right else 0
        hour = tens * 10 + ones
    elif len(value) == 1:
        hour = digits.get(value, -1)
    else:
        return None
    return hour if 0 <= hour <= 23 else None


def _infer_shift_start_time(name: object) -> tuple[str | None, str]:
    text = re.sub(r"\s+", "", _clean_text(name))
    match = _SHIFT_NAME_TIME_PATTERN.fullmatch(text)
    if not match:
        return None, "unrecognized"
    hour = _chinese_hour(match.group("hour"))
    if hour is None:
        return None, "ambiguous"
    period = match.group("period")
    ranges = {"早": range(0, 12), "中": range(12, 15), "晚": range(12, 24)}
    if hour not in ranges[period]:
        return None, "ambiguous"
    return f"{hour:02d}:00", "applied"


def _configured_position_default_cpd(conn, position_name: str) -> float | None:
    return ScheduleRepository(conn).configured_cpd_for_position(position_name)


def _position_default_cpd(conn, position_name: str) -> float:
    return _configured_position_default_cpd(conn, position_name) or 80.0


def _backup_columns(row: dict) -> list[str]:
    return [
        str(row.get("backup_position_1") or "").strip(),
        str(row.get("backup_position_2") or "").strip(),
        str(row.get("backup_position_3") or "").strip(),
    ]


def _validate_unique_aliases(rows: list[dict]) -> None:
    seen: dict[str, str] = {}
    identity_values: dict[str, str] = {}
    for row in rows:
        code = _clean_text(row.get("employee_code")) or _clean_text(row.get("name"))
        for field in ("employee_code", "name"):
            value = _clean_text(row.get(field))
            if value and code:
                identity_values[value] = code
    duplicates: list[str] = []
    for row in rows:
        alias = _clean_text(row.get("alias"))
        if not alias:
            continue
        code = _clean_text(row.get("employee_code")) or _clean_text(row.get("name"))
        if alias in seen and seen[alias] != code:
            duplicates.append(alias)
        elif alias in identity_values and identity_values[alias] != code:
            duplicates.append(alias)
        else:
            seen[alias] = code
    if duplicates:
        readable = "、".join(sorted(set(duplicates)))
        raise ValueError(f"花名必须一一对应，发现重复花名：{readable}")


class MasterDataService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def employees(self) -> list[dict]:
        with self.db.session() as conn:
            rows = []
            for raw in ScheduleRepository(conn).list_employee_rows(active_only=False):
                row = dict(raw)
                backup_positions = _split_positions(row.get("backup_positions"))[:3]
                row["backup_position_1"] = backup_positions[0] if len(backup_positions) > 0 else ""
                row["backup_position_2"] = backup_positions[1] if len(backup_positions) > 1 else ""
                row["backup_position_3"] = backup_positions[2] if len(backup_positions) > 2 else ""
                rows.append(row)
            return rows

    def shifts(self) -> list[dict]:
        with self.db.session() as conn:
            rows = []
            for shift in ScheduleRepository(conn).list_shifts(work_only=False):
                row = shift.__dict__.copy()
                row["is_work_shift"] = "是" if row.get("is_work_shift") else "否"
                row["color_hex"] = _clean_color(row.get("color_hex"))
                rows.append(row)
            return rows

    def positions(self) -> list[dict]:
        with self.db.session() as conn:
            rows = []
            for raw in ScheduleRepository(conn).list_position_rows():
                row = dict(raw)
                row["is_active"] = "是" if row.get("is_active") else "否"
                row["use_forecast_capacity"] = "是" if row.get("use_forecast_capacity") else "否"
                rows.append(row)
            return rows

    def position_shift_staffing_rows(self) -> list[dict]:
        with self.db.session() as conn:
            rows = []
            for raw in ScheduleRepository(conn).list_position_shift_staffing_rows():
                row = dict(raw)
                row["is_active"] = "是" if row.get("is_active") else "否"
                rows.append(row)
            return rows

    def productivity_rows(self) -> list[dict]:
        with self.db.session() as conn:
            return [dict(raw) for raw in ScheduleRepository(conn).list_productivity_rows()]

    def personal_productivity_rows(self) -> list[dict]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            saved = {
                (str(row["employee_code"]), str(row["position_name"])): dict(row)
                for row in repo.list_productivity_rows()
                if row["employee_code"]
            }
            rows = []
            for raw in repo.list_employee_rows(active_only=False):
                employee = dict(raw)
                positions = [_clean_text(employee.get("primary_position"))]
                positions.extend(_split_positions(employee.get("backup_positions")))
                seen: set[str] = set()
                for position_name in [item for item in positions if item]:
                    if position_name in seen:
                        continue
                    seen.add(position_name)
                    current = saved.get((str(employee["employee_code"]), position_name), {})
                    default_cpd = _configured_position_default_cpd(conn, position_name)
                    stored_cpd = _safe_float(current.get("cpd"))
                    cpd_mode = "percent" if current.get("cpd_mode") == "percent" else "fixed"
                    stored_percent = _safe_float(current.get("cpd_percent"))
                    effective_cpd = (
                        default_cpd * stored_percent / 100
                        if cpd_mode == "percent" and default_cpd and stored_percent
                        else stored_cpd
                    )
                    derived_percent = round((effective_cpd / default_cpd) * 100, 1) if effective_cpd and default_cpd else 100
                    rows.append(
                        {
                            "employee_code": employee.get("employee_code", ""),
                            "employee_name": employee.get("name", ""),
                            "alias": employee.get("alias", ""),
                            "position_name": position_name,
                            "cpd": f"{effective_cpd:g}" if effective_cpd is not None else "",
                            "cpd_mode": cpd_mode,
                            "cpd_percent": f"{stored_percent if cpd_mode == 'percent' and stored_percent is not None else derived_percent:g}",
                            "position_default_cpd": f"{default_cpd:g}" if default_cpd is not None else "",
                            "effective_cpd": f"{effective_cpd:g}" if effective_cpd is not None else "",
                            "notes": current.get("notes", ""),
                        }
                    )
            return rows

    def save_employees(self, rows: list[dict]) -> int:
        _validate_unique_aliases(rows)
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            count = 0
            for row in rows:
                if not row.get("employee_code") or not row.get("name"):
                    continue
                row["primary_position"] = _clean_text(row.get("primary_position"))
                employee_id = repo.upsert_employee(row)
                if row.get("primary_position"):
                    repo.upsert_position(row.get("primary_position", ""), None)
                repo.set_backup_capabilities(employee_id, [item for item in _backup_columns(row) if item])
                count += 1
            return count

    def preview_employee_deletion(self, employee_ids: list[int]) -> dict:
        with self.db.session() as conn:
            ids = list(dict.fromkeys(int(employee_id) for employee_id in employee_ids))
            if not ids:
                return {
                    "employee_count": 0,
                    "employee_names": [],
                    "can_delete": True,
                    "removable_references": [],
                    "blocking_references": [],
                    "next_step": "没有需要删除的已保存人员。",
                }
            placeholders = ", ".join("?" for _ in ids)
            employee_rows = conn.execute(
                f"SELECT name, employee_code FROM employee WHERE id IN ({placeholders}) ORDER BY employee_code, id",
                tuple(ids),
            ).fetchall()
            blocking_checks = [
                ("个人需求", f"SELECT COUNT(*) FROM schedule_request WHERE employee_id IN ({placeholders}) OR target_employee_id IN ({placeholders})", (*ids, *ids)),
                ("班表", f"SELECT COUNT(*) FROM schedule_detail WHERE employee_id IN ({placeholders})", tuple(ids)),
                ("冲突", f"SELECT COUNT(*) FROM schedule_conflict WHERE employee_id IN ({placeholders})", tuple(ids)),
                ("休假额度", f"SELECT COUNT(*) FROM leave_quota WHERE employee_id IN ({placeholders})", tuple(ids)),
                ("调岗记录", f"SELECT COUNT(*) FROM position_assignment WHERE employee_id IN ({placeholders})", tuple(ids)),
                ("欠休记录", f"SELECT COUNT(*) FROM rest_debt WHERE employee_id IN ({placeholders})", tuple(ids)),
                ("班表版本", f"SELECT COUNT(*) FROM schedule_version_assignment WHERE employee_id IN ({placeholders})", tuple(ids)),
                ("变更日志", f"SELECT COUNT(*) FROM schedule_change_log WHERE employee_id IN ({placeholders})", tuple(ids)),
            ]
            blocking_references = self._reference_counts(conn, blocking_checks)
            productivity_count = int(conn.execute(
                f"SELECT COUNT(*) FROM productivity WHERE employee_id IN ({placeholders})",
                tuple(ids),
            ).fetchone()[0])
            fairness_count = int(conn.execute(
                f"SELECT COUNT(*) FROM fairness_ledger WHERE employee_id IN ({placeholders})",
                tuple(ids),
            ).fetchone()[0])
            material_fairness_count = int(conn.execute(
                f"""
                SELECT COUNT(*) FROM fairness_ledger
                WHERE employee_id IN ({placeholders})
                  AND (
                    total_work_days <> 0 OR weekend_work_days <> 0 OR night_shift_count <> 0
                    OR backup_assignment_count <> 0 OR single_rest_count <> 0
                    OR consecutive_work_max <> 0 OR request_total <> 0 OR request_satisfied <> 0
                    OR rest_debt_delta <> 0 OR rest_debt_cumulative <> 0 OR burden_score <> 0
                    OR fairness_notes NOT IN ('', '[]')
                  )
                """,
                tuple(ids),
            ).fetchone()[0])
            if material_fairness_count:
                blocking_references.append({"label": "历史公平账本", "count": material_fairness_count})
            removable_references = []
            if productivity_count:
                removable_references.append({"label": "个人 CPD", "count": productivity_count})
            if fairness_count and not material_fairness_count:
                removable_references.append({"label": "无工作记录的公平账本", "count": fairness_count})
            can_delete = not blocking_references
            return {
                "employee_count": len(employee_rows),
                "employee_names": [str(row["name"] or row["employee_code"] or "未命名人员") for row in employee_rows],
                "can_delete": can_delete,
                "removable_references": removable_references,
                "blocking_references": blocking_references,
                "next_step": (
                    "这些人员没有班表、版本或其他历史引用；确认删除时会同时清理上列可删除的附属记录。"
                    if can_delete
                    else "为保留历史班表与公平记录，不能直接删除。请在人员表填写离职日期后保存；该日期及之后不会进入排班候选。"
                ),
            }

    def delete_employees(self, employee_ids: list[int]) -> int:
        preview = self.preview_employee_deletion(employee_ids)
        blocking = preview["blocking_references"]
        if blocking:
            detail = "、".join(f"{item['label']} {item['count']} 条" for item in blocking)
            raise MasterDataInUseError(
                f"无法删除人员，仍有关联的历史记录：{detail}。{preview['next_step']}"
            )
        with self.db.session() as conn:
            ids = list(dict.fromkeys(int(employee_id) for employee_id in employee_ids))
            if not ids:
                return 0
            repo = ScheduleRepository(conn)
            repo.delete_employee_removable_records(
                ids,
                any(item["label"] == "无工作记录的公平账本" for item in preview["removable_references"]),
            )
            return repo.delete_employees(ids)

    @staticmethod
    def _reference_counts(conn, checks: list[tuple[str, str, tuple]]) -> list[dict[str, int | str]]:
        references: list[dict[str, int | str]] = []
        for label, query, params in checks:
            count = int(conn.execute(query, params).fetchone()[0])
            if count:
                references.append({"label": label, "count": count})
        return references

    def delete_positions(self, position_names: list[str]) -> int:
        names = list(dict.fromkeys(_clean_text(name) for name in position_names if _clean_text(name)))
        if not names:
            return 0
        placeholders = ", ".join("?" for _ in names)
        with self.db.session() as conn:
            shift_reference_count = sum(
                1
                for row in conn.execute("SELECT position_name FROM shift WHERE position_name <> ''").fetchall()
                if any(position in names for position in _split_positions(row["position_name"]))
            )
            checks = [
                ("人员主岗位", f"SELECT COUNT(*) FROM employee WHERE primary_position IN ({placeholders})", tuple(names)),
                ("人员 Backup 岗位", f"SELECT COUNT(*) FROM backup_capability WHERE position_name IN ({placeholders}) AND is_active = 1", tuple(names)),
                ("个人 CPD", f"SELECT COUNT(*) FROM productivity WHERE employee_id IS NOT NULL AND position_name IN ({placeholders})", tuple(names)),
                ("人力需求", f"SELECT COUNT(*) FROM demand_forecast WHERE position_name IN ({placeholders})", tuple(names)),
                ("流入量预测", f"SELECT COUNT(*) FROM forecast_interval WHERE position_name IN ({placeholders})", tuple(names)),
                ("已生成班表", f"SELECT COUNT(*) FROM schedule_detail WHERE position_name IN ({placeholders})", tuple(names)),
                ("调岗记录", f"SELECT COUNT(*) FROM position_assignment WHERE position_name IN ({placeholders})", tuple(names)),
            ]
            extra_details = [f"班次 {shift_reference_count} 条"] if shift_reference_count else None
            self._raise_if_referenced(conn, "岗位", checks, extra_details)
            conn.execute(f"DELETE FROM position_shift_staffing WHERE position_name IN ({placeholders})", tuple(names))
            conn.execute(f"DELETE FROM productivity WHERE employee_id IS NULL AND position_name IN ({placeholders})", tuple(names))
            cursor = conn.execute(f"DELETE FROM position WHERE position_name IN ({placeholders})", tuple(names))
            return cursor.rowcount

    def delete_shifts(self, shift_ids: list[int]) -> int:
        ids = list(dict.fromkeys(int(shift_id) for shift_id in shift_ids))
        if not ids:
            return 0
        placeholders = ", ".join("?" for _ in ids)
        with self.db.session() as conn:
            checks = [
                ("个人需求", f"SELECT COUNT(*) FROM schedule_request WHERE target_shift_id IN ({placeholders})", tuple(ids)),
                ("人力需求", f"SELECT COUNT(*) FROM demand_forecast WHERE shift_id IN ({placeholders})", tuple(ids)),
                ("已生成班表", f"SELECT COUNT(*) FROM schedule_detail WHERE shift_id IN ({placeholders})", tuple(ids)),
                ("冲突", f"SELECT COUNT(*) FROM schedule_conflict WHERE shift_id IN ({placeholders})", tuple(ids)),
                ("班表版本", f"SELECT COUNT(*) FROM schedule_version_assignment WHERE shift_id IN ({placeholders})", tuple(ids)),
                ("变更日志", f"SELECT COUNT(*) FROM schedule_change_log WHERE old_shift_id IN ({placeholders}) OR new_shift_id IN ({placeholders})", (*ids, *ids)),
            ]
            self._raise_if_referenced(conn, "班次", checks)
            cursor = conn.execute(f"DELETE FROM shift WHERE id IN ({placeholders})", tuple(ids))
            return cursor.rowcount

    def delete_personal_productivity(self, pairs: list[dict]) -> int:
        with self.db.session() as conn:
            employee_ids = ScheduleRepository(conn).employee_name_to_id()
            count = 0
            for pair in pairs:
                employee_key = _clean_text(pair.get("employee_code") or pair.get("employee_name"))
                position_name = _clean_text(pair.get("position_name"))
                employee_id = employee_ids.get(employee_key)
                if employee_id is None or not position_name:
                    continue
                cursor = conn.execute(
                    "DELETE FROM productivity WHERE employee_id = ? AND position_name = ?",
                    (employee_id, position_name),
                )
                count += cursor.rowcount
            return count

    def preview_shift_time(self, row: dict) -> dict[str, object]:
        current_start = _normalize_time(row.get("start_time"), "09:00")
        inference = "preserved"
        message = ""
        if _truthy(row.get("allow_name_inference"), False):
            inferred_start, inference = _infer_shift_start_time(row.get("name"))
            if inferred_start:
                current_start = inferred_start
                message = f"已按班次名称识别开始时间为 {current_start}。"
            else:
                inference = "ambiguous" if inference == "ambiguous" else "unrecognized"
                message = "班次名称未包含唯一的 24 小时制时间，已保留当前开始时间。"
        paid_hours = _safe_float(row.get("paid_hours"))
        valid_hours = paid_hours is not None and paid_hours > 0
        end_time = _end_time_from_hours(current_start, paid_hours, row.get("end_time") or "18:00")
        return {
            "start_time": current_start,
            "end_time": end_time,
            "paid_hours": paid_hours if valid_hours else row.get("paid_hours"),
            "inference": inference,
            "message": message,
            "valid_hours": valid_hours,
        }

    @staticmethod
    def _raise_if_referenced(conn, label: str, checks: list[tuple[str, str, tuple]], extra_details: list[str] | None = None) -> None:
        details: list[str] = list(extra_details or [])
        for reference_label, query, params in checks:
            count = int(conn.execute(query, params).fetchone()[0])
            if count:
                details.append(f"{reference_label} {count} 条")
        if details:
            raise MasterDataInUseError(f"无法删除{label}，仍被{'、'.join(details)}引用。")

    def save_shifts(self, rows: list[dict]) -> int:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            existing_codes = {shift.shift_code for shift in repo.list_shifts(work_only=False)}
            existing_colors = {_clean_color(shift.color_hex) for shift in repo.list_shifts(work_only=False) if _clean_color(shift.color_hex)}
            count = 0
            for row in rows:
                if not row.get("name"):
                    continue
                row = dict(row)
                is_existing = bool(_clean_text(row.get("id")))
                if not is_existing and not _clean_text(row.get("shift_code")):
                    row["shift_code"] = next_shift_code(_clean_text(row.get("name")), existing_codes)
                elif not is_existing:
                    row["shift_code"] = _clean_text(row.get("shift_code"))
                    existing_codes.add(row["shift_code"])
                row["start_time"] = _normalize_time(row.get("start_time"), "09:00")
                row["end_time"] = _end_time_from_hours(row["start_time"], row.get("paid_hours"), row.get("end_time"))
                row["position_name"] = _normalize_positions(row.get("position_name"))
                row["is_night"] = 0
                row["min_rest_hours"] = 10
                row["paid_hours"] = _work_hours(row["start_time"], row["end_time"], row.get("paid_hours"))
                row["is_work_shift"] = 1 if _truthy(row.get("is_work_shift"), True) else 0
                row["color_hex"] = _clean_color(row.get("color_hex"))
                if not row["color_hex"]:
                    row["color_hex"] = _next_shift_color(existing_colors, f"{row.get('name')}-{row.get('start_time')}")
                else:
                    existing_colors.add(row["color_hex"])
                repo.upsert_shift(row)
                count += 1
            return count

    def save_positions(self, rows: list[dict]) -> int:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            count = 0
            for row in rows:
                position_name = _clean_text(row.get("position_name"))
                if not position_name:
                    continue
                default_cpd = _safe_float(row.get("default_cpd"))
                default_minimum_staff = int(_safe_float(row.get("default_minimum_staff")) or 0)
                repo.upsert_position(
                    position_name=position_name,
                    default_cpd=default_cpd,
                    default_minimum_staff=default_minimum_staff,
                    use_forecast_capacity=_truthy(row.get("use_forecast_capacity"), True),
                    is_active=_truthy(row.get("is_active"), True),
                )
                if default_cpd is not None and default_cpd > 0:
                    repo.upsert_productivity(
                        employee_id=None,
                        position_name=position_name,
                        cpd=default_cpd,
                        source="manual",
                        effective_from=None,
                        effective_to=None,
                        notes="岗位默认CPD",
                    )
                count += 1
            return count

    def save_position_shift_staffing(self, rows: list[dict]) -> int:
        with self.db.session() as conn:
            return ScheduleRepository(conn).save_position_shift_staffing_rows(rows)

    def save_productivity(self, rows: list[dict]) -> int:
        with self.db.session() as conn:
            return ScheduleRepository(conn).save_productivity_rows(rows)

    def save_personal_productivity(self, rows: list[dict]) -> tuple[int, list[str]]:
        with self.db.session() as conn:
            repo = ScheduleRepository(conn)
            employees = {
                str(row["employee_code"]): dict(row)
                for row in repo.list_employee_rows(active_only=False)
            }
            employees_by_name = {
                str(row["name"]): dict(row)
                for row in repo.list_employee_rows(active_only=False)
            }
            employees_by_alias = {
                str(row["alias"]): dict(row)
                for row in repo.list_employee_rows(active_only=False)
                if str(row["alias"] or "").strip()
            }
            warnings: list[str] = []
            count = 0
            for row in rows:
                employee_key = str(row.get("employee_code") or "").strip()
                name_key = str(row.get("employee_name") or row.get("name") or "").strip()
                employee = employees.get(employee_key) or employees_by_name.get(name_key) or employees_by_alias.get(name_key)
                position_name = str(row.get("position_name") or "").strip()
                if not employee or not position_name:
                    continue
                cpd_mode = "percent" if str(row.get("cpd_mode") or "").strip() == "percent" else "fixed"
                percent_text = str(row.get("cpd_percent") or "").strip().replace("%", "")
                percent = _safe_float(percent_text)
                if cpd_mode == "percent":
                    if not valid_personal_cpd_percent(percent):
                        warnings.append(f"{employee.get('name')} 的岗位“{position_name}”百分比需在 10% 到 200% 之间，已跳过。")
                        continue
                    default_cpd = _configured_position_default_cpd(conn, position_name)
                    if default_cpd is None or default_cpd <= 0:
                        warnings.append(f"{employee.get('name')} 的岗位“{position_name}”没有有效的岗位默认 CPD，百分比设置已跳过。")
                        continue
                    cpd = default_cpd * percent / 100
                else:
                    cpd = _safe_float(row.get("cpd"))
                if cpd is None or cpd <= 0:
                    warnings.append(f"{employee.get('name')} 的岗位“{position_name}”缺少有效的个人 CPD，已跳过。")
                    continue
                allowed = {str(employee.get("primary_position") or "").strip()}
                allowed.update(_split_positions(employee.get("backup_positions")))
                allowed.discard("")
                if allowed and position_name not in allowed:
                    warnings.append(f"{employee.get('name')} 的岗位“{position_name}”不是主岗位或 Backup 岗位，已跳过。")
                    continue
                repo.upsert_productivity(
                    employee_id=int(employee["id"]),
                    position_name=position_name,
                    cpd=cpd,
                    cpd_mode=cpd_mode,
                    cpd_percent=percent if cpd_mode == "percent" else None,
                    source="manual",
                    effective_from=None,
                    effective_to=None,
                    notes=str(row.get("notes") or ""),
                )
                count += 1
            return count, warnings
