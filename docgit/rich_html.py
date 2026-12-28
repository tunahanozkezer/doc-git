"""Rich formatted HTML diff engine for .docx documents.

Preserves headings, bold/italic/underline/colors, styled tables, and embedded pictures
as inline data URLs — producing both Side-by-Side formatted HTML and In-Line Track-Changes
formatted HTML (works with zero external Office dependencies!).
"""

from __future__ import annotations

import base64
import difflib
import hashlib
import html
import io
from dataclasses import dataclass
from typing import Any

from docgit.diff_engine import compute_word_spans


BLIP_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
EMBED_ATTR = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
SHD_TAG = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}shd"
FILL_ATTR = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}fill"


@dataclass
class RichBlock:
    kind: str  # "heading" | "paragraph" | "table" | "image"
    signature: str
    plain_text: str
    html_clean: str
    meta: dict[str, Any]
    body_index: int = 0


def _render_spans_html(spans: list[dict[str, str]], mode: str) -> str:
    parts: list[str] = []
    for sp in spans:
        esc = html.escape(sp["text"])
        k = sp["kind"]
        if k == "equal":
            parts.append(esc)
        elif k == "del":
            if mode in ("inline", "left"):
                parts.append(f'<del class="dg-del">{esc}</del>')
        elif k == "add":
            if mode in ("inline", "right"):
                parts.append(f'<ins class="dg-add">{esc}</ins>')
    return "".join(parts)


def _extract_run_html(run: Any) -> str:
    txt = html.escape(run.text or "")
    if not txt:
        return ""
    styles: list[str] = []
    if run.font and run.font.color and run.font.color.rgb:
        styles.append(f"color:#{run.font.color.rgb}")
    if run.font and run.font.size:
        pt = run.font.size.pt
        if pt and 7 <= pt <= 48:
            styles.append(f"font-size:{pt:.1f}pt")
    out = txt.replace("\n", "<br/>")
    if run.bold:
        out = f"<strong>{out}</strong>"
    if run.italic:
        out = f"<em>{out}</em>"
    if run.underline:
        out = f"<u>{out}</u>"
    if run.font and run.font.strike:
        out = f"<s>{out}</s>"
    if styles:
        out = f'<span style="{";".join(styles)}">{out}</span>'
    return out


def _extract_images_from_element(elm: Any, doc: Any) -> list[dict[str, Any]]:
    images: list[dict[str, Any]] = []
    for blip in elm.iter(BLIP_NS):
        rid = blip.attrib.get(EMBED_ATTR)
        if not rid or rid not in doc.part.related_parts:
            continue
        part = doc.part.related_parts[rid]
        blob: bytes = part.blob
        content_type = getattr(part, "content_type", "image/png") or "image/png"
        sha = hashlib.sha256(blob).hexdigest()[:16]
        b64 = base64.b64encode(blob).decode("ascii")
        images.append(
            {
                "sha": sha,
                "data_url": f"data:{content_type};base64,{b64}",
                "content_type": content_type,
                "size_bytes": len(blob),
            }
        )
    return images


def _get_cell_shading(cell: Any) -> str | None:
    tc_pr = cell._tc.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tcPr")
    if tc_pr is None:
        return None
    shd = tc_pr.find(SHD_TAG)
    if shd is None:
        return None
    fill = shd.attrib.get(FILL_ATTR)
    if fill and fill.lower() not in ("auto", "ffffff"):
        return f"#{fill}"
    return None


