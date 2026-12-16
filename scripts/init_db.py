from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.db import init_database


def main() -> int:
    path = init_database()
    print(f"数据库已初始化：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

