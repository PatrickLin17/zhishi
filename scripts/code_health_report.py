from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".css"}
EXCLUDED_PARTS = {
    ".git",
    ".venv",
    "app-dist",
    "build",
    "data",
    "dist",
    "logs",
    "node_modules",
    "tmp",
}
DEFAULT_CONFIG = ROOT / "scripts" / "code_health_exceptions.json"
DEFAULT_REPORT = ROOT / "tmp" / "code_health" / "code_health_report.json"

IMPORT_RE = re.compile(
    r"(?:^|\n)\s*(?:import(?:[\s\S]*?from\s*)?|export(?:[\s\S]*?from\s*)?)['\"]([^'\"]+)['\"]",
    re.MULTILINE,
)
REQUIRE_RE = re.compile(r"\brequire\(\s*['\"]([^'\"]+)['\"]\s*\)")
CSS_IMPORT_RE = re.compile(r"@import\s+(?:url\()?['\"]([^'\"]+)['\"]")
TS_EXPORT_RE = re.compile(
    r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|let|var|enum)\s+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
TS_EXPORT_LIST_RE = re.compile(r"^\s*export\s*\{([^}]+)\}", re.MULTILINE)


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _is_owned(path: Path, root: Path) -> bool:
    try:
        relative = path.relative_to(root)
    except ValueError:
        return False
    return path.suffix.lower() in CODE_SUFFIXES and not any(part in EXCLUDED_PARTS for part in relative.parts)


def discover_owned_files(root: Path) -> tuple[list[Path], str]:
    command = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if command.returncode == 0:
        candidates = [root / item for item in command.stdout.splitlines() if item]
        source = "git_tracked_and_untracked"
    else:
        candidates = list(root.rglob("*"))
        source = "filesystem_fallback"
    return sorted(path for path in candidates if path.is_file() and _is_owned(path, root)), source


def load_config(path: Path) -> dict:
    if not path.exists():
        return {
            "schema_version": 1,
            "size_thresholds": {},
            "oversized_files": [],
            "dependency_cycles": [],
            "duplicate_blocks": [],
            "unused_exports": [],
        }
    return json.loads(path.read_text(encoding="utf-8"))


def threshold_for(path: str, suffix: str, config: dict) -> int:
    thresholds = config.get("size_thresholds") or {}
    best: tuple[int, int] | None = None
    for prefix, value in thresholds.items():
        if prefix.startswith("."):
            matches = suffix == prefix
            score = len(prefix)
        else:
            matches = path.startswith(prefix.rstrip("/") + "/") or path == prefix.rstrip("/")
            score = 1000 + len(prefix)
        if matches and (best is None or score > best[0]):
            best = (score, int(value))
    return best[1] if best else 800


def _symbol_spans(path: Path, text: str) -> list[dict]:
    if path.suffix != ".py":
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    result = []
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            result.append(
                {
                    "name": node.name,
                    "kind": type(node).__name__.removesuffix("Def").lower(),
                    "start_line": node.lineno,
                    "end_line": node.end_lineno,
                    "lines": node.end_lineno - node.lineno + 1,
                }
            )
    return result


def _exception_by_path(entries: list[dict], path: str) -> dict | None:
    return next((entry for entry in entries if entry.get("path") == path and str(entry.get("reason") or "").strip()), None)


def responsibility_sizes(files: list[Path], root: Path, config: dict) -> list[dict]:
    exceptions = config.get("oversized_files") or []
    result = []
    for file_path in files:
        text = file_path.read_text(encoding="utf-8")
        relative = _relative(file_path, root)
        lines = text.splitlines()
        logical_lines = sum(1 for line in lines if line.strip() and not line.lstrip().startswith(("#", "//")))
        symbols = _symbol_spans(file_path, text)
        threshold = threshold_for(relative, file_path.suffix.lower(), config)
        oversized = len(lines) > threshold
        exception = _exception_by_path(exceptions, relative) if oversized else None
        result.append(
            {
                "path": relative,
                "language": file_path.suffix.lower().lstrip("."),
                "line_count": len(lines),
                "logical_line_count": logical_lines,
                "top_level_symbol_count": len(symbols),
                "largest_top_level_symbol": max(symbols, key=lambda item: item["lines"], default=None),
                "threshold": threshold,
                "status": "exception" if exception else ("high_risk" if oversized else "ok"),
                "exception_reason": exception.get("reason") if exception else None,
            }
        )
    return result


