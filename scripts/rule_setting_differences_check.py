from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from tests.rule_setting_evidence import build_evidence


def main() -> None:
    parser = argparse.ArgumentParser(description="逐项证明排班设置的可观察差异。")
    parser.add_argument("--report", type=Path, default=ROOT / "tmp" / "rule_setting_differences" / "rule_setting_differences_report.json")
    args = parser.parse_args()

    scenarios = build_evidence()
    payload = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "deterministic_conditions": {
            "solver": "OR-Tools CP-SAT",
            "num_search_workers": 1,
            "max_time_seconds_per_witness": 5,
            "default_business_database_used": False,
            "temporary_database_only": True,
            "comparison_rule": "same_minimal_data_change_one_variable",
        },
        "summary": {
            "scenario_count": len(scenarios),
            "passed": sum(1 for row in scenarios if row["conclusion"] == "pass"),
            "failed": sum(1 for row in scenarios if row["conclusion"] != "pass"),
        },
        "scenarios": scenarios,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(args.report), **payload["summary"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
