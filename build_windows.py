r"""One-command Windows standalone executable & installer builder for DocGit.

Usage:
    .\.venv\Scripts\python.exe build_windows.py
    .\.venv\Scripts\python.exe build_windows.py --skip-frontend
    .\.venv\Scripts\python.exe build_windows.py --skip-app        # Build Setup.exe from existing dist\DocGit
    .\.venv\Scripts\python.exe build_windows.py --skip-installer  # Build only dist\DocGit\DocGit.exe
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).parent.resolve()
ASSETS_DIR = ROOT / "assets"
ICON_PATH = ASSETS_DIR / "docgit.ico"
INSTALLER_DIR = ROOT / "installer"
ISS_SCRIPT = INSTALLER_DIR / "docgit.iss"
WIZARD_LARGE_BMP = INSTALLER_DIR / "wizard_large.bmp"
WIZARD_SMALL_BMP = INSTALLER_DIR / "wizard_small.bmp"
FRONTEND_DIR = ROOT / "frontend"
DIST_DIR = ROOT / "dist"
DIST_APP_DIR = DIST_DIR / "DocGit"


def read_app_version() -> str:
    """Read package version from docgit/__init__.py (fallback: 0.1.0)."""
    init_file = ROOT / "docgit" / "__init__.py"
    if init_file.is_file():
        match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_file.read_text(encoding="utf-8"))
        if match:
            return match.group(1)
    return "0.1.0"


def _render_emblem(size: int) -> "Image.Image":
    """Render DocGit's indigo-violet emblem as an RGBA Pillow Image."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    scale = size / 256.0
    radius = max(4, int(round(52 * scale)))
    pad = max(2, int(round(8 * scale)))

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (pad, pad, size - pad - 1, size - pad - 1),
        radius=radius,
        fill=255,
    )

    grad = Image.new("RGBA", (size, size), (0, 0, 0, 255))
    gpx = grad.load()
    c0 = (79, 70, 229)   # indigo-600
    c1 = (124, 58, 237)  # violet-600
    denom = max(1.0, 2.0 * (size - 1))
    for y in range(size):
        for x in range(size):
            t = (x + y) / denom
            r = int(c0[0] + (c1[0] - c0[0]) * t)
            g = int(c0[1] + (c1[1] - c0[1]) * t)
            b = int(c0[2] + (c1[2] - c0[2]) * t)
            gpx[x, y] = (r, g, b, 255)

    img.paste(grad, (0, 0), mask)
    draw = ImageDraw.Draw(img)

    def pt(px: int, py: int) -> tuple[int, int]:
        return (int(round(px * scale)), int(round(py * scale)))

    stroke = max(2, int(round(12 * scale)))
    diff_stroke = max(2, int(round(13 * scale)))

    doc_pts = [pt(76, 48), pt(148, 48), pt(186, 86), pt(186, 208), pt(76, 208)]
    draw.polygon(doc_pts, outline=(255, 255, 255, 255), fill=(255, 255, 255, 28))
    draw.line(doc_pts + [doc_pts[0]], fill=(255, 255, 255, 255), width=stroke, joint="curve")
    draw.line([pt(148, 48), pt(148, 86), pt(186, 86)], fill=(255, 255, 255, 255), width=stroke, joint="curve")

    # Green "+"
    draw.line([pt(104, 128), pt(156, 128)], fill=(110, 231, 183, 255), width=diff_stroke)
    draw.line([pt(130, 102), pt(130, 154)], fill=(110, 231, 183, 255), width=diff_stroke)
    # Soft rose "-"
    draw.line([pt(104, 174), pt(156, 174)], fill=(253, 164, 175, 255), width=diff_stroke)

    return img


