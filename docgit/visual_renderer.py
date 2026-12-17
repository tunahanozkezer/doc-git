"""Full-fidelity visual document renderer & pixel/region diff engine for DocGit.

Preserves original document formatting (tables, pictures, charts, fonts, colors, page layout)
by rendering documents to PDF pages and PNGs via:
1. PyMuPDF (`fitz`) directly for `.pdf`
2. LibreOffice headless (`soffice --headless --convert-to pdf`) for `.docx`, `.xlsx`, `.pptx`, `.odt`, `.ods`, `.odp`, `.rtf`
3. Microsoft Office headless COM export (Windows fallback when Word/Excel/PowerPoint is installed)

Generates:
- Clean Base & Compare full-fidelity page renders (for Side-by-Side & Interactive Wipe Slider)
- Annotated Base (rose highlights) & Compare (emerald highlights) pages with changed-region bounding boxes
- In-Line Visual Redline Overlay pages (unchanged content intact, removals in crimson, additions in emerald)
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw


RENDER_CACHE_ROOT = Path(tempfile.gettempdir()) / "docgit-render-cache"
_OFFICE_COM_LOCK = threading.Lock()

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
        Path(r"C:\Program Files\Microsoft Office\root\Office15"),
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
        proc = subprocess.run(cmd, capture_output=True, timeout=90)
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


def _convert_via_ms_office(input_path: Path, out_pdf: Path, kind: str) -> Path:
    in_str = _ps_escape(input_path)
    out_str = _ps_escape(out_pdf)

    if kind == "word":
        script = f"""
$ErrorActionPreference = 'Stop'
$word = $null
$doc = $null
try {{
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $doc = $word.Documents.Open('{in_str}', $false, $true)
    $doc.ExportAsFixedFormat('{out_str}', 17)
}} finally {{
    if ($doc -ne $null) {{ $doc.Close($false) | Out-Null }}
    if ($word -ne $null) {{ $word.Quit() | Out-Null }}
}}
"""
    elif kind == "excel":
        script = f"""
$ErrorActionPreference = 'Stop'
$excel = $null
$wb = $null
try {{
    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $wb = $excel.Workbooks.Open('{in_str}', 0, $true)
    foreach ($ws in $wb.Worksheets) {{
        $ws.PageSetup.Zoom = $false
        $ws.PageSetup.FitToPagesWide = 1
        $ws.PageSetup.FitToPagesTall = $false
        if ($ws.UsedRange.Columns.Count -gt 4) {{
            $ws.PageSetup.Orientation = 2
        }}
    }}
    $wb.ExportAsFixedFormat(0, '{out_str}')
}} finally {{
    if ($wb -ne $null) {{ $wb.Close($false) | Out-Null }}
    if ($excel -ne $null) {{ $excel.Quit() | Out-Null }}
}}
"""
    elif kind == "powerpoint":
        script = f"""
