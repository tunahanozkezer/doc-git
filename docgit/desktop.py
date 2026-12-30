"""Standalone low-resource Windows desktop launcher for DocGit.

Designed for minimal CPU & RAM usage:
- Uses the OS-installed Microsoft Edge (or Chrome) in native chromeless `--app` window mode
  instead of bundling Electron/Chromium (saves ~150 MB disk and ~200-350 MB RAM).
- Runs FastAPI/Uvicorn in-process on a single thread with h11 HTTP and no access-log spam.
- Automatically stops the local server and frees all memory the instant the window is closed.
- Prevents duplicate background instances using a lightweight Windows mutex + instance file.
- Supports `--textconv <file>` so `git diff` in a terminal works with the frozen DocGit.exe.
"""

from __future__ import annotations

import argparse
import ctypes
import gc
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any


def _resolve_app_data_dir() -> Path:
    system = platform.system()
    if system == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".docgit"))
        return base / "DocGit"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "DocGit"
    xdg_data = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")
    return base / "docgit"


APP_DATA_DIR = _resolve_app_data_dir()
INSTANCE_FILE = APP_DATA_DIR / "instance.json"
WEBVIEW_PROFILE_DIR = APP_DATA_DIR / "webview-profile"
_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _find_free_port(preferred: int = 8877) -> int:
    for port in (preferred, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
        except OSError:
            continue
    return 8877


def _is_server_alive(url: str, timeout: float = 0.6) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _resolve_initial_repo(cli_repo: str | None) -> Path:
    if cli_repo:
        candidate = Path(cli_repo).expanduser().resolve()
        if candidate.exists() and candidate.is_dir():
            return candidate

    # Prefer the most recently opened existing project from ~/.docgit/projects.json
    try:
        from docgit.projects import ProjectRegistry

        registry = ProjectRegistry()
        raw_projects = registry._load_raw()
        raw_projects.sort(key=lambda p: p.get("last_opened", 0), reverse=True)
        for p in raw_projects:
            p_path = Path(p.get("path", ""))
            if p_path.exists() and p_path.is_dir():
                return p_path.resolve()
    except Exception:
        pass

    cwd = Path.cwd().resolve()
    if (cwd / ".git").exists():
        return cwd

    docs_dir = Path.home() / "Documents"
    return docs_dir if docs_dir.exists() else Path.home()


def _find_chromium_app_browser() -> tuple[str, str] | None:
    """Locate system Microsoft Edge or Google Chrome for native chromeless App Window mode."""
    candidates: list[tuple[str, str]] = []
    system = platform.system()
    if system == "Windows":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates.extend(
            [
                ("edge", os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe")),
                ("edge", os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe")),
                ("edge", os.path.join(local, "Microsoft", "Edge", "Application", "msedge.exe")),
                ("chrome", os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe")),
                ("chrome", os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe")),
                ("chrome", os.path.join(local, "Google", "Chrome", "Application", "chrome.exe")),
            ]
        )
    elif system == "Darwin":
        candidates.extend(
            [
                ("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                ("edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                ("chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
                ("chrome", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            ]
        )

    for kind, path_str in candidates:
        if path_str and Path(path_str).is_file():
            return kind, path_str

    for kind, exe_name in (
        ("edge", "msedge"),
        ("edge", "microsoft-edge"),
        ("edge", "microsoft-edge-stable"),
        ("chrome", "chrome"),
        ("chrome", "google-chrome"),
        ("chrome", "google-chrome-stable"),
        ("chrome", "chromium"),
        ("chrome", "chromium-browser"),
        ("chrome", "brave-browser"),
    ):
        found = shutil.which(exe_name)
        if found:
            return kind, found
    return None


def _resolve_icon_path() -> str | None:
    meipass = getattr(sys, "_MEIPASS", None)
    icon_names = ("docgit.ico", "docgit.png") if platform.system() == "Windows" else ("docgit.png", "docgit.ico")
    candidates: list[Path] = []
    for name in icon_names:
        if meipass:
            candidates.append(Path(meipass) / "assets" / name)
        candidates.append(Path(__file__).resolve().parent.parent / "assets" / name)
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def _harden_edge_webview2(window: Any) -> None:
    """Disable all browser-like chrome, menus, DevTools, and accelerators on CoreWebView2."""
    try:
        import time as _t

        # Wait briefly until WebView2 finishes initializing on the WinForms thread
        for _ in range(80):
            native = getattr(window, "native", None)
            browser = getattr(native, "browser", None) if native is not None else None
            wv = getattr(browser, "webview", None) if browser is not None else None
            core = getattr(wv, "CoreWebView2", None) if wv is not None else None
            if core is not None:
                def _apply_settings() -> None:
                    try:
                        s = core.Settings
                        s.AreDefaultContextMenusEnabled = False
                        s.AreDevToolsEnabled = False
                        s.AreBrowserAcceleratorKeysEnabled = False
                        s.IsStatusBarEnabled = False
                        s.IsZoomControlEnabled = False
                        s.IsBuiltInErrorPageEnabled = False
                        s.AreDefaultScriptDialogsEnabled = False
                    except Exception:
                        pass

                try:
                    from System import Action  # type: ignore[import-not-found]

                    wv.Invoke(Action(_apply_settings))
                except Exception:
                    _apply_settings()
                break
            _t.sleep(0.05)
    except Exception:
        pass
    _trim_process_memory()


def _disable_profile_translate(user_data_dir: Path) -> None:
    """Persistently disable Chromium/Edge automatic translate prompts in the app profile."""
    try:
        default_dir = user_data_dir / "Default"
        default_dir.mkdir(parents=True, exist_ok=True)
        prefs_path = default_dir / "Preferences"
        prefs: dict[str, Any] = {}
        if prefs_path.is_file():
            parsed = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                prefs = parsed
        translate_cfg = prefs.get("translate")
        if not isinstance(translate_cfg, dict):
            translate_cfg = {}
            prefs["translate"] = translate_cfg
        if translate_cfg.get("enabled") is not False:
            translate_cfg["enabled"] = False
            prefs_path.write_text(json.dumps(prefs, separators=(",", ":")), encoding="utf-8")
    except Exception:
        pass


def _run_native_webview_window(url: str) -> bool:
    """Host DocGit inside a true native desktop window using the OS WebView runtime.

    - Windows: Edge WebView2 (`edgechromium`)
    - macOS: Cocoa WKWebView (`cocoa`)
    - Linux: GTK WebKit2 / Qt auto-detected (falls back cleanly to Chromium App Window if unavailable)

    Returns True if the native window ran and closed cleanly, False to trigger fallback.
    """
    try:
        import webview
    except Exception:
        return False

    system = platform.system()
    try:
        WEBVIEW_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        wv2_dir = WEBVIEW_PROFILE_DIR / "wv2"
        wv2_dir.mkdir(parents=True, exist_ok=True)
        if system == "Windows":
            _disable_profile_translate(wv2_dir / "EBWebView")
            os.environ.setdefault(
                "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
                "--disable-features=ElasticOverscroll,Translate,msEdgeTranslate",
            )

        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["SHOW_DEFAULT_MENUS"] = False
        webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False

        icon_path = _resolve_icon_path()
        window = webview.create_window(
            title="DocGit",
            url=url,
            width=1380,
            height=860,
            min_size=(960, 620),
            resizable=True,
            text_select=True,
            zoomable=False,
            draggable=False,
            background_color="#0f172a",
        )

        if system == "Windows":
            if window is not None:
                def _on_loaded() -> None:
                    _harden_edge_webview2(window)

                try:
                    window.events.loaded += _on_loaded
                except Exception:
                    pass

            webview.start(
                func=_harden_edge_webview2,
                args=(window,),
                gui="edgechromium",
                debug=False,
                http_server=False,
                private_mode=False,
                storage_path=str(wv2_dir),
                icon=icon_path,
            )
        elif system == "Darwin":
            webview.start(
                func=_trim_process_memory,
                gui="cocoa",
                debug=False,
                http_server=False,
                private_mode=False,
                storage_path=str(wv2_dir),
            )
        else:
            webview.start(
                func=_trim_process_memory,
                debug=False,
                http_server=False,
                private_mode=False,
                storage_path=str(wv2_dir),
                icon=icon_path,
            )
        return True
    except Exception:
        return False


def _launch_app_window(url: str) -> subprocess.Popen[bytes] | None:
    """Launch a low-RAM native chromeless desktop window pointing at ``url``."""
    browser = _find_chromium_app_browser()
    if browser is None:
        webbrowser.open(url)
        return None

    kind, exe_path = browser
    WEBVIEW_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    profile_dir = WEBVIEW_PROFILE_DIR / kind
    profile_dir.mkdir(parents=True, exist_ok=True)
    _disable_profile_translate(profile_dir)

    args = [
        exe_path,
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        "--window-size=1380,860",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-sync",
        "--disable-background-mode",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        "--process-per-site",
        "--metrics-recording-only",
        "--password-store=basic",
    ]
    if kind == "edge":
        args.append(
            "--disable-features=Translate,msEdgeTranslate,msEdgeSidebarV2,msHubApps,EdgeCollections,msEdgeShoppingAssistant,msEdgeStartupBoost"
        )
    else:
        args.append("--disable-features=Translate")

    return subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _focus_existing_window() -> bool:
    """Bring an already-running DocGit native window to the foreground on Windows."""
    if platform.system() != "Windows":
        return False
    try:
        user32 = ctypes.windll.user32
        found_hwnd: list[int] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value
                if title == "DocGit" or title.startswith("DocGit — "):
                    found_hwnd.append(hwnd)
                    return False
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        if found_hwnd:
            hwnd = found_hwnd[0]
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


def _acquire_single_instance_mutex() -> tuple[Any | None, bool]:
    """Return (mutex_handle, already_running) using a named Windows mutex."""
    if platform.system() != "Windows":
        return None, False
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, "Local\\DocGitDesktopAppMutex_v1")
        already_exists = kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
        return handle, already_exists
    except Exception:
        return None, False


def _read_running_instance_url() -> str | None:
    if not INSTANCE_FILE.exists():
        return None
    try:
        data = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
        url = str(data.get("url") or "")
        if url and _is_server_alive(url, timeout=0.6):
            return url
    except Exception:
        pass
    return None


def _write_instance_info(port: int, url: str) -> None:
    try:
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
        INSTANCE_FILE.write_text(
            json.dumps({"pid": os.getpid(), "port": port, "url": url}, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def _clear_instance_info() -> None:
    try:
        if INSTANCE_FILE.exists():
            data = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
            if data.get("pid") == os.getpid():
                INSTANCE_FILE.unlink(missing_ok=True)
    except Exception:
        pass


def _trim_process_memory() -> None:
    gc.collect()
    if platform.system() == "Windows":
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
            kernel32.SetProcessWorkingSetSize.restype = ctypes.c_int
            handle = kernel32.GetCurrentProcess()
            kernel32.SetProcessWorkingSetSize(handle, ctypes.c_size_t(-1), ctypes.c_size_t(-1))
        except Exception:
            pass


def _run_textconv_mode(file_arg: str) -> int:
    from docgit.extractors import extract_document_from_path

    p = Path(file_arg)
    if not p.exists():
        msg = f"DocGit textconv: file not found: {p}\n".encode("utf-8")
        if sys.stderr is not None and hasattr(sys.stderr, "buffer"):
            sys.stderr.buffer.write(msg)
        return 1
    doc = extract_document_from_path(p)
    payload = (doc.to_plain_text() + "\n").encode("utf-8", errors="replace")
    if sys.stdout is not None and hasattr(sys.stdout, "buffer"):
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()
    else:
        os.write(1, payload)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="DocGit", description="DocGit Desktop Application")
    parser.add_argument("folder", nargs="?", default=None, help="Optional repository folder to open")
    parser.add_argument("--repo", "-C", dest="repo", default=None, help="Repository folder to open")
    parser.add_argument("--port", "-p", type=int, default=8877, help="Preferred localhost port")
    parser.add_argument("--registry-file", dest="registry_file", default=None, help="Optional project registry path")
    parser.add_argument("--no-window", action="store_true", help="Run backend server without opening a window")
    parser.add_argument("--textconv", metavar="FILE", default=None, help="Run Git textconv extractor and exit")
    args = parser.parse_args(argv)

    if args.textconv is not None:
        return _run_textconv_mode(args.textconv)

    # In windowed PyInstaller builds (console=False), Explorer launches have sys.stdout/stderr = None.
    # Point them to os.devnull so libraries (uvicorn, logging, etc.) never crash on .isatty() / .write().
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    # Ensure single-instance desktop app unless user explicitly launches a headless port
    mutex_handle = None
    if not args.no_window:
        mutex_handle, already_running = _acquire_single_instance_mutex()
        if already_running:
            if _focus_existing_window():
                return 0
            existing_url = _read_running_instance_url()
            if existing_url:
                _run_native_webview_window(existing_url)
                return 0

    repo_path = _resolve_initial_repo(args.repo or args.folder)
    port = _find_free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    ui_url = url
    try:
        import hashlib
        from docgit.server import STATIC_DIR

        idx_file = STATIC_DIR / "index.html"
        if idx_file.is_file():
            ver_tag = hashlib.sha256(idx_file.read_bytes()).hexdigest()[:10]
            ui_url = f"{url}/?v={ver_tag}"
    except Exception:
        pass

    # Lazy-import web stack only when actually launching the app (keeps --textconv instant)
    import uvicorn
    from docgit.server import create_app
    from docgit.visual_renderer import prune_render_cache

    shutdown_event = threading.Event()
    server_holder: dict[str, Any] = {}

    def request_shutdown() -> None:
        shutdown_event.set()
        doc_state = server_holder.get("doc_state")
        prewarmer = getattr(doc_state, "prewarmer", None) if doc_state is not None else None
        if prewarmer is not None:
            prewarmer.stop()
        srv = server_holder.get("server")
        if srv is not None:
            srv.should_exit = True

    fastapi_app = create_app(
        repo_path=repo_path,
        registry_file=args.registry_file,
        on_shutdown_requested=request_shutdown,
        enable_visual_prewarm=True,
    )
    server_holder["doc_state"] = getattr(fastapi_app.state, "docgit_state", None)
    config = uvicorn.Config(
        fastapi_app,
        host="127.0.0.1",
        port=port,
        log_config=None,
        log_level="error",
        use_colors=False,
        access_log=False,
        http="h11",
        ws="none",
        lifespan="off",
        limit_concurrency=128,
        timeout_keep_alive=65,
    )
    server = uvicorn.Server(config)
    # Disable signal handlers when running inside a background thread
    server.install_signal_handlers = lambda: None  # type: ignore[assignment]
    server_holder["server"] = server

    server_thread = threading.Thread(target=server.run, name="docgit-uvicorn", daemon=True)
    server_thread.start()

    # Wait until HTTP server is ready (typically < 300ms)
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if _is_server_alive(url, timeout=0.35):
            break
        if not server_thread.is_alive():
            return 1
        time.sleep(0.05)

    _write_instance_info(port, url)
    # Prune old temp visual renders in background so disk stays lean
    threading.Thread(target=prune_render_cache, name="docgit-cache-prune", daemon=True).start()
    _trim_process_memory()

    try:
        if args.no_window:
            while server_thread.is_alive() and not shutdown_event.is_set():
                time.sleep(0.25)
            return 0

        # Primary: True native Win32 desktop window via OS Edge WebView2 (zero browser chrome/menus)
        if _run_native_webview_window(ui_url):
            return 0

        # Fallback: OS Edge/Chrome chromeless app window
        browser_proc = _launch_app_window(ui_url)
        if browser_proc is not None:
            launch_ts = time.monotonic()
            # Wait for the app window process to exit cleanly
            while browser_proc.poll() is None and not shutdown_event.is_set():
                time.sleep(0.25)

            # Edge may occasionally hand off to an already-open window of the same profile and exit immediately.
            # If the process exited within 2.5s, fall back to watching active client connections instead of killing early.
            if (time.monotonic() - launch_ts) < 2.5 and not shutdown_event.is_set():
                _wait_until_clients_disconnect(fastapi_app, shutdown_event)
        else:
            # Fallback when opened in system default browser
            _wait_until_clients_disconnect(fastapi_app, shutdown_event)
    except KeyboardInterrupt:
        pass
    finally:
        request_shutdown()
        server_thread.join(timeout=3.0)
        _clear_instance_info()
        if mutex_handle is not None and platform.system() == "Windows":
            try:
                ctypes.windll.kernel32.CloseHandle(mutex_handle)
            except Exception:
                pass
    return 0


def _wait_until_clients_disconnect(fastapi_app: Any, shutdown_event: threading.Event) -> None:
    """Keep backend alive while UI is connected; shut down after grace period when closed."""
    doc_state = getattr(fastapi_app.state, "docgit_state", None)
    if doc_state is None:
        while not shutdown_event.is_set():
            time.sleep(0.5)
        return

    saw_client = False
    start_ts = time.monotonic()
    while not shutdown_event.is_set():
        active = getattr(doc_state, "active_sse_clients", 0)
        last_ts = getattr(doc_state, "last_client_ts", start_ts)
        if active > 0:
            saw_client = True
        elif saw_client and (time.monotonic() - last_ts) > 12.0:
            return
        elif not saw_client and (time.monotonic() - start_ts) > 45.0:
            return
        time.sleep(0.5)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        import traceback

        try:
            APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
            (APP_DATA_DIR / "crash.log").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        raise
