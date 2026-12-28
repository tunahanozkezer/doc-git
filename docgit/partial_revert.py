"""Granular partial revert engine for editable documents.

Allows rolling back individual changes in a working-tree document to match a base
Git revision while leaving all other edits in the file intact:
- Excel (.xlsx, .xlsm): individual cell or entire row (preserving styles & formulas)
- Delimited spreadsheets (.csv, .tsv): individual cell or entire row
- Word (.docx): individual paragraph, heading, embedded image, table, table row, or table cell
  (via OOXML element cloning with relationship preservation)
- PowerPoint (.pptx): slide title, text paragraph, table row, or speaker notes
- PDF (.pdf): individual page or changed visual region (via PyMuPDF redaction + vector region stamp)
- Plain / structured text (.md, .txt, .json, .yaml, .yml, .xml, .html, .rst, .ini, .toml, .log):
  individual line or diff hunk (preserving line endings & BOM)
- Batch targets: atomically revert multiple visual/document targets in safe index order
"""

from __future__ import annotations

import copy
import csv
import difflib
import io
import json
import re
from pathlib import Path
from typing import Any

from docgit.extractors import SUPPORTED_EXTENSIONS

_WORD_TOKEN_RE = re.compile(r"\w+|[^\w\s]+|\s+", re.UNICODE)


EMBED_ATTR = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
LINK_ATTR = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}link"
REL_ID_ATTR = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
IMAGE_RELTYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"

PARTIAL_REVERT_EXTENSIONS = {
    ".xlsx",
    ".xlsm",
    ".csv",
    ".tsv",
    ".docx",
    ".pptx",
    ".pdf",
    *{ext for ext, cat in SUPPORTED_EXTENSIONS.items() if cat == "text"},
}


class PartialRevertError(ValueError):
    """Raised when a granular revert cannot be applied."""


def supports_partial_revert(filename: str) -> bool:
    ext = Path(filename).suffix.lower()
    return ext in PARTIAL_REVERT_EXTENSIONS


def documents_semantically_equal(
    a: bytes | None,
    b: bytes | None,
    filename: str,
) -> bool:
    """Return True if two versions of ``filename`` have identical document content.

    Used after partial stage / unstage / revert so re-serialized Office ZIP archives
    (.docx/.xlsx/.pptx) or PDFs whose content now matches HEAD or WORKING don't remain
    phantom-modified solely due to ZIP timestamps or serializer metadata.
    """
    if a == b:
        return True
    if a is None or b is None:
        return False

    ext = Path(filename).suffix.lower()
    if ext not in (".docx", ".xlsx", ".xlsm", ".pptx", ".pdf"):
        return False

    try:
        from docgit.diff_engine import diff_raw_bytes

        diff = diff_raw_bytes(a, b, filename)
        if not diff.get("is_identical"):
            return False

        if ext == ".docx":
            from docgit.rich_html import compute_rich_html_diff

            rich = compute_rich_html_diff(a, b, filename)
            if rich.get("available"):
                if any(blk.get("status") != "equal" for blk in rich.get("blocks", [])):
                    return False
            return True

        if ext == ".pdf":
            import pymupdf

            doc_a = pymupdf.open(stream=a, filetype="pdf")
            doc_b = pymupdf.open(stream=b, filetype="pdf")
            try:
                if len(doc_a) != len(doc_b):
                    return False
                mat = pymupdf.Matrix(1.0, 1.0)  # fast 72 DPI check
                for idx in range(len(doc_a)):
                    pa = doc_a[idx].get_pixmap(matrix=mat, alpha=False)
                    pb = doc_b[idx].get_pixmap(matrix=mat, alpha=False)
                    if pa.width != pb.width or pa.height != pb.height or pa.samples != pb.samples:
                        return False
            finally:
                doc_a.close()
                doc_b.close()
            return True

        return True
    except Exception:
        return False


