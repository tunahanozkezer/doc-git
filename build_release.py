r"""Cross-platform standalone app & installer builder for DocGit (Windows, macOS, Linux).

Produces release-ready installers in `dist/release/`:
  - Windows (x64):
      * DocGit-Setup-<version>-windows-x64.exe      (Inno Setup 6 wizard)
      * DocGit-<version>-windows-x64-portable.zip   (portable bundle)
  - macOS (arm64 / x64):
      * DocGit-<version>-macos-<arch>.dmg           (drag-to-Applications disk image)
  - Linux (x64 / arm64):
      * DocGit-<version>-linux-<arch>.deb           (Debian/Ubuntu package)
      * DocGit-<version>-linux-<arch>.tar.gz        (universal archive with install.sh)

Usage:
    python build_release.py
    python build_release.py --skip-frontend
    python build_release.py --skip-app
    python build_release.py --version 0.1.0
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

from build_windows import (
    ASSETS_DIR,
    DIST_APP_DIR,
    DIST_DIR,
    ICON_PATH,
    _render_emblem,
    build_executable,
    build_frontend,
    build_installer as build_windows_installer,
    format_size,
    generate_app_icon,
    read_app_version,
)


ROOT = Path(__file__).parent.resolve()
RELEASE_DIR = DIST_DIR / "release"
ICON_PNG_PATH = ASSETS_DIR / "docgit.png"
ICON_ICNS_PATH = ASSETS_DIR / "docgit.icns"


def normalize_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64", "x64"):
        return "x64"
    if machine in ("arm64", "aarch64"):
        return "arm64"
    return machine or "x64"


def deb_arch(arch: str) -> str:
    return {"x64": "amd64", "arm64": "arm64"}.get(arch, arch)


def generate_cross_platform_icons() -> None:
    """Generate .ico, .png (512x512), and on macOS .icns from the DocGit emblem."""
    from PIL import Image

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    generate_app_icon(ICON_PATH)

    emblem_512 = _render_emblem(512)
    emblem_512.save(ICON_PNG_PATH, format="PNG")
    print(f"[build] Generated PNG icon: {ICON_PNG_PATH}")

    if sys.platform == "darwin":
        iconutil = shutil.which("iconutil")
        if iconutil:
            with tempfile.TemporaryDirectory(prefix="docgit-iconset-") as tmp:
                iconset_dir = Path(tmp) / "docgit.iconset"
                iconset_dir.mkdir(parents=True, exist_ok=True)
                emblem_1024 = _render_emblem(1024)
                for px in (16, 32, 128, 256, 512):
                    emblem_1024.resize((px, px), Image.Resampling.LANCZOS).save(
                        iconset_dir / f"icon_{px}x{px}.png", format="PNG"
                    )
                    px2 = px * 2
                    emblem_1024.resize((px2, px2), Image.Resampling.LANCZOS).save(
                        iconset_dir / f"icon_{px}x{px}@2x.png", format="PNG"
                    )
                subprocess.run(
                    [iconutil, "-c", "icns", str(iconset_dir), "-o", str(ICON_ICNS_PATH)],
                    check=True,
                )
                print(f"[build] Generated macOS ICNS icon: {ICON_ICNS_PATH}")


def package_windows(version: str, arch: str, iscc_override: str | None = None) -> list[Path]:
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    artifacts: list[Path] = []

    setup_exe = build_windows_installer(version, iscc_override=iscc_override)
    release_setup = RELEASE_DIR / f"DocGit-Setup-{version}-windows-{arch}.exe"
    shutil.copy2(setup_exe, release_setup)
    artifacts.append(release_setup)

    portable_zip = RELEASE_DIR / f"DocGit-{version}-windows-{arch}-portable.zip"
    print(f"[build] Creating portable Windows archive: {portable_zip} ...")
    with zipfile.ZipFile(portable_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(DIST_APP_DIR.rglob("*")):
            if file_path.is_file():
                arcname = Path("DocGit") / file_path.relative_to(DIST_APP_DIR)
                zf.write(file_path, arcname.as_posix())
    artifacts.append(portable_zip)
    return artifacts


def package_macos(version: str, arch: str) -> list[Path]:
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    app_bundle = DIST_DIR / "DocGit.app"
    if not app_bundle.is_dir():
        raise FileNotFoundError(f"Expected macOS app bundle not found: {app_bundle}")

    # Ad-hoc sign bundle so macOS Gatekeeper / local launch stays consistent
    codesign = shutil.which("codesign")
    if codesign:
        print("[build] Applying ad-hoc codesign to DocGit.app ...")
        subprocess.run(
            [codesign, "--force", "--deep", "--sign", "-", str(app_bundle)],
            check=False,
        )

    dmg_path = RELEASE_DIR / f"DocGit-{version}-macos-{arch}.dmg"
    if dmg_path.exists():
        dmg_path.unlink()

    print(f"[build] Creating macOS DMG installer: {dmg_path} ...")
    with tempfile.TemporaryDirectory(prefix="docgit-dmg-") as tmp:
        stage_dir = Path(tmp) / "dmg-root"
        stage_dir.mkdir(parents=True, exist_ok=True)
        # Preserve symlinks inside .app bundle
        subprocess.run(["cp", "-R", str(app_bundle), str(stage_dir / "DocGit.app")], check=True)
        os.symlink("/Applications", stage_dir / "Applications")

        subprocess.run(
            [
                "hdiutil",
                "create",
                "-volname",
                f"DocGit {version}",
                "-srcfolder",
                str(stage_dir),
                "-ov",
                "-format",
                "UDZO",
                str(dmg_path),
            ],
            check=True,
        )

    return [dmg_path]


def _make_desktop_entry(exec_cmd: str, icon_name: str = "docgit") -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=DocGit\n"
        "Comment=Git-backed document version control with visual diffs\n"
        f"Exec={exec_cmd}\n"
        f"Icon={icon_name}\n"
        "Terminal=false\n"
        "Categories=Development;Office;Utility;\n"
        "StartupWMClass=DocGit\n"
    )


def _make_linux_install_sh() -> str:
    return """#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${HOME}/.local/opt/docgit"