def _parse_docx_blocks(data: bytes) -> list[RichBlock]:
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(data))
    blocks: list[RichBlock] = []

    for body_idx, child in enumerate(doc.element.body.iterchildren()):
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            imgs = _extract_images_from_element(child, doc)
            for img in imgs:
                img_html = (
                    f'<figure class="dg-figure">'
                    f'<img src="{img["data_url"]}" alt="Embedded document image" class="dg-img" />'
                    f"</figure>"
                )
                blocks.append(
                    RichBlock(
                        kind="image",
                        signature=f"IMG:{img['sha']}",
                        plain_text=f"[Image {img['sha']}]",
                        html_clean=img_html,
                        meta=img,
                        body_index=body_idx,
                    )
                )

            plain = p.text.strip()
            if not plain:
                continue

            inner_html = "".join(_extract_run_html(r) for r in p.runs) or html.escape(plain)
            style_name = (p.style.name or "").lower() if p.style else ""
            if style_name.startswith("heading") or style_name == "title":
                level = 1
                for ch in style_name:
                    if ch.isdigit():
                        level = min(4, max(1, int(ch)))
                        break
                tag = f"h{level}"
                blocks.append(
                    RichBlock(
                        kind="heading",
                        signature=f"H{level}:{plain}",
                        plain_text=plain,
                        html_clean=f'<{tag} class="dg-h{level}">{inner_html}</{tag}>',
                        meta={"tag": tag, "level": level},
                        body_index=body_idx,
                    )
                )
            elif "list" in style_name:
                blocks.append(
                    RichBlock(
                        kind="paragraph",
                        signature=f"LI:{plain}",
                        plain_text=plain,
                        html_clean=f'<p class="dg-li">• {inner_html}</p>',
                        meta={"tag": "p", "class": "dg-li", "bullet": True},
                        body_index=body_idx,
                    )
                )
            else:
                blocks.append(
                    RichBlock(
                        kind="paragraph",
                        signature=f"P:{plain}",
                        plain_text=plain,
                        html_clean=f'<p class="dg-p">{inner_html}</p>',
                        meta={"tag": "p", "class": "dg-p", "bullet": False},
                        body_index=body_idx,
                    )
                )

        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows_data: list[list[dict[str, Any]]] = []
            flat_sig_parts: list[str] = []
            for r_idx, row in enumerate(tbl.rows):
                row_cells: list[dict[str, Any]] = []
                for cell in row.cells:
                    txt = " ".join(cell.text.split())
                    bg = _get_cell_shading(cell)
                    cell_imgs = _extract_images_from_element(cell._tc, doc)
                    row_cells.append({"text": txt, "bg": bg, "images": cell_imgs})
                    flat_sig_parts.append(txt)
                rows_data.append(row_cells)

            tbl_html = _render_table_clean(rows_data)
            blocks.append(
                RichBlock(
                    kind="table",
                    signature="TBL:" + "|".join(flat_sig_parts),
                    plain_text="\n".join(" | ".join(c["text"] for c in r) for r in rows_data),
                    html_clean=tbl_html,
                    meta={"rows": rows_data},
                    body_index=body_idx,
                )
            )

    return blocks


def _render_table_clean(rows_data: list[list[dict[str, Any]]], extra_class: str = "") -> str:
    html_rows: list[str] = []
    for r_idx, row in enumerate(rows_data):
        tag = "th" if r_idx == 0 else "td"
        cells_html = []
        for cell in row:
            style = f' style="background:{cell["bg"]}"' if cell.get("bg") else ""
            imgs_html = "".join(
                f'<img src="{im["data_url"]}" class="dg-cell-img" />' for im in cell.get("images", [])
            )
            cells_html.append(f"<{tag}{style}>{html.escape(cell['text'])}{imgs_html}</{tag}>")
        html_rows.append(f"<tr>{''.join(cells_html)}</tr>")
    cls = f"dg-table {extra_class}".strip()
    return f'<div class="dg-table-wrap"><table class="{cls}">{"".join(html_rows)}</table></div>'