def _python_module_map(files: list[Path], root: Path) -> dict[str, str]:
    result = {}
    for path in files:
        if path.suffix != ".py":
            continue
        relative = path.relative_to(root)
        parts = list(relative.with_suffix("").parts)
        if parts and parts[0] == "src":
            parts = parts[1:]
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            result[".".join(parts)] = _relative(path, root)
    return result


def _python_imports(path: Path, text: str, root: Path, modules: dict[str, str]) -> set[str]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    current = path.relative_to(root).with_suffix("").parts
    if current and current[0] == "src":
        current = current[1:]
    package = list(current[:-1])
    imports = set()
    for node in tree.body:
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: max(0, len(package) - node.level + 1)]
                module = ".".join([*base, *(node.module or "").split(".")]).strip(".")
            else:
                module = node.module or ""
            names = [module]
        for name in names:
            probe = name
            while probe:
                if probe in modules:
                    imports.add(modules[probe])
                    break
                probe = probe.rsplit(".", 1)[0] if "." in probe else ""
    return imports


def _resolve_relative_import(path: Path, specifier: str, root: Path, owned: set[str]) -> str | None:
    if not specifier.startswith("."):
        return None
    base = (path.parent / specifier).resolve()
    candidates = [
        base,
        *(base.with_suffix(suffix) for suffix in (".ts", ".tsx", ".js", ".mjs", ".cjs", ".css")),
        *(base / f"index{suffix}" for suffix in (".ts", ".tsx", ".js", ".mjs", ".cjs")),
    ]
    for candidate in candidates:
        try:
            relative = candidate.relative_to(root).as_posix()
        except ValueError:
            continue
        if relative in owned:
            return relative
    return None


def dependency_graph(files: list[Path], root: Path) -> dict[str, set[str]]:
    owned = {_relative(path, root) for path in files}
    modules = _python_module_map(files, root)
    graph = {path: set() for path in owned}
    for path in files:
        relative = _relative(path, root)
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".py":
            graph[relative].update(_python_imports(path, text, root, modules))
            continue
        specs = list(IMPORT_RE.findall(text)) + list(REQUIRE_RE.findall(text))
        if path.suffix == ".css":
            specs.extend(CSS_IMPORT_RE.findall(text))
        for specifier in specs:
            resolved = _resolve_relative_import(path, specifier, root, owned)
            if resolved:
                graph[relative].add(resolved)
    for source in graph:
        graph[source].discard(source)
    return graph


def strongly_connected_components(graph: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    stack: list[str] = []
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    active: set[str] = set()
    components: list[list[str]] = []

    def visit(node: str) -> None:
        nonlocal index
        indices[node] = lowlinks[node] = index
        index += 1
        stack.append(node)
        active.add(node)
        for target in graph.get(node, set()):
            if target not in indices:
                visit(target)
                lowlinks[node] = min(lowlinks[node], lowlinks[target])
            elif target in active:
                lowlinks[node] = min(lowlinks[node], indices[target])
        if lowlinks[node] == indices[node]:
            component = []
            while stack:
                target = stack.pop()
                active.remove(target)
                component.append(target)
                if target == node:
                    break
            if len(component) > 1:
                components.append(sorted(component))

    for node in sorted(graph):
        if node not in indices:
            visit(node)
    return sorted(components)


def dependency_cycles(graph: dict[str, set[str]], config: dict) -> list[dict]:
    exceptions = config.get("dependency_cycles") or []
    result = []
    for members in strongly_connected_components(graph):
        exception = next(
            (
                item
                for item in exceptions
                if sorted(item.get("members") or []) == members and str(item.get("reason") or "").strip()
            ),
            None,
        )
        result.append(
            {
                "members": members,
                "status": "exception" if exception else "high_risk",
                "exception_reason": exception.get("reason") if exception else None,
            }
        )
    return result


def _python_duplicate_blocks(path: Path, text: str, root: Path) -> list[dict]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    result = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        line_count = node.end_lineno - node.lineno + 1
        if line_count < 12 or node.name in {"__init__", "main", "setUp", "tearDown"}:
            continue
        payload = ast.dump(ast.Module(body=node.body, type_ignores=[]), include_attributes=False)
        if len(payload) < 500:
            continue
        result.append(
            {
                "fingerprint": hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16],
                "path": _relative(path, root),
                "symbol": node.name,
                "start_line": node.lineno,
                "end_line": node.end_lineno,
                "line_count": line_count,
            }
        )
    return result


