"""Full-fidelity visual document renderer & pixel/region diff engine for DocGit.

Preserves original document formatting (tables, pictures, charts, fonts, colors, page layout)
by rendering documents to PDF pages and PNGs via:
1. PyMuPDF (`fitz`) directly for `.pdf`
2. LibreOffice headless (`soffice --headless --convert-to pdf`) for `.docx`, `.xlsx`, `.pptx`, `.odt`, `.ods`, `.odp`, `.rtf`
3. Microsoft Office headless COM export (Windows fallback when Word/Excel/PowerPoint is installed)

Performance features:
- Batches multiple Office documents of the same kind (e.g. Base + Compare, or pre-warm queue)
  into a single MS Office COM session, or runs LibreOffice conversions in parallel.
- Deduplicates in-flight PDF and diff renders so foreground requests share background work.
- Parallelizes CPU-bound page diffing, redline compositing, and fast PNG (`compress_level=1`)
  encoding across CPU cores in bounded batches to keep peak RAM low.
- Reuses a single PNG for unchanged pages instead of writing 5 identical copies.
- Supports low-priority, cancellable background pre-warming of changed documents.
"""

from __future__ import annotations

import ctypes
import gc
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from docgit.visual_layout_diff import (
    align_page_images_with_spacers,
    build_layout_aware_inline_overlay,
    compute_layout_aware_changes,
    extract_page_layout,
)


RENDER_CACHE_ROOT = Path(tempfile.gettempdir()) / "docgit-render-cache"
_OFFICE_COM_LOCKS: dict[str, threading.Lock] = {
    "word": threading.Lock(),
    "excel": threading.Lock(),
    "powerpoint": threading.Lock(),
}
_PDF_INFLIGHT_LOCK = threading.Lock()
_PDF_INFLIGHT_EVENTS: dict[str, threading.Event] = {}
_DIFF_INFLIGHT_LOCK = threading.Lock()
_DIFF_INFLIGHT_EVENTS: dict[str, threading.Event] = {}
_FOREGROUND_LOCK = threading.Lock()
_FOREGROUND_DIFF_COUNT = 0

_CACHE_PRUNE_LOCK = threading.Lock()
_LAST_PRUNE_TS = 0.0
_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MAX_CACHE_BYTES = 200 * 1024 * 1024  # 200 MB cap for temp visual cache
_MAX_DIFF_ENTRIES = 120
_PNG_COMPRESS_LEVEL = 1  # Fast lossless PNG (4-6x faster than optimize=True)
_MAX_PAGE_WORKERS = min(4, max(2, os.cpu_count() or 2))

OFFICE_PDF_EXTENSIONS = {
    ".docx",
    ".doc",
    ".xlsx",
    ".xlsm",
    ".xls",
    ".pptx",
    ".ppt",
    ".odt",
    ".ods",
    ".odp",
    ".rtf",
}


def is_visually_renderable(filename: str) -> bool:
    ext = Path(filename).suffix.lower()
    return ext == ".pdf" or ext in OFFICE_PDF_EXTENSIONS