BIN_DIR="${HOME}/.local/bin"
APPS_DIR="${HOME}/.local/share/applications"
ICON_DIR="${HOME}/.local/share/icons/hicolor/256x256/apps"

echo "Installing DocGit to ${INSTALL_DIR} ..."
rm -rf "${INSTALL_DIR}"
mkdir -p "${INSTALL_DIR}" "${BIN_DIR}" "${APPS_DIR}" "${ICON_DIR}"
cp -a "${SCRIPT_DIR}/DocGit/." "${INSTALL_DIR}/"
chmod +x "${INSTALL_DIR}/DocGit"

cat > "${BIN_DIR}/docgit-desktop" <<'EOF'
#!/usr/bin/env bash
exec "${HOME}/.local/opt/docgit/DocGit" "$@"
EOF
chmod +x "${BIN_DIR}/docgit-desktop"

cp "${SCRIPT_DIR}/docgit.png" "${ICON_DIR}/docgit.png"
cat > "${APPS_DIR}/docgit.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=DocGit
Comment=Git-backed document version control with visual diffs
Exec=${BIN_DIR}/docgit-desktop %f
Icon=docgit
Terminal=false
Categories=Development;Office;Utility;
StartupWMClass=DocGit
EOF

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APPS_DIR}" || true
fi

echo "DocGit installed! Launch it from your application menu or run: ${BIN_DIR}/docgit-desktop"
"""


def _make_linux_uninstall_sh() -> str:
    return """#!/usr/bin/env bash
set -euo pipefail

rm -rf "${HOME}/.local/opt/docgit"
rm -f "${HOME}/.local/bin/docgit-desktop"
rm -f "${HOME}/.local/share/applications/docgit.desktop"
rm -f "${HOME}/.local/share/icons/hicolor/256x256/apps/docgit.png"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${HOME}/.local/share/applications" || true
fi