$ErrorActionPreference = 'Stop'
$ppt = $null
$pres = $null
try {{
    $ppt = New-Object -ComObject PowerPoint.Application
    $pres = $ppt.Presentations.Open('{in_str}', -1, 0, 0)
    $pres.SaveAs('{out_str}', 32)
}} finally {{
    if ($pres -ne $null) {{ $pres.Close() | Out-Null }}
    if ($ppt -ne $null) {{ $ppt.Quit() | Out-Null }}
}}
"""
    else:
        raise RuntimeError(f"Unsupported MS Office kind: {kind}")

    with _OFFICE_COM_LOCK:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=90,
        )
    if proc.returncode != 0 or not out_pdf.exists():
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Microsoft Office ({kind}) PDF export failed: {err}")
    return out_pdf


def convert_to_pdf_bytes(data: bytes, filename: str) -> tuple[bytes | None, str | None, str | None]:
    """Convert raw document bytes to PDF bytes.

    Returns (pdf_bytes, engine_used, error_message).
    """
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return data, "pymupdf", None

    if ext not in OFFICE_PDF_EXTENSIONS:
        return None, None, f"Visual PDF rendering is not applicable for {ext or 'this'} files."

    content_sha = hashlib.sha256(data).hexdigest()
    pdf_cache_dir = RENDER_CACHE_ROOT / "pdfs"
    pdf_cache_dir.mkdir(parents=True, exist_ok=True)
    cached_pdf = pdf_cache_dir / f"{content_sha}.pdf"
    cached_engine = pdf_cache_dir / f"{content_sha}.engine"
    if cached_pdf.exists() and cached_pdf.stat().st_size > 0:
        eng = cached_engine.read_text(encoding="utf-8").strip() if cached_engine.exists() else "cached"
        return cached_pdf.read_bytes(), eng, None

    lo = find_libreoffice()
    mso = find_ms_office()
    errors: list[str] = []

    with tempfile.TemporaryDirectory(prefix="docgit-render-") as tmp:
        tmp_dir = Path(tmp)
        safe_input = tmp_dir / f"document{ext}"
        safe_input.write_bytes(data)

        if lo:
            try:
                out_dir = tmp_dir / "lo_out"
                out_dir.mkdir()
                pdf_path = _convert_via_libreoffice(safe_input, out_dir, lo)
                pdf_bytes = pdf_path.read_bytes()
                cached_pdf.write_bytes(pdf_bytes)
                cached_engine.write_text("libreoffice", encoding="utf-8")
                return pdf_bytes, "libreoffice", None
            except Exception as exc:
                errors.append(str(exc))

        ms_kind = _ms_office_kind_for_ext(ext)
        if ms_kind and mso.get(ms_kind):
            try:
                out_pdf = tmp_dir / "mso_out.pdf"
                pdf_path = _convert_via_ms_office(safe_input, out_pdf, ms_kind)
                pdf_bytes = pdf_path.read_bytes()
                cached_pdf.write_bytes(pdf_bytes)
                cached_engine.write_text(f"ms_office ({ms_kind})", encoding="utf-8")
                return pdf_bytes, f"ms_office ({ms_kind})", None
            except Exception as exc:
                errors.append(str(exc))

    if not lo and not any(mso.values()):
        return (
            None,
            None,
            "Install LibreOffice (soffice) to render exact PDF pages for Office documents. "
            "Falling back to Formatted HTML / Sheet Grid view.",
        )

    return None, None, "; ".join(errors) or "Unable to convert document to PDF."


def render_pdf_pages(pdf_bytes: bytes, dpi: int = 140) -> list[Image.Image]:
    """Render each page of a PDF to a Pillow RGB Image using PyMuPDF."""
    import pymupdf

    images: list[Image.Image] = []
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        zoom = dpi / 72.0
        matrix = pymupdf.Matrix(zoom, zoom)
        for page in doc:
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            images.append(img)
    finally:
        doc.close()
    return images


def _pad_to_size(img: Image.Image | None, width: int, height: int) -> Image.Image:
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    if img is not None:
        canvas.paste(img, (0, 0))
    return canvas


def _detect_changed_regions(
    base_img: Image.Image,
    comp_img: Image.Image,
    cell_size: int = 20,
    pixel_threshold: int = 20,
) -> tuple[list[tuple[int, int, int, int]], float]:
    """Detect bounding boxes of visually changed areas between two same-sized RGB pages."""
    diff = ImageChops.difference(base_img, comp_img).convert("L")
    # Binary mask of pixels differing by more than threshold
    mask = diff.point(lambda p: 255 if p > pixel_threshold else 0)
    w, h = mask.size
    hist = mask.histogram()
    changed_pixels = hist[255] if len(hist) > 255 else 0
    changed_pct = (changed_pixels / max(1, w * h)) * 100.0
    if changed_pixels == 0:
        return [], 0.0

    # Downsample mask into grid cells to quickly cluster nearby changed regions
    gw = max(1, (w + cell_size - 1) // cell_size)
    gh = max(1, (h + cell_size - 1) // cell_size)
    # Use BOX / MAX pooling via crop or resize
    # Pillow's resize with BILINEAR/BOX averages pixels -> any cell > 0 has changes!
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

    # Fast channel-wise composite using Pillow point/composite ops (no Python pixel loops!)
    # For changed pixels:
    #   Base darker than Compare (removed ink/element) -> strong R, low G/B
    #   Compare darker than Base (added ink/element)   -> strong G, low R/B
    #   Color shift / image edit                       -> blend with green/red channels
    removed_strength = ImageChops.subtract(c_gray, b_gray)  # high where Base had darker content
    added_strength = ImageChops.subtract(b_gray, c_gray)    # high where Compare has darker content

    # Tint removed pixels rose-red on white background
    # R stays high (235), G and B drop with removed_strength
    inv_rem = ImageChops.invert(removed_strength)
    inv_add = ImageChops.invert(added_strength)

    # Build redline RGB image for changed areas:
    # Start from lightened compare image, then blend rose for removals and emerald for additions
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

    # Combine removed and added layers cleanly via multiply on white
    diff_composite = ImageChops.multiply(removed_layer, added_layer)
    # Also softly tint where colors changed even if luminance was similar (e.g., colored image/table fill change)
    color_edit_blend = Image.blend(comp_img, diff_composite, 0.72)

    # Softly fade unchanged background slightly (12% toward white) so red/green changes stand out clearly
    soft_unchanged = Image.blend(comp_img, white, 0.12)
    result = Image.composite(color_edit_blend, soft_unchanged, changed_mask)
    return result


def compute_visual_diff(
    base_bytes: bytes | None,
    compare_bytes: bytes | None,
    filename: str,
    base_label: str = "Base",
    compare_label: str = "Compare",
    dpi: int = 140,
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

    base_sha = hashlib.sha256(base_bytes).hexdigest()[:16] if base_bytes is not None else "empty"
    comp_sha = hashlib.sha256(compare_bytes).hexdigest()[:16] if compare_bytes is not None else "empty"
    ext = Path(filename).suffix.lower()
    cache_key = hashlib.sha256(f"{base_sha}:{comp_sha}:{ext}:{dpi}:v1".encode()).hexdigest()[:24]
    diff_dir = RENDER_CACHE_ROOT / "diffs" / cache_key

    manifest_path = diff_dir / "manifest.json"
    if manifest_path.exists():
        import json

        cached = json.loads(manifest_path.read_text(encoding="utf-8"))
        cached["base_label"] = base_label
        cached["compare_label"] = compare_label
        cached["engines"] = engines
        return cached

    base_pdf, base_eng, base_err = (
        convert_to_pdf_bytes(base_bytes, filename) if base_bytes is not None else (None, None, None)
    )
    comp_pdf, comp_eng, comp_err = (
        convert_to_pdf_bytes(compare_bytes, filename) if compare_bytes is not None else (None, None, None)
    )

    if base_pdf is None and comp_pdf is None:
        return {
            "available": False,
            "reason": comp_err or base_err or "Visual page rendering unavailable for this file type.",
            "engines": engines,
            "pages": [],
        }

    base_pages = render_pdf_pages(base_pdf, dpi=dpi) if base_pdf is not None else []
    comp_pages = render_pdf_pages(comp_pdf, dpi=dpi) if comp_pdf is not None else []

    diff_dir.mkdir(parents=True, exist_ok=True)
    total_pages = max(len(base_pages), len(comp_pages))
    pages_meta: list[dict[str, Any]] = []
    changed_pages = 0

    for idx in range(total_pages):
        page_num = idx + 1
        b_img = base_pages[idx] if idx < len(base_pages) else None
        c_img = comp_pages[idx] if idx < len(comp_pages) else None

        w = max(b_img.width if b_img else 0, c_img.width if c_img else 0, 1)
        h = max(b_img.height if b_img else 0, c_img.height if c_img else 0, 1)
        b_norm = _pad_to_size(b_img, w, h)
        c_norm = _pad_to_size(c_img, w, h)

        if b_img is None:
            status = "added"
            boxes = [(8, 8, w - 9, h - 9)]
            changed_pct = 100.0
        elif c_img is None:
            status = "deleted"
            boxes = [(8, 8, w - 9, h - 9)]
            changed_pct = 100.0
        else:
            boxes, changed_pct = _detect_changed_regions(b_norm, c_norm)
            status = "modified" if boxes else "equal"

        if status != "equal":
            changed_pages += 1

        b_clean_name = f"p{page_num}_base.png"
        c_clean_name = f"p{page_num}_compare.png"
        b_diff_name = f"p{page_num}_base_diff.png"
        c_diff_name = f"p{page_num}_compare_diff.png"
        overlay_name = f"p{page_num}_overlay.png"

        b_norm.save(diff_dir / b_clean_name, format="PNG", optimize=True)
        c_norm.save(diff_dir / c_clean_name, format="PNG", optimize=True)

        if boxes:
            b_annot = _draw_highlight_boxes(b_norm, boxes, (244, 63, 94, 48), (225, 29, 72, 210))
            c_annot = _draw_highlight_boxes(c_norm, boxes, (16, 185, 129, 48), (5, 150, 105, 210))
            overlay_img = _build_inline_redline_overlay(b_norm, c_norm)
            overlay_img = _draw_highlight_boxes(overlay_img, boxes, (0, 0, 0, 0), (245, 158, 11, 140))
        else:
            b_annot = b_norm
            c_annot = c_norm
            overlay_img = c_norm

        b_annot.save(diff_dir / b_diff_name, format="PNG", optimize=True)
        c_annot.save(diff_dir / c_diff_name, format="PNG", optimize=True)
        overlay_img.save(diff_dir / overlay_name, format="PNG", optimize=True)

        base_url = f"/api/visual/image/{cache_key}"
        pages_meta.append(
            {
                "page": page_num,
                "status": status,
                "has_changes": status != "equal",
                "changed_percent": changed_pct,
                "region_count": len(boxes),
                "width": w,
                "height": h,
                "base_exists": b_img is not None,
                "compare_exists": c_img is not None,
                "urls": {
                    "base_clean": f"{base_url}/{b_clean_name}",
                    "compare_clean": f"{base_url}/{c_clean_name}",
                    "base_diff": f"{base_url}/{b_diff_name}",
                    "compare_diff": f"{base_url}/{c_diff_name}",
                    "inline_overlay": f"{base_url}/{overlay_name}",
                },
            }
        )

    payload = {
        "available": True,
        "cache_key": cache_key,
        "filename": filename,
        "engine": comp_eng or base_eng or "pymupdf",
        "engines": engines,
        "base_label": base_label,
        "compare_label": compare_label,
        "base_page_count": len(base_pages),
        "compare_page_count": len(comp_pages),
        "total_pages": total_pages,
        "changed_pages": changed_pages,
        "pages": pages_meta,
    }

    import json

    manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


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
