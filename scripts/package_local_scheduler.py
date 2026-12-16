from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path


APP_FOLDER = "本地客服排班"
APP_EXE = "本地客服排班.exe"
SIDECAR_EXE = "local-scheduler-api.exe"
EXCLUDED_ARCHIVE_PARTS = {
    ".git",
    ".codex",
    ".agents",
    ".venv",
    "node_modules",
    "tests",
    "sample_data",
    "scripts",
    "docs",
    "tmp",
    "logs",
}
DEVELOPMENT_ROOTS = EXCLUDED_ARCHIVE_PARTS | {"build", "dist", "data", "app-dist", ".github"}
RUNTIME_SOURCE_ROOTS = {"assets", "electron", "renderer", "src", "public"}
KNOWN_ROOT_FILES = {
    ".gitignore",
    "AGENTS.md",
    "LICENSE",
    "README.md",
    "THIRD_PARTY_NOTICES.md",
    "index.html",
    "package.json",
    "package-lock.json",
    "postcss.config.cjs",
    "pyproject.toml",
    "requirements.txt",
    "requirements-build.txt",
    "tailwind.config.cjs",
    "tsconfig.json",
    "vite.config.ts",
    "启动排班工具.bat",
}
SOURCE_EXCLUDED_PARTS = {"__pycache__", "tests", "test", ".pytest_cache"}
REQUIRED_NOTICES = (
    "LICENSE", "LICENSES.chromium.html", "PROJECT-LICENSE.txt",
    "licenses/python.txt", "licenses/ortools.txt", "licenses/electron.txt",
    "resources/app/app-dist/THIRD_PARTY_NOTICES.txt",
    "resources/app/app-dist/licenses/modern-normalize.txt",
)


class PackageError(RuntimeError):
    pass


def run(command: list[str], *, cwd: Path) -> None:
    print("+", subprocess.list2cmdline(command))
    completed = subprocess.run(command, cwd=cwd, check=False)
    if completed.returncode:
        raise PackageError(f"命令失败（退出码 {completed.returncode}）：{command[0]}")


def copy_tree(source: Path, destination: Path) -> None:
    def native_path(value: Path) -> str:
        absolute = str(value.resolve())
        return "\\\\?\\" + absolute if os.name == "nt" and not absolute.startswith("\\\\?\\") else absolute

    shutil.copytree(native_path(source), native_path(destination), dirs_exist_ok=True)