echo "DocGit uninstalled."
"""


def package_linux(version: str, arch: str) -> list[Path]:
    from PIL import Image

    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    app_bin = DIST_APP_DIR / "DocGit"
    if not app_bin.is_file():
        raise FileNotFoundError(f"Expected Linux executable not found: {app_bin}")

    app_bin.chmod(app_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    artifacts: list[Path] = []

    icon_256 = _render_emblem(256)

    # 1. Universal Linux .tar.gz with install.sh / uninstall.sh
    tar_path = RELEASE_DIR / f"DocGit-{version}-linux-{arch}.tar.gz"
    print(f"[build] Creating universal Linux archive: {tar_path} ...")
    with tempfile.TemporaryDirectory(prefix="docgit-linux-tar-") as tmp:
        root_name = f"DocGit-{version}-linux-{arch}"
        stage = Path(tmp) / root_name
        stage.mkdir(parents=True, exist_ok=True)
        shutil.copytree(DIST_APP_DIR, stage / "DocGit", symlinks=True)
        icon_256.save(stage / "docgit.png", format="PNG")

        install_sh = stage / "install.sh"
        install_sh.write_text(_make_linux_install_sh(), encoding="utf-8", newline="\n")
        install_sh.chmod(0o755)

        uninstall_sh = stage / "uninstall.sh"
        uninstall_sh.write_text(_make_linux_uninstall_sh(), encoding="utf-8", newline="\n")
        uninstall_sh.chmod(0o755)

        if (ROOT / "LICENSE").is_file():
            shutil.copy2(ROOT / "LICENSE", stage / "LICENSE")

        with tarfile.open(tar_path, "w:gz") as tf:
            tf.add(stage, arcname=root_name)
    artifacts.append(tar_path)

    # 2. Debian / Ubuntu .deb package via dpkg-deb
    dpkg_deb = shutil.which("dpkg-deb")
    if dpkg_deb:
        deb_path = RELEASE_DIR / f"DocGit-{version}-linux-{arch}.deb"
        print(f"[build] Creating Debian/Ubuntu package: {deb_path} ...")
        with tempfile.TemporaryDirectory(prefix="docgit-deb-") as tmp:
            pkg_root = Path(tmp) / "pkg"
            debian_dir = pkg_root / "DEBIAN"
            opt_dir = pkg_root / "opt" / "docgit"
            bin_dir = pkg_root / "usr" / "bin"
            apps_dir = pkg_root / "usr" / "share" / "applications"
            icon256_dir = pkg_root / "usr" / "share" / "icons" / "hicolor" / "256x256" / "apps"
            icon512_dir = pkg_root / "usr" / "share" / "icons" / "hicolor" / "512x512" / "apps"

            for d in (debian_dir, bin_dir, apps_dir, icon256_dir, icon512_dir):
                d.mkdir(parents=True, exist_ok=True)

            shutil.copytree(DIST_APP_DIR, opt_dir, symlinks=True)
            (opt_dir / "DocGit").chmod(0o755)

            launcher = bin_dir / "docgit-desktop"
            launcher.write_text('#!/bin/sh\nexec /opt/docgit/DocGit "$@"\n', encoding="utf-8", newline="\n")
            launcher.chmod(0o755)

            desktop_file = apps_dir / "docgit.desktop"
            desktop_file.write_text(_make_desktop_entry("/usr/bin/docgit-desktop %f"), encoding="utf-8", newline="\n")
            desktop_file.chmod(0o644)

            icon_256.save(icon256_dir / "docgit.png", format="PNG")
            (icon256_dir / "docgit.png").chmod(0o644)
            if ICON_PNG_PATH.is_file():
                shutil.copy2(ICON_PNG_PATH, icon512_dir / "docgit.png")
                (icon512_dir / "docgit.png").chmod(0o644)

            installed_kb = max(1, sum(f.stat().st_size for f in opt_dir.rglob("*") if f.is_file()) // 1024)
            control_text = (
                "Package: docgit\n"
                f"Version: {version}\n"
                "Section: utils\n"
                "Priority: optional\n"
                f"Architecture: {deb_arch(arch)}\n"
                f"Installed-Size: {installed_kb}\n"
                "Depends: git\n"
                "Recommends: libreoffice, zenity\n"
                "Maintainer: DocGit Contributors <noreply@github.com>\n"
                "Description: Git-backed document version control with visual diffs\n"
                " Compare .docx, .pdf, .xlsx, .pptx, and OpenDocument files while\n"
                " preserving formatting, with Git branch, commit, and remote sync.\n"
            )
            control_file = debian_dir / "control"
            control_file.write_text(control_text, encoding="utf-8", newline="\n")
            control_file.chmod(0o644)
            debian_dir.chmod(0o755)

            subprocess.run([dpkg_deb, "--build", "--root-owner-group", str(pkg_root), str(deb_path)], check=True)
        artifacts.append(deb_path)

    return artifacts


def main() -> int:
    parser = argparse.ArgumentParser(description="Build cross-platform DocGit release installers")
    parser.add_argument("--version", default=None, help="Override version string (e.g. 0.1.0)")
    parser.add_argument("--skip-frontend", action="store_true", help="Skip npm run build")
    parser.add_argument("--skip-app", action="store_true", help="Skip frontend & PyInstaller; package existing dist/")
    parser.add_argument("--iscc", default=None, help="Explicit path to Windows Inno Setup ISCC.exe")
    args = parser.parse_args()

    version = (args.version or read_app_version()).lstrip("v")
    arch = normalize_arch()

    if not args.skip_app:
        generate_cross_platform_icons()
        if not args.skip_frontend:
            build_frontend()
        build_executable()
    else:
        generate_cross_platform_icons()

    if sys.platform == "win32":
        artifacts = package_windows(version, arch, iscc_override=args.iscc)
    elif sys.platform == "darwin":
        artifacts = package_macos(version, arch)
    elif sys.platform.startswith("linux"):
        artifacts = package_linux(version, arch)
    else:
        raise RuntimeError(f"Unsupported platform for release packaging: {sys.platform}")

    print("\n" + "=" * 64)
    print(f"DocGit {version} release packages built for {sys.platform} ({arch}):")
    for art in artifacts:
        print(f"  - {art} ({format_size(art.stat().st_size)})")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