def find_libreoffice() -> str | None:
    """Locate LibreOffice `soffice` executable if installed."""
    env_path = os.environ.get("DOCGIT_SOFFICE_PATH")
    if env_path and Path(env_path).is_file():
        return env_path

    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found

    candidates = [
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        "/usr/bin/soffice",
        "/usr/local/bin/soffice",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c
    return None


def find_ms_office() -> dict[str, str | None]:
    """Locate Microsoft Office executables on Windows."""
    result: dict[str, str | None] = {"word": None, "excel": None, "powerpoint": None}
    if platform.system() != "Windows":
        return result

    roots = [
        Path(r"C:\Program Files\Microsoft Office\root\Office16"),
        Path(r"C:\Program Files (x86)\Microsoft Office\root\Office16"),
        Path(r"C:\Program Files\Microsoft Office\Office16"),
        Path(r"C:\Program Files\Microsoft Office\Office15"),
    ]
    mapping = {"word": "WINWORD.EXE", "excel": "EXCEL.EXE", "powerpoint": "POWERPNT.EXE"}
    for root in roots:
        if not root.exists():
            continue
        for key, exe in mapping.items():
            if result[key] is None and (root / exe).is_file():
                result[key] = str(root / exe)
    return result


def has_pymupdf() -> bool:
    try:
        import pymupdf  # noqa: F401
        return True
    except ImportError:
        return False


def detect_visual_engines() -> dict[str, Any]:
    lo = find_libreoffice()
    mso = find_ms_office()
    return {
        "pymupdf": has_pymupdf(),
        "libreoffice": lo,
        "ms_office": {k: bool(v) for k, v in mso.items()},
        "can_render_pdf": has_pymupdf(),
        "can_render_office": bool(lo) or any(mso.values()),
    }


def _ms_office_kind_for_ext(ext: str) -> str | None:
    if ext in (".docx", ".doc", ".odt", ".rtf"):
        return "word"
    if ext in (".xlsx", ".xlsm", ".xls", ".ods"):
        return "excel"
    if ext in (".pptx", ".ppt", ".odp"):
        return "powerpoint"
    return None


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{threading.get_ident()}.{time.time_ns()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _atomic_write_text(target: Path, text: str) -> None:
    _atomic_write_bytes(target, text.encode("utf-8"))


def _convert_via_libreoffice(input_path: Path, out_dir: Path, soffice: str) -> Path:
    with tempfile.TemporaryDirectory(prefix="docgit-lo-profile-") as profile_dir:
        profile_uri = Path(profile_dir).resolve().as_uri()
        cmd = [
            soffice,
            "--headless",
            "--nologo",
            "--nodefault",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile_uri}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(input_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=_SUBPROCESS_FLAGS)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"LibreOffice conversion failed: {err or proc.returncode}")
        pdf_path = out_dir / f"{input_path.stem}.pdf"
        if not pdf_path.exists():
            pdfs = list(out_dir.glob("*.pdf"))
            if not pdfs:
                raise RuntimeError("LibreOffice produced no PDF output.")
            pdf_path = pdfs[0]
        return pdf_path


def _ps_escape(path: Path) -> str:
    return str(path.resolve()).replace("'", "''")


def _build_ms_office_batch_script(manifest_path: Path, kind: str) -> str:
    """Build a PowerShell script that exports 1..N documents in a single Office COM session."""
    manifest_str = _ps_escape(manifest_path)

    if kind == "word":
        return f"""
$ErrorActionPreference = 'Stop'
$jobs = @((Get-Content -Raw -Encoding UTF8 '{manifest_str}' | ConvertFrom-Json).jobs)
$word = $null
try {{
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $word.ScreenUpdating = $false
    try {{ $word.AutomationSecurity = 3 }} catch {{}}
    foreach ($job in $jobs) {{
        $doc = $null
        try {{
            [object]$fn = [string]$job.in
            [object]$confirm = $false
            [object]$ro = $true
            try {{
                $doc = $word.Documents.Open([ref]$fn, [ref]$confirm, [ref]$ro)
            }} catch {{
                $doc = $word.Documents.Open([string]$job.in, $false, $true)
            }}
            $doc.ExportAsFixedFormat([string]$job.out, 17)
        }} catch {{
            [Console]::Error.WriteLine($_.Exception.Message)
        }} finally {{
            if ($doc -ne $null) {{
                [object]$saveChanges = 0
                try {{ $doc.Close([ref]$saveChanges) | Out-Null }} catch {{ try {{ $doc.Close($false) | Out-Null }} catch {{}} }}
            }}
        }}
    }}
}} finally {{
    if ($word -ne $null) {{
        [object]$saveChanges = 0
        try {{ $word.Quit([ref]$saveChanges) | Out-Null }} catch {{ try {{ $word.Quit() | Out-Null }} catch {{}} }}
    }}
}}
"""
    if kind == "excel":
        return f"""
$ErrorActionPreference = 'Stop'
$jobs = @((Get-Content -Raw -Encoding UTF8 '{manifest_str}' | ConvertFrom-Json).jobs)
$excel = $null
try {{
    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.ScreenUpdating = $false
    $excel.EnableEvents = $false
    $excel.AskToUpdateLinks = $false
    try {{ $excel.AutomationSecurity = 3 }} catch {{}}
    foreach ($job in $jobs) {{
        $wb = $null
        try {{
            $wb = $excel.Workbooks.Open([string]$job.in, 0, $true)
            foreach ($ws in $wb.Worksheets) {{
                $ws.PageSetup.Zoom = $false
                $ws.PageSetup.FitToPagesWide = 1
                $ws.PageSetup.FitToPagesTall = $false
                if ($ws.UsedRange.Columns.Count -gt 4) {{
                    $ws.PageSetup.Orientation = 2
                }}
            }}
            $wb.ExportAsFixedFormat(0, [string]$job.out)
        }} catch {{
            [Console]::Error.WriteLine($_.Exception.Message)
        }} finally {{
            if ($wb -ne $null) {{ $wb.Close($false) | Out-Null }}
        }}
    }}
}} finally {{
    if ($excel -ne $null) {{ $excel.Quit() | Out-Null }}
}}
"""
    if kind == "powerpoint":
        return f"""
$ErrorActionPreference = 'Stop'
$jobs = @((Get-Content -Raw -Encoding UTF8 '{manifest_str}' | ConvertFrom-Json).jobs)
$ppt = $null
try {{
    $ppt = New-Object -ComObject PowerPoint.Application
    try {{ $ppt.AutomationSecurity = 3 }} catch {{}}
    foreach ($job in $jobs) {{
        $pres = $null
        try {{
            $pres = $ppt.Presentations.Open([string]$job.in, -1, 0, 0)
            $pres.SaveAs([string]$job.out, 32)
        }} catch {{
            [Console]::Error.WriteLine($_.Exception.Message)
        }} finally {{
            if ($pres -ne $null) {{ $pres.Close() | Out-Null }}
        }}
    }}
}} finally {{
    if ($ppt -ne $null) {{ $ppt.Quit() | Out-Null }}
}}
"""
    raise RuntimeError(f"Unsupported MS Office kind: {kind}")


def _convert_batch_via_ms_office(
    jobs: list[tuple[Path, Path]],
    kind: str,
) -> tuple[dict[Path, Path], str]:
    """Export one or more documents of the same Office kind in a single COM launch.

    Returns (succeeded_map[input_path -> out_pdf], stderr_text).
    """
    if not jobs:
        return {}, ""

    manifest_dir = jobs[0][1].parent
    manifest_path = manifest_dir / f"mso_batch_{kind}_{time.time_ns()}.json"
    manifest_payload = {
        "jobs": [
            {"in": str(inp.resolve()), "out": str(out.resolve())}
            for inp, out in jobs
        ]
    }
    manifest_path.write_text(json.dumps(manifest_payload), encoding="utf-8")
    script = _build_ms_office_batch_script(manifest_path, kind)
    lock = _OFFICE_COM_LOCKS.get(kind) or threading.Lock()
    timeout_sec = min(240, 60 + 30 * len(jobs))

    with lock:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=timeout_sec,
            creationflags=_SUBPROCESS_FLAGS,
        )

    err = proc.stderr.decode("utf-8", errors="replace").strip()
    succeeded: dict[Path, Path] = {}
    for inp, out in jobs:
        if out.exists() and out.stat().st_size > 0:
            succeeded[inp] = out
    return succeeded, err


def _convert_via_ms_office(input_path: Path, out_pdf: Path, kind: str) -> Path:
    succeeded, err = _convert_batch_via_ms_office([(input_path, out_pdf)], kind)
    if input_path not in succeeded:
        raise RuntimeError(f"Microsoft Office ({kind}) PDF export failed: {err}")
    return out_pdf


def _read_cached_pdf(content_sha: str) -> tuple[bytes, str] | None:
    pdf_cache_dir = RENDER_CACHE_ROOT / "pdfs"
    cached_pdf = pdf_cache_dir / f"{content_sha}.pdf"
    cached_engine = pdf_cache_dir / f"{content_sha}.engine"
    if cached_pdf.exists() and cached_pdf.stat().st_size > 0:
        try:
            eng = cached_engine.read_text(encoding="utf-8").strip() if cached_engine.exists() else "cached"
            return cached_pdf.read_bytes(), eng
        except OSError:
            return None
    return None


def _write_cached_pdf(content_sha: str, pdf_bytes: bytes, engine: str) -> None:
    pdf_cache_dir = RENDER_CACHE_ROOT / "pdfs"
    pdf_cache_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_bytes(pdf_cache_dir / f"{content_sha}.pdf", pdf_bytes)
    _atomic_write_text(pdf_cache_dir / f"{content_sha}.engine", engine)