def generate_app_icon(out_path: Path) -> None:
    """Generate a crisp multi-resolution Windows .ico matching DocGit's indigo-violet emblem."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = _render_emblem(256)
    img.save(
        out_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"[build] Generated icon: {out_path}")


def generate_wizard_images() -> None:
    """Generate Inno Setup modern wizard sidebar (164x314) and header (55x58) BMP assets."""
    from PIL import Image, ImageDraw

    INSTALLER_DIR.mkdir(parents=True, exist_ok=True)

    # Large sidebar banner (164x314): sleek dark-slate to deep-indigo gradient with centered emblem
    w, h = 164, 314
    large = Image.new("RGB", (w, h), (15, 23, 42))
    lpx = large.load()
    top_c = (15, 23, 42)     # slate-900
    mid_c = (30, 27, 75)     # indigo-950
    bot_c = (49, 46, 129)    # indigo-900
    for y in range(h):
        t = y / max(1, h - 1)
        if t < 0.55:
            u = t / 0.55
            c = tuple(int(top_c[i] + (mid_c[i] - top_c[i]) * u) for i in range(3))
        else:
            u = (t - 0.55) / 0.45
            c = tuple(int(mid_c[i] + (bot_c[i] - mid_c[i]) * u) for i in range(3))
        for x in range(w):
            lpx[x, y] = c

    # Subtle decorative geometric rings
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    odraw.ellipse((-45, 190, 175, 410), outline=(129, 140, 248, 45), width=2)
    odraw.ellipse((25, -55, 225, 145), outline=(167, 139, 250, 35), width=2)
    large = Image.alpha_composite(large.convert("RGBA"), overlay)

    emblem = _render_emblem(256).resize((96, 96), Image.Resampling.LANCZOS)
    large.alpha_composite(emblem, ((w - 96) // 2, 72))

    # Subtle emerald/rose accent bars below emblem
    adraw = ImageDraw.Draw(large)
    adraw.rounded_rectangle((46, 188, 118, 193), radius=2, fill=(110, 231, 183, 210))
    adraw.rounded_rectangle((58, 201, 106, 206), radius=2, fill=(253, 164, 175, 190))

    large.convert("RGB").save(WIZARD_LARGE_BMP, format="BMP")

    # Small header icon (55x58) on clean white background
    sw, sh = 55, 58
    small = Image.new("RGBA", (sw, sh), (255, 255, 255, 255))
    small_emblem = _render_emblem(256).resize((48, 48), Image.Resampling.LANCZOS)
    small.alpha_composite(small_emblem, ((sw - 48) // 2, (sh - 48) // 2))
    small.convert("RGB").save(WIZARD_SMALL_BMP, format="BMP")
    print(f"[build] Generated installer artwork: {WIZARD_LARGE_BMP.name}, {WIZARD_SMALL_BMP.name}")


def build_frontend() -> None:
    print("[build] Building React frontend into docgit/static/ ...")
    npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
    subprocess.run([npm_cmd, "run", "build"], cwd=str(FRONTEND_DIR), check=True)


def build_executable() -> None:
    print("[build] Packaging standalone Windows executable via PyInstaller (onedir) ...")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            str(ROOT / "docgit.spec"),
        ],
        cwd=str(ROOT),
        check=True,
    )


def find_iscc(explicit_path: str | None = None) -> Path | None:
    """Locate Inno Setup compiler (ISCC.exe) on Windows."""
    if explicit_path:
        p = Path(explicit_path).expanduser().resolve()
        return p if p.is_file() else None

    which_found = shutil.which("ISCC") or shutil.which("iscc")
    if which_found:
        return Path(which_found)

    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def build_installer(version: str, iscc_override: str | None = None) -> Path:
    if not ISS_SCRIPT.is_file():
        raise FileNotFoundError(f"Installer script not found: {ISS_SCRIPT}")

    iscc = find_iscc(iscc_override)
    if iscc is None:
        raise FileNotFoundError(
            "Inno Setup 6 (ISCC.exe) was not found. Install it with:\n"
            "  winget install --id JRSoftware.InnoSetup --exact"
        )

    generate_wizard_images()
    print(f"[build] Compiling Windows Setup installer via Inno Setup ({iscc}) ...")
    cmd = [
        str(iscc),
        f"/DAppVersion={version}",
        f"/DSourceDir={DIST_APP_DIR}",
        f"/DOutputDir={DIST_DIR}",
        f"/DIconFile={ICON_PATH}",
        f"/DLicenseFile={ROOT / 'LICENSE'}",
        f"/DWizardImageFile={WIZARD_LARGE_BMP}",
        f"/DWizardSmallImageFile={WIZARD_SMALL_BMP}",
        str(ISS_SCRIPT),
    ]
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    setup_exe = DIST_DIR / f"DocGit-Setup-{version}.exe"
    if not setup_exe.is_file():
        raise RuntimeError(f"Expected installer was not produced: {setup_exe}")
    return setup_exe


def format_size(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024)
    return f"{mb:.1f} MB"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build standalone Windows DocGit.exe and Setup installer")
    parser.add_argument("--skip-frontend", action="store_true", help="Skip npm run build")
    parser.add_argument("--skip-app", action="store_true", help="Skip frontend & PyInstaller; package existing dist/DocGit")
    parser.add_argument("--skip-installer", action="store_true", help="Skip building the Inno Setup installer")
    parser.add_argument("--iscc", default=None, help="Explicit path to Inno Setup ISCC.exe")
    args = parser.parse_args()

    version = read_app_version()

    if not args.skip_app:
        generate_app_icon(ICON_PATH)
        if not args.skip_frontend:
            build_frontend()
        build_executable()
    elif not ICON_PATH.is_file():
        generate_app_icon(ICON_PATH)

    exe_path = DIST_APP_DIR / "DocGit.exe"
    if not exe_path.exists():
        print("ERROR: dist/DocGit/DocGit.exe was not found. Run without --skip-app first.", file=sys.stderr)
        return 1

    total_bytes = sum(f.stat().st_size for f in DIST_APP_DIR.rglob("*") if f.is_file())
    setup_exe: Path | None = None
    if not args.skip_installer:
        setup_exe = build_installer(version, iscc_override=args.iscc)

    print("\n" + "=" * 60)
    print(f"DocGit {version} Windows build completed successfully!")
    print(f"  Portable app : {exe_path} ({format_size(total_bytes)})")
    if setup_exe is not None:
        print(f"  Setup wizard : {setup_exe} ({format_size(setup_exe.stat().st_size)})")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
