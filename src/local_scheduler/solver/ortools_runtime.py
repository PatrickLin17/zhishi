from __future__ import annotations

from functools import cache
from types import ModuleType


@cache
def load_cp_model() -> ModuleType | None:
    """Load OR-Tools CP-SAT only when a solve actually needs it.

    The local API, import/export and schedule views do not depend on the
    solver runtime, so importing those modules must not load OR-Tools. A
    missing installation stays a per-solve ``missing_ortools`` result.
    """
    try:
        from ortools.sat.python import cp_model
    except Exception:
        return None
    return cp_model
