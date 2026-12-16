"""Exercise the shipped executable with an isolated database and no system Python."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request


class RuntimeClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url
        self.token = token
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, route: str, body=None, method: str | None = None, *, authorized=True):
        headers = {"Content-Type": "application/json"}
        if authorized:
            headers["x-scheduler-token"] = self.token
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.base_url + route, data, headers, method=method)
        try:
            with self.opener.open(request, timeout=10) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"{request.get_method()} {route}: {error.code}: {detail}") from error

    def wait(self, route: str, timeout: float = 60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = self.request(route)
            if result["status"] not in {"queued", "running", "cancelling"}:
                if result["status"] != "succeeded":
                    raise RuntimeError(f"Frozen worker failed: {route}: {result}")
                return result
            time.sleep(0.15)
        raise RuntimeError(f"Frozen worker timed out: {route}")


def exercise_api(client: RuntimeClient, state: Path) -> None:
    from openpyxl import load_workbook
    import xlwt

    try:
        client.request("/overview", authorized=False)
        raise AssertionError("Unauthenticated request was accepted")
    except RuntimeError as error:
        if ": 401:" not in str(error):
            raise
    position = "客服"
    client.request("/positions", [{"position_name": position, "default_cpd": 80, "is_active": "是"}], "PUT")
    template = state / "人员 (导入).xlsx"
    client.request("/exports/employee_template", {"path": str(template)})
    book = load_workbook(template)
    sheet = book["人员模板"]
    # Retain the generated workbook's headers and replace its example rows.
    if sheet.max_row > 1:
        sheet.delete_rows(2, sheet.max_row - 1)
    sheet.append(["E001", "测试甲", "甲", position])
    sheet.append(["E002", "测试乙", "乙", position])
    book.save(template)
    book.close()
    report = client.request("/imports/employees", {"path": str(template)})
    if report.get("imported") != 2:
        raise AssertionError(f"Frozen Excel import failed: {report}")
    legacy = state / "旧版人员.xls"
    legacy_book = xlwt.Workbook()
    legacy_sheet = legacy_book.add_sheet("人员")
    for row_index, row in enumerate([["工号", "姓名", "主岗位"], ["E003", "测试丙", position]]):
        for column_index, value in enumerate(row):
            legacy_sheet.write(row_index, column_index, value)
    legacy_book.save(str(legacy))
    legacy_report = client.request("/imports/employees", {"path": str(legacy)})
    if legacy_report.get("imported") != 1:
        raise AssertionError(f"Frozen XLS import failed: {legacy_report}")
    client.request("/shifts", [{"name": "白班", "start_time": "09:00", "end_time": "18:00", "paid_hours": 8, "position_name": position, "is_work_shift": 1}], "PUT")
    shift = next(item for item in client.request("/shifts") if item["name"] == "白班")
    client.request("/position-shift-staffing", [{"position_name": position, "shift_id": shift["id"], "minimum_staff": 1, "maximum_staff": 2, "is_active": "是"}], "PUT")
    cycle = client.request("/cycles", {"name": "运行包验证", "start_date": "2026-10-26", "end_date": "2026-10-26"})
    cycle_id = cycle["id"]
    client.request("/imports/forecast/confirm", {"cycle_id": cycle_id, "rows": [{"forecast_date": "2026-10-26", "start_minute": 540, "end_minute": 1080, "position_name": position, "forecast_volume": 5}]})
    prefix = f"/schedule/{cycle_id}"
    job = client.request(prefix + "/jobs", {"position_scope": [position]})
    client.wait(prefix + "/jobs/" + job["job_id"])
    batch = client.request(prefix + "/candidate-batches", {"position_scope": [position]})
    finished = client.wait(prefix + "/candidate-batches/" + batch["batch_id"])
    if len(finished.get("plans", [])) != 4:
        raise AssertionError(f"Expected four frozen candidate plans: {finished}")
    comparison = client.request(prefix + "/staffing-comparisons", {"position_scope": [position], "scenarios": [{"changes": [{"type": "forecast_volume_percent", "start_date": "2026-10-26", "end_date": "2026-10-26", "percent": 100, "position_name": position}]}]})
    client.wait(prefix + "/staffing-comparisons/" + comparison["task_id"])
    output = state / "班表 (导出).xlsx"
    client.request("/exports/final", {"cycle_id": cycle_id, "path": str(output)})
    exported = load_workbook(output, read_only=True)
    try:
        if not exported.sheetnames or output.stat().st_size < 1000:
            raise AssertionError("Frozen export is empty")
    finally:
        exported.close()
    print("Frozen acceptance passed: token guard, Excel import, auto worker, four candidates, staffing comparison, Excel export", flush=True)


def verify_runtime(app_root: Path, report_path: Path | None = None) -> None:
    executable = app_root / "resources" / "app" / "backend" / "local-scheduler-api.exe"
    with tempfile.TemporaryDirectory(prefix="运行验证 (离线) ") as temporary:
        state = Path(temporary)
        # Only Windows system programs are visible. Poisoned Python settings must be ignored.
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}
        env.update({"LOCAL_SCHEDULER_HOME": str(state), "LOCAL_SCHEDULER_DB": str(state / "data" / "scheduler.db"), "PATH": str(Path(os.environ["SystemRoot"]) / "System32"), "PYTHONIOENCODING": "utf-8"})
        imports = subprocess.run([str(executable), "--verify-imports"], cwd=state, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        if imports.returncode:
            raise RuntimeError(f"Frozen imports failed: {imports.stdout}\n{imports.stderr}")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        token = os.urandom(24).hex()
        client = RuntimeClient(f"http://127.0.0.1:{port}", token)
        with (state / "backend.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen([str(executable), "--host", "127.0.0.1", "--port", str(port), "--token", token], cwd=state, env=env, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                deadline = time.monotonic() + 60
                health = None
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        break
                    try:
                        health = client.request("/health")
                        if health.get("ok"):
                            break
                    except (OSError, RuntimeError):
                        time.sleep(0.2)
                if not health or not health.get("ok"):
                    raise RuntimeError("Frozen backend did not become ready")
                if Path(health["db_path"]).resolve() != (state / "data" / "scheduler.db").resolve():
                    raise AssertionError(f"Wrong database: {health}")
                exercise_api(client, state)
                process.terminate()
                process.wait(timeout=10)
                process = subprocess.Popen([str(executable), "--host", "127.0.0.1", "--port", str(port), "--token", token], cwd=state, env=env, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
                deadline = time.monotonic() + 60
                while True:
                    try:
                        count = client.request("/overview")["counts"]["employees"]
                        if count != 3:
                            raise AssertionError(f"Data did not persist: {count}")
                        break
                    except OSError:
                        if time.monotonic() >= deadline or process.poll() is not None:
                            raise
                        time.sleep(0.2)
                if report_path:
                    report_path.parent.mkdir(parents=True, exist_ok=True)
                    report_path.write_text(json.dumps({"ok": True, "runtime": str(app_root), "checks": ["imports", "isolated_database", "restricted_PATH", "token", "XLSX_import", "XLS_import", "auto_worker", "candidate_worker", "comparison_worker", "Excel_export", "restart_persistence"], "native_desktop": False}, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as error:
                log.flush()
                raise RuntimeError(f"{error}\nBackend log:\n{(state / 'backend.log').read_text(encoding='utf-8', errors='replace')[-8000:]}") from error
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("app_root", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    verify_runtime(args.app_root.resolve(), args.report)
