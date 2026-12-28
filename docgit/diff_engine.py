"""Document-aware diff engine producing side-by-side, inline, and spreadsheet grid diffs."""

from __future__ import annotations

import difflib
import re
from typing import Any

from docgit.extractors import ExtractedDocument, SheetData, _col_letter, extract_document
from docgit.partial_revert import supports_partial_revert


TOKEN_RE = re.compile(r"\w+|[^\w\s]+|\s+", re.UNICODE)


def _tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text)


def compute_word_spans(
    old_text: str,
    new_text: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Compute word-level spans for left pane, right pane, and merged inline view."""
    old_tokens = _tokenize(old_text)
    new_tokens = _tokenize(new_text)
    sm = difflib.SequenceMatcher(None, old_tokens, new_tokens, autojunk=False)

    left_spans: list[dict[str, Any]] = []
    right_spans: list[dict[str, Any]] = []
    merged_spans: list[dict[str, Any]] = []

    def push(spans: list[dict[str, Any]], kind: str, text: str, op_index: int | None = None):
        if not text:
            return
        if kind == "equal" and spans and spans[-1]["kind"] == "equal":
            spans[-1]["text"] += text
        else:
            item: dict[str, Any] = {"kind": kind, "text": text}
            if op_index is not None:
                item["op_index"] = op_index
            spans.append(item)

    for op_idx, (tag, i1, i2, j1, j2) in enumerate(sm.get_opcodes()):
        old_chunk = "".join(old_tokens[i1:i2])
        new_chunk = "".join(new_tokens[j1:j2])
        if tag == "equal":
            push(left_spans, "equal", old_chunk)
            push(right_spans, "equal", new_chunk)
            push(merged_spans, "equal", old_chunk)
        elif tag == "delete":
            push(left_spans, "del", old_chunk, op_idx)
            push(merged_spans, "del", old_chunk, op_idx)
        elif tag == "insert":
            push(right_spans, "add", new_chunk, op_idx)
            push(merged_spans, "add", new_chunk, op_idx)
        elif tag == "replace":
            push(left_spans, "del", old_chunk, op_idx)
            push(right_spans, "add", new_chunk, op_idx)
            push(merged_spans, "del", old_chunk, op_idx)
            push(merged_spans, "add", new_chunk, op_idx)

    return left_spans, right_spans, merged_spans


def _pair_replace_block(
    old_lines: list[str],
    new_lines: list[str],
    i1: int,
    i2: int,
    j1: int,
    j2: int,
) -> list[tuple[int | None, int | None]]:
    """Pair up lines inside a replace opcode based on similarity."""
    old_len = i2 - i1
    new_len = j2 - j1
    pairs: list[tuple[int | None, int | None]] = []
    common = min(old_len, new_len)
    for k in range(common):
        pairs.append((i1 + k, j1 + k))
    if old_len > common:
        for k in range(common, old_len):
            pairs.append((i1 + k, None))
    elif new_len > common:
        for k in range(common, new_len):
            pairs.append((None, j1 + k))
    return pairs


def _build_row_revert_target(
    status: str,
    o_idx: int | None,
    n_idx: int | None,
    insert_before_n_idx: int | None,
    category: str,
    extension: str,
    base_doc: ExtractedDocument | None,
    compare_doc: ExtractedDocument | None,
    insert_before_o_idx: int | None = None,
) -> dict[str, Any] | None:
    if status == "equal":
        return None
    if category == "text":
        return {
            "kind": "text_line",
            "action": status,
            "left_line": (o_idx + 1) if o_idx is not None else None,
            "right_line": (n_idx + 1) if n_idx is not None else None,
            "insert_before_right_line": (insert_before_n_idx + 1) if insert_before_n_idx is not None else None,
            "insert_before_left_line": (insert_before_o_idx + 1) if insert_before_o_idx is not None else None,
        }

    b_targets = base_doc.line_targets if base_doc else None
    c_targets = compare_doc.line_targets if compare_doc else None
    b_meta = b_targets[o_idx] if (b_targets and o_idx is not None and 0 <= o_idx < len(b_targets)) else None
    c_meta = c_targets[n_idx] if (c_targets and n_idx is not None and 0 <= n_idx < len(c_targets)) else None

    if extension == ".docx":
        if status == "modified" and b_meta and c_meta:
            if b_meta.get("kind") == "docx_table_row" and c_meta.get("kind") == "docx_table_row":
                return {
                    "kind": "docx_table_row",
                    "base_body_index": b_meta["body_index"],
                    "compare_body_index": c_meta["body_index"],
                    "row_index": c_meta["row_index"],
                }
            if "body_index" in b_meta and "body_index" in c_meta:
                return {
                    "kind": "docx_block",
                    "action": "modified",
                    "base_body_index": b_meta["body_index"],
                    "compare_body_index": c_meta["body_index"],
                    "block_kind": c_meta.get("block_kind", "paragraph"),
                }
        elif status == "add" and c_meta:
            if c_meta.get("kind") == "docx_block":
                insert_before_base_body_idx: int | None = None
                if b_targets and insert_before_o_idx is not None:
                    for k in range(insert_before_o_idx, len(b_targets)):
                        if b_targets[k] and "body_index" in b_targets[k]:
                            insert_before_base_body_idx = b_targets[k]["body_index"]
                            break
                return {
                    "kind": "docx_block",
                    "action": "add",
                    "compare_body_index": c_meta["body_index"],
                    "insert_before_base_body_index": insert_before_base_body_idx,
                    "block_kind": c_meta.get("block_kind", "paragraph"),
                }
        elif status == "del" and b_meta:
            if b_meta.get("kind") == "docx_block":
                insert_before_body_idx: int | None = None
                if c_targets and insert_before_n_idx is not None:
                    for k in range(insert_before_n_idx, len(c_targets)):
                        if c_targets[k] and "body_index" in c_targets[k]:
                            insert_before_body_idx = c_targets[k]["body_index"]
                            break
                return {
                    "kind": "docx_block",
                    "action": "del",
                    "base_body_index": b_meta["body_index"],
                    "insert_before_compare_body_index": insert_before_body_idx,
                    "block_kind": b_meta.get("block_kind", "paragraph"),
                }
        return None

    if extension == ".pptx":
        if status == "modified" and b_meta and c_meta and b_meta.get("item_kind") == c_meta.get("item_kind"):
            return {
                "kind": "pptx_item",
                "action": "modified",
                "item_kind": c_meta["item_kind"],
                "slide_index": c_meta.get("slide_index"),
                "shape_index": c_meta.get("shape_index"),
                "para_index": c_meta.get("para_index"),
                "row_index": c_meta.get("row_index"),
                "base_slide_index": b_meta.get("slide_index"),
                "base_shape_index": b_meta.get("shape_index"),
                "base_para_index": b_meta.get("para_index"),
                "base_row_index": b_meta.get("row_index"),
            }
        if status == "add" and c_meta and c_meta.get("item_kind") == "shape_para":
            return {
                "kind": "pptx_item",
                "action": "add",
                "item_kind": "shape_para",
                "slide_index": c_meta.get("slide_index"),
                "shape_index": c_meta.get("shape_index"),
                "para_index": c_meta.get("para_index"),
            }
        if status == "del" and b_meta and b_meta.get("item_kind") == "shape_para":
            return {
                "kind": "pptx_item",
                "action": "del",
                "item_kind": "shape_para",
                "slide_index": b_meta.get("slide_index"),
                "shape_index": b_meta.get("shape_index"),
                "base_slide_index": b_meta.get("slide_index"),
                "base_shape_index": b_meta.get("shape_index"),
                "base_para_index": b_meta.get("para_index"),
            }
        return None

    return None


def diff_extracted_documents(
    base_doc: ExtractedDocument | None,
    compare_doc: ExtractedDocument | None,
    filename: str,
    base_label: str = "Base",
    compare_label: str = "Compare",
) -> dict[str, Any]:
    """Compute a complete structured diff payload for side-by-side, inline, and spreadsheet views."""
    old_lines = base_doc.lines if base_doc else []
    new_lines = compare_doc.lines if compare_doc else []

    category = (compare_doc or base_doc).category if (compare_doc or base_doc) else "text"
    extension = (compare_doc or base_doc).extension if (compare_doc or base_doc) else ""

    sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)

    side_by_side: list[dict[str, Any]] = []
    inline_rows: list[dict[str, Any]] = []

    additions = 0
    deletions = 0
    modifications = 0
    unchanged = 0

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                o_idx = i1 + offset
                n_idx = j1 + offset
                text = old_lines[o_idx]
                row_idx = len(side_by_side)
                side_by_side.append(
                    {
                        "index": row_idx,
                        "status": "equal",
                        "left_line": o_idx + 1,
                        "right_line": n_idx + 1,
                        "left_text": text,
                        "right_text": text,
                        "left_spans": [{"kind": "equal", "text": text}],
                        "right_spans": [{"kind": "equal", "text": text}],
                    }
                )
                inline_rows.append(
                    {
                        "index": len(inline_rows),
                        "status": "equal",
                        "left_line": o_idx + 1,
                        "right_line": n_idx + 1,
                        "text": text,
                        "spans": [{"kind": "equal", "text": text}],
                    }
                )
                unchanged += 1
        elif tag == "delete":
            hunk_target = (
                {
                    "kind": "text_hunk",
                    "base_start": i1,
                    "base_end": i2,
                    "compare_start": j1,
                    "compare_end": j2,
                }
                if (category == "text" and (i2 - i1) > 1)
                else None
            )
            for pos, o_idx in enumerate(range(i1, i2)):
                text = old_lines[o_idx]
                rev = _build_row_revert_target("del", o_idx, None, j1, category, extension, base_doc, compare_doc)
                hunk = hunk_target if pos == 0 else None
                side_by_side.append(
                    {
                        "index": len(side_by_side),
                        "status": "del",
                        "left_line": o_idx + 1,
                        "right_line": None,
                        "left_text": text,
                        "right_text": "",
                        "left_spans": [{"kind": "del", "text": text}],
                        "right_spans": [],
                        "revert_target": rev,
                        "hunk_revert_target": hunk,
                    }
                )
                inline_rows.append(
                    {
                        "index": len(inline_rows),
                        "status": "del",
                        "left_line": o_idx + 1,
                        "right_line": None,
                        "text": text,
                        "spans": [{"kind": "del", "text": text}],
                        "revert_target": rev,
                        "hunk_revert_target": hunk,
                    }
                )
                deletions += 1
        elif tag == "insert":
            hunk_target = (
                {
                    "kind": "text_hunk",
                    "base_start": i1,
                    "base_end": i2,
                    "compare_start": j1,
                    "compare_end": j2,
                }
                if (category == "text" and (j2 - j1) > 1)
                else None
            )
            for pos, n_idx in enumerate(range(j1, j2)):
                text = new_lines[n_idx]
                rev = _build_row_revert_target("add", None, n_idx, n_idx, category, extension, base_doc, compare_doc, insert_before_o_idx=i1)
                hunk = hunk_target if pos == 0 else None
                side_by_side.append(
                    {
                        "index": len(side_by_side),
                        "status": "add",
                        "left_line": None,
                        "right_line": n_idx + 1,
                        "left_text": "",
                        "right_text": text,
                        "left_spans": [],
                        "right_spans": [{"kind": "add", "text": text}],
                        "revert_target": rev,
                        "hunk_revert_target": hunk,
                    }
                )
                inline_rows.append(
                    {
                        "index": len(inline_rows),
                        "status": "add",
                        "left_line": None,
                        "right_line": n_idx + 1,
                        "text": text,
                        "spans": [{"kind": "add", "text": text}],
                        "revert_target": rev,
                        "hunk_revert_target": hunk,
                    }
                )
                additions += 1
        elif tag == "replace":
            pairs = _pair_replace_block(old_lines, new_lines, i1, i2, j1, j2)
            hunk_target = (
                {
                    "kind": "text_hunk",
                    "base_start": i1,
                    "base_end": i2,
                    "compare_start": j1,
                    "compare_end": j2,
                }
                if (category == "text" and len(pairs) > 1)
                else None
            )
            for pos, (o_idx, n_idx) in enumerate(pairs):
                hunk = hunk_target if pos == 0 else None
                if o_idx is not None and n_idx is not None:
                    o_text = old_lines[o_idx]
                    n_text = new_lines[n_idx]
                    rev = _build_row_revert_target("modified", o_idx, n_idx, n_idx, category, extension, base_doc, compare_doc)
                    # For .docx headings/list items, strip matching synthetic "# " / "- " prefix before
                    # computing word op_indices so they align 1-to-1 with raw Word paragraph text!
                    docx_prefix = ""
                    if rev and rev.get("kind") == "docx_block" and rev.get("action") == "modified":
                        m_o = re.match(r"^(#{1,6} |- )", o_text)
                        m_n = re.match(r"^(#{1,6} |- )", n_text)
                        if m_o and m_n and m_o.group(1) == m_n.group(1):
                            docx_prefix = m_o.group(1)
                    if docx_prefix:
                        p_len = len(docx_prefix)
                        ls, rs, ms = compute_word_spans(o_text[p_len:], n_text[p_len:])
                        prefix_sp = {"kind": "equal", "text": docx_prefix}
                        left_spans = [prefix_sp] + ls
                        right_spans = [prefix_sp] + rs
                        merged_spans = [prefix_sp] + ms
                    else:
                        left_spans, right_spans, merged_spans = compute_word_spans(o_text, n_text)
                    side_by_side.append(
                        {
                            "index": len(side_by_side),
                            "status": "modified",
                            "left_line": o_idx + 1,
                            "right_line": n_idx + 1,
                            "left_text": o_text,
                            "right_text": n_text,
                            "left_spans": left_spans,
                            "right_spans": right_spans,
                            "revert_target": rev,
                            "hunk_revert_target": hunk,
                        }
                    )
                    inline_rows.append(
                        {
                            "index": len(inline_rows),
                            "status": "modified",
                            "left_line": o_idx + 1,
                            "right_line": n_idx + 1,
                            "text": n_text,
                            "old_text": o_text,
                            "spans": merged_spans,
                            "revert_target": rev,
                            "hunk_revert_target": hunk,
                        }
                    )
                    modifications += 1
                elif o_idx is not None:
                    o_text = old_lines[o_idx]
                    rev = _build_row_revert_target("del", o_idx, None, j2, category, extension, base_doc, compare_doc)
                    side_by_side.append(
                        {
                            "index": len(side_by_side),
                            "status": "del",
                            "left_line": o_idx + 1,
                            "right_line": None,
                            "left_text": o_text,
                            "right_text": "",
                            "left_spans": [{"kind": "del", "text": o_text}],
                            "right_spans": [],
                            "revert_target": rev,
                            "hunk_revert_target": hunk,
                        }
                    )
                    inline_rows.append(
                        {
                            "index": len(inline_rows),
                            "status": "del",
                            "left_line": o_idx + 1,
                            "right_line": None,
                            "text": o_text,
                            "spans": [{"kind": "del", "text": o_text}],
                            "revert_target": rev,
                            "hunk_revert_target": hunk,
                        }
                    )
                    deletions += 1
                elif n_idx is not None:
                    n_text = new_lines[n_idx]
                    rev = _build_row_revert_target("add", None, n_idx, n_idx, category, extension, base_doc, compare_doc, insert_before_o_idx=i2)
                    side_by_side.append(
                        {
                            "index": len(side_by_side),
                            "status": "add",
                            "left_line": None,
                            "right_line": n_idx + 1,
                            "left_text": "",
                            "right_text": n_text,
                            "left_spans": [],
                            "right_spans": [{"kind": "add", "text": n_text}],
                            "revert_target": rev,
                            "hunk_revert_target": hunk,
                        }
                    )
                    inline_rows.append(
                        {
                            "index": len(inline_rows),
                            "status": "add",
                            "left_line": None,
                            "right_line": n_idx + 1,
                            "text": n_text,
                            "spans": [{"kind": "add", "text": n_text}],
                            "revert_target": rev,
                            "hunk_revert_target": hunk,
                        }
                    )
                    additions += 1

    # Map sections to diff row indices and detect whether each section has changes
    target_doc = compare_doc if (compare_doc and compare_doc.sections) else base_doc
    use_right = target_doc is compare_doc and compare_doc is not None
    sections_nav: list[dict[str, Any]] = []
    if target_doc:
        for sec in target_doc.sections:
            row_idx = 0
            has_changes = False
            found = False
            for r in side_by_side:
                line_no = r["right_line"] if use_right else r["left_line"]
                if line_no is not None and sec.start_line <= line_no <= sec.end_line:
                    if not found:
                        row_idx = r["index"]
                        found = True
                    if r["status"] != "equal":
                        has_changes = True
            sections_nav.append(
                {
                    "id": sec.id,
                    "title": sec.title,
                    "kind": sec.kind,
                    "row_index": row_idx,
                    "has_changes": has_changes,
                }
            )

    # Compute spreadsheet cell-by-cell diff if applicable
    sheet_diffs: list[dict[str, Any]] | None = None
    if (base_doc and base_doc.sheets is not None) or (compare_doc and compare_doc.sheets is not None):
        sheet_diffs = _diff_spreadsheets(
            base_doc.sheets if base_doc and base_doc.sheets is not None else [],
            compare_doc.sheets if compare_doc and compare_doc.sheets is not None else [],
        )

    is_identical = (additions == 0 and deletions == 0 and modifications == 0)
    if sheet_diffs:
        if any(s["status"] != "equal" for s in sheet_diffs):
            is_identical = False

    return {
        "filename": filename,
        "extension": extension,
        "category": category,
        "base_label": base_label,
        "compare_label": compare_label,
        "base_metadata": base_doc.metadata if base_doc else {},
        "compare_metadata": compare_doc.metadata if compare_doc else {},
        "base_exists": base_doc is not None,
        "compare_exists": compare_doc is not None,
        "is_binary_only": bool(
            (base_doc and base_doc.is_binary_only) or (compare_doc and compare_doc.is_binary_only)
        ),
        "is_identical": is_identical,
        "can_partial_revert": supports_partial_revert(filename),
        "stats": {
            "additions": additions,
            "deletions": deletions,
            "modifications": modifications,
            "unchanged": unchanged,
            "total_changes": additions + deletions + modifications,
        },
        "sections": sections_nav,
        "side_by_side": side_by_side,
        "inline": inline_rows,
        "sheet_diffs": sheet_diffs,
    }


def _diff_spreadsheets(
    base_sheets: list[SheetData],
    compare_sheets: list[SheetData],
) -> list[dict[str, Any]]:
    base_map = {s.name: s for s in base_sheets}
    comp_map = {s.name: s for s in compare_sheets}

    # Preserve ordering: compare sheets first, then removed sheets
    ordered_names: list[str] = []
    for s in compare_sheets:
        if s.name not in ordered_names:
            ordered_names.append(s.name)
    for s in base_sheets:
        if s.name not in ordered_names:
            ordered_names.append(s.name)

    result: list[dict[str, Any]] = []
    for name in ordered_names:
        b_sheet = base_map.get(name)
        c_sheet = comp_map.get(name)
        b_rows = b_sheet.rows if b_sheet else []
        c_rows = c_sheet.rows if c_sheet else []

        max_rows = max(len(b_rows), len(c_rows))
        max_cols = max(
            max((len(r) for r in b_rows), default=0),
            max((len(r) for r in c_rows), default=0),
        )
        columns = [_col_letter(c) for c in range(max_cols)]

        diff_rows: list[dict[str, Any]] = []
        added_cells = 0
        removed_cells = 0
        modified_cells = 0
        changed_rows = 0

        for r_idx in range(max_rows):
            b_row = b_rows[r_idx] if r_idx < len(b_rows) else []
            c_row = c_rows[r_idx] if r_idx < len(c_rows) else []
            cells: list[dict[str, Any]] = []
            row_has_change = False
            row_only_added = r_idx >= len(b_rows)
            row_only_removed = r_idx >= len(c_rows)

            for c_idx in range(max_cols):
                old_val = b_row[c_idx] if c_idx < len(b_row) else ""
                new_val = c_row[c_idx] if c_idx < len(c_row) else ""
                if old_val == new_val:
                    cell_status = "equal"
                elif old_val == "" and new_val != "":
                    cell_status = "add"
                    added_cells += 1
                    row_has_change = True
                elif old_val != "" and new_val == "":
                    cell_status = "del"
                    removed_cells += 1
                    row_has_change = True
                else:
                    cell_status = "modified"
                    modified_cells += 1
                    row_has_change = True

                cells.append(
                    {
                        "col": columns[c_idx],
                        "old_value": old_val,
                        "new_value": new_val,
                        "status": cell_status,
                    }
                )

            if row_only_added and row_has_change:
                row_status = "add"
            elif row_only_removed and row_has_change:
                row_status = "del"
            elif row_has_change:
                row_status = "modified"
            else:
                row_status = "equal"

            if row_has_change:
                changed_rows += 1

            diff_rows.append(
                {
                    "row_number": r_idx + 1,
                    "status": row_status,
                    "cells": cells,
                }
            )

        if b_sheet is None:
            sheet_status = "add"
        elif c_sheet is None:
            sheet_status = "del"
        elif added_cells or removed_cells or modified_cells:
            sheet_status = "modified"
        else:
            sheet_status = "equal"

        result.append(
            {
                "name": name,
                "status": sheet_status,
                "columns": columns,
                "rows": diff_rows,
                "stats": {
                    "added_cells": added_cells,
                    "removed_cells": removed_cells,
                    "modified_cells": modified_cells,
                    "changed_rows": changed_rows,
                    "total_rows": max_rows,
                },
            }
        )

    return result


def diff_raw_bytes(
    base_bytes: bytes | None,
    compare_bytes: bytes | None,
    filename: str,
    base_label: str = "Base",
    compare_label: str = "Compare",
) -> dict[str, Any]:
    """Convenience helper to extract and diff two byte payloads directly."""
    base_doc = extract_document(base_bytes, filename) if base_bytes is not None else None
    compare_doc = extract_document(compare_bytes, filename) if compare_bytes is not None else None
    return diff_extracted_documents(
        base_doc=base_doc,
        compare_doc=compare_doc,
        filename=filename,
        base_label=base_label,
        compare_label=compare_label,
    )
