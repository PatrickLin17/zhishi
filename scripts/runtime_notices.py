"""Collect notices from the Python environment used to freeze the Windows app."""
from __future__ import annotations

from importlib import metadata
from pathlib import Path
import re
import sqlite3
import ssl
import sys
import tomllib

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


LEGAL_FILE = re.compile(r"^(licen[cs]e|notice|copying|copyright|authors)([._-]|$)", re.I)


def dependencies(root: Path) -> dict[str, metadata.Distribution]:
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    pending = [Requirement(line) for line in project["dependencies"]]
    resolved = {}
    while pending:
        req = pending.pop()
        if req.marker and not req.marker.evaluate({"extra": ""}):
            continue
        key = canonicalize_name(req.name)
        dist = metadata.distribution(key)
        if not req.specifier.contains(dist.version, prereleases=True):
            raise ValueError(f"安装版本与声明不符：{req}，实际为 {dist.version}")
        if key not in resolved:
            resolved[key] = dist
            pending.extend(Requirement(item) for item in dist.requires or [])
    return resolved


def package_text(dist: metadata.Distribution) -> str:
    files = sorted(f for f in dist.files or () if LEGAL_FILE.match(f.name))
    if not any(f.name.lower().startswith(("license", "licence", "copying")) for f in files):
        raise ValueError(f"缺少许可原文：{dist.name} {dist.version}")
    parts = [f"{dist.name}=={dist.version}  https://pypi.org/project/{dist.name}/{dist.version}/"]
    for file in files:
        text = file.read_text(encoding="utf-8-sig").strip()
        if not text:
            raise ValueError(f"许可文件为空：{dist.name} {file}")
        parts.append(f"{file}\n{text}")
    return "\n\n".join(parts)


def python_notices(root: Path) -> str:
    # Include the full declared dependency closure, even if PyInstaller omits
    # unused modules, plus packaging utilities that may enter the frozen app.
    packages = dependencies(root)
    version = sys.version.split()[0]
    license_text = (Path(sys.base_prefix) / "LICENSE.txt").read_text(encoding="utf-8-sig")
    if "PYTHON SOFTWARE FOUNDATION" not in license_text.upper():
        raise ValueError("缺少 Python 解释器许可原文")
    sections = [
        "Python dependency notices (including dependencies not necessarily frozen)\n"
        f"CPython {version}  https://www.python.org/downloads/\n"
        f"SQLite {sqlite3.sqlite_version}  https://www.sqlite.org/copyright.html\n"
        f"{ssl.OPENSSL_VERSION}  https://www.openssl.org/\n"
        "OpenSSL 3.x uses the Apache License 2.0 reproduced below.\n\n"
        + license_text.strip(),
        *(package_text(dist) for _, dist in sorted(packages.items())),
        "Additional packaging utilities and their vendored notices",
    ]
    for name in ("packaging", "setuptools"):
        if name not in packages:
            sections.append(package_text(metadata.distribution(name)))
    return "\n".join(line.rstrip() for line in "\n\n".join(sections).splitlines()) + "\n"


def write_notices(root: Path, target: Path) -> None:
    native = root / "docs" / "licenses" / f"ortools-{metadata.version('ortools')}.txt"
    if not native.is_file() or not native.stat().st_size:
        raise ValueError(f"请核对当前 OR-Tools 版本的原生依赖许可和源码入口：{native.name}")
    target.mkdir(parents=True, exist_ok=True)
    (target / "ortools.txt").write_bytes(native.read_bytes())
    (target / "python.txt").write_text(python_notices(root), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    write_notices(Path(__file__).resolve().parents[1], Path(sys.argv[1]))