def convert_batch_to_pdf_bytes(
    items: list[tuple[bytes, str]],
) -> list[tuple[bytes | None, str | None, str | None]]:
    """Convert a batch of raw document bytes to PDF bytes efficiently.

    - Uses disk PDF cache and deduplicates identical content hashes.
    - Coordinates with any in-flight conversions of the same SHA.
    - Runs LibreOffice conversions in parallel, or batches MS Office COM exports
      per Office app kind (launching Word/Excel/PowerPoint only once per kind).
    """
    if not items:
        return []

    results: list[tuple[bytes | None, str | None, str | None] | None] = [None] * len(items)
    # Map content_sha -> (data, ext, list of indices needing it)
    needed_by_sha: dict[str, tuple[bytes, str, list[int]]] = {}

    for idx, (data, filename) in enumerate(items):
        ext = Path(filename).suffix.lower()
        if ext == ".pdf":
            results[idx] = (data, "pymupdf", None)
            continue
        if ext not in OFFICE_PDF_EXTENSIONS:
            results[idx] = (None, None, f"Visual PDF rendering is not applicable for {ext or 'this'} files.")
            continue

        sha = hashlib.sha256(data).hexdigest()
        cached = _read_cached_pdf(sha)
        if cached is not None:
            results[idx] = (cached[0], cached[1], None)
            continue

        if sha in needed_by_sha:
            needed_by_sha[sha][2].append(idx)
        else:
            needed_by_sha[sha] = (data, ext, [idx])

    if not needed_by_sha:
        return [r if r is not None else (None, None, "Conversion error") for r in results]

    # Coordinate in-flight SHAs so concurrent calls don't double-launch Office/LibreOffice
    to_convert: dict[str, tuple[bytes, str, list[int]]] = {}
    wait_events: list[tuple[str, threading.Event, list[int]]] = []
    owned_events: dict[str, threading.Event] = {}

    with _PDF_INFLIGHT_LOCK:
        for sha, (data, ext, idxs) in needed_by_sha.items():
            cached = _read_cached_pdf(sha)
            if cached is not None:
                for i in idxs:
                    results[i] = (cached[0], cached[1], None)
                continue
            existing_evt = _PDF_INFLIGHT_EVENTS.get(sha)
            if existing_evt is not None:
                wait_events.append((sha, existing_evt, idxs))
            else:
                evt = threading.Event()
                _PDF_INFLIGHT_EVENTS[sha] = evt
                owned_events[sha] = evt
                to_convert[sha] = (data, ext, idxs)

    try:
        if to_convert:
            lo = find_libreoffice()
            mso = find_ms_office()
            errors_by_sha: dict[str, list[str]] = {sha: [] for sha in to_convert}
            resolved_shas: set[str] = set()

            if not lo and not any(mso.values()):
                msg = (
                    "Install LibreOffice (soffice) to render exact PDF pages for Office documents. "
                    "Falling back to Formatted HTML / Sheet Grid view."
                )
                for sha, (_data, _ext, idxs) in to_convert.items():
                    for i in idxs:
                        results[i] = (None, None, msg)
                    resolved_shas.add(sha)
            else:
                with tempfile.TemporaryDirectory(prefix="docgit-render-batch-") as tmp:
                    tmp_dir = Path(tmp)
                    input_paths: dict[str, Path] = {}
                    for n, (sha, (data, ext, _idxs)) in enumerate(to_convert.items()):
                        p = tmp_dir / f"doc_{n}{ext}"
                        p.write_bytes(data)
                        input_paths[sha] = p

                    # 1. LibreOffice (parallel across CPU cores, isolated profile per call)
                    if lo:
                        def _run_lo(sha_item: str) -> tuple[str, bytes | None, str | None]:
                            out_dir = tmp_dir / f"lo_out_{sha_item[:12]}"
                            out_dir.mkdir(exist_ok=True)
                            try:
                                pdf_p = _convert_via_libreoffice(input_paths[sha_item], out_dir, lo)
                                return sha_item, pdf_p.read_bytes(), None
                            except Exception as exc:
                                return sha_item, None, str(exc)

                        max_lo_workers = min(len(to_convert), 4)
                        if max_lo_workers == 1:
                            lo_outputs = [_run_lo(next(iter(to_convert)))]
                        else:
                            with ThreadPoolExecutor(max_workers=max_lo_workers) as pool:
                                lo_outputs = list(pool.map(_run_lo, list(to_convert.keys())))

                        for sha, pdf_bytes, err in lo_outputs:
                            if pdf_bytes is not None:
                                _write_cached_pdf(sha, pdf_bytes, "libreoffice")
                                for i in to_convert[sha][2]:
                                    results[i] = (pdf_bytes, "libreoffice", None)
                                resolved_shas.add(sha)
                            elif err:
                                errors_by_sha[sha].append(err)

                    # 2. Microsoft Office COM fallback (batched per Office kind, parallel across kinds)
                    mso_groups: dict[str, list[tuple[str, Path, Path]]] = {}
                    for sha, (_data, ext, _idxs) in to_convert.items():
                        if sha in resolved_shas:
                            continue
                        ms_kind = _ms_office_kind_for_ext(ext)
                        if ms_kind and mso.get(ms_kind):
                            out_pdf = tmp_dir / f"mso_{sha[:12]}.pdf"
                            mso_groups.setdefault(ms_kind, []).append((sha, input_paths[sha], out_pdf))

                    def _run_mso_group(group_item: tuple[str, list[tuple[str, Path, Path]]]) -> tuple[str, dict[str, bytes], str]:
                        kind, entries = group_item
                        jobs = [(inp, out) for _s, inp, out in entries]
                        try:
                            succeeded, err = _convert_batch_via_ms_office(jobs, kind)
                        except Exception as exc:
                            return kind, {}, str(exc)
                        out_map: dict[str, bytes] = {}
                        for s, inp, _out in entries:
                            if inp in succeeded:
                                out_map[s] = succeeded[inp].read_bytes()
                        return kind, out_map, err

                    if len(mso_groups) == 1:
                        mso_outputs = [_run_mso_group(next(iter(mso_groups.items())))]
                    elif len(mso_groups) > 1:
                        with ThreadPoolExecutor(max_workers=len(mso_groups)) as pool:
                            mso_outputs = list(pool.map(_run_mso_group, list(mso_groups.items())))
                    else:
                        mso_outputs = []

                    for kind, out_map, err in mso_outputs:
                        engine_label = f"ms_office ({kind})"
                        for sha, _inp, _out in mso_groups[kind]:
                            if sha in out_map:
                                pdf_bytes = out_map[sha]
                                _write_cached_pdf(sha, pdf_bytes, engine_label)
                                for i in to_convert[sha][2]:
                                    results[i] = (pdf_bytes, engine_label, None)
                                resolved_shas.add(sha)
                            elif err:
                                errors_by_sha[sha].append(f"Microsoft Office ({kind}) PDF export failed: {err}")

                    for sha, (_data, _ext, idxs) in to_convert.items():
                        if sha not in resolved_shas:
                            err_msg = "; ".join(errors_by_sha[sha]) or "Unable to convert document to PDF."
                            for i in idxs:
                                results[i] = (None, None, err_msg)
    finally:
        if owned_events:
            with _PDF_INFLIGHT_LOCK:
                for sha, evt in owned_events.items():
                    _PDF_INFLIGHT_EVENTS.pop(sha, None)
                    evt.set()

    # Wait on any SHAs that another thread was already converting
    for sha, evt, idxs in wait_events:
        evt.wait(timeout=180.0)
        cached = _read_cached_pdf(sha)
        if cached is not None:
            for i in idxs:
                results[i] = (cached[0], cached[1], None)
        else:
            # Retry once directly if the other thread failed
            data, ext, _ = needed_by_sha[sha]
            retry_res = convert_batch_to_pdf_bytes([(data, f"retry{ext}")])[0]
            for i in idxs:
                results[i] = retry_res

    return [r if r is not None else (None, None, "Unable to convert document to PDF.") for r in results]