def _diff_table_html(
    old_rows: list[list[dict[str, Any]]],
    new_rows: list[list[dict[str, Any]]],
) -> tuple[str, str, str]:
    """Return (left_html, right_html, inline_html) for a modified table preserving full table layout."""
    max_r = max(len(old_rows), len(new_rows))
    max_c = max(
        max((len(r) for r in old_rows), default=0),
        max((len(r) for r in new_rows), default=0),
    )

    left_trs: list[str] = []
    right_trs: list[str] = []
    inline_trs: list[str] = []

    for r in range(max_r):
        o_row = old_rows[r] if r < len(old_rows) else None
        n_row = new_rows[r] if r < len(new_rows) else None
        tag = "th" if r == 0 else "td"
        l_tds, r_tds, i_tds = [], [], []

        for c in range(max_c):
            o_cell = o_row[c] if (o_row and c < len(o_row)) else None
            n_cell = n_row[c] if (n_row and c < len(n_row)) else None
            o_txt = o_cell["text"] if o_cell else ""
            n_txt = n_cell["text"] if n_cell else ""
            o_bg = o_cell.get("bg") if o_cell else None
            n_bg = n_cell.get("bg") if n_cell else None

            if o_row is None:
                l_tds.append(f'<{tag} class="dg-cell-empty"></{tag}>')
                r_tds.append(f'<{tag} class="dg-cell-add">{html.escape(n_txt)}</{tag}>')
                i_tds.append(f'<{tag} class="dg-cell-add"><ins class="dg-add">{html.escape(n_txt)}</ins></{tag}>')
            elif n_row is None:
                l_tds.append(f'<{tag} class="dg-cell-del">{html.escape(o_txt)}</{tag}>')
                r_tds.append(f'<{tag} class="dg-cell-empty"></{tag}>')
                i_tds.append(f'<{tag} class="dg-cell-del"><del class="dg-del">{html.escape(o_txt)}</del></{tag}>')
            elif o_txt == n_txt:
                l_style = f' style="background:{o_bg}"' if o_bg else ""
                n_style = f' style="background:{n_bg}"' if n_bg else ""
                esc = html.escape(n_txt)
                l_tds.append(f"<{tag}{l_style}>{esc}</{tag}>")
                r_tds.append(f"<{tag}{n_style}>{esc}</{tag}>")
                i_tds.append(f"<{tag}{n_style}>{esc}</{tag}>")
            else:
                l_spans, r_spans, m_spans = compute_word_spans(o_txt, n_txt)
                l_tds.append(f'<{tag} class="dg-cell-mod-del">{_render_spans_html(l_spans, "left")}</{tag}>')
                r_tds.append(f'<{tag} class="dg-cell-mod-add">{_render_spans_html(r_spans, "right")}</{tag}>')
                i_tds.append(f'<{tag} class="dg-cell-mod">{_render_spans_html(m_spans, "inline")}</{tag}>')

        left_trs.append(f"<tr>{''.join(l_tds)}</tr>")
        right_trs.append(f"<tr>{''.join(r_tds)}</tr>")
        inline_trs.append(f"<tr>{''.join(i_tds)}</tr>")

    return (
        f'<div class="dg-table-wrap"><table class="dg-table">{"".join(left_trs)}</table></div>',
        f'<div class="dg-table-wrap"><table class="dg-table">{"".join(right_trs)}</table></div>',
        f'<div class="dg-table-wrap"><table class="dg-table">{"".join(inline_trs)}</table></div>',
    )


def _wrap_block_text(block: RichBlock, inner_html: str) -> str:
    if block.kind == "heading":
        tag = block.meta["tag"]
        lvl = block.meta["level"]
        return f'<{tag} class="dg-h{lvl}">{inner_html}</{tag}>'
    bullet = "• " if block.meta.get("bullet") else ""
    cls = block.meta.get("class", "dg-p")
    return f'<p class="{cls}">{bullet}{inner_html}</p>'


