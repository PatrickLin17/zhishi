"""Fail packaging if a PE import needs an unbundled third-party DLL."""
from __future__ import annotations

from pathlib import Path

import pefile


# Windows 10/11 desktop system components; redistributable C++/Python DLLs
# deliberately do not appear here and must travel with the application.
WINDOWS_DLLS = set("""
advapi32.dll bcrypt.dll bcryptprimitives.dll bthprops.cpl cfgmgr32.dll
comctl32.dll comdlg32.dll crypt32.dll d3d11.dll d3d12.dll d3d9.dll dbghelp.dll
dcomp.dll dhcpcsvc.dll dwmapi.dll dwrite.dll dxgi.dll fontsub.dll gdi32.dll
hid.dll iphlpapi.dll kernel32.dll mf.dll mfplat.dll mfreadwrite.dll mmdevapi.dll
msvcrt.dll mscoree.dll ncrypt.dll ntdll.dll ole32.dll oleacc.dll oleaut32.dll pdh.dll
propsys.dll rpcrt4.dll secur32.dll setupapi.dll shell32.dll shlwapi.dll
uiautomationcore.dll urlmon.dll user32.dll userenv.dll uxtheme.dll version.dll
winhttp.dll winmm.dll winspool.drv wintrust.dll winusb.dll ws2_32.dll wtsapi32.dll
""".split())


def audit_native_libraries(app_root: Path) -> dict:
    files = [file for file in app_root.rglob("*") if file.suffix.lower() in {".dll", ".pyd", ".exe"}]
    bundled = {file.name.lower() for file in files}
    required = {"vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "python312.dll"}
    # Python 3.11 builds must include their matching interpreter instead.
    if "python311.dll" in bundled:
        required = required - {"python312.dll"} | {"python311.dll"}
    if required - bundled:
        raise RuntimeError(f"运行包缺少原生运行组件：{sorted(required - bundled)}")
    unresolved = {}
    system = set()
    for file in files:
        pe = pefile.PE(str(file), fast_load=True)
        try:
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"], pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"]])
            entries = [*getattr(pe, "DIRECTORY_ENTRY_IMPORT", []), *getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", [])]
            for entry in entries:
                name = entry.dll.decode("ascii").lower()
                if name in bundled:
                    continue
                if name.startswith(("api-ms-", "ext-ms-")) or name in WINDOWS_DLLS:
                    system.add(name)
                else:
                    unresolved.setdefault(name, []).append(file.relative_to(app_root).as_posix())
        finally:
            pe.close()
    if unresolved:
        raise RuntimeError(f"检测到未随包提供或尚未分类的 DLL 依赖：{unresolved}")
    return {"checked_binaries": len(files), "bundled_runtime_dlls": sorted(required), "windows_dependencies": sorted(system)}