def convert_to_pdf_bytes(data: bytes, filename: str) -> tuple[bytes | None, str | None, str | None]:
    """Convert raw document bytes to PDF bytes.

    Returns (pdf_bytes, engine_used, error_message).
    """
    return convert_batch_to_pdf_bytes([(data, filename)])[0]


def trim_render_memory() -> None:
    """Release PyMuPDF internal C caches, run Python GC, and trim Windows working set."""
    try:
        import pymupdf

        if hasattr(pymupdf, "TOOLS") and hasattr(pymupdf.TOOLS, "store_shrink"):
            pymupdf.TOOLS.store_shrink(100)
    except Exception:
        pass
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


def prune_render_cache(
    max_bytes: int = _MAX_CACHE_BYTES,
    max_diff_entries: int = _MAX_DIFF_ENTRIES,
    force: bool = False,
) -> None:
    """Keep the temporary render cache bounded on disk (LRU eviction by mtime)."""
    global _LAST_PRUNE_TS
    now = time.monotonic()
    if not force and (now - _LAST_PRUNE_TS) < 300.0:
        return
    if not _CACHE_PRUNE_LOCK.acquire(blocking=False):
        return
    try:
        _LAST_PRUNE_TS = now
        if not RENDER_CACHE_ROOT.exists():
            return

        # 1. Bound diff cache directories by count and total bytes
        diffs_dir = RENDER_CACHE_ROOT / "diffs"
        if diffs_dir.exists():
            entries: list[tuple[float, int, Path]] = []
            total_size = 0
            for child in diffs_dir.iterdir():
                if not child.is_dir():
                    continue
                try:
                    mtime = child.stat().st_mtime
                    size = sum(f.stat().st_size for f in child.rglob("*") if f.is_file())
                    total_size += size
                    entries.append((mtime, size, child))
                except OSError:
                    continue
            entries.sort(key=lambda item: item[0])  # oldest first
            while entries and (len(entries) > max_diff_entries or total_size > int(max_bytes * 0.7)):
                _, sz, victim = entries.pop(0)
                shutil.rmtree(victim, ignore_errors=True)
                total_size -= sz

        # 2. Bound cached PDF conversions
        pdfs_dir = RENDER_CACHE_ROOT / "pdfs"
        if pdfs_dir.exists():
            pdf_files: list[tuple[float, int, Path]] = []
            pdf_total = 0
            for f in pdfs_dir.glob("*.pdf"):
                try:
                    st = f.stat()
                    pdf_total += st.st_size
                    pdf_files.append((st.st_mtime, st.st_size, f))
                except OSError:
                    continue
            pdf_files.sort(key=lambda item: item[0])
            while pdf_files and pdf_total > int(max_bytes * 0.3):
                _, sz, victim = pdf_files.pop(0)
                try:
                    victim.unlink(missing_ok=True)
                    victim.with_suffix(".engine").unlink(missing_ok=True)
                except OSError:
                    pass
                pdf_total -= sz
    finally:
        _CACHE_PRUNE_LOCK.release()


def _render_single_pdf_page(page: Any, matrix: Any) -> Image.Image:
    pix = page.get_pixmap(matrix=matrix, alpha=False)
    try:
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    finally:
        del pix


def render_pdf_pages(pdf_bytes: bytes, dpi: int = 120) -> list[Image.Image]:
    """Render each page of a PDF to a Pillow RGB Image using PyMuPDF."""
    import pymupdf

    images: list[Image.Image] = []
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        zoom = dpi / 72.0
        matrix = pymupdf.Matrix(zoom, zoom)
        for page in doc:
            images.append(_render_single_pdf_page(page, matrix))
    finally:
        doc.close()
    return images


def _pad_to_size(img: Image.Image | None, width: int, height: int) -> Image.Image:
    if img is not None and img.width == width and img.height == height:
        return img
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    if img is not None:
        canvas.paste(img, (0, 0))
    return canvas


def _save_png_fast(img: Image.Image, target: Path) -> None:
    """Save lossless PNG using fast zlib level 1 (4-6x faster than optimize=True)."""
    img.save(target, format="PNG", compress_level=_PNG_COMPRESS_LEVEL)


