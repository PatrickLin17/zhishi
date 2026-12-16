from __future__ import annotations

import re


def next_shift_code(name: str, existing_codes: set[str]) -> str:
    prefix = "S"
    if "早" in name:
        prefix = "M"
    elif "中" in name:
        prefix = "A"
    elif "晚" in name:
        prefix = "E"
    match = re.search(r"[A-Za-z0-9]+", name)
    if match:
        prefix = match.group(0).upper()[:6]
    index = 1
    while True:
        code = f"{prefix}{index:03d}"
        if code not in existing_codes:
            existing_codes.add(code)
            return code
        index += 1