def _build_table_diff_data(
    old_rows: list[list[dict[str, Any]]],
    new_rows: list[list[dict[str, Any]]],
    base_body_index: int,
    compare_body_index: int,
) -> dict[str, Any]:
    """Build structured cell-by-cell table diff data with granular revert targets."""
    max_r = max(len(old_rows), len(new_rows))
    max_c = max(
        max((len(r) for r in old_rows), default=0),
        max((len(r) for r in new_rows), default=0),
    )
    rows: list[dict[str, Any]] = []
    for r in range(max_r):
        o_row = old_rows[r] if r < len(old_rows) else None
        n_row = new_rows[r] if r < len(new_rows) else None
        row_cells: list[dict[str, Any]] = []
        row_changed = False

        for c in range(max_c):
            o_cell = o_row[c] if (o_row and c < len(o_row)) else None
            n_cell = n_row[c] if (n_row and c < len(n_row)) else None
            o_txt = o_cell["text"] if o_cell else ""
            n_txt = n_cell["text"] if n_cell else ""
            o_bg = o_cell.get("bg") if o_cell else None
            n_bg = n_cell.get("bg") if n_cell else None

            if o_row is None:
                c_status = "add"
                l_html = ""
                r_html = html.escape(n_txt)
                i_html = f'<ins class="dg-add">{html.escape(n_txt)}</ins>'
                row_changed = True
                cell_rev = None
            elif n_row is None:
                c_status = "del"
                l_html = html.escape(o_txt)
                r_html = ""
                i_html = f'<del class="dg-del">{html.escape(o_txt)}</del>'
                row_changed = True
                cell_rev = None
            elif o_txt == n_txt:
                c_status = "equal"
                esc = html.escape(n_txt)
                l_html = esc
                r_html = esc
                i_html = esc
                cell_rev = None
            else:
                c_status = "modified"
                l_spans, r_spans, m_spans = compute_word_spans(o_txt, n_txt)
                l_html = _render_spans_html(l_spans, "left")
                r_html = _render_spans_html(r_spans, "right")
                i_html = _render_spans_html(m_spans, "inline")
                row_changed = True
                cell_rev = {
                    "kind": "docx_table_cell",
                    "base_body_index": base_body_index,
                    "compare_body_index": compare_body_index,
                    "row_index": r,
                    "col_index": c,
                }

            row_cells.append(
                {
                    "col_index": c,
                    "status": c_status,
                    "old_text": o_txt,
                    "new_text": n_txt,
                    "old_bg": o_bg,
                    "new_bg": n_bg,
                    "left_html": l_html,
                    "right_html": r_html,
                    "inline_html": i_html,
                    "revert_target": cell_rev,
                }
            )

        if o_row is None:
            r_status = "add"
        elif n_row is None:
            r_status = "del"
        elif row_changed:
            r_status = "modified"
        else:
            r_status = "equal"

        rows.append(
            {
                "row_index": r,
                "is_header": r == 0,
                "status": r_status,
                "revert_target": (
                    {
                        "kind": "docx_table_row",
                        "base_body_index": base_body_index,
                        "compare_body_index": compare_body_index,
                        "row_index": r,
                    }
                    if r_status != "equal"
                    else None
                ),
                "cells": row_cells,
            }
        )

    return {
        "base_body_index": base_body_index,
        "compare_body_index": compare_body_index,
        "rows": rows,
    }


