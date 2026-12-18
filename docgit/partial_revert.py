"""Granular partial revert engine for editable documents.

Allows rolling back individual changes in a working-tree document to match a base
Git revision while leaving all other edits in the file intact:
- Excel (.xlsx, .xlsm): individual cell or entire row (preserving styles & formulas)
- Delimited spreadsheets (.csv, .tsv): individual cell or entire row
- Word (.docx): individual paragraph, heading, embedded image, table, table row, or table cell
  (via OOXML element cloning with relationship preservation)
- PowerPoint (.pptx): slide title, text paragraph, table row, or speaker notes
- Plain / structured text (.md, .txt, .json, .yaml, .yml, .xml, .html, .rst, .ini, .toml, .log):
  individual line or diff hunk (preserving line endings & BOM)
"""

from __future__ import annotations

import copy
import csv
import io
import json
from pathlib import Path
from typing import Any

from docgit.extractors import SUPPORTED_EXTENSIONS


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
    *{ext for ext, cat in SUPPORTED_EXTENSIONS.items() if cat == "text"},
}


class PartialRevertError(ValueError):
    """Raised when a granular revert cannot be applied."""


def supports_partial_revert(filename: str) -> bool:
    ext = Path(filename).suffix.lower()
    return ext in PARTIAL_REVERT_EXTENSIONS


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

    if kind in ("sheet_cell", "sheet_row"):
        if ext in (".xlsx", ".xlsm"):
            return _revert_xlsx(base_bytes, working_bytes, ext, target)
        if ext in (".csv", ".tsv"):
            return _revert_delimited(base_bytes, working_bytes, "\t" if ext == ".tsv" else ",", target)
        raise PartialRevertError(f"Cell/row revert is not supported for '{ext}' files.")

    if kind in ("docx_block", "docx_table_cell", "docx_table_row"):
        if ext != ".docx":
            raise PartialRevertError(f"Word block revert is only supported for .docx files (got '{ext}').")
        return _revert_docx(base_bytes, working_bytes, target)

    if kind == "pptx_item":
        if ext != ".pptx":
            raise PartialRevertError(f"Slide revert is only supported for .pptx files (got '{ext}').")
        return _revert_pptx(base_bytes, working_bytes, target)

    if kind in ("text_line", "text_hunk"):
        if ext not in PARTIAL_REVERT_EXTENSIONS or ext in (".xlsx", ".xlsm", ".docx", ".pptx"):
            # Allow generic UTF-8 text files if not binary
            if b"\x00" in working_bytes[:4096]:
                raise PartialRevertError(f"Line revert is not supported for binary file '{filename}'.")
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
