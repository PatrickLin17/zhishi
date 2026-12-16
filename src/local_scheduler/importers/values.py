from __future__ import annotations

import re


def column_index(columns: list[str], column: str | int | None) -> int | None:
    if column is None or column == "":
        return None
    if isinstance(column, int):
        return column if 0 <= column < len(columns) else None
    text = str(column).strip()
    if text in columns:
        return columns.index(text)
    if re.fullmatch(r"[A-Za-z]+", text):
        total = 0
        for char in text.upper():
            total = total * 26 + (ord(char) - ord("A") + 1)
        index = total - 1
        return index if 0 <= index < len(columns) else None
    if text.isdigit():
        index = int(text) - 1
        return index if 0 <= index < len(columns) else None
    return None