def require_path(path: Path, label: str) -> None:
    if not path.exists():
        raise PackageError(f"缺少{label}：{path}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def relative_files(root: Path, *, include_python: bool | None = None) -> list[Path]:
    if not root.exists():
        return []
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file() or SOURCE_EXCLUDED_PARTS.intersection(path.relative_to(root).parts):
            continue
        is_python = path.suffix == ".py"
        if include_python is None or include_python == is_python:
            files.append(path)
    return sorted(files)


def verify_project_layout(project_root: Path) -> None:
    unknown = []
    for path in project_root.iterdir():
        if path.name in DEVELOPMENT_ROOTS or path.name in RUNTIME_SOURCE_ROOTS or path.name in KNOWN_ROOT_FILES:
            continue
        unknown.append(path.name)
    if unknown:
        raise PackageError(
            "发现尚未分类的项目根目录内容，已停止打包以避免漏带运行文件："
            + "、".join(sorted(unknown))
            + "。请先确认它是运行内容还是开发内容，并更新仓库打包规则。"
        )


def source_modules(source_root: Path) -> list[str]:
    package_root = source_root / "local_scheduler"
    require_path(package_root, "Python 运行包目录")
    modules = []
    for path in relative_files(package_root, include_python=True):
        relative = path.relative_to(source_root).with_suffix("")
        parts = list(relative.parts)
        if parts[-1] == "__init__":
            parts.pop()
        if parts:
            modules.append(".".join(parts))
    return sorted(set(modules))


def source_resources(source_root: Path) -> list[Path]:
    return relative_files(source_root / "local_scheduler", include_python=False)


def input_manifest(project_root: Path) -> dict:
    roots = ["electron", "renderer", "assets", "src", "public"]
    files = [
        project_root / name
        for name in ["package.json", "package-lock.json", "pyproject.toml", "requirements.txt", "requirements-build.txt", "vite.config.ts", "scripts/package_local_scheduler.py", "scripts/runtime_package_check.py", "scripts/runtime_doctor.cs", "scripts/runtime_native_audit.py"]
        if (project_root / name).is_file()
    ]
    files.extend([project_root / "LICENSE", project_root / "scripts" / "runtime_notices.py"])
    for pattern in ("ortools-*.txt", "electron-*.txt"):
        files.extend((project_root / "docs" / "licenses").glob(pattern))
    for root_name in roots:
        files.extend(relative_files(project_root / root_name))
    files.append(project_root / "scripts" / "runtime_doctor.manifest")
    return {
        "format": 3,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "inputs": [
            {"path": str(path.relative_to(project_root)).replace("\\", "/"), "sha256": sha256(path)}
            for path in sorted(set(files))
        ],
    }


def build_sidecar(project_root: Path, work_dir: Path) -> Path:
    python = project_root / ".venv" / "Scripts" / "python.exe"
    require_path(python, "用于构建独立后端的 Python 环境")
    entrypoint = project_root / "src" / "local_scheduler" / "packaged_entry.py"
    source_root = project_root / "src"
    resources = source_resources(source_root)
    if not resources:
        raise PackageError("未发现 Python 运行资源文件，无法验证数据库结构等运行数据是否会被带入。")
    dist_dir = work_dir / "pyinstaller-dist"
    build_dir = work_dir / "pyinstaller-build"
    separator = ";" if os.name == "nt" else ":"
    command = [
            str(python),
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--noupx",
            "--clean",
            "--onedir",
            "--name",
            SIDECAR_EXE.removesuffix(".exe"),
            "--paths",
            str(source_root),
            "--collect-all",
            "ortools",
            "--exclude-module",
            "numpy.tests",
            "--exclude-module",
            "pandas.tests",
            "--exclude-module",
            "openpyxl.tests",
            "--distpath",
            str(dist_dir),
            "--workpath",
            str(build_dir),
            "--specpath",
            str(work_dir),
    ]
    for module in source_modules(source_root):
        command.extend(["--hidden-import", module])
    for resource in resources:
        destination = resource.relative_to(source_root).parent.as_posix()
        command.extend(["--add-data", f"{resource}{separator}{destination}"])
    command.append(str(entrypoint))
    run(command, cwd=project_root)
    output = dist_dir / SIDECAR_EXE.removesuffix(".exe")
    require_path(output / SIDECAR_EXE, "冻结后的本地 API")
    return output


def create_runtime(project_root: Path, sidecar: Path, staging: Path) -> Path:
    from runtime_native_audit import audit_native_libraries

    electron_dist = project_root / "node_modules" / "electron" / "dist"
    built_renderer = project_root / "app-dist"
    require_path(electron_dist / "electron.exe", "Electron 运行时")
    require_path(built_renderer / "index.html", "已构建的桌面页面")
    app_root = staging / APP_FOLDER
    copy_tree(electron_dist, app_root)
    electron_exe = app_root / "electron.exe"
    electron_exe.rename(app_root / APP_EXE)
    app_dir = app_root / "resources" / "app"
    copy_tree(project_root / "electron", app_dir / "electron")
    (app_dir / "backend").mkdir(parents=True)
    (app_dir / "package.json").write_text(
        json.dumps({"name": "local-scheduler-runtime", "private": True, "main": "electron/main.cjs"}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    (app_dir / "electron" / "main.cjs").write_text(
        (project_root / "electron" / "main.cjs").read_text(encoding="utf-8"), encoding="utf-8"
    )
    copy_tree(built_renderer, app_dir / "app-dist")
    copy_tree(project_root / "assets", app_dir / "assets")
    copy_tree(sidecar, app_dir / "backend")
    # Electron owns the root LICENSE. Never replace it with the project terms.
    shutil.copyfile(project_root / "LICENSE", app_root / "PROJECT-LICENSE.txt")
    notices = app_root / "licenses"
    run(
        [str(project_root / ".venv" / "Scripts" / "python.exe"),
         str(project_root / "scripts" / "runtime_notices.py"), str(notices)],
        cwd=project_root,
    )
    version = (electron_dist / "version").read_text(encoding="utf-8").strip()
    supplement = project_root / "docs" / "licenses" / f"electron-{version}.txt"
    require_path(supplement, "当前 Electron 版本的许可和源码入口")
    shutil.copyfile(supplement, notices / "electron.txt")
    (app_root / "使用说明.txt").write_text(
        "双击 本地客服排班.exe 启动。\n\n"
        "项目权利声明见 PROJECT-LICENSE.txt。Electron 及内置组件许可见 LICENSE 和 LICENSES.chromium.html。\n"
        "Python、OR-Tools 许可和相关源码入口见 licenses 文件夹。\n"
        "界面组件许可见 resources/app/app-dist/THIRD_PARTY_NOTICES.txt 和同级 licenses 文件夹。\n\n"
        "无需安装 Python、Node.js 或 npm；完整解压后可离线启动。\n"
        "本包不包含任何已有业务数据。数据保存在 %LOCALAPPDATA%\\LocalScheduler\\data\\scheduler.db。\n"
        "移动或重新解压程序不会移动或清空数据；旧源码版的 data\\scheduler.db 不会自动迁移。\n"
        "如无法打开，双击 运行环境检查.exe；报告位于 %LOCALAPPDATA%\\LocalScheduler\\logs。\n"
        "请先完整解压 ZIP，再运行程序；不要从压缩包内直接打开。\n",
        encoding="utf-8",
    )
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    require_path(compiler, "Windows 自带 .NET Framework 编译器")
    run([str(compiler), "/nologo", "/target:exe", "/platform:x64", "/optimize+", "/reference:System.Runtime.Serialization.dll", "/win32manifest:" + str(project_root / "scripts" / "runtime_doctor.manifest"), "/out:" + str(app_root / "运行环境检查.exe"), str(project_root / "scripts" / "runtime_doctor.cs")], cwd=project_root)
    (app_root / "运行环境检查.exe.config").write_text('<configuration><runtime><AppContextSwitchOverrides value="Switch.System.IO.UseLegacyPathHandling=false;Switch.System.IO.BlockLongPaths=false"/></runtime></configuration>\n', encoding="utf-8")
    manifest = input_manifest(project_root)
    manifest["target"] = "windows-x64"
    manifest["native_dependencies"] = audit_native_libraries(app_root)
    manifest["files"] = [
        {"path": file.relative_to(app_root).as_posix(), "sha256": sha256(file)}
        for file in sorted(app_root.rglob("*")) if file.is_file()
    ]
    (app_root / "runtime-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return app_root


def verify_sidecar(app_root: Path) -> None:
    from runtime_package_check import verify_runtime

    verify_runtime(app_root, app_root.parent / "runtime-acceptance.json")


def archive_runtime(app_root: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise PackageError(f"输出文件已存在，请选择新文件名：{output}")
    base = output.with_suffix("")
    created = Path(shutil.make_archive(str(base), "zip", root_dir=app_root.parent, base_dir=app_root.name))
    if created != output:
        created.replace(output)


def verify_archive(output: Path) -> None:
    with zipfile.ZipFile(output) as archive:
        names = [Path(name) for name in archive.namelist()]
        included = {item.filename for item in archive.infolist() if item.file_size}
        missing = [name for name in REQUIRED_NOTICES if f"{APP_FOLDER}/{name}" not in included]
        if missing:
            raise PackageError(f"压缩包缺少许可材料或文件为空：{missing}")
    if not any(path.name == APP_EXE for path in names):
        raise PackageError("压缩包中未找到桌面启动程序。")
    if not any(path.name == "runtime-manifest.json" for path in names):
        raise PackageError("压缩包中缺少运行输入清单，无法追溯本次构建。")
    forbidden = []
    for path in names:
        parts = set(path.parts)
        if "scheduler.db" in parts or parts.intersection(EXCLUDED_ARCHIVE_PARTS):
            forbidden.append(path.as_posix())
    if forbidden:
        raise PackageError(f"压缩包包含不应交付的文件：{forbidden[:5]}")


def default_output() -> Path:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path.cwd() / "build" / f"LocalScheduler-windows-x64-{timestamp}.zip"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成本地排班工具的公司运行测试包。")
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--keep-unpacked", action="store_true")
    parser.add_argument("--skip-renderer-build", action="store_true")
    parser.add_argument("--audit-only", action="store_true", help="仅检查当前项目运行输入是否已被打包规则覆盖。")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    project_root = args.project_root.resolve()
    output = (args.output or default_output()).resolve()
    if os.name != "nt" or sys.maxsize <= 2**32:
        raise PackageError("请在 Windows x64、Python 3.11/3.12 环境构建。")
    if sys.version_info[:2] not in {(3, 11), (3, 12)}:
        raise PackageError("构建需要 Python 3.11 或 3.12；使用者无需安装 Python。")
    unpacked = output.parent / ("runtime-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    if output.exists() or (args.keep_unpacked and unpacked.exists()):
        raise PackageError("输出已存在，请选择新文件名；不会覆盖已有运行包。")
    require_path(project_root / "package.json", "项目 package.json")
    require_path(project_root / "electron" / "main.cjs", "Electron 主进程文件")
    verify_project_layout(project_root)
    if args.audit_only:
        source_root = project_root / "src"
        print("打包覆盖检查通过。")
        print(f"Python 模块：{len(source_modules(source_root))}")
        print(f"Python 运行资源：{len(source_resources(source_root))}")
        print(f"运行输入文件：{len(input_manifest(project_root)['inputs'])}")
        return 0
    if not args.skip_renderer_build:
        run(["npm.cmd", "run", "build"], cwd=project_root)
    work_parent = project_root / "tmp" / "packaging"
    work_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="package-", dir=work_parent) as temporary:
        work_dir = Path(temporary)
        sidecar = build_sidecar(project_root, work_dir)
        staging = work_dir / "staging"
        app_root = create_runtime(project_root, sidecar, staging)
        verify_sidecar(app_root)
        archive_runtime(app_root, output)
        verify_archive(output)
        output.with_suffix(".zip.sha256").write_text(f"{sha256(output)}  {output.name}\n", encoding="utf-8")
        if args.keep_unpacked:
            copy_tree(app_root, unpacked)
            print(f"已保留解压目录：{unpacked}")
        shutil.copyfile(staging / "runtime-acceptance.json", output.with_suffix(".acceptance.json"))
    print(f"已生成公司测试包：{output}")
    print(f"压缩包大小：{output.stat().st_size / 1024 / 1024:.1f} MB")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PackageError as error:
        print(f"打包失败：{error}", file=sys.stderr)
        raise SystemExit(1)
