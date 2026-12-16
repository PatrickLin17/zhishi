from __future__ import annotations

import re

from local_scheduler.models import Shift


def position_key(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"\s+", "", text)
    text = text.replace("客服-", "").replace("客服_", "").replace("客服", "")
    if "-" in text:
        text = text.rsplit("-", 1)[-1]
    if "_" in text:
        text = text.rsplit("_", 1)[-1]
    return text


def positions_match(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if left == right:
        return True
    left_key = position_key(left)
    right_key = position_key(right)
    return bool(left_key and right_key and (left_key == right_key or left_key.endswith(right_key) or right_key.endswith(left_key)))


_positions_match = positions_match


def any_position_matches(candidate_position: str, target_positions: set[str]) -> bool:
    return any(positions_match(candidate_position, target_position) for target_position in target_positions)


def payload_bool(value: object, default: bool = False) -> bool:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "是", "启用"}


def _position_tokens(value: str) -> set[str]:
    text = str(value or "").strip()
    if not text:
        return set()
    for separator in (",", "，", ";", "；", "\n"):
        text = text.replace(separator, "、")
    return {part.strip() for part in text.split("、") if part.strip()}


def _shift_supports_position(shift: Shift, position_name: str) -> bool:
    shift_positions = _position_tokens(shift.position_name)
    return not position_name or not shift_positions or any(_positions_match(position, position_name) for position in shift_positions)


def _position_options(value: str) -> set[str]:
    tokens = _position_tokens(value)
    text = str(value or "").strip()
    return tokens or ({text} if text else set())


def _shift_supports_any_position(shift: Shift, position_name: str) -> bool:
    options = _position_options(position_name)
    return not options or any(_shift_supports_position(shift, option) for option in options)


def _split_config_values(value: object) -> list[str]:
    if isinstance(value, list):
        raw = [str(item).strip() for item in value]
    else:
        raw = [part.strip() for part in re.split(r"[,，;；、\n]+", str(value or ""))]
    return [item for item in raw if item]