def compute_rich_html_diff(
    base_bytes: bytes | None,
    compare_bytes: bytes | None,
    filename: str,
) -> dict[str, Any]:
    """Build rich formatted Side-by-Side & In-Line HTML diffs preserving tables and images."""
    if not filename.lower().endswith(".docx"):
        return {"available": False, "blocks": []}

    old_blocks = _parse_docx_blocks(base_bytes) if base_bytes else []
    new_blocks = _parse_docx_blocks(compare_bytes) if compare_bytes else []

    old_sigs = [b.signature for b in old_blocks]
    new_sigs = [b.signature for b in new_blocks]
    sm = difflib.SequenceMatcher(None, old_sigs, new_sigs, autojunk=False)

    diff_blocks: list[dict[str, Any]] = []

    def push_block(
        status: str,
        kind: str,
        left_html: str,
        right_html: str,
        inline_html: str,
        revert_target: dict[str, Any] | None = None,
        table_diff: dict[str, Any] | None = None,
        word_spans: dict[str, Any] | None = None,
    ):
        item: dict[str, Any] = {
            "index": len(diff_blocks),
            "status": status,
            "kind": kind,
            "left_html": left_html,
            "right_html": right_html,
            "inline_html": inline_html,
            "revert_target": revert_target,
        }
        if table_diff is not None:
            item["table_diff"] = table_diff
        if word_spans is not None:
            item["word_spans"] = word_spans
        diff_blocks.append(item)

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        next_comp_body_idx = new_blocks[j2].body_index if j2 < len(new_blocks) else None
        next_base_body_idx = old_blocks[i2].body_index if i2 < len(old_blocks) else None
        if tag == "equal":
            for k in range(i2 - i1):
                b = new_blocks[j1 + k]
                push_block("equal", b.kind, b.html_clean, b.html_clean, b.html_clean)
        elif tag == "delete":
            for i in range(i1, i2):
                b = old_blocks[i]
                wrapped = f'<div class="dg-block-del">{b.html_clean}</div>'
                rev = {
                    "kind": "docx_block",
                    "action": "del",
                    "base_body_index": b.body_index,
                    "insert_before_compare_body_index": next_comp_body_idx,
                    "block_kind": b.kind,
                }
                push_block("del", b.kind, wrapped, "", wrapped, revert_target=rev)
        elif tag == "insert":
            for j in range(j1, j2):
                b = new_blocks[j]
                wrapped = f'<div class="dg-block-add">{b.html_clean}</div>'
                rev = {
                    "kind": "docx_block",
                    "action": "add",
                    "compare_body_index": b.body_index,
                    "insert_before_base_body_index": next_base_body_idx,
                    "block_kind": b.kind,
                }
                push_block("add", b.kind, "", wrapped, wrapped, revert_target=rev)
        elif tag == "replace":
            old_slice = old_blocks[i1:i2]
            new_slice = new_blocks[j1:j2]
            common = min(len(old_slice), len(new_slice))
            for k in range(common):
                ob = old_slice[k]
                nb = new_slice[k]
                rev = {
                    "kind": "docx_block",
                    "action": "modified",
                    "base_body_index": ob.body_index,
                    "compare_body_index": nb.body_index,
                    "block_kind": nb.kind,
                }
                if ob.kind == "table" and nb.kind == "table":
                    lh, rh, ih = _diff_table_html(ob.meta["rows"], nb.meta["rows"])
                    td = _build_table_diff_data(ob.meta["rows"], nb.meta["rows"], ob.body_index, nb.body_index)
                    push_block("modified", "table", lh, rh, ih, revert_target=rev, table_diff=td)
                elif ob.kind == "image" and nb.kind == "image":
                    lh = f'<div class="dg-img-del"><span class="dg-img-tag">Previous Image</span>{ob.html_clean}</div>'
                    rh = f'<div class="dg-img-add"><span class="dg-img-tag">Updated Image</span>{nb.html_clean}</div>'
                    ih = f'<div class="dg-img-pair">{lh}{rh}</div>'
                    push_block("modified", "image", lh, rh, ih, revert_target=rev)
                elif ob.kind in ("heading", "paragraph") and nb.kind in ("heading", "paragraph"):
                    ls, rs, ms = compute_word_spans(ob.plain_text, nb.plain_text)
                    lh = _wrap_block_text(ob, _render_spans_html(ls, "left"))
                    rh = _wrap_block_text(nb, _render_spans_html(rs, "right"))
                    ih = _wrap_block_text(nb, _render_spans_html(ms, "inline"))
                    ws_meta = {
                        "tag": nb.meta.get("tag", "p"),
                        "level": nb.meta.get("level"),
                        "bullet": bool(nb.meta.get("bullet")),
                        "left_spans": ls,
                        "right_spans": rs,
                        "inline_spans": ms,
                    }
                    push_block("modified", nb.kind, lh, rh, ih, revert_target=rev, word_spans=ws_meta)
                else:
                    lh = f'<div class="dg-block-del">{ob.html_clean}</div>'
                    rh = f'<div class="dg-block-add">{nb.html_clean}</div>'
                    push_block("modified", nb.kind, lh, rh, lh + rh, revert_target=rev)
            for k in range(common, len(old_slice)):
                ob = old_slice[k]
                wrapped = f'<div class="dg-block-del">{ob.html_clean}</div>'
                rev = {
                    "kind": "docx_block",
                    "action": "del",
                    "base_body_index": ob.body_index,
                    "insert_before_compare_body_index": next_comp_body_idx,
                    "block_kind": ob.kind,
                }
                push_block("del", ob.kind, wrapped, "", wrapped, revert_target=rev)
            for k in range(common, len(new_slice)):
                nb = new_slice[k]
                wrapped = f'<div class="dg-block-add">{nb.html_clean}</div>'
                rev = {
                    "kind": "docx_block",
                    "action": "add",
                    "compare_body_index": nb.body_index,
                    "insert_before_base_body_index": next_base_body_idx,
                    "block_kind": nb.kind,
                }
                push_block("add", nb.kind, "", wrapped, wrapped, revert_target=rev)

    return {
        "available": True,
        "filename": filename,
        "blocks": diff_blocks,
    }