def _paragraph_duplicate_blocks(path: Path, text: str, root: Path) -> list[dict]:
    result = []
    lines = text.splitlines()
    start = 0
    for index in range(len(lines) + 1):
        if index < len(lines) and lines[index].strip():
            continue
        block = lines[start:index]
        start = index + 1
        normalized = [re.sub(r"\s+", " ", line.strip()) for line in block if line.strip()]
        if len(normalized) < 12 or sum(len(line) for line in normalized) < 500:
            continue
        if all(line.startswith(("import ", "from ", "export type ")) for line in normalized):
            continue
        payload = "\n".join(normalized)
        result.append(
            {
                "fingerprint": hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16],
                "path": _relative(path, root),
                "symbol": None,
                "start_line": start - len(block),
                "end_line": index,
                "line_count": len(block),
            }
        )
    return result


def duplicate_blocks(files: list[Path], root: Path, config: dict) -> list[dict]:
    occurrences: dict[str, list[dict]] = defaultdict(list)
    for path in files:
        text = path.read_text(encoding="utf-8")
        blocks = _python_duplicate_blocks(path, text, root) if path.suffix == ".py" else _paragraph_duplicate_blocks(path, text, root)
        for block in blocks:
            occurrences[block["fingerprint"]].append(block)
    exceptions = config.get("duplicate_blocks") or []
    result = []
    for fingerprint, items in sorted(occurrences.items()):
        if len({item["path"] for item in items}) < 2:
            continue
        exception = next(
            (item for item in exceptions if item.get("fingerprint") == fingerprint and str(item.get("reason") or "").strip()),
            None,
        )
        result.append(
            {
                "fingerprint": fingerprint,
                "status": "exception" if exception else "review",
                "exception_reason": exception.get("reason") if exception else None,
                "occurrences": items,
            }
        )
    return result


def _python_explicit_exports(text: str) -> set[str]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    exports = set()
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(target, ast.Name) and target.id == "__all__" for target in targets):
            continue
        value = node.value
        if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
            exports.update(item.value for item in value.elts if isinstance(item, ast.Constant) and isinstance(item.value, str))
    return exports


def _typescript_exports(text: str) -> set[str]:
    exports = set(TS_EXPORT_RE.findall(text))
    for group in TS_EXPORT_LIST_RE.findall(text):
        for item in group.split(","):
            source = item.strip().split(" as ", 1)[0].strip()
            if re.fullmatch(r"[A-Za-z_$][\w$]*", source):
                exports.add(source)
    return exports


def suspected_unused_exports(files: list[Path], root: Path, config: dict) -> list[dict]:
    texts = {_relative(path, root): path.read_text(encoding="utf-8") for path in files}
    references: dict[str, set[str]] = defaultdict(set)
    for path, text in texts.items():
        for word in set(re.findall(r"\b[A-Za-z_$][\w$]*\b", text)):
            references[word].add(path)
    exceptions = config.get("unused_exports") or []
    result = []
    for path, text in texts.items():
        suffix = Path(path).suffix
        names = _python_explicit_exports(text) if suffix == ".py" else (_typescript_exports(text) if suffix in {".ts", ".tsx", ".js", ".mjs"} else set())
        for name in sorted(names):
            if references.get(name, set()) - {path} or len(re.findall(rf"\b{re.escape(name)}\b", text)) > 1:
                continue
            exception = next(
                (
                    item
                    for item in exceptions
                    if item.get("path") == path and item.get("symbol") == name and str(item.get("reason") or "").strip()
                ),
                None,
            )
            result.append(
                {
                    "path": path,
                    "symbol": name,
                    "status": "exception" if exception else "review",
                    "exception_reason": exception.get("reason") if exception else None,
                }
            )
    return result


