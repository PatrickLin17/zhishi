from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORK_DIR = ROOT / "tmp" / "scheduling_audit_acceptance"
DEFAULT_MANUAL_PACKAGE = Path.home() / "Desktop" / "排班算法手动测试数据"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the reusable scheduler audit evidence suite in isolated work directories.")
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    parser.add_argument("--manual-package", type=Path, default=DEFAULT_MANUAL_PACKAGE)
    return parser.parse_args()


def read_json(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def run_check(name: str, command: list[str], report_path: Path) -> dict[str, Any]:
    started = time.perf_counter()
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    report = read_json(report_path)
    report_status = report.get("status") or report.get("conclusion")
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    if not report_status and summary.get("scenario_count") == summary.get("passed") and int(summary.get("failed") or 0) == 0:
        report_status = "passed"
    return {
        "name": name,
        "status": "passed" if result.returncode == 0 else "failed",
        "returncode": result.returncode,
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "report_path": str(report_path.resolve()),
        "report_status": report_status or "unknown",
        "stdout_tail": result.stdout[-2000:],
        "stderr_tail": result.stderr[-2000:],
    }


def main() -> int:
    args = parse_args()
    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    rule_report = work_dir / "rule_setting_differences_report.json"
    e2e_dir = work_dir / "e2e_real_schedule"
    e2e_report = e2e_dir / "e2e_report.json"
    scale_dir = work_dir / "scale_acceptance"
    scale_report = scale_dir / "scale_acceptance_report.json"
    manual_root = work_dir / "manual_package"
    manual_report = manual_root / "manual_schedule_acceptance_report.json"
    checks = [
        run_check(
            "rule_setting_differences",
            [sys.executable, str(ROOT / "scripts" / "rule_setting_differences_check.py"), "--report", str(rule_report)],
            rule_report,
        ),
        run_check(
            "e2e_real_schedule",
            [sys.executable, str(ROOT / "scripts" / "e2e_real_schedule_check.py"), "--work-dir", str(e2e_dir)],
            e2e_report,
        ),
        run_check(
            "schedule_scale_acceptance",
            [sys.executable, str(ROOT / "scripts" / "schedule_scale_acceptance.py"), "--work-dir", str(scale_dir)],
            scale_report,
        ),
        run_check(
            "manual_schedule_package",
            [
                sys.executable,
                str(ROOT / "scripts" / "manual_schedule_test_package_check.py"),
                "accept",
                "--source-package",
                str(args.manual_package.resolve()),
                "--validation-root",
                str(manual_root / "validation"),
                "--report",
                str(manual_report),
            ],
            manual_report,
        ),
    ]
    report = {
        "status": "passed" if all(item["status"] == "passed" for item in checks) else "failed",
        "default_database_used": False,
        "manual_package": str(args.manual_package.resolve()),
        "checks": checks,
    }
    report_path = work_dir / "scheduling_audit_acceptance_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report_path.resolve())
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