def revert_document_change(
    base_bytes: bytes | None,
    working_bytes: bytes | None,
    filename: str,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    """Apply a targeted partial revert to ``working_bytes`` using ``base_bytes``.

    Returns ``(updated_working_bytes, human_readable_summary)``.
    """
    if working_bytes is None:
        raise PartialRevertError(
            f"'{filename}' does not exist in the working tree. Use Restore Base to recover the whole file."
        )

    ext = Path(filename).suffix.lower()
    kind = str(target.get("kind") or "")

    if kind == "batch":
        return _revert_batch(base_bytes, working_bytes, filename, target)

    if kind in ("pdf_page", "pdf_region"):
        if ext != ".pdf":
            raise PartialRevertError(f"PDF visual revert is only supported for .pdf files (got '{ext}').")
        return _revert_pdf(base_bytes, working_bytes, target)

    if kind in ("sheet_cell", "sheet_row"):
        if ext in (".xlsx", ".xlsm"):
            return _revert_xlsx(base_bytes, working_bytes, ext, target)
        if ext in (".csv", ".tsv"):
            return _revert_delimited(base_bytes, working_bytes, "\t" if ext == ".tsv" else ",", target)
        raise PartialRevertError(f"Cell/row revert is not supported for '{ext}' files.")

    if kind in ("docx_block", "docx_table_cell", "docx_table_row", "docx_word"):
        if ext != ".docx":
            raise PartialRevertError(f"Word block revert is only supported for .docx files (got '{ext}').")
        if kind == "docx_word":
            return _apply_docx_word(base_bytes, working_bytes, target, direction="to_base")
        return _revert_docx(base_bytes, working_bytes, target)

    if kind == "pptx_item":
        if ext != ".pptx":
            raise PartialRevertError(f"Slide revert is only supported for .pptx files (got '{ext}').")
        return _revert_pptx(base_bytes, working_bytes, target)

    if kind in ("text_line", "text_hunk", "text_word"):
        if ext not in PARTIAL_REVERT_EXTENSIONS or ext in (".xlsx", ".xlsm", ".docx", ".pptx", ".pdf"):
            # Allow generic UTF-8 text files if not binary
            if b"\x00" in working_bytes[:4096]:
                raise PartialRevertError(f"Line/word revert is not supported for binary file '{filename}'.")
        if kind == "text_word":
            return _apply_text_word(base_bytes, working_bytes, ext, target, direction="to_base")
        return _revert_text(base_bytes, working_bytes, ext, target)

    raise PartialRevertError(f"Unsupported revert target kind: '{kind}'.")


# ---------------------------------------------------------------------------
# Excel (.xlsx / .xlsm)
# ---------------------------------------------------------------------------


def _copy_xlsx_cell(base_ws: Any | None, comp_ws: Any, row: int, col_idx: int) -> None:
    comp_cell = comp_ws.cell(row=row, column=col_idx)
    if base_ws is not None and row <= (base_ws.max_row or 0) and col_idx <= (base_ws.max_column or 0):
        base_cell = base_ws.cell(row=row, column=col_idx)
        comp_cell.value = base_cell.value
        if base_cell.has_style:
            comp_cell.number_format = base_cell.number_format
            if base_cell.font is not None:
                comp_cell.font = copy.copy(base_cell.font)
            if base_cell.fill is not None:
                comp_cell.fill = copy.copy(base_cell.fill)
            if base_cell.border is not None:
                comp_cell.border = copy.copy(base_cell.border)
            if base_cell.alignment is not None:
                comp_cell.alignment = copy.copy(base_cell.alignment)
    else:
        comp_cell.value = None


def _revert_xlsx(
    base_bytes: bytes | None,
    working_bytes: bytes,
    ext: str,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    import openpyxl
    from openpyxl.utils import column_index_from_string

    kind = target["kind"]
    sheet_name = target.get("sheet")
    row = int(target.get("row", 0))
    if not sheet_name or row < 1:
        raise PartialRevertError("Sheet name and 1-based row number are required.")

    keep_vba = ext == ".xlsm"
    work_wb = openpyxl.load_workbook(io.BytesIO(working_bytes), data_only=False, keep_vba=keep_vba)
    base_wb = (
        openpyxl.load_workbook(io.BytesIO(base_bytes), data_only=False)
        if base_bytes is not None
        else None
    )

    try:
        base_ws = base_wb[sheet_name] if (base_wb is not None and sheet_name in base_wb.sheetnames) else None
        if sheet_name not in work_wb.sheetnames:
            if base_ws is not None:
                comp_ws = work_wb.create_sheet(title=sheet_name)
            else:
                raise PartialRevertError(f"Sheet '{sheet_name}' not found in workbook.")
        else:
            comp_ws = work_wb[sheet_name]

        if kind == "sheet_cell":
            col_letter = str(target.get("col") or "").strip().upper()
            if not col_letter:
                raise PartialRevertError("Column letter is required for cell revert.")
            col_idx = column_index_from_string(col_letter)
            _copy_xlsx_cell(base_ws, comp_ws, row, col_idx)
            summary = f"Reverted cell {col_letter}{row} in '{sheet_name}'"
        else:
            max_col = max(comp_ws.max_column or 0, (base_ws.max_column or 0) if base_ws is not None else 0)
            for c_idx in range(1, max_col + 1):
                _copy_xlsx_cell(base_ws, comp_ws, row, c_idx)
            summary = f"Reverted row {row} in '{sheet_name}'"

        out = io.BytesIO()
        work_wb.save(out)
        return out.getvalue(), summary
    finally:
        work_wb.close()
        if base_wb is not None:
            base_wb.close()


# ---------------------------------------------------------------------------
# Delimited spreadsheets (.csv / .tsv)
# ---------------------------------------------------------------------------


def _revert_delimited(
    base_bytes: bytes | None,
    working_bytes: bytes,
    delimiter: str,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    from openpyxl.utils import column_index_from_string

    kind = target["kind"]
    row = int(target.get("row", 0))
    if row < 1:
        raise PartialRevertError("1-based row number is required.")

    has_bom = working_bytes.startswith(b"\xef\xbb\xbf")
    newline = "\r\n" if b"\r\n" in working_bytes else "\n"

    work_text = working_bytes.decode("utf-8-sig", errors="replace")
    work_rows = [list(r) for r in csv.reader(io.StringIO(work_text), delimiter=delimiter)]

    base_rows: list[list[str]] = []
    if base_bytes is not None:
        base_text = base_bytes.decode("utf-8-sig", errors="replace")
        base_rows = [list(r) for r in csv.reader(io.StringIO(base_text), delimiter=delimiter)]

    r_idx = row - 1
    if kind == "sheet_cell":
        col_letter = str(target.get("col") or "").strip().upper()
        if not col_letter:
            raise PartialRevertError("Column letter is required for cell revert.")
        c_idx = column_index_from_string(col_letter) - 1
        base_val = base_rows[r_idx][c_idx] if (r_idx < len(base_rows) and c_idx < len(base_rows[r_idx])) else ""
        while len(work_rows) <= r_idx:
            work_rows.append([])
        while len(work_rows[r_idx]) <= c_idx:
            work_rows[r_idx].append("")
        work_rows[r_idx][c_idx] = base_val
        summary = f"Reverted cell {col_letter}{row}"
    else:
        if r_idx < len(base_rows):
            while len(work_rows) <= r_idx:
                work_rows.append([])
            work_rows[r_idx] = list(base_rows[r_idx])
        elif r_idx < len(work_rows):
            work_rows[r_idx] = [""] * len(work_rows[r_idx])
        summary = f"Reverted row {row}"

    # Trim trailing completely empty rows that were beyond base
    while len(work_rows) > len(base_rows) and work_rows and all(c == "" for c in work_rows[-1]):
        work_rows.pop()

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator=newline)
    writer.writerows(work_rows)
    encoded = buf.getvalue().encode("utf-8")
    if has_bom:
        encoded = b"\xef\xbb\xbf" + encoded
    return encoded, summary


# ---------------------------------------------------------------------------
# Word (.docx)
# ---------------------------------------------------------------------------


def _clone_docx_element_with_rels(base_doc: Any, comp_doc: Any, base_el: Any) -> Any:
    """Deep-copy an OOXML element from ``base_doc`` and migrate any image/link relationships."""
    cloned = copy.deepcopy(base_el)
    rid_map: dict[str, str] = {}
    base_rels = base_doc.part.rels

    for elem in cloned.iter():
        for attr in (EMBED_ATTR, LINK_ATTR, REL_ID_ATTR):
            old_rid = elem.attrib.get(attr)
            if not old_rid or old_rid not in base_rels:
                continue
            if old_rid in rid_map:
                elem.attrib[attr] = rid_map[old_rid]
                continue
            rel = base_rels[old_rid]
            new_rid: str | None = None
            try:
                if rel.is_external:
                    new_rid = comp_doc.part.relate_to(rel.target_ref, rel.reltype, is_external=True)
                elif rel.reltype == IMAGE_RELTYPE:
                    new_rid, _ = comp_doc.part.get_or_add_image(io.BytesIO(rel.target_part.blob))
            except Exception:
                new_rid = None
            if new_rid:
                rid_map[old_rid] = new_rid
                elem.attrib[attr] = new_rid

    return cloned


def _insert_docx_body_element(comp_body: Any, element: Any, insert_before_index: int | None) -> None:
    children = list(comp_body.iterchildren())
    if insert_before_index is not None and 0 <= insert_before_index < len(children):
        comp_body.insert(insert_before_index, element)
        return
    # Always keep <w:sectPr> as the final child of <w:body>
    sect_pr_tag = f"{W_NS}sectPr"
    for idx, child in enumerate(children):
        if child.tag == sect_pr_tag:
            comp_body.insert(idx, element)
            return
    comp_body.append(element)


XML_SPACE_ATTR = "{http://www.w3.org/XML/1998/namespace}space"


def _patch_docx_paragraph_ranges(
    p_el: Any,
    para_obj: Any,
    replacements: list[tuple[int, int, str]],
    rebuilt_full_text: str,
) -> None:
    """Apply character-range replacements in ``p_el`` while preserving per-run formatting."""
    raw_text = para_obj.text
    lead_ws = len(raw_text) - len(raw_text.lstrip())
    t_elems = list(p_el.iter(f"{W_NS}t"))
    concat_t = "".join(t.text or "" for t in t_elems)

    if t_elems and concat_t == raw_text:
        for c_start, c_end, rep_text in sorted(replacements, key=lambda item: item[0], reverse=True):
            start = lead_ws + c_start
            end = lead_ws + c_end

            spans: list[tuple[Any, int, int]] = []
            pos = 0
            for t_el in t_elems:
                txt = t_el.text or ""
                spans.append((t_el, pos, pos + len(txt)))
                pos += len(txt)

            if start == end:
                # Pure insertion
                target_span = None
                for sp in spans:
                    if sp[1] <= start <= sp[2]:
                        target_span = sp
                        break
                if target_span is None:
                    target_span = spans[-1]
                t_el, t_start, _t_end = target_span
                txt = t_el.text or ""
                local = max(0, min(len(txt), start - t_start))
                t_el.text = txt[:local] + rep_text + txt[local:]
                t_el.set(XML_SPACE_ATTR, "preserve")
            else:
                overlapping = [sp for sp in spans if sp[2] > start and sp[1] < end]
                if not overlapping:
                    continue
                for idx_ov, (t_el, t_start, _t_end) in enumerate(overlapping):
                    txt = t_el.text or ""
                    local_s = max(0, start - t_start)
                    local_e = min(len(txt), end - t_start)
                    if idx_ov == 0:
                        t_el.text = txt[:local_s] + rep_text + txt[local_e:]
                    else:
                        t_el.text = txt[:local_s] + txt[local_e:]
                    t_el.set(XML_SPACE_ATTR, "preserve")
        return

    # Fallback when paragraph contains <w:tab/> or <w:br/> elements
    lead_str = raw_text[:lead_ws]
    trail_len = len(raw_text) - len(raw_text.rstrip())
    trail_str = raw_text[len(raw_text) - trail_len :] if trail_len > 0 else ""
    final_text = lead_str + rebuilt_full_text + trail_str
    if para_obj.runs:
        para_obj.runs[0].text = final_text
        for extra in para_obj.runs[1:]:
            extra.text = ""
    else:
        para_obj.text = final_text


def _apply_docx_word(
    base_bytes: bytes | None,
    compare_bytes: bytes | None,
    target: dict[str, Any],
    direction: str = "to_base",
) -> tuple[bytes, str]:
    """Apply or revert specific word-diff opcodes inside a modified .docx paragraph/heading."""
    from docx import Document
    from docx.oxml.text.paragraph import CT_P
    from docx.text.paragraph import Paragraph

    if base_bytes is None or compare_bytes is None:
        raise PartialRevertError("Both base and compare .docx versions are required for word-level changes.")

    base_idx = target.get("base_body_index")
    comp_idx = target.get("compare_body_index")
    if base_idx is None or comp_idx is None:
        raise PartialRevertError("Both base_body_index and compare_body_index are required for docx_word.")

    raw_ops = target.get("op_indices")
    if isinstance(raw_ops, list) and raw_ops:
        selected_ops = {int(x) for x in raw_ops}
    elif target.get("op_index") is not None:
        selected_ops = {int(target["op_index"])}
    else:
        raise PartialRevertError("op_index or op_indices is required for docx_word.")

    base_doc = Document(io.BytesIO(base_bytes))
    comp_doc = Document(io.BytesIO(compare_bytes))
    base_children = list(base_doc.element.body.iterchildren())
    comp_children = list(comp_doc.element.body.iterchildren())

    b_i = int(base_idx)
    c_i = int(comp_idx)
    if (
        not (0 <= b_i < len(base_children))
        or not (0 <= c_i < len(comp_children))
        or not isinstance(base_children[b_i], CT_P)
        or not isinstance(comp_children[c_i], CT_P)
    ):
        raise PartialRevertError("Target Word paragraph not found — please refresh and try again.")

    base_p = Paragraph(base_children[b_i], base_doc)
    comp_p = Paragraph(comp_children[c_i], comp_doc)
    old_text = base_p.text.strip()
    new_text = comp_p.text.strip()

    old_tokens = _WORD_TOKEN_RE.findall(old_text)
    new_tokens = _WORD_TOKEN_RE.findall(new_text)
    opcodes = difflib.SequenceMatcher(None, old_tokens, new_tokens, autojunk=False).get_opcodes()

    valid_ops = [op_i for op_i in sorted(selected_ops) if 0 <= op_i < len(opcodes) and opcodes[op_i][0] != "equal"]
    if not valid_ops:
        raise PartialRevertError("Selected Word span has no change to apply.")

    valid_set = set(valid_ops)
    replacements: list[tuple[int, int, str]] = []
    rebuilt_parts: list[str] = []
    snippets: list[str] = []

    if direction == "to_base":
        dest_pos = 0
        for op_i, (_tag, i1, i2, j1, j2) in enumerate(opcodes):
            o_chunk = "".join(old_tokens[i1:i2])
            n_chunk = "".join(new_tokens[j1:j2])
            if op_i in valid_set:
                replacements.append((dest_pos, dest_pos + len(n_chunk), o_chunk))
                rebuilt_parts.append(o_chunk)
                oc, nc = o_chunk.strip(), n_chunk.strip()
                if oc or nc:
                    snippets.append(f'"{nc}" → "{oc}"' if (oc and nc) else (f'"{nc}"' if nc else f'"{oc}"'))
            else:
                rebuilt_parts.append(n_chunk)
            dest_pos += len(n_chunk)

        _patch_docx_paragraph_ranges(comp_children[c_i], comp_p, replacements, "".join(rebuilt_parts))
        out = io.BytesIO()
        comp_doc.save(out)
        summary = f"Reverted word {', '.join(snippets[:2])}" if snippets else "Reverted Word text span"
        return out.getvalue(), summary

    dest_pos = 0
    for op_i, (_tag, i1, i2, j1, j2) in enumerate(opcodes):
        o_chunk = "".join(old_tokens[i1:i2])
        n_chunk = "".join(new_tokens[j1:j2])
        if op_i in valid_set:
            replacements.append((dest_pos, dest_pos + len(o_chunk), n_chunk))
            rebuilt_parts.append(n_chunk)
            oc, nc = o_chunk.strip(), n_chunk.strip()
            if oc or nc:
                snippets.append(f'"{oc}" → "{nc}"' if (oc and nc) else (f'"{nc}"' if nc else f'"{oc}"'))
        else:
            rebuilt_parts.append(o_chunk)
        dest_pos += len(o_chunk)

    _patch_docx_paragraph_ranges(base_children[b_i], base_p, replacements, "".join(rebuilt_parts))
    out = io.BytesIO()
    base_doc.save(out)
    summary = f"Staged word {', '.join(snippets[:2])}" if snippets else "Staged Word text span"
    return out.getvalue(), summary


def _revert_docx(
    base_bytes: bytes | None,
    working_bytes: bytes,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table

    kind = target["kind"]
    comp_doc = Document(io.BytesIO(working_bytes))
    base_doc = Document(io.BytesIO(base_bytes)) if base_bytes is not None else None

    comp_body = comp_doc.element.body
    comp_children = list(comp_body.iterchildren())
    base_children = list(base_doc.element.body.iterchildren()) if base_doc is not None else []

    if kind == "docx_block":
        action = str(target.get("action") or "modified")
        block_kind = str(target.get("block_kind") or "block")
        base_idx = target.get("base_body_index")
        comp_idx = target.get("compare_body_index")

        if action == "modified":
            if base_doc is None or base_idx is None or comp_idx is None:
                raise PartialRevertError("Both base and working block indices are required to revert a modified block.")
            if not (0 <= base_idx < len(base_children)) or not (0 <= comp_idx < len(comp_children)):
                raise PartialRevertError("Document changed since diff was computed — please refresh and try again.")
            cloned = _clone_docx_element_with_rels(base_doc, comp_doc, base_children[base_idx])
            comp_body.replace(comp_children[comp_idx], cloned)
            summary = f"Reverted {block_kind}"
        elif action == "add":
            if comp_idx is None or not (0 <= comp_idx < len(comp_children)):
                raise PartialRevertError("Working block index out of range — please refresh and try again.")
            comp_el = comp_children[comp_idx]
            # If removing an image that shares a paragraph with non-empty text, remove only drawing runs
            if block_kind == "image" and isinstance(comp_el, CT_P):
                text_content = "".join(t.text or "" for t in comp_el.iter(f"{W_NS}t")).strip()
                if text_content:
                    drawing_tag = f"{W_NS}drawing"
                    for run_el in list(comp_el.findall(f"{W_NS}r")):
                        if run_el.find(f".//{drawing_tag}") is not None:
                            comp_el.remove(run_el)
                else:
                    comp_body.remove(comp_el)
            else:
                comp_body.remove(comp_el)
            summary = f"Removed added {block_kind}"
        elif action == "del":
            if base_doc is None or base_idx is None or not (0 <= base_idx < len(base_children)):
                raise PartialRevertError("Base block index out of range.")
            cloned = _clone_docx_element_with_rels(base_doc, comp_doc, base_children[base_idx])
            insert_before = target.get("insert_before_compare_body_index")
            _insert_docx_body_element(comp_body, cloned, insert_before)
            summary = f"Restored deleted {block_kind}"
        else:
            raise PartialRevertError(f"Unknown docx block action: '{action}'.")

    elif kind == "docx_table_cell":
        base_idx = target.get("base_body_index")
        comp_idx = target.get("compare_body_index")
        row_idx = int(target.get("row_index", -1))
        col_idx = int(target.get("col_index", -1))
        if (
            base_doc is None
            or base_idx is None
            or comp_idx is None
            or not (0 <= base_idx < len(base_children))
            or not (0 <= comp_idx < len(comp_children))
            or not isinstance(base_children[base_idx], CT_Tbl)
            or not isinstance(comp_children[comp_idx], CT_Tbl)
        ):
            raise PartialRevertError("Target table not found — please refresh and try again.")

        base_tbl = Table(base_children[base_idx], base_doc)
        comp_tbl = Table(comp_children[comp_idx], comp_doc)
        if not (0 <= row_idx < len(comp_tbl.rows)) or not (0 <= col_idx < len(comp_tbl.rows[row_idx].cells)):
            raise PartialRevertError(f"Table cell (row {row_idx + 1}, col {col_idx + 1}) not found in working document.")

        comp_cell = comp_tbl.rows[row_idx].cells[col_idx]
        if row_idx < len(base_tbl.rows) and col_idx < len(base_tbl.rows[row_idx].cells):
            base_cell = base_tbl.rows[row_idx].cells[col_idx]
            tc_pr_tag = f"{W_NS}tcPr"
            shd_tag = f"{W_NS}shd"

            # Replace cell body children while preserving cell width/borders in <w:tcPr>
            for child in list(comp_cell._tc.iterchildren()):
                if child.tag != tc_pr_tag:
                    comp_cell._tc.remove(child)
            for child in base_cell._tc.iterchildren():
                if child.tag != tc_pr_tag:
                    comp_cell._tc.append(_clone_docx_element_with_rels(base_doc, comp_doc, child))

            # Sync cell shading if present in base
            base_tc_pr = base_cell._tc.find(tc_pr_tag)
            comp_tc_pr = comp_cell._tc.find(tc_pr_tag)
            if base_tc_pr is not None:
                base_shd = base_tc_pr.find(shd_tag)
                if comp_tc_pr is not None:
                    old_shd = comp_tc_pr.find(shd_tag)
                    if old_shd is not None:
                        comp_tc_pr.remove(old_shd)
                    if base_shd is not None:
                        comp_tc_pr.append(copy.deepcopy(base_shd))
        else:
            comp_cell.text = ""

        summary = f"Reverted table cell (row {row_idx + 1}, col {col_idx + 1})"

    elif kind == "docx_table_row":
        base_idx = target.get("base_body_index")
        comp_idx = target.get("compare_body_index")
        row_idx = int(target.get("row_index", -1))
        if (
            base_doc is None
            or base_idx is None
            or comp_idx is None
            or not (0 <= base_idx < len(base_children))
            or not (0 <= comp_idx < len(comp_children))
            or not isinstance(base_children[base_idx], CT_Tbl)
            or not isinstance(comp_children[comp_idx], CT_Tbl)
        ):
            raise PartialRevertError("Target table not found — please refresh and try again.")

        tr_tag = f"{W_NS}tr"
        base_tbl_el = base_children[base_idx]
        comp_tbl_el = comp_children[comp_idx]
        base_trs = base_tbl_el.findall(tr_tag)
        comp_trs = comp_tbl_el.findall(tr_tag)

        if 0 <= row_idx < len(base_trs) and 0 <= row_idx < len(comp_trs):
            cloned_tr = _clone_docx_element_with_rels(base_doc, comp_doc, base_trs[row_idx])
            comp_tbl_el.replace(comp_trs[row_idx], cloned_tr)
            summary = f"Reverted table row {row_idx + 1}"
        elif row_idx >= len(base_trs) and 0 <= row_idx < len(comp_trs):
            comp_tbl_el.remove(comp_trs[row_idx])
            summary = f"Removed added table row {row_idx + 1}"
        elif 0 <= row_idx < len(base_trs) and row_idx >= len(comp_trs):
            cloned_tr = _clone_docx_element_with_rels(base_doc, comp_doc, base_trs[row_idx])
            comp_tbl_el.append(cloned_tr)
            summary = f"Restored deleted table row {row_idx + 1}"
        else:
            raise PartialRevertError(f"Table row {row_idx + 1} out of range.")
    else:
        raise PartialRevertError(f"Unsupported docx target kind: '{kind}'.")

    out = io.BytesIO()
    comp_doc.save(out)
    return out.getvalue(), summary


# ---------------------------------------------------------------------------
# PowerPoint (.pptx)
# ---------------------------------------------------------------------------


def _set_pptx_paragraph_text(para: Any, new_text: str) -> None:
    if para.runs:
        para.runs[0].text = new_text
        for extra_run in para.runs[1:]:
            extra_run.text = ""
    else:
        para.text = new_text


def _revert_pptx(
    base_bytes: bytes | None,
    working_bytes: bytes,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    from pptx import Presentation

    comp_prs = Presentation(io.BytesIO(working_bytes))
    base_prs = Presentation(io.BytesIO(base_bytes)) if base_bytes is not None else None

    action = str(target.get("action") or "modified")
    item_kind = str(target.get("item_kind") or "")
    slide_idx = target.get("slide_index")
    base_slide_idx = target.get("base_slide_index", slide_idx)

    if slide_idx is None or not (0 <= int(slide_idx) < len(comp_prs.slides)):
        raise PartialRevertError("Target slide not found in working presentation.")
    comp_slide = comp_prs.slides[int(slide_idx)]
    base_slide = (
        base_prs.slides[int(base_slide_idx)]
        if (base_prs is not None and base_slide_idx is not None and 0 <= int(base_slide_idx) < len(base_prs.slides))
        else None
    )

    if item_kind == "title":
        if not comp_slide.shapes.title or not comp_slide.shapes.title.has_text_frame:
            raise PartialRevertError(f"Slide {int(slide_idx) + 1} has no editable title.")
        base_title = ""
        if base_slide is not None and base_slide.shapes.title and base_slide.shapes.title.has_text_frame:
            base_title = base_slide.shapes.title.text_frame.text
        _set_pptx_paragraph_text(comp_slide.shapes.title.text_frame.paragraphs[0], base_title)
        summary = f"Reverted title on Slide {int(slide_idx) + 1}"

    elif item_kind == "shape_para":
        comp_shapes = list(comp_slide.shapes)
        base_shapes = list(base_slide.shapes) if base_slide is not None else []
        s_idx = target.get("shape_index")
        p_idx = target.get("para_index")
        bs_idx = target.get("base_shape_index", s_idx)
        bp_idx = target.get("base_para_index", p_idx)

        if s_idx is None or not (0 <= int(s_idx) < len(comp_shapes)) or not comp_shapes[int(s_idx)].has_text_frame:
            raise PartialRevertError("Target text box not found on slide.")
        comp_tf = comp_shapes[int(s_idx)].text_frame

        if action == "add":
            if p_idx is None or not (0 <= int(p_idx) < len(comp_tf.paragraphs)):
                raise PartialRevertError("Target paragraph not found on slide.")
            para = comp_tf.paragraphs[int(p_idx)]
            if len(comp_tf.paragraphs) > 1:
                para._p.getparent().remove(para._p)
            else:
                _set_pptx_paragraph_text(para, "")
            summary = f"Removed added bullet on Slide {int(slide_idx) + 1}"
        elif action == "del":
            if (
                bs_idx is None
                or bp_idx is None
                or not (0 <= int(bs_idx) < len(base_shapes))
                or not base_shapes[int(bs_idx)].has_text_frame
            ):
                raise PartialRevertError("Base paragraph not found.")
            base_tf = base_shapes[int(bs_idx)].text_frame
            base_text = base_tf.paragraphs[int(bp_idx)].text
            new_p = comp_tf.add_paragraph()
            new_p.text = base_text
            summary = f"Restored deleted bullet on Slide {int(slide_idx) + 1}"
        else:
            if (
                p_idx is None
                or bs_idx is None
                or bp_idx is None
                or not (0 <= int(p_idx) < len(comp_tf.paragraphs))
                or not (0 <= int(bs_idx) < len(base_shapes))
                or not base_shapes[int(bs_idx)].has_text_frame
            ):
                raise PartialRevertError("Target slide paragraph out of range.")
            base_tf = base_shapes[int(bs_idx)].text_frame
            if not (0 <= int(bp_idx) < len(base_tf.paragraphs)):
                raise PartialRevertError("Base slide paragraph out of range.")
            _set_pptx_paragraph_text(comp_tf.paragraphs[int(p_idx)], base_tf.paragraphs[int(bp_idx)].text)
            summary = f"Reverted text on Slide {int(slide_idx) + 1}"

    elif item_kind == "table_row":
        comp_shapes = list(comp_slide.shapes)
        base_shapes = list(base_slide.shapes) if base_slide is not None else []
        s_idx = target.get("shape_index")
        r_idx = target.get("row_index")
        bs_idx = target.get("base_shape_index", s_idx)
        br_idx = target.get("base_row_index", r_idx)
        if s_idx is None or r_idx is None or not (0 <= int(s_idx) < len(comp_shapes)) or not comp_shapes[int(s_idx)].has_table:
            raise PartialRevertError("Target slide table not found.")
        comp_tbl = comp_shapes[int(s_idx)].table
        base_tbl = (
            base_shapes[int(bs_idx)].table
            if (bs_idx is not None and 0 <= int(bs_idx) < len(base_shapes) and base_shapes[int(bs_idx)].has_table)
            else None
        )
        if not (0 <= int(r_idx) < len(comp_tbl.rows)):
            raise PartialRevertError("Target slide table row out of range.")
        for c_i, cell in enumerate(comp_tbl.rows[int(r_idx)].cells):
            if (
                base_tbl is not None
                and br_idx is not None
                and 0 <= int(br_idx) < len(base_tbl.rows)
                and c_i < len(base_tbl.rows[int(br_idx)].cells)
            ):
                cell.text = base_tbl.rows[int(br_idx)].cells[c_i].text
            else:
                cell.text = ""
        summary = f"Reverted table row {int(r_idx) + 1} on Slide {int(slide_idx) + 1}"

    elif item_kind == "notes":
        base_notes = ""
        if base_slide is not None and base_slide.has_notes_slide and base_slide.notes_slide.notes_text_frame:
            base_notes = base_slide.notes_slide.notes_text_frame.text
        comp_slide.notes_slide.notes_text_frame.text = base_notes
        summary = f"Reverted speaker notes on Slide {int(slide_idx) + 1}"

    else:
        raise PartialRevertError(f"Unsupported PowerPoint target item_kind: '{item_kind}'.")

    out = io.BytesIO()
    comp_prs.save(out)
    return out.getvalue(), summary


# ---------------------------------------------------------------------------
# Plain / Structured Text
# ---------------------------------------------------------------------------


def _decode_text_lines(data: bytes | None, ext: str) -> list[str]:
    if data is None:
        return []
    text = data.decode("utf-8-sig", errors="replace")
    if ext == ".json":
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except Exception:
            pass
    return text.splitlines()


def _apply_text_word(
    base_bytes: bytes | None,
    compare_bytes: bytes | None,
    ext: str,
    target: dict[str, Any],
    direction: str = "to_base",
) -> tuple[bytes, str]:
    """Apply or revert a single word/token diff opcode on a modified text line.

    - ``direction == "to_base"``: modifies ``compare_bytes`` so opcode ``op_index`` matches ``base_bytes``.
    - ``direction == "to_compare"``: modifies ``base_bytes`` so opcode ``op_index`` matches ``compare_bytes``.
    """
    src_bytes = compare_bytes if direction == "to_base" else base_bytes
    if src_bytes is None:
        raise PartialRevertError("Target text content is missing for word-level change.")

    has_bom = src_bytes.startswith(b"\xef\xbb\xbf")
    newline = "\r\n" if b"\r\n" in src_bytes else "\n"
    raw_src = src_bytes.decode("utf-8-sig", errors="replace")
    had_trailing_nl = raw_src.endswith(("\n", "\r"))

    base_lines = _decode_text_lines(base_bytes, ext)
    comp_lines = _decode_text_lines(compare_bytes, ext)

    left_line = target.get("left_line")
    right_line = target.get("right_line")
    op_index = target.get("op_index")
    if left_line is None or right_line is None or op_index is None:
        raise PartialRevertError("left_line, right_line, and op_index are required for word-level change.")

    l_idx = int(left_line) - 1
    r_idx = int(right_line) - 1
    op_i = int(op_index)
    if not (0 <= l_idx < len(base_lines)) or not (0 <= r_idx < len(comp_lines)):
        raise PartialRevertError("Line index out of range — please refresh and try again.")

    old_tokens = _WORD_TOKEN_RE.findall(base_lines[l_idx])
    new_tokens = _WORD_TOKEN_RE.findall(comp_lines[r_idx])
    opcodes = difflib.SequenceMatcher(None, old_tokens, new_tokens, autojunk=False).get_opcodes()
    if not (0 <= op_i < len(opcodes)):
        raise PartialRevertError("Word span out of range — please refresh and try again.")

    tag, ti1, ti2, tj1, tj2 = opcodes[op_i]
    if tag == "equal":
        raise PartialRevertError("Selected word span has no change to apply.")

    old_chunk = "".join(old_tokens[ti1:ti2]).strip()
    new_chunk = "".join(new_tokens[tj1:tj2]).strip()

    rebuilt_parts: list[str] = []
    if direction == "to_base":
        for idx_op, (_t, i1, i2, j1, j2) in enumerate(opcodes):
            if idx_op == op_i:
                rebuilt_parts.extend(old_tokens[i1:i2])
            else:
                rebuilt_parts.extend(new_tokens[j1:j2])
        comp_lines[r_idx] = "".join(rebuilt_parts)
        out_lines = comp_lines
        snippet = f'"{new_chunk}" → "{old_chunk}"' if (old_chunk and new_chunk) else (f'"{new_chunk}"' if new_chunk else f'"{old_chunk}"')
        summary = f"Reverted word {snippet} on line {right_line}"
    else:
        for idx_op, (_t, i1, i2, j1, j2) in enumerate(opcodes):
            if idx_op == op_i:
                rebuilt_parts.extend(new_tokens[j1:j2])
            else:
                rebuilt_parts.extend(old_tokens[i1:i2])
        base_lines[l_idx] = "".join(rebuilt_parts)
        out_lines = base_lines
        snippet = f'"{old_chunk}" → "{new_chunk}"' if (old_chunk and new_chunk) else (f'"{new_chunk}"' if new_chunk else f'"{old_chunk}"')
        summary = f"Staged word {snippet} on line {left_line}"

    out_text = newline.join(out_lines)
    if out_lines and had_trailing_nl:
        out_text += newline
    encoded = out_text.encode("utf-8")
    if has_bom:
        encoded = b"\xef\xbb\xbf" + encoded
    return encoded, summary


def _revert_text(
    base_bytes: bytes | None,
    working_bytes: bytes,
    ext: str,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    has_bom = working_bytes.startswith(b"\xef\xbb\xbf")
    newline = "\r\n" if b"\r\n" in working_bytes else "\n"
    raw_work_text = working_bytes.decode("utf-8-sig", errors="replace")
    had_trailing_nl = raw_work_text.endswith(("\n", "\r"))

    base_lines = _decode_text_lines(base_bytes, ext)
    work_lines = _decode_text_lines(working_bytes, ext)

    kind = target["kind"]
    if kind == "text_hunk":
        b_start = int(target["base_start"])
        b_end = int(target["base_end"])
        c_start = int(target["compare_start"])
        c_end = int(target["compare_end"])
        if not (0 <= b_start <= b_end <= len(base_lines)) or not (0 <= c_start <= c_end <= len(work_lines)):
            raise PartialRevertError("File changed since diff was computed — please refresh and try again.")
        work_lines[c_start:c_end] = base_lines[b_start:b_end]
        summary = f"Reverted hunk (lines {c_start + 1}–{max(c_start + 1, c_end)})"

    elif kind == "text_line":
        action = str(target.get("action") or "")
        left_line = target.get("left_line")
        right_line = target.get("right_line")

        if action == "modified":
            if left_line is None or right_line is None:
                raise PartialRevertError("Line numbers required for modified line revert.")
            l_idx, r_idx = int(left_line) - 1, int(right_line) - 1
            if not (0 <= l_idx < len(base_lines)) or not (0 <= r_idx < len(work_lines)):
                raise PartialRevertError("Line index out of range — please refresh and try again.")
            work_lines[r_idx] = base_lines[l_idx]
            summary = f"Reverted line {right_line}"
        elif action == "add":
            if right_line is None:
                raise PartialRevertError("Right line number required for added line revert.")
            r_idx = int(right_line) - 1
            if not (0 <= r_idx < len(work_lines)):
                raise PartialRevertError("Line index out of range — please refresh and try again.")
            del work_lines[r_idx]
            summary = f"Removed added line {right_line}"
        elif action == "del":
            if left_line is None:
                raise PartialRevertError("Left line number required for deleted line revert.")
            l_idx = int(left_line) - 1
            if not (0 <= l_idx < len(base_lines)):
                raise PartialRevertError("Base line index out of range.")
            insert_at = target.get("insert_before_right_line")
            if insert_at is None:
                ins_idx = len(work_lines)
            else:
                ins_idx = max(0, min(len(work_lines), int(insert_at) - 1))
            work_lines.insert(ins_idx, base_lines[l_idx])
            summary = f"Restored deleted line {left_line}"
        else:
            raise PartialRevertError(f"Unknown text line action: '{action}'.")
    else:
        raise PartialRevertError(f"Unsupported text target kind: '{kind}'.")

    out_text = newline.join(work_lines)
    if work_lines and had_trailing_nl:
        out_text += newline
    encoded = out_text.encode("utf-8")
    if has_bom:
        encoded = b"\xef\xbb\xbf" + encoded
    return encoded, summary


# ---------------------------------------------------------------------------
# PDF (.pdf) — Page-level & Visual Region-level Discard
# ---------------------------------------------------------------------------


def _revert_pdf(
    base_bytes: bytes | None,
    working_bytes: bytes,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    import pymupdf

    kind = str(target.get("kind") or "")
    page_index = int(target.get("page_index", -1))
    if page_index < 0:
        raise PartialRevertError("A valid 0-based page_index is required for PDF revert.")

    comp_doc = pymupdf.open(stream=working_bytes, filetype="pdf")
    base_doc = pymupdf.open(stream=base_bytes, filetype="pdf") if base_bytes is not None else None

    try:
        if kind == "pdf_page":
            action = str(target.get("action") or "modified")
            if action == "modified":
                if base_doc is None or not (0 <= page_index < len(base_doc)):
                    raise PartialRevertError(f"Page {page_index + 1} was not found in the base PDF.")
                if not (0 <= page_index < len(comp_doc)):
                    raise PartialRevertError(f"Page {page_index + 1} was not found in the working PDF.")
                comp_doc.insert_pdf(base_doc, from_page=page_index, to_page=page_index, start_at=page_index)
                comp_doc.delete_page(page_index + 1)
                summary = f"Discarded visual changes on Page {page_index + 1}"
            elif action == "added":
                if not (0 <= page_index < len(comp_doc)):
                    raise PartialRevertError(f"Added Page {page_index + 1} was not found in the working PDF.")
                if len(comp_doc) <= 1:
                    raise PartialRevertError(
                        "Cannot remove the only remaining page of a PDF. Use Restore Base or Discard File instead."
                    )
                comp_doc.delete_page(page_index)
                summary = f"Removed added Page {page_index + 1}"
            elif action == "deleted":
                if base_doc is None or not (0 <= page_index < len(base_doc)):
                    raise PartialRevertError(f"Deleted Page {page_index + 1} was not found in the base PDF.")
                insert_at = max(0, min(page_index, len(comp_doc)))
                comp_doc.insert_pdf(base_doc, from_page=page_index, to_page=page_index, start_at=insert_at)
                summary = f"Restored deleted Page {page_index + 1}"
            else:
                raise PartialRevertError(f"Unknown PDF page action: '{action}'.")

        elif kind == "pdf_region":
            if base_doc is None or not (0 <= page_index < len(base_doc)):
                raise PartialRevertError(f"Page {page_index + 1} was not found in the base PDF.")
            if not (0 <= page_index < len(comp_doc)):
                raise PartialRevertError(f"Page {page_index + 1} was not found in the working PDF.")

            raw_rect = target.get("rect")
            if not isinstance(raw_rect, (list, tuple)) or len(raw_rect) != 4:
                raise PartialRevertError("A 4-element rect [x0, y0, x1, y1] is required for pdf_region revert.")

            cp = comp_doc[page_index]
            bp = base_doc[page_index]
            rect = pymupdf.Rect(
                float(raw_rect[0]),
                float(raw_rect[1]),
                float(raw_rect[2]),
                float(raw_rect[3]),
            )

            # Expand slightly to include any intersecting words on either page so redaction never clips half a glyph,
            # while ignoring tiny descender grazes from adjacent lines.
            eff_rect = pymupdf.Rect(rect)
            for w in cp.get_text("words") + bp.get_text("words"):
                wr = pymupdf.Rect(w[:4])
                if not wr.intersects(rect):
                    continue
                wh = max(1e-3, wr.height)
                ww = max(1e-3, wr.width)
                inter = wr & rect
                if (inter.height / wh) >= 0.35 and (inter.width / ww) >= 0.2:
                    eff_rect |= wr

            eff_rect &= cp.rect
            if eff_rect.is_empty or eff_rect.width <= 0 or eff_rect.height <= 0:
                raise PartialRevertError("Visual region lies outside page bounds.")

            cp.add_redact_annot(eff_rect, fill=(1, 1, 1))
            cp.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            )

            clip_rect = eff_rect & bp.rect
            if not clip_rect.is_empty and clip_rect.width > 0 and clip_rect.height > 0:
                cp.show_pdf_page(
                    clip_rect,
                    base_doc,
                    page_index,
                    clip=clip_rect,
                    keep_proportion=False,
                    overlay=True,
                )

            label = str(target.get("label") or "").strip()
            summary = f"Discarded visual region on Page {page_index + 1}" + (f": {label}" if label else "")
        else:
            raise PartialRevertError(f"Unsupported PDF revert target kind: '{kind}'.")

        out_bytes = comp_doc.tobytes(garbage=3, deflate=True)
        return out_bytes, summary
    finally:
        comp_doc.close()
        if base_doc is not None:
            base_doc.close()


# ---------------------------------------------------------------------------
# Batch Revert (Safe Multi-Target Ordering)
# ---------------------------------------------------------------------------


def _flatten_and_dedup_targets(raw_targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    flat: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _walk(items: list[dict[str, Any]]) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("kind") == "batch" and isinstance(item.get("targets"), list):
                _walk(item["targets"])
                continue
            key = json.dumps(item, sort_keys=True, default=str)
            if key not in seen:
                seen.add(key)
                flat.append(item)

    _walk(raw_targets)

    # Remove narrower targets subsumed by a broader target in the same batch
    whole_docx_blocks = {
        t.get("compare_body_index")
        for t in flat
        if t.get("kind") == "docx_block" and t.get("compare_body_index") is not None
    }
    whole_docx_tables = {
        t.get("compare_body_index")
        for t in flat
        if t.get("kind") == "docx_block"
        and t.get("block_kind") == "table"
        and t.get("compare_body_index") is not None
    }
    whole_docx_rows = {
        (t.get("compare_body_index"), int(t.get("row_index", -1)))
        for t in flat
        if t.get("kind") == "docx_table_row" and t.get("compare_body_index") is not None
    }
    whole_sheet_rows = {
        (t.get("sheet"), int(t.get("row", -1)))
        for t in flat
        if t.get("kind") == "sheet_row"
    }
    whole_pdf_pages = {
        int(t.get("page_index", -1))
        for t in flat
        if t.get("kind") == "pdf_page"
    }

    pruned: list[dict[str, Any]] = []
    merged_docx_words: dict[tuple[Any, Any], dict[str, Any]] = {}
    for t in flat:
        k = t.get("kind")
        if k == "docx_word":
            cbi = t.get("compare_body_index")
            bbi = t.get("base_body_index")
            if cbi in whole_docx_blocks:
                continue
            ops = list(t.get("op_indices") or ([] if t.get("op_index") is None else [t["op_index"]]))
            key_pair = (bbi, cbi)
            if key_pair in merged_docx_words:
                existing_ops = set(merged_docx_words[key_pair]["op_indices"])
                existing_ops.update(int(o) for o in ops)
                merged_docx_words[key_pair]["op_indices"] = sorted(existing_ops)
            else:
                merged = dict(t)
                merged["op_indices"] = sorted({int(o) for o in ops})
                merged.pop("op_index", None)
                merged_docx_words[key_pair] = merged
                pruned.append(merged)
            continue
        if k == "docx_table_row" and t.get("compare_body_index") in whole_docx_tables:
            continue
        if k == "docx_table_cell":
            cbi = t.get("compare_body_index")
            ri = int(t.get("row_index", -1))
            if cbi in whole_docx_tables or (cbi, ri) in whole_docx_rows:
                continue
        if k == "sheet_cell" and (t.get("sheet"), int(t.get("row", -1))) in whole_sheet_rows:
            continue
        if k == "pdf_region" and int(t.get("page_index", -1)) in whole_pdf_pages:
            continue
        pruned.append(t)

    return pruned


def _batch_sort_key(t: dict[str, Any]) -> tuple[int, int, int, int]:
    """Order targets so in-place edits run first, then removals (descending), then insertions (descending)."""
    k = str(t.get("kind") or "")
    action = str(t.get("action") or "modified")

    if k == "docx_block":
        if action == "modified":
            return (0, int(t.get("compare_body_index") or 0), 0, 0)
        if action == "add":
            return (1, -int(t.get("compare_body_index") or 0), 0, 0)
        if action == "del":
            ins = t.get("insert_before_compare_body_index")
            ins_val = int(ins) if ins is not None else 10**9
            return (2, -ins_val, -int(t.get("base_body_index") or 0), 0)

    if k == "docx_table_cell":
        return (0, int(t.get("compare_body_index") or 0), int(t.get("row_index") or 0), int(t.get("col_index") or 0))

    if k == "docx_table_row":
        return (1, -int(t.get("compare_body_index") or 0), -int(t.get("row_index") or 0), 0)

    if k == "pptx_item":
        s_idx = int(t.get("slide_index") or 0)
        sh_idx = int(t.get("shape_index") or 0)
        p_idx = int(t.get("para_index") or 0)
        if action == "add":
            return (1, -s_idx, -sh_idx, -p_idx)
        if action == "del":
            return (2, s_idx, sh_idx, int(t.get("base_para_index") or 0))
        return (0, s_idx, sh_idx, p_idx)

    if k == "pdf_page":
        p_idx = int(t.get("page_index") or 0)
        if action == "added":
            return (1, -p_idx, 0, 0)
        if action == "deleted":
            return (2, p_idx, 0, 0)
        return (0, p_idx, 0, 0)

    if k == "pdf_region":
        return (0, int(t.get("page_index") or 0), 0, 0)

    if k == "text_line":
        if action == "add":
            return (1, -int(t.get("right_line") or 0), 0, 0)
        if action == "del":
            ins = t.get("insert_before_right_line")
            ins_val = int(ins) if ins is not None else 10**9
            return (2, -ins_val, -int(t.get("left_line") or 0), 0)
        return (0, int(t.get("right_line") or 0), 0, 0)

    return (0, 0, 0, 0)


def _revert_batch(
    base_bytes: bytes | None,
    working_bytes: bytes,
    filename: str,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    raw_targets = target.get("targets")
    if not isinstance(raw_targets, list) or not raw_targets:
        raise PartialRevertError("Batch revert requires a non-empty list of targets.")

    ordered = sorted(_flatten_and_dedup_targets(raw_targets), key=_batch_sort_key)
    if not ordered:
        raise PartialRevertError("No valid targets found in batch revert.")

    current = working_bytes
    summaries: list[str] = []
    for sub in ordered:
        current, sub_summary = revert_document_change(
            base_bytes=base_bytes,
            working_bytes=current,
            filename=filename,
            target=sub,
        )
        summaries.append(sub_summary)

    label = str(target.get("label") or "").strip()
    if label:
        return current, label
    if len(summaries) == 1:
        return current, summaries[0]
    return current, f"Discarded {len(summaries)} visual changes"


# ---------------------------------------------------------------------------
# Granular Partial Stage & Partial Unstage (Git Index Operations)
# ---------------------------------------------------------------------------


def _invert_target_for_stage(target: dict[str, Any]) -> dict[str, Any]:
    """Invert a (base -> compare) revert target into a (compare -> base) forward-stage target."""
    kind = str(target.get("kind") or "")

    if kind == "batch":
        subs = target.get("targets")
        if not isinstance(subs, list):
            raise PartialRevertError("Batch stage requires a list of targets.")
        out: dict[str, Any] = {
            "kind": "batch",
            "targets": [_invert_target_for_stage(s) for s in subs if isinstance(s, dict)],
        }
        if target.get("label"):
            out["label"] = f"Staged: {target['label']}"
        return out

    if kind in ("sheet_cell", "sheet_row", "pdf_region"):
        return dict(target)

    if kind in ("docx_table_cell", "docx_table_row"):
        inv = dict(target)
        inv["base_body_index"] = target.get("compare_body_index")
        inv["compare_body_index"] = target.get("base_body_index")
        return inv

    if kind == "docx_block":
        action = str(target.get("action") or "modified")
        block_kind = target.get("block_kind", "paragraph")
        if action == "modified":
            return {
                "kind": "docx_block",
                "action": "modified",
                "base_body_index": target.get("compare_body_index"),
                "compare_body_index": target.get("base_body_index"),
                "block_kind": block_kind,
            }
        if action == "add":
            return {
                "kind": "docx_block",
                "action": "del",
                "base_body_index": target.get("compare_body_index"),
                "insert_before_compare_body_index": target.get("insert_before_base_body_index"),
                "block_kind": block_kind,
            }
        if action == "del":
            return {
                "kind": "docx_block",
                "action": "add",
                "compare_body_index": target.get("base_body_index"),
                "block_kind": block_kind,
            }
        raise PartialRevertError(f"Unknown docx block action: '{action}'.")

    if kind == "pptx_item":
        action = str(target.get("action") or "modified")
        inv_action = "del" if action == "add" else ("add" if action == "del" else "modified")
        return {
            "kind": "pptx_item",
            "action": inv_action,
            "item_kind": target.get("item_kind"),
            "slide_index": target.get("base_slide_index", target.get("slide_index")),
            "shape_index": target.get("base_shape_index", target.get("shape_index")),
            "para_index": target.get("base_para_index", target.get("para_index")),
            "row_index": target.get("base_row_index", target.get("row_index")),
            "base_slide_index": target.get("slide_index"),
            "base_shape_index": target.get("shape_index"),
            "base_para_index": target.get("para_index"),
            "base_row_index": target.get("row_index"),
        }

    if kind == "text_hunk":
        return {
            "kind": "text_hunk",
            "base_start": target["compare_start"],
            "base_end": target["compare_end"],
            "compare_start": target["base_start"],
            "compare_end": target["base_end"],
        }

    if kind == "text_line":
        action = str(target.get("action") or "")
        if action == "modified":
            return {
                "kind": "text_line",
                "action": "modified",
                "left_line": target.get("right_line"),
                "right_line": target.get("left_line"),
            }
        if action == "add":
            return {
                "kind": "text_line",
                "action": "del",
                "left_line": target.get("right_line"),
                "insert_before_right_line": target.get("insert_before_left_line"),
            }
        if action == "del":
            return {
                "kind": "text_line",
                "action": "add",
                "right_line": target.get("left_line"),
            }
        raise PartialRevertError(f"Unknown text line action: '{action}'.")

    if kind == "pdf_page":
        action = str(target.get("action") or "modified")
        inv_action = "deleted" if action == "added" else ("added" if action == "deleted" else "modified")
        return {
            "kind": "pdf_page",
            "action": inv_action,
            "page_index": target.get("page_index"),
        }

    raise PartialRevertError(f"Unsupported stage target kind: '{kind}'.")


def _reword_summary(summary: str, verb: str) -> str:
    for prefix in ("Reverted ", "Discarded ", "Removed added ", "Restored deleted ", "Removed ", "Restored "):
        if summary.startswith(prefix):
            return f"{verb} {summary[len(prefix):]}"
    if summary.startswith(f"{verb} "):
        return summary
    return f"{verb}: {summary}"


def stage_document_change(
    staged_bytes: bytes | None,
    working_bytes: bytes | None,
    filename: str,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    """Apply a single granular change from ``working_bytes`` onto ``staged_bytes`` (the Git index)."""
    ext = Path(filename).suffix.lower()
    kind = str(target.get("kind") or "")

    if kind == "text_word":
        if staged_bytes is None or working_bytes is None:
            raise PartialRevertError("Both staged and working text are required for word-level staging.")
        return _apply_text_word(staged_bytes, working_bytes, ext, target, direction="to_compare")

    if kind == "docx_word":
        if staged_bytes is None or working_bytes is None:
            raise PartialRevertError(
                f"'{filename}' must be staged once before staging individual words."
            )
        return _apply_docx_word(staged_bytes, working_bytes, target, direction="to_compare")

    if kind == "batch":
        # Handle batches that may include docx_word targets alongside other targets cleanly
        raw_targets = target.get("targets")
        if not isinstance(raw_targets, list) or not raw_targets:
            raise PartialRevertError("Batch stage requires a non-empty list of targets.")
        flattened = _flatten_and_dedup_targets(raw_targets)
        has_docx_word = any(sub.get("kind") == "docx_word" for sub in flattened)
        if has_docx_word:
            # Apply docx_word targets directly (preserving SequenceMatcher opcode alignment),
            # then apply any remaining non-word targets via inverted batch stage.
            current = staged_bytes
            if current is None:
                raise PartialRevertError(
                    f"'{filename}' is not in the Git index yet. Stage the initial file once before staging individual changes."
                )
            word_subs = [sub for sub in flattened if sub.get("kind") == "docx_word"]
            other_subs = [sub for sub in flattened if sub.get("kind") != "docx_word"]
            summaries: list[str] = []
            for wsub in word_subs:
                current, s = _apply_docx_word(current, working_bytes, wsub, direction="to_compare")
                summaries.append(s)
            if other_subs:
                inv_batch = _invert_target_for_stage({"kind": "batch", "targets": other_subs})
                current, s = revert_document_change(
                    base_bytes=working_bytes,
                    working_bytes=current,
                    filename=filename,
                    target=inv_batch,
                )
                summaries.append(_reword_summary(s, "Staged"))
            label = str(target.get("label") or "").strip()
            if label:
                return current, _reword_summary(label, "Staged")
            return current, (summaries[0] if len(summaries) == 1 else f"Staged {len(summaries)} changes")

    # Allow staging individual lines/hunks/cells from brand-new untracked text or CSV/TSV files
    effective_staged = staged_bytes
    if effective_staged is None:
        if ext in (".csv", ".tsv") or (
            ext not in (".xlsx", ".xlsm", ".docx", ".pptx", ".pdf")
            and working_bytes is not None
            and b"\x00" not in working_bytes[:4096]
        ):
            effective_staged = b""
        else:
            raise PartialRevertError(
                f"'{filename}' is not in the Git index yet. Stage the initial file once before staging individual changes."
            )

    inv_target = _invert_target_for_stage(target)
    updated, raw_summary = revert_document_change(
        base_bytes=working_bytes,
        working_bytes=effective_staged,
        filename=filename,
        target=inv_target,
    )
    return updated, _reword_summary(raw_summary, "Staged")


def unstage_document_change(
    head_bytes: bytes | None,
    staged_bytes: bytes | None,
    filename: str,
    target: dict[str, Any],
) -> tuple[bytes, str]:
    """Revert a single granular change in ``staged_bytes`` back to ``head_bytes`` (leaving disk untouched)."""
    if staged_bytes is None:
        raise PartialRevertError(f"'{filename}' has no staged version in the Git index.")

    updated, raw_summary = revert_document_change(
        base_bytes=head_bytes,
        working_bytes=staged_bytes,
        filename=filename,
        target=target,
    )
    return updated, _reword_summary(raw_summary, "Unstaged")