def _detect_changed_regions(
    base_img: Image.Image,
    comp_img: Image.Image,
    cell_size: int = 20,
    pixel_threshold: int = 22,
) -> tuple[list[tuple[int, int, int, int]], float]:
    """Detect bounding boxes of visually changed areas between two same-sized RGB pages.

    Uses a 3x3 morphological envelope so subpixel (<1px) font-hinting or justified-text
    kerning jitter between Word/Office PDF exports does not cause false-positive highlights,
    while preserving single-character edits and subtle solid shading/fill changes.
    """
    quick_diff = ImageChops.difference(base_img, comp_img)
    qr, qg, qb = quick_diff.split()
    quick_max = ImageChops.lighter(ImageChops.lighter(qr, qg), qb)
    if quick_max.point(lambda p: 255 if p > pixel_threshold else 0).getbbox() is None:
        return [], 0.0

    # Symmetric 3x3 envelope distance: immune to subpixel (<1px) glyph anti-aliasing shifts
    comp_min = comp_img.filter(ImageFilter.MinFilter(3))
    comp_max = comp_img.filter(ImageFilter.MaxFilter(3))
    d_base = ImageChops.lighter(
        ImageChops.subtract(comp_min, base_img),
        ImageChops.subtract(base_img, comp_max),
    )
    base_min = base_img.filter(ImageFilter.MinFilter(3))
    base_max = base_img.filter(ImageFilter.MaxFilter(3))
    d_comp = ImageChops.lighter(
        ImageChops.subtract(base_min, comp_img),
        ImageChops.subtract(comp_img, base_max),
    )
    env_rgb = ImageChops.lighter(d_base, d_comp)
    er, eg, eb = env_rgb.split()
    env_max = ImageChops.lighter(ImageChops.lighter(er, eg), eb)

    # Keep high-contrast strokes (>75, e.g. any real character/line change) OR solid low-contrast
    # areas (>pixel_threshold surviving 3x3 erosion, e.g. subtle pastel cell/highlight shading)
    mask_high = env_max.point(lambda p: 255 if p > 75 else 0)
    mask_low = env_max.point(lambda p: 255 if p > pixel_threshold else 0)
    mask_solid = mask_low.filter(ImageFilter.MinFilter(3))
    mask = ImageChops.lighter(mask_high, mask_solid)

    w, h = mask.size
    hist = mask.histogram()
    changed_pixels = hist[255] if len(hist) > 255 else 0
    changed_pct = (changed_pixels / max(1, w * h)) * 100.0
    if changed_pixels == 0:
        return [], 0.0

    # Downsample mask into grid cells to quickly cluster nearby changed regions
    gw = max(1, (w + cell_size - 1) // cell_size)
    gh = max(1, (h + cell_size - 1) // cell_size)
    # Pillow's resize with BOX averages pixels -> any cell > 0 has changes!
    grid_img = mask.resize((gw, gh), resample=Image.Resampling.BOX)
    grid_px = grid_img.load()

    active: list[list[bool]] = [[grid_px[x, y] > 0 for x in range(gw)] for y in range(gh)]
    visited: list[list[bool]] = [[False] * gw for _ in range(gh)]
    boxes: list[tuple[int, int, int, int]] = []

    # Connected components with 1-cell dilation margin so words on a line merge cleanly
    for gy in range(gh):
        for gx in range(gw):
            if not active[gy][gx] or visited[gy][gx]:
                continue
            stack = [(gx, gy)]
            visited[gy][gx] = True
            min_x = max_x = gx
            min_y = max_y = gy
            while stack:
                cx, cy = stack.pop()
                min_x = min(min_x, cx)
                max_x = max(max_x, cx)
                min_y = min(min_y, cy)
                max_y = max(max_y, cy)
                for dy in (-1, 0, 1):
                    for dx in (-2, -1, 0, 1, 2):
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < gw and 0 <= ny < gh and active[ny][nx] and not visited[ny][nx]:
                            visited[ny][nx] = True
                            stack.append((nx, ny))
            pad = 6
            x0 = max(0, min_x * cell_size - pad)
            y0 = max(0, min_y * cell_size - pad)
            x1 = min(w - 1, (max_x + 1) * cell_size + pad)
            y1 = min(h - 1, (max_y + 1) * cell_size + pad)
            boxes.append((x0, y0, x1, y1))

    return boxes, round(changed_pct, 2)


def _draw_highlight_boxes(
    img: Image.Image,
    boxes: list[tuple[int, int, int, int]],
    fill_rgba: tuple[int, int, int, int],
    outline_rgba: tuple[int, int, int, int],
) -> Image.Image:
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for box in boxes:
        draw.rounded_rectangle(box, radius=4, fill=fill_rgba, outline=outline_rgba, width=2)
    return Image.alpha_composite(base, overlay).convert("RGB")


def _build_inline_redline_overlay(base_img: Image.Image, comp_img: Image.Image) -> Image.Image:
    """Create a crisp visual redline composite:
    - Unchanged areas preserved clearly
    - Content present only in Base rendered in crimson/rose
    - Content present only in Compare rendered in emerald green
    """
    b_gray = base_img.convert("L")
    c_gray = comp_img.convert("L")
    rgb_diff = ImageChops.difference(base_img, comp_img).convert("L")
    # Mask of changed pixels (255 = changed, 0 = unchanged)
    changed_mask = rgb_diff.point(lambda p: 255 if p > 18 else 0)

    removed_strength = ImageChops.subtract(c_gray, b_gray)  # high where Base had darker content
    added_strength = ImageChops.subtract(b_gray, c_gray)    # high where Compare has darker content

    inv_rem = ImageChops.invert(removed_strength)
    inv_add = ImageChops.invert(added_strength)

    white = Image.new("RGB", base_img.size, (255, 255, 255))
    removed_layer = Image.merge(
        "RGB",
        (
            Image.new("L", base_img.size, 230),
            inv_rem.point(lambda v: max(45, int(v * 0.85))),
            inv_rem.point(lambda v: max(60, int(v * 0.88))),
        ),
    )
    added_layer = Image.merge(
        "RGB",
        (
            inv_add.point(lambda v: max(20, int(v * 0.82))),
            Image.new("L", base_img.size, 175),
            inv_add.point(lambda v: max(65, int(v * 0.85))),
        ),
    )

    diff_composite = ImageChops.multiply(removed_layer, added_layer)
    color_edit_blend = Image.blend(comp_img, diff_composite, 0.72)
    soft_unchanged = Image.blend(comp_img, white, 0.12)
    result = Image.composite(color_edit_blend, soft_unchanged, changed_mask)
    return result


def _process_and_save_page(
    page_num: int,
    b_img: Image.Image | None,
    c_img: Image.Image | None,
    base_exists: bool,
    compare_exists: bool,
    diff_dir: Path,
    base_url: str,
    b_layout: dict[str, Any] | None = None,
    c_layout: dict[str, Any] | None = None,
    zoom: float = 120 / 72.0,
) -> dict[str, Any]:
    """Thread-safe worker: diff two rendered page images, draw overlays, and save fast PNGs."""
    w = max(b_img.width if b_img else 0, c_img.width if c_img else 0, 1)
    h = max(b_img.height if b_img else 0, c_img.height if c_img else 0, 1)
    b_norm = _pad_to_size(b_img, w, h)
    c_norm = _pad_to_size(c_img, w, h)
    if b_img is not None and b_img is not b_norm:
        b_img.close()
    if c_img is not None and c_img is not c_norm:
        c_img.close()

    c_overlay_src = c_norm
    extra_to_close: list[Image.Image] = []
    try:
        region_pairs: list[dict[str, Any]] | None = None
        base_boxes: list[tuple[int, int, int, int]]
        comp_boxes: list[tuple[int, int, int, int]]
        spacer_count = 0

        if not base_exists:
            status = "added"
            boxes = [(8, 8, w - 9, h - 9)]
            base_boxes = []
            comp_boxes = boxes
            changed_pct = 100.0
        elif not compare_exists:
            status = "deleted"
            boxes = [(8, 8, w - 9, h - 9)]
            base_boxes = boxes
            comp_boxes = []
            changed_pct = 100.0
        else:
            boxes, changed_pct = _detect_changed_regions(b_norm, c_norm)
            base_boxes = boxes
            comp_boxes = boxes
            if boxes and b_layout is not None and c_layout is not None:
                layout_diff = compute_layout_aware_changes(b_layout, c_layout, w, h, zoom)
                if layout_diff is not None:
                    region_pairs = layout_diff["region_pairs"]
                    base_boxes = layout_diff["base_boxes"]
                    comp_boxes = layout_diff["comp_boxes"]
                    changed_pct = layout_diff["changed_pct"]

                    alignment_plan = layout_diff.get("alignment_plan")
                    if alignment_plan is not None:
                        aligned = align_page_images_with_spacers(
                            b_norm, c_norm, alignment_plan, region_pairs
                        )
                        if aligned is not None:
                            extra_to_close.extend([b_norm, c_norm, aligned["c_aligned_plain"]])
                            b_norm = aligned["b_aligned"]
                            c_norm = aligned["c_aligned"]
                            c_overlay_src = aligned["c_aligned_plain"]
                            w = aligned["width"]
                            h = aligned["height"]
                            region_pairs = aligned["region_pairs"]
                            base_boxes = aligned["base_boxes"]
                            comp_boxes = aligned["comp_boxes"]
                            spacer_count = len(aligned["spacer_bands"])

                    boxes = [rp["comp_box"] or rp["base_box"] for rp in region_pairs]
            status = "modified" if boxes else "equal"

        b_clean_name = f"p{page_num}_base.png"
        c_clean_name = f"p{page_num}_compare.png"
        b_diff_name = f"p{page_num}_base_diff.png"
        c_diff_name = f"p{page_num}_compare_diff.png"
        overlay_name = f"p{page_num}_overlay.png"

        if not boxes:
            # Unchanged page: save 1 PNG instead of 5 identical copies!
            _save_png_fast(c_norm, diff_dir / b_clean_name)
            same_url = f"{base_url}/{b_clean_name}"
            urls = {
                "base_clean": same_url,
                "compare_clean": same_url,
                "base_diff": same_url,
                "compare_diff": same_url,
                "inline_overlay": same_url,
            }
        else:
            _save_png_fast(b_norm, diff_dir / b_clean_name)
            _save_png_fast(c_norm, diff_dir / c_clean_name)
            b_annot = (
                _draw_highlight_boxes(b_norm, base_boxes, (244, 63, 94, 48), (225, 29, 72, 210))
                if base_boxes
                else b_norm.copy()
            )
            c_annot = (
                _draw_highlight_boxes(c_norm, comp_boxes, (16, 185, 129, 48), (5, 150, 105, 210))
                if comp_boxes
                else c_norm.copy()
            )
            if region_pairs is not None:
                overlay_img_boxed = build_layout_aware_inline_overlay(
                    b_norm, c_overlay_src, region_pairs, _build_inline_redline_overlay
                )
            else:
                overlay_img = _build_inline_redline_overlay(b_norm, c_norm)
                overlay_img_boxed = _draw_highlight_boxes(overlay_img, boxes, (0, 0, 0, 0), (245, 158, 11, 140))
                overlay_img.close()
            _save_png_fast(b_annot, diff_dir / b_diff_name)
            _save_png_fast(c_annot, diff_dir / c_diff_name)
            _save_png_fast(overlay_img_boxed, diff_dir / overlay_name)
            b_annot.close()
            c_annot.close()
            overlay_img_boxed.close()
            urls = {
                "base_clean": f"{base_url}/{b_clean_name}",
                "compare_clean": f"{base_url}/{c_clean_name}",
                "base_diff": f"{base_url}/{b_diff_name}",
                "compare_diff": f"{base_url}/{c_diff_name}",
                "inline_overlay": f"{base_url}/{overlay_name}",
            }

        return {
            "page_num": page_num,
            "status": status,
            "boxes": boxes,
            "region_pairs": region_pairs,
            "changed_pct": changed_pct,
            "width": w,
            "height": h,
            "spacer_count": spacer_count,
            "base_exists": base_exists,
            "compare_exists": compare_exists,
            "urls": urls,
        }
    finally:
        b_norm.close()
        c_norm.close()
        for img in extra_to_close:
            try:
                img.close()
            except Exception:
                pass


def visual_diff_cache_key(
    base_bytes: bytes | None,
    compare_bytes: bytes | None,
    filename: str,
    dpi: int = 120,
    base_filename: str | None = None,
) -> str:
    base_sha = hashlib.sha256(base_bytes).hexdigest()[:16] if base_bytes is not None else "empty"
    comp_sha = hashlib.sha256(compare_bytes).hexdigest()[:16] if compare_bytes is not None else "empty"
    ext = Path(filename).suffix.lower()
    base_ext = Path(base_filename).suffix.lower() if base_filename else ext
    ext_key = ext if base_ext == ext else f"{base_ext}>{ext}"
    return hashlib.sha256(f"{base_sha}:{comp_sha}:{ext_key}:{dpi}:v8".encode()).hexdigest()[:24]


def is_visual_diff_cached(
    base_bytes: bytes | None,
    compare_bytes: bytes | None,
    filename: str,
    dpi: int = 120,
) -> bool:
    key = visual_diff_cache_key(base_bytes, compare_bytes, filename, dpi=dpi)
    return (RENDER_CACHE_ROOT / "diffs" / key / "manifest.json").exists()


def _enter_foreground_diff() -> None:
    global _FOREGROUND_DIFF_COUNT
    with _FOREGROUND_LOCK:
        _FOREGROUND_DIFF_COUNT += 1


def _exit_foreground_diff() -> None:
    global _FOREGROUND_DIFF_COUNT
    with _FOREGROUND_LOCK:
        _FOREGROUND_DIFF_COUNT = max(0, _FOREGROUND_DIFF_COUNT - 1)


def _is_foreground_diff_active() -> bool:
    with _FOREGROUND_LOCK:
        return _FOREGROUND_DIFF_COUNT > 0


def compute_visual_diff(
    base_bytes: bytes | None,
    compare_bytes: bytes | None,
    filename: str,
    base_label: str = "Base",
    compare_label: str = "Compare",
    dpi: int = 120,
    is_background: bool = False,
    base_filename: str | None = None,
) -> dict[str, Any]:
    """Render both versions as full-fidelity visual pages and compute visual diffs."""
    engines = detect_visual_engines()
    if not engines["pymupdf"]:
        return {
            "available": False,
            "reason": "PyMuPDF is not installed.",
            "engines": engines,
            "pages": [],
        }

    cache_key = visual_diff_cache_key(
        base_bytes, compare_bytes, filename, dpi=dpi, base_filename=base_filename
    )
    diff_dir = RENDER_CACHE_ROOT / "diffs" / cache_key
    manifest_path = diff_dir / "manifest.json"

    def _load_cached_manifest() -> dict[str, Any] | None:
        if not manifest_path.exists():
            return None
        try:
            cached = json.loads(manifest_path.read_text(encoding="utf-8"))
            cached["base_label"] = base_label
            cached["compare_label"] = compare_label
            cached["engines"] = engines
            return cached
        except Exception:
            return None

    cached = _load_cached_manifest()
    if cached is not None:
        return cached

    if not is_background:
        _enter_foreground_diff()

    # Deduplicate in-flight visual diff computation for the exact same cache_key
    owned_event: threading.Event | None = None
    wait_event: threading.Event | None = None
    with _DIFF_INFLIGHT_LOCK:
        cached = _load_cached_manifest()
        if cached is not None:
            if not is_background:
                _exit_foreground_diff()
            return cached
        existing_evt = _DIFF_INFLIGHT_EVENTS.get(cache_key)
        if existing_evt is not None:
            wait_event = existing_evt
        else:
            owned_event = threading.Event()
            _DIFF_INFLIGHT_EVENTS[cache_key] = owned_event

    if wait_event is not None:
        try:
            wait_event.wait(timeout=180.0)
            cached = _load_cached_manifest()
            if cached is not None:
                return cached
        finally:
            if not is_background:
                _exit_foreground_diff()
        # Fall through and compute directly if the in-flight worker failed
        return compute_visual_diff(
            base_bytes=base_bytes,
            compare_bytes=compare_bytes,
            filename=filename,
            base_label=base_label,
            compare_label=compare_label,
            dpi=dpi,
            is_background=is_background,
            base_filename=base_filename,
        )

    try:
        from docgit.visual_targets import VisualTargetResolver

        # Batch Base + Compare PDF conversion together (single Office COM session or parallel LibreOffice)
        # while overlapping VisualTargetResolver precomputation in parallel!
        batch_items: list[tuple[bytes, str]] = []
        base_idx: int | None = None
        comp_idx: int | None = None
        if base_bytes is not None:
            base_idx = len(batch_items)
            batch_items.append((base_bytes, base_filename or filename))
        if compare_bytes is not None:
            comp_idx = len(batch_items)
            batch_items.append((compare_bytes, filename))

        with ThreadPoolExecutor(max_workers=2) as prep_pool:
            resolver_future = prep_pool.submit(
                VisualTargetResolver,
                base_bytes=base_bytes,
                compare_bytes=compare_bytes,
                filename=filename,
            )
            pdf_results = convert_batch_to_pdf_bytes(batch_items) if batch_items else []
            resolver = resolver_future.result()

        base_pdf, base_eng, base_err = pdf_results[base_idx] if base_idx is not None else (None, None, None)
        comp_pdf, comp_eng, comp_err = pdf_results[comp_idx] if comp_idx is not None else (None, None, None)

        if base_pdf is None and comp_pdf is None:
            return {
                "available": False,
                "reason": comp_err or base_err or "Visual page rendering unavailable for this file type.",
                "engines": engines,
                "pages": [],
            }

        import pymupdf

        base_pdf_doc = pymupdf.open(stream=base_pdf, filetype="pdf") if base_pdf is not None else None
        comp_pdf_doc = pymupdf.open(stream=comp_pdf, filetype="pdf") if comp_pdf is not None else None

        base_page_count = len(base_pdf_doc) if base_pdf_doc is not None else 0
        comp_page_count = len(comp_pdf_doc) if comp_pdf_doc is not None else 0
        zoom = dpi / 72.0
        matrix = pymupdf.Matrix(zoom, zoom)

        diff_dir.mkdir(parents=True, exist_ok=True)
        total_pages = max(base_page_count, comp_page_count)
        base_url = f"/api/visual/image/{cache_key}"
        pages_meta: list[dict[str, Any]] = []
        changed_pages = 0

        try:
            # Process in bounded batches so peak RAM stays O(workers) even for 100+ page PDFs,
            # while running Pillow diffing, redline compositing, and PNG encoding in parallel!
            workers = min(_MAX_PAGE_WORKERS, max(1, total_pages))
            batch_size = max(1, workers * 2)

            def _maybe_extract_layouts(
                bp: Any | None,
                cp: Any | None,
                bi: Image.Image | None,
                ci: Image.Image | None,
            ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
                if bp is None or cp is None or bi is None or ci is None:
                    return None, None
                if bi.size == ci.size and ImageChops.difference(bi, ci).getbbox() is None:
                    return None, None
                return extract_page_layout(bp), extract_page_layout(cp)

            if workers == 1:
                for idx in range(total_pages):
                    page_num = idx + 1
                    b_pdf_page = base_pdf_doc[idx] if (base_pdf_doc is not None and idx < base_page_count) else None
                    c_pdf_page = comp_pdf_doc[idx] if (comp_pdf_doc is not None and idx < comp_page_count) else None
                    b_img = _render_single_pdf_page(b_pdf_page, matrix) if b_pdf_page is not None else None
                    c_img = _render_single_pdf_page(c_pdf_page, matrix) if c_pdf_page is not None else None
                    b_layout, c_layout = _maybe_extract_layouts(b_pdf_page, c_pdf_page, b_img, c_img)

                    page_res = _process_and_save_page(
                        page_num=page_num,
                        b_img=b_img,
                        c_img=c_img,
                        base_exists=b_pdf_page is not None,
                        compare_exists=c_pdf_page is not None,
                        diff_dir=diff_dir,
                        base_url=base_url,
                        b_layout=b_layout,
                        c_layout=c_layout,
                        zoom=zoom,
                    )
                    if page_res["status"] != "equal":
                        changed_pages += 1
                    regions_meta, page_revert_target = resolver.resolve_page_regions(
                        page_index=idx,
                        status=page_res["status"],
                        boxes=page_res["boxes"],
                        img_w=page_res["width"],
                        img_h=page_res["height"],
                        dpi=dpi,
                        base_pdf_page=b_pdf_page,
                        comp_pdf_page=c_pdf_page,
                        region_pairs=page_res["region_pairs"],
                    )
                    pages_meta.append(
                        {
                            "page": page_num,
                            "status": page_res["status"],
                            "has_changes": page_res["status"] != "equal",
                            "changed_percent": page_res["changed_pct"],
                            "region_count": len(page_res["boxes"]),
                            "width": page_res["width"],
                            "height": page_res["height"],
                            "spacer_count": page_res.get("spacer_count", 0),
                            "base_exists": page_res["base_exists"],
                            "compare_exists": page_res["compare_exists"],
                            "regions": regions_meta,
                            "page_revert_target": page_revert_target,
                            "urls": page_res["urls"],
                        }
                    )
            else:
                with ThreadPoolExecutor(max_workers=workers) as page_pool:
                    for batch_start in range(0, total_pages, batch_size):
                        batch_end = min(total_pages, batch_start + batch_size)
                        futures: list[tuple[int, Any, Any, Any]] = []

                        # Rasterize batch on main thread (MuPDF is single-threaded per document),
                        # immediately submit heavy Pillow diff + PNG encoding to worker threads.
                        for idx in range(batch_start, batch_end):
                            page_num = idx + 1
                            b_pdf_page = base_pdf_doc[idx] if (base_pdf_doc is not None and idx < base_page_count) else None
                            c_pdf_page = comp_pdf_doc[idx] if (comp_pdf_doc is not None and idx < comp_page_count) else None
                            b_img = _render_single_pdf_page(b_pdf_page, matrix) if b_pdf_page is not None else None
                            c_img = _render_single_pdf_page(c_pdf_page, matrix) if c_pdf_page is not None else None
                            b_layout, c_layout = _maybe_extract_layouts(b_pdf_page, c_pdf_page, b_img, c_img)
                            fut = page_pool.submit(
                                _process_and_save_page,
                                page_num,
                                b_img,
                                c_img,
                                b_pdf_page is not None,
                                c_pdf_page is not None,
                                diff_dir,
                                base_url,
                                b_layout,
                                c_layout,
                                zoom,
                            )
                            futures.append((idx, b_pdf_page, c_pdf_page, fut))

                        # Collect in strict page order and resolve revert targets on main thread
                        for idx, b_pdf_page, c_pdf_page, fut in futures:
                            page_res = fut.result()
                            if page_res["status"] != "equal":
                                changed_pages += 1
                            regions_meta, page_revert_target = resolver.resolve_page_regions(
                                page_index=idx,
                                status=page_res["status"],
                                boxes=page_res["boxes"],
                                img_w=page_res["width"],
                                img_h=page_res["height"],
                                dpi=dpi,
                                base_pdf_page=b_pdf_page,
                                comp_pdf_page=c_pdf_page,
                                region_pairs=page_res["region_pairs"],
                            )
                            pages_meta.append(
                                {
                                    "page": page_res["page_num"],
                                    "status": page_res["status"],
                                    "has_changes": page_res["status"] != "equal",
                                    "changed_percent": page_res["changed_pct"],
                                    "region_count": len(page_res["boxes"]),
                                    "width": page_res["width"],
                                    "height": page_res["height"],
                                    "spacer_count": page_res.get("spacer_count", 0),
                                    "base_exists": page_res["base_exists"],
                                    "compare_exists": page_res["compare_exists"],
                                    "regions": regions_meta,
                                    "page_revert_target": page_revert_target,
                                    "urls": page_res["urls"],
                                }
                            )
        finally:
            if base_pdf_doc is not None:
                base_pdf_doc.close()
            if comp_pdf_doc is not None:
                comp_pdf_doc.close()
            trim_render_memory()

        payload = {
            "available": True,
            "can_visual_discard": resolver.supported,
            "cache_key": cache_key,
            "filename": filename,
            "engine": comp_eng or base_eng or "pymupdf",
            "engines": engines,
            "base_label": base_label,
            "compare_label": compare_label,
            "base_page_count": base_page_count,
            "compare_page_count": comp_page_count,
            "total_pages": total_pages,
            "changed_pages": changed_pages,
            "pages": pages_meta,
        }

        _atomic_write_text(manifest_path, json.dumps(payload, indent=2))
        prune_render_cache()
        return payload
    finally:
        if owned_event is not None:
            with _DIFF_INFLIGHT_LOCK:
                _DIFF_INFLIGHT_EVENTS.pop(cache_key, None)
                owned_event.set()
        if not is_background:
            _exit_foreground_diff()


class VisualPrewarmer:
    """Low-priority single-worker background pre-warmer for changed visual documents.

    Batches Office PDF exports across all changed files in the active repo so clicking
    any changed document opens instantly from cache. Automatically cancels stale work
    when the user switches repositories or shuts down.
    """

    def __init__(self, max_files: int = 8, max_file_bytes: int = 25 * 1024 * 1024) -> None:
        self._max_files = max_files
        self._max_file_bytes = max_file_bytes
        self._lock = threading.Lock()
        self._wakeup = threading.Event()
        self._stopped = False
        self._generation = 0
        self._pending_task: tuple[int, Any, list[str]] | None = None
        self._thread: threading.Thread | None = None

    def schedule(self, repo: Any, changes: list[dict[str, Any]]) -> None:
        """Queue changed visual documents from `repo` for background pre-rendering."""
        if self._stopped:
            return
        paths: list[str] = []
        seen: set[str] = set()
        for ch in changes:
            if ch.get("is_meta"):
                continue
            rel = str(ch.get("path") or "")
            if not rel or rel in seen or not is_visually_renderable(rel):
                continue
            seen.add(rel)
            paths.append(rel)
            if len(paths) >= self._max_files:
                break

        with self._lock:
            self._generation += 1
            gen = self._generation
            if not paths:
                self._pending_task = None
                return
            self._pending_task = (gen, repo, paths)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._worker_loop,
                    name="docgit-visual-prewarm",
                    daemon=True,
                )
                self._thread.start()
            self._wakeup.set()

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._generation += 1
            self._pending_task = None
            self._wakeup.set()

    def _is_stale(self, gen: int) -> bool:
        return self._stopped or gen != self._generation

    def _worker_loop(self) -> None:
        while not self._stopped:
            self._wakeup.wait(timeout=30.0)
            self._wakeup.clear()
            with self._lock:
                task = self._pending_task
                self._pending_task = None
            if task is None:
                continue
            gen, repo, paths = task
            # Brief debounce so immediate user clicks take priority first
            for _ in range(8):
                if self._is_stale(gen):
                    break
                time.sleep(0.1)
            if self._is_stale(gen):
                continue
            try:
                self._run_prewarm(gen, repo, paths)
            except Exception:
                pass

    def _run_prewarm(self, gen: int, repo: Any, paths: list[str]) -> None:
        engines = detect_visual_engines()
        if not engines["pymupdf"]:
            return

        # Collect uncached (path, base_bytes, compare_bytes)
        work_items: list[tuple[str, bytes | None, bytes | None]] = []
        pdf_batch: list[tuple[bytes, str]] = []

        for rel_path in paths:
            if self._is_stale(gen):
                return
            ext = Path(rel_path).suffix.lower()
            if ext != ".pdf" and not engines["can_render_office"]:
                continue
            try:
                base_bytes = repo.read_file_at_ref(rel_path, "HEAD")
                comp_bytes = repo.read_file_at_ref(rel_path, "WORKING")
            except Exception:
                continue
            if base_bytes is None and comp_bytes is None:
                continue
            if (base_bytes and len(base_bytes) > self._max_file_bytes) or (
                comp_bytes and len(comp_bytes) > self._max_file_bytes
            ):
                continue
            if is_visual_diff_cached(base_bytes, comp_bytes, rel_path, dpi=120):
                continue
            work_items.append((rel_path, base_bytes, comp_bytes))
            if base_bytes is not None and ext != ".pdf":
                pdf_batch.append((base_bytes, rel_path))
            if comp_bytes is not None and ext != ".pdf":
                pdf_batch.append((comp_bytes, rel_path))

        if not work_items or self._is_stale(gen):
            return

        # Yield briefly if the user already clicked a file in the foreground
        while _is_foreground_diff_active() and not self._is_stale(gen):
            time.sleep(0.25)
        if self._is_stale(gen):
            return

        # Batch-convert all uncached Office PDFs in a single Office COM session per app kind!
        if pdf_batch:
            convert_batch_to_pdf_bytes(pdf_batch)

        # Render & cache each visual diff (now hitting the warm PDF cache!)
        for rel_path, base_bytes, comp_bytes in work_items:
            if self._is_stale(gen):
                return
            while _is_foreground_diff_active() and not self._is_stale(gen):
                time.sleep(0.25)
            if self._is_stale(gen):
                return
            try:
                compute_visual_diff(
                    base_bytes=base_bytes,
                    compare_bytes=comp_bytes,
                    filename=rel_path,
                    base_label="HEAD",
                    compare_label="WORKING",
                    dpi=120,
                    is_background=True,
                )
            except Exception:
                continue


def get_cached_visual_image(cache_key: str, image_name: str) -> Path | None:
    """Safely resolve a cached visual diff PNG path."""
    if not cache_key.isalnum() or "/" in image_name or "\\" in image_name or ".." in image_name:
        return None
    target = (RENDER_CACHE_ROOT / "diffs" / cache_key / image_name).resolve()
    base = (RENDER_CACHE_ROOT / "diffs").resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target if target.exists() and target.is_file() else None