def incremental_scope(all_paths: set[str], graph: dict[str, set[str]], changed_paths: list[str], root: Path) -> set[str]:
    if not changed_paths:
        return set(all_paths)
    seeds = set()
    for raw in changed_paths:
        candidate = Path(raw)
        if candidate.is_absolute():
            try:
                normalized = candidate.resolve().relative_to(root).as_posix()
            except ValueError:
                continue
        else:
            normalized = candidate.as_posix().lstrip("./")
        seeds.update(path for path in all_paths if path == normalized or path.startswith(normalized.rstrip("/") + "/"))
    reverse: dict[str, set[str]] = defaultdict(set)
    for source, targets in graph.items():
        for target in targets:
            reverse[target].add(source)
    selected = set(seeds)
    for seed in seeds:
        selected.update(graph.get(seed, set()))
        selected.update(reverse.get(seed, set()))
    return selected


def build_report(root: Path, config: dict, changed_paths: list[str]) -> dict:
    files, discovery_source = discover_owned_files(root)
    all_paths = {_relative(path, root) for path in files}
    graph = dependency_graph(files, root)
    selected = incremental_scope(all_paths, graph, changed_paths, root)
    sizes = responsibility_sizes(files, root, config)
    cycles = dependency_cycles(graph, config)
    duplicates = duplicate_blocks(files, root, config)
    unused = suspected_unused_exports(files, root, config)

    if changed_paths:
        sizes = [item for item in sizes if item["path"] in selected]
        cycles = [item for item in cycles if any(path in selected for path in item["members"])]
        duplicates = [
            item for item in duplicates if any(occurrence["path"] in selected for occurrence in item["occurrences"])
        ]
        unused = [item for item in unused if item["path"] in selected]

    unexplained_size = sum(item["status"] == "high_risk" for item in sizes)
    unexplained_cycles = sum(item["status"] == "high_risk" for item in cycles)
    unexplained_high_risk = unexplained_size + unexplained_cycles
    return {
        "schema_version": 1,
        "check": "owned-code-health",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "passed": unexplained_high_risk == 0,
        "scope": {
            "mode": "incremental" if changed_paths else "full",
            "changed_paths": changed_paths,
            "discovery_source": discovery_source,
            "owned_code_extensions": sorted(CODE_SUFFIXES),
            "excluded_parts": sorted(EXCLUDED_PARTS),
            "total_owned_files": len(files),
            "selected_files": sorted(selected),
            "selected_file_count": len(selected),
        },
        "summary": {
            "unexplained_high_risk": unexplained_high_risk,
            "unexplained_oversized_files": unexplained_size,
            "unexplained_dependency_cycles": unexplained_cycles,
            "duplicate_blocks_for_review": sum(item["status"] == "review" for item in duplicates),
            "suspected_unused_exports_for_review": sum(item["status"] == "review" for item in unused),
        },
        "responsibility_sizes": sizes,
        "dependency_cycles": cycles,
        "duplicate_blocks": duplicates,
        "suspected_unused_exports": unused,
        "policy": {
            "blocking_findings": ["unexplained oversized responsibility", "unexplained module-level dependency cycle"],
            "review_only_findings": ["exact duplicate block", "suspected unused explicit export"],
            "deletion_evidence_required": [
                "static zero references",
                "dynamic entry-point exclusion",
                "matching automated checks",
                "focused or native behavior evidence",
            ],
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Report low-noise health signals for all tracked first-party code.")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--changed-path", action="append", default=[])
    parser.add_argument("--print-report", action="store_true", help="Print the full report instead of a compact summary.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = args.root.resolve()
    config_path = args.config if args.config.is_absolute() else root / args.config
    report_path = args.report if args.report.is_absolute() else root / args.report
    report = build_report(root, load_config(config_path), args.changed_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    output = report if args.print_report else {
        "check": report["check"],
        "passed": report["passed"],
        "mode": report["scope"]["mode"],
        "total_owned_files": report["scope"]["total_owned_files"],
        "selected_file_count": report["scope"]["selected_file_count"],
        "summary": report["summary"],
        "report": str(report_path),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
