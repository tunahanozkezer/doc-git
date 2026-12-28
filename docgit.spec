# -*- mode: python ; coding: utf-8 -*-
"""Lean cross-platform PyInstaller spec for standalone DocGit desktop app (Windows, macOS, Linux).

Optimized for fast startup, small disk footprint, and minimal RAM/CPU:
- Uses `onedir` (no temp-folder self-extraction on launch).
- Excludes unused heavy libraries (onnxruntime, numpy, networkx, pymupdf_layout,
  tkinter, matplotlib, pytest, cli-only rich/typer, websockets, etc.).
- Bundles only the built React SPA (`docgit/static`), OS-appropriate icon assets,
  required Office XML templates, and OS-native WebView bindings.
"""

import re
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).resolve()
STATIC_DIR = ROOT / "docgit" / "static"
ASSETS_DIR = ROOT / "assets"
ICON_ICO = ASSETS_DIR / "docgit.ico"
ICON_PNG = ASSETS_DIR / "docgit.png"
ICON_ICNS = ASSETS_DIR / "docgit.icns"

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")


def _read_version() -> str:
    init_file = ROOT / "docgit" / "__init__.py"
    if init_file.is_file():
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_file.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return "0.1.0"


APP_VERSION = _read_version()

datas = []
if STATIC_DIR.exists():
    datas.append((str(STATIC_DIR), "docgit/static"))
if IS_WIN and ICON_ICO.exists():
    datas.append((str(ICON_ICO), "assets"))
if ICON_PNG.exists():
    datas.append((str(ICON_PNG), "assets"))

# python-docx and python-pptx require their built-in XML template files
datas += collect_data_files("docx")
datas += collect_data_files("pptx")
datas += collect_data_files("webview")

binaries = []
binaries += collect_dynamic_libs("watchfiles")
binaries += collect_dynamic_libs("pymupdf")

hiddenimports = [
    # Uvicorn h11 / asyncio minimal runtime
    "uvicorn.logging",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.lifespan.off",
    # Watchfiles Rust backend
    "watchfiles._rust_notify",
    # Native WebView GUI wrapper
    "webview",
    # Multipart upload support
    "multipart",
    "python_multipart",
    # Lazy-loaded demo module (kept functional if user opens Demo Workspace)
    "docgit.demo",
]

if IS_WIN:
    datas += collect_data_files("pythonnet")
    datas += collect_data_files("clr_loader")
    binaries += collect_dynamic_libs("webview")
    binaries += collect_dynamic_libs("clr_loader")
    hiddenimports += [
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        "clr",
        "pythonnet",
        "clr_loader",
        "cffi",
    ]
elif IS_MAC:
    hiddenimports += [
        "webview.platforms.cocoa",
        "objc",
        "Foundation",
        "AppKit",
        "WebKit",
        "Cocoa",
        "Security",
    ]
elif IS_LINUX:
    hiddenimports += [
        "webview.platforms.gtk",
    ]

# Aggressive excludes to keep bundle lean and prevent unused native DLLs/ML runtimes from loading
excludes = [
    # Heavy ML / numeric / layout libraries not needed by DocGit
    "onnxruntime",
    "numpy",
    "networkx",
    "pymupdf_layout",
    "pymupdf4llm",
    "protobuf",
    "flatbuffers",
    "scipy",
    "pandas",
    "matplotlib",
    "torch",
    "cv2",
    # Unused GUI/test/dev/CLI-only libraries
    "tkinter",
    "_tkinter",
    "tcl",
    "tk",
    "pytest",
    "_pytest",
    "httpx",
    "httpcore",
    "iniconfig",
    "pluggy",
    "IPython",
    "jupyter",
    "notebook",
    "unittest",
    "pydoc",
    "doctest",
    "test",
    "setuptools",
    "pip",
    "wheel",
    "typer",
    "rich",
    "pygments",
    "markdown_it",
    "mdurl",
    "tabulate",
    "xlsxwriter",
    "yaml",
    "dotenv",
    "websockets",
    "httptools",
    "uvloop",
    "psutil",
]

a = Analysis(
    [str(ROOT / "docgit" / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)

# Strip unused ~50+ MB of ONNX layout models, C++ mupdf-devel headers/libs, unused Pillow codecs,
# Android jar, and non-x64 Windows WebView2/ClrLoader binaries
def _is_unused_bloat(dest_name: str) -> bool:
    norm = dest_name.replace("\\", "/").lower()
    if "pymupdf/layout/" in norm or norm.endswith(".onnx"):
        return True
    if "pymupdf/mupdf-devel/" in norm or norm.endswith(".lib"):
        return True
    if "pil/_avif" in norm or "pil/_webp" in norm:
        return True
    if norm.endswith("pywebview-android.jar"):
        return True
    if IS_WIN:
        if "runtimes/win-x86/" in norm or "runtimes/win-arm64/" in norm:
            return True
        if norm.endswith("webbrowserinterop.x86.dll") or "ffi/dlls/x86/" in norm:
            return True
    return False

a.datas = [entry for entry in a.datas if not _is_unused_bloat(entry[0])]
a.binaries = [entry for entry in a.binaries if not _is_unused_bloat(entry[0])]

pyz = PYZ(a.pure)

exe_icon = None
if IS_WIN and ICON_ICO.exists():
    exe_icon = str(ICON_ICO)
elif IS_MAC and ICON_ICNS.exists():
    exe_icon = str(ICON_ICNS)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DocGit",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX decompression slows startup & increases AV false positives
    console=False,  # Native windowed app (no console window)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=exe_icon,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="DocGit",
)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="DocGit.app",
        icon=str(ICON_ICNS) if ICON_ICNS.exists() else None,
        bundle_identifier="com.docgit.app",
        version=APP_VERSION,
        info_plist={
            "CFBundleName": "DocGit",
            "CFBundleDisplayName": "DocGit",
            "CFBundleIdentifier": "com.docgit.app",
            "CFBundleVersion": APP_VERSION,
            "CFBundleShortVersionString": APP_VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
            "NSHumanReadableCopyright": "MIT License - DocGit Contributors",
        },
    )
