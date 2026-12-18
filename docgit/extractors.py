"""Document text and structure extractors for DocGit.

Supports:
- Word / Rich Text: .docx, .odt, .rtf
- PDF: .pdf
- Spreadsheets: .xlsx, .xlsm, .ods, .csv, .tsv
- Presentations: .pptx, .odp
- Plain / Structured Text: .txt, .md, .markdown, .json, .yaml, .yml, .xml, .html, .htm, .rst, .ini, .toml
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET


SUPPORTED_EXTENSIONS: dict[str, str] = {
    # Word / Documents
    ".docx": "word",
    ".odt": "word",
    ".rtf": "word",
    # PDF
    ".pdf": "pdf",
    # Spreadsheets
    ".xlsx": "spreadsheet",
    ".xlsm": "spreadsheet",
    ".ods": "spreadsheet",
    ".csv": "spreadsheet",
    ".tsv": "spreadsheet",
    # Presentations
    ".pptx": "presentation",
    ".odp": "presentation",
    # Text / Markup
    ".txt": "text",
    ".md": "text",
    ".markdown": "text",
    ".json": "text",
    ".yaml": "text",
    ".yml": "text",
    ".xml": "text",
    ".html": "text",
    ".htm": "text",
    ".rst": "text",
    ".ini": "text",
    ".toml": "text",
    ".log": "text",
}


@dataclass
class DocumentSection:
    id: str
    title: str
    kind: str  # page | slide | sheet | heading | table | document
    start_line: int  # 1-based line index in ExtractedDocument.lines
    end_line: int  # 1-based inclusive
    lines: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "start_line": self.start_line,
            "end_line": self.end_line,
        }


@dataclass
class SheetData:
    name: str
    rows: list[list[str]]

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "rows": self.rows}


@dataclass
class ExtractedDocument:
    filename: str
    extension: str
    category: str
    lines: list[str]
    sections: list[DocumentSection] = field(default_factory=list)
    sheets: list[SheetData] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    is_binary_only: bool = False
    error: str | None = None
    line_targets: list[dict[str, Any] | None] | None = None

    def to_plain_text(self) -> str:
        return "\n".join(self.lines)


def get_file_category(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return SUPPORTED_EXTENSIONS.get(ext, "binary")


def is_supported_document(filename: str) -> bool:
    ext = Path(filename).suffix.lower()
    return ext in SUPPORTED_EXTENSIONS


def extract_document(data: bytes, filename: str) -> ExtractedDocument:
    """Extract normalized lines, sections, and optional spreadsheet grids from raw bytes."""
    ext = Path(filename).suffix.lower()
    category = SUPPORTED_EXTENSIONS.get(ext, "binary")
    base_meta: dict[str, Any] = {
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest()[:16],
    }

    if not data:
        return ExtractedDocument(
            filename=filename,
            extension=ext,
            category=category,
            lines=[],
            sections=[],
            sheets=[] if category == "spreadsheet" else None,
            metadata=base_meta,
        )

    try:
        if ext == ".docx":
            return _extract_docx(data, filename, ext, base_meta)
        if ext == ".pdf":
            return _extract_pdf(data, filename, ext, base_meta)
        if ext in (".xlsx", ".xlsm"):
            return _extract_xlsx(data, filename, ext, base_meta)
        if ext in (".csv", ".tsv"):
            return _extract_delimited(data, filename, ext, base_meta, "\t" if ext == ".tsv" else ",")
        if ext == ".pptx":
            return _extract_pptx(data, filename, ext, base_meta)
        if ext == ".odt":
            return _extract_odt(data, filename, ext, base_meta)
        if ext == ".ods":
            return _extract_ods(data, filename, ext, base_meta)
        if ext == ".odp":
            return _extract_odp(data, filename, ext, base_meta)
        if ext == ".rtf":
            return _extract_rtf(data, filename, ext, base_meta)
        if category == "text":
            return _extract_text(data, filename, ext, base_meta)
    except Exception as exc:
        return ExtractedDocument(
            filename=filename,
            extension=ext,
            category=category,
            lines=[f"[Extraction error for {filename}: {exc}]"],
            metadata=base_meta,
            error=str(exc),
        )

    # Check if unknown extension happens to be UTF-8 text
    if b"\x00" not in data[:4096]:
        try:
            text = data.decode("utf-8")
            lines = text.splitlines()
            return ExtractedDocument(
                filename=filename,
                extension=ext,
                category="text",
                lines=lines,
                sections=[
                    DocumentSection(
                        id="doc",
                        title=Path(filename).name,
                        kind="document",
                        start_line=1,
                        end_line=max(1, len(lines)),
                        lines=lines,
                    )
                ],
                metadata=base_meta,
            )
        except UnicodeDecodeError:
            pass

    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="binary",
        lines=[
            f"[Binary file: {filename}]",
            f"Size: {len(data):,} bytes",
            f"SHA-256: {base_meta['sha256']}",
        ],
        metadata=base_meta,
        is_binary_only=True,
    )


def extract_document_from_path(path: Path) -> ExtractedDocument:
    return extract_document(path.read_bytes(), path.name)


# ---------------------------------------------------------------------------
# Word (.docx)
# ---------------------------------------------------------------------------


def _iter_docx_block_items(doc: Any):
    """Yield paragraphs and tables in document body order."""
    from docx.document import Document as DocxDocument
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    parent_elm = doc.element.body if isinstance(doc, DocxDocument) else doc._element
    for child in parent_elm.iterchildren():
        if isinstance(child, CT_P):
            yield ("paragraph", Paragraph(child, doc))
        elif isinstance(child, CT_Tbl):
            yield ("table", Table(child, doc))


def _iter_docx_indexed_block_items(doc: Any):
    """Yield (body_child_index, kind, item) for paragraphs and tables in body order."""
    from docx.document import Document as DocxDocument
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    parent_elm = doc.element.body if isinstance(doc, DocxDocument) else doc._element
    for body_idx, child in enumerate(parent_elm.iterchildren()):
        if isinstance(child, CT_P):
            yield (body_idx, "paragraph", Paragraph(child, doc))
        elif isinstance(child, CT_Tbl):
            yield (body_idx, "table", Table(child, doc))


def _extract_docx(data: bytes, filename: str, ext: str, meta: dict[str, Any]) -> ExtractedDocument:
    from docx import Document

    doc = Document(io.BytesIO(data))
    props = doc.core_properties
    if props.title:
        meta["title"] = props.title
    if props.author:
        meta["author"] = props.author

    lines: list[str] = []
    line_targets: list[dict[str, Any] | None] = []
    sections: list[DocumentSection] = []
    current_section_title = "Document Start"
    current_section_start = 1
    current_section_lines: list[str] = []
    table_count = 0
    para_count = 0

    def flush_section(sec_idx: int):
        nonlocal current_section_lines
        if current_section_lines:
            sections.append(
                DocumentSection(
                    id=f"sec-{sec_idx}",
                    title=current_section_title,
                    kind="heading",
                    start_line=current_section_start,
                    end_line=len(lines),
                    lines=list(current_section_lines),
                )
            )
            current_section_lines = []

    for body_idx, kind, item in _iter_docx_indexed_block_items(doc):
        if kind == "paragraph":
            text = item.text.strip()
            if not text:
                continue
            para_count += 1
            style_name = (item.style.name or "").lower() if item.style else ""
            if style_name.startswith("heading") or style_name == "title":
                flush_section(len(sections) + 1)
                level = 1
                m = re.search(r"(\d+)", style_name)
                if m:
                    level = min(6, max(1, int(m.group(1))))
                prefix = "#" * level + " "
                formatted = f"{prefix}{text}"
                current_section_title = text
                current_section_start = len(lines) + 1
                lines.append(formatted)
                line_targets.append({"kind": "docx_block", "body_index": body_idx, "block_kind": "heading"})
                current_section_lines.append(formatted)
            elif "list" in style_name:
                formatted = f"- {text}"
                lines.append(formatted)
                line_targets.append({"kind": "docx_block", "body_index": body_idx, "block_kind": "paragraph"})
                current_section_lines.append(formatted)
            else:
                for subline in text.splitlines():
                    lines.append(subline)
                    line_targets.append({"kind": "docx_block", "body_index": body_idx, "block_kind": "paragraph"})
                    current_section_lines.append(subline)
        elif kind == "table":
            table_count += 1
            header_line = f"[Table {table_count}]"
            lines.append(header_line)
            line_targets.append({"kind": "docx_block", "body_index": body_idx, "block_kind": "table"})
            current_section_lines.append(header_line)
            for r_idx, row in enumerate(item.rows):
                cells = [" ".join(cell.text.split()) for cell in row.cells]
                row_line = "| " + " | ".join(cells) + " |"
                lines.append(row_line)
                line_targets.append({"kind": "docx_table_row", "body_index": body_idx, "row_index": r_idx})
                current_section_lines.append(row_line)

    flush_section(len(sections) + 1)
    meta["paragraphs"] = para_count
    meta["tables"] = table_count

    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="word",
        lines=lines,
        sections=sections,
        metadata=meta,
        line_targets=line_targets,
    )


# ---------------------------------------------------------------------------
# PDF (.pdf)
# ---------------------------------------------------------------------------


def _extract_pdf(data: bytes, filename: str, ext: str, meta: dict[str, Any]) -> ExtractedDocument:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    meta["pages"] = len(reader.pages)
    if reader.metadata:
        if reader.metadata.title:
            meta["title"] = str(reader.metadata.title)
        if reader.metadata.author:
            meta["author"] = str(reader.metadata.author)

    lines: list[str] = []
    sections: list[DocumentSection] = []

    for idx, page in enumerate(reader.pages, start=1):
        start_line = len(lines) + 1
        page_header = f"--- Page {idx} ---"
        page_lines = [page_header]
        raw_text = page.extract_text() or ""
        for raw_line in raw_text.splitlines():
            cleaned = raw_line.rstrip()
            if cleaned or (page_lines and page_lines[-1] != ""):
                page_lines.append(cleaned)
        if len(page_lines) == 1:
            page_lines.append("(No extractable text on this page)")
        lines.extend(page_lines)
        sections.append(
            DocumentSection(
                id=f"page-{idx}",
                title=f"Page {idx}",
                kind="page",
                start_line=start_line,
                end_line=len(lines),
                lines=page_lines,
            )
        )

    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="pdf",
        lines=lines,
        sections=sections,
        metadata=meta,
    )


# ---------------------------------------------------------------------------
# Excel (.xlsx / .xlsm)
# ---------------------------------------------------------------------------


def _format_cell_value(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return f"{val:.6g}"
    return str(val).replace("\r\n", " ").replace("\n", " ").strip()


def _trim_grid(rows: list[list[str]]) -> list[list[str]]:
    # Trim trailing empty rows
    while rows and all(c == "" for c in rows[-1]):
        rows.pop()
    if not rows:
        return []
    max_col = 0
    for row in rows:
        for idx in range(len(row) - 1, -1, -1):
            if row[idx] != "":
                max_col = max(max_col, idx + 1)
                break
    if max_col == 0:
        return []
    return [row[:max_col] + [""] * max(0, max_col - len(row)) for row in rows]


def _col_letter(col_idx: int) -> str:
    """0-based column index to Excel column letter (0 -> A, 26 -> AA)."""
    result = ""
    n = col_idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def _extract_xlsx(data: bytes, filename: str, ext: str, meta: dict[str, Any]) -> ExtractedDocument:
    import openpyxl

    wb_vals = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    wb_formulas = openpyxl.load_workbook(io.BytesIO(data), data_only=False, read_only=True)

    sheets: list[SheetData] = []
    lines: list[str] = []
    sections: list[DocumentSection] = []

    try:
        meta["sheets"] = len(wb_vals.sheetnames)
        for sheet_name in wb_vals.sheetnames:
            ws_v = wb_vals[sheet_name]
            ws_f = wb_formulas[sheet_name]

            v_rows = list(ws_v.iter_rows(values_only=True))
            f_rows = list(ws_f.iter_rows(values_only=True))

            max_r = max(len(v_rows), len(f_rows))
            grid: list[list[str]] = []
            for r in range(max_r):
                vr = v_rows[r] if r < len(v_rows) else ()
                fr = f_rows[r] if r < len(f_rows) else ()
                max_c = max(len(vr), len(fr))
                row_vals: list[str] = []
                for c in range(max_c):
                    v = vr[c] if c < len(vr) else None
                    f = fr[c] if c < len(fr) else None
                    # If cached value is missing for a formula, show formula
                    if v is None and isinstance(f, str) and f.startswith("="):
                        row_vals.append(f)
                    elif isinstance(f, str) and f.startswith("=") and v is not None:
                        row_vals.append(f"{_format_cell_value(v)} [{f}]")
                    else:
                        row_vals.append(_format_cell_value(v))
                grid.append(row_vals)

            grid = _trim_grid(grid)
            sheets.append(SheetData(name=sheet_name, rows=grid))

            start_line = len(lines) + 1
            sec_lines = [f"=== Sheet: {sheet_name} ==="]
            if not grid:
                sec_lines.append("(Empty sheet)")
            else:
                col_headers = ["Row"] + [_col_letter(i) for i in range(len(grid[0]))]
                sec_lines.append("| " + " | ".join(col_headers) + " |")
                for r_idx, row in enumerate(grid, start=1):
                    sec_lines.append(f"| {r_idx} | " + " | ".join(row) + " |")
            lines.extend(sec_lines)
            sections.append(
                DocumentSection(
                    id=f"sheet-{len(sections) + 1}",
                    title=sheet_name,
                    kind="sheet",
                    start_line=start_line,
                    end_line=len(lines),
                    lines=sec_lines,
                )
            )
    finally:
        wb_vals.close()
        wb_formulas.close()

    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="spreadsheet",
        lines=lines,
        sections=sections,
        sheets=sheets,
        metadata=meta,
    )


# ---------------------------------------------------------------------------
# CSV / TSV
# ---------------------------------------------------------------------------


def _extract_delimited(
    data: bytes, filename: str, ext: str, meta: dict[str, Any], delimiter: str
) -> ExtractedDocument:
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    raw_rows = [[cell.strip() for cell in row] for row in reader]
    grid = _trim_grid(raw_rows)
    sheet_name = Path(filename).stem
    sheets = [SheetData(name=sheet_name, rows=grid)]

    lines = [f"=== Sheet: {sheet_name} ==="]
    if grid:
        col_headers = ["Row"] + [_col_letter(i) for i in range(len(grid[0]))]
        lines.append("| " + " | ".join(col_headers) + " |")
        for r_idx, row in enumerate(grid, start=1):
            lines.append(f"| {r_idx} | " + " | ".join(row) + " |")
    else:
        lines.append("(Empty table)")

    meta["rows"] = len(grid)
    meta["columns"] = len(grid[0]) if grid else 0
    sections = [
        DocumentSection(
            id="sheet-1",
            title=sheet_name,
            kind="sheet",
            start_line=1,
            end_line=len(lines),
            lines=lines,
        )
    ]

    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="spreadsheet",
        lines=lines,
        sections=sections,
        sheets=sheets,
        metadata=meta,
    )


# ---------------------------------------------------------------------------
# PowerPoint (.pptx)
# ---------------------------------------------------------------------------


def _extract_pptx(data: bytes, filename: str, ext: str, meta: dict[str, Any]) -> ExtractedDocument:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    meta["slides"] = len(prs.slides)

    lines: list[str] = []
    line_targets: list[dict[str, Any] | None] = []
    sections: list[DocumentSection] = []

    for idx, slide in enumerate(prs.slides, start=1):
        start_line = len(lines) + 1
        title_text = ""
        has_title = bool(slide.shapes.title and slide.shapes.title.has_text_frame)
        if has_title:
            title_text = slide.shapes.title.text_frame.text.strip()
        sec_title = f"Slide {idx}: {title_text}" if title_text else f"Slide {idx}"
        sec_lines = [f"=== {sec_title} ==="]
        sec_targets: list[dict[str, Any] | None] = [
            {"kind": "pptx_item", "slide_index": idx - 1, "item_kind": "title"} if has_title else None
        ]

        for s_idx, shape in enumerate(slide.shapes):
            if shape.has_text_frame:
                for p_idx, p in enumerate(shape.text_frame.paragraphs):
                    t = p.text.strip()
                    if t and t != title_text:
                        sec_lines.append(t)
                        sec_targets.append(
                            {
                                "kind": "pptx_item",
                                "slide_index": idx - 1,
                                "item_kind": "shape_para",
                                "shape_index": s_idx,
                                "para_index": p_idx,
                            }
                        )
            if shape.has_table:
                sec_lines.append("[Slide Table]")
                sec_targets.append(None)
                for r_idx, row in enumerate(shape.table.rows):
                    cells = [" ".join(c.text.split()) for c in row.cells]
                    sec_lines.append("| " + " | ".join(cells) + " |")
                    sec_targets.append(
                        {
                            "kind": "pptx_item",
                            "slide_index": idx - 1,
                            "item_kind": "table_row",
                            "shape_index": s_idx,
                            "row_index": r_idx,
                        }
                    )

        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                sec_lines.append(f"[Speaker Notes] {notes}")
                sec_targets.append({"kind": "pptx_item", "slide_index": idx - 1, "item_kind": "notes"})

        lines.extend(sec_lines)
        line_targets.extend(sec_targets)
        sections.append(
            DocumentSection(
                id=f"slide-{idx}",
                title=sec_title,
                kind="slide",
                start_line=start_line,
                end_line=len(lines),
                lines=sec_lines,
            )
        )

    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="presentation",
        lines=lines,
        sections=sections,
        metadata=meta,
        line_targets=line_targets,
    )


# ---------------------------------------------------------------------------
# OpenDocument (.odt, .ods, .odp) via standard XML
# ---------------------------------------------------------------------------


def _odf_text(elem: ET.Element) -> str:
    return "".join(elem.itertext()).strip()


def _extract_odt(data: bytes, filename: str, ext: str, meta: dict[str, Any]) -> ExtractedDocument:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml_bytes = zf.read("content.xml")
    root = ET.fromstring(xml_bytes)
    lines: list[str] = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "h":
            txt = _odf_text(elem)
            if txt:
                lines.append(f"# {txt}")
        elif tag == "p":
            txt = _odf_text(elem)
            if txt:
                lines.append(txt)
    sections = [
        DocumentSection(
            id="doc",
            title=Path(filename).name,
            kind="document",
            start_line=1,
            end_line=max(1, len(lines)),
            lines=lines,
        )
    ]
    return ExtractedDocument(
        filename=filename, extension=ext, category="word", lines=lines, sections=sections, metadata=meta
    )


def _extract_ods(data: bytes, filename: str, ext: str, meta: dict[str, Any]) -> ExtractedDocument:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml_bytes = zf.read("content.xml")
    root = ET.fromstring(xml_bytes)
    sheets: list[SheetData] = []
    lines: list[str] = []
    sections: list[DocumentSection] = []

    ns_table = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    for table in root.iter(f"{ns_table}table"):
        name = table.attrib.get(f"{ns_table}name", f"Sheet{len(sheets) + 1}")
        grid: list[list[str]] = []
        for row_el in table.findall(f"{ns_table}table-row"):
            row_vals: list[str] = []
            for cell_el in row_el.findall(f"{ns_table}table-cell"):
                repeat = int(cell_el.attrib.get(f"{ns_table}number-columns-repeated", "1"))
                txt = _odf_text(cell_el)
                # Guard against huge empty trailing repeated cells
                if txt == "" and repeat > 50:
                    continue
                row_vals.extend([txt] * min(repeat, 100))
            grid.append(row_vals)
        grid = _trim_grid(grid)
        sheets.append(SheetData(name=name, rows=grid))
        start_line = len(lines) + 1
        sec_lines = [f"=== Sheet: {name} ==="]
        for r_idx, row in enumerate(grid, start=1):
            sec_lines.append(f"| {r_idx} | " + " | ".join(row) + " |")
        lines.extend(sec_lines)
        sections.append(
            DocumentSection(
                id=f"sheet-{len(sections) + 1}",
                title=name,
                kind="sheet",
                start_line=start_line,
                end_line=len(lines),
                lines=sec_lines,
            )
        )

    meta["sheets"] = len(sheets)
    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="spreadsheet",
        lines=lines,
        sections=sections,
        sheets=sheets,
        metadata=meta,
    )


def _extract_odp(data: bytes, filename: str, ext: str, meta: dict[str, Any]) -> ExtractedDocument:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml_bytes = zf.read("content.xml")
    root = ET.fromstring(xml_bytes)
    ns_draw = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
    lines: list[str] = []
    sections: list[DocumentSection] = []
    for idx, page in enumerate(root.iter(f"{ns_draw}page"), start=1):
        start_line = len(lines) + 1
        sec_lines = [f"=== Slide {idx} ==="]
        for elem in page.iter():
            if elem.tag.split("}")[-1] == "p":
                txt = _odf_text(elem)
                if txt:
                    sec_lines.append(txt)
        lines.extend(sec_lines)
        sections.append(
            DocumentSection(
                id=f"slide-{idx}",
                title=f"Slide {idx}",
                kind="slide",
                start_line=start_line,
                end_line=len(lines),
                lines=sec_lines,
            )
        )
    meta["slides"] = len(sections)
    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="presentation",
        lines=lines,
        sections=sections,
        metadata=meta,
    )


# ---------------------------------------------------------------------------
# RTF & Plain Text
# ---------------------------------------------------------------------------


def _extract_rtf(data: bytes, filename: str, ext: str, meta: dict[str, Any]) -> ExtractedDocument:
    raw = data.decode("latin-1", errors="replace")
    # Strip RTF destinations like fonttbl/colortbl
    cleaned = re.sub(r"\{\\\*[^{}]*\}", "", raw)
    cleaned = re.sub(r"\\par[d]?\b", "\n", cleaned)
    cleaned = re.sub(r"\\line\b", "\n", cleaned)
    cleaned = re.sub(r"\\tab\b", "\t", cleaned)
    cleaned = re.sub(r"\\'[0-9a-fA-F]{2}", lambda m: bytes.fromhex(m.group(0)[2:]).decode("latin-1"), cleaned)
    cleaned = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", cleaned)
    cleaned = cleaned.replace("{", "").replace("}", "")
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="word",
        lines=lines,
        sections=[
            DocumentSection(
                id="doc",
                title=Path(filename).name,
                kind="document",
                start_line=1,
                end_line=max(1, len(lines)),
                lines=lines,
            )
        ],
        metadata=meta,
    )


def _extract_text(data: bytes, filename: str, ext: str, meta: dict[str, Any]) -> ExtractedDocument:
    text = data.decode("utf-8-sig", errors="replace")
    if ext == ".json":
        try:
            parsed = json.loads(text)
            text = json.dumps(parsed, indent=2, ensure_ascii=False)
        except Exception:
            pass
    lines = text.splitlines()
    sections: list[DocumentSection] = []
    if ext in (".md", ".markdown"):
        cur_title = "Introduction"
        cur_start = 1
        cur_lines: list[str] = []
        for idx, line in enumerate(lines, start=1):
            if re.match(r"^#{1,6}\s+", line):
                if cur_lines:
                    sections.append(
                        DocumentSection(
                            id=f"sec-{len(sections) + 1}",
                            title=cur_title,
                            kind="heading",
                            start_line=cur_start,
                            end_line=idx - 1,
                            lines=cur_lines,
                        )
                    )
                cur_title = re.sub(r"^#{1,6}\s+", "", line).strip()
                cur_start = idx
                cur_lines = [line]
            else:
                cur_lines.append(line)
        if cur_lines:
            sections.append(
                DocumentSection(
                    id=f"sec-{len(sections) + 1}",
                    title=cur_title,
                    kind="heading",
                    start_line=cur_start,
                    end_line=len(lines),
                    lines=cur_lines,
                )
            )
    if not sections:
        sections.append(
            DocumentSection(
                id="doc",
                title=Path(filename).name,
                kind="document",
                start_line=1,
                end_line=max(1, len(lines)),
                lines=lines,
            )
        )
    meta["lines"] = len(lines)
    return ExtractedDocument(
        filename=filename,
        extension=ext,
        category="text",
        lines=lines,
        sections=sections,
        metadata=meta,
    )
