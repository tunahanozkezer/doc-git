"""Map visual diff bounding boxes on rendered PDF pages to granular partial-revert targets.

Supports:
- Native PDF (.pdf): exact page-level (`pdf_page`) and rectangular region-level (`pdf_region`) targets
- Word (.docx): matches visual regions to changed paragraphs, headings, embedded images, table rows,
  and table cells from `rich_html`
- Excel (.xlsx, .xlsm): matches visual regions to changed spreadsheet cells and rows from `diff_engine`
- PowerPoint (.pptx): matches visual regions on each slide using both text and normalized shape geometry
"""

from __future__ import annotations

import difflib
import html
import io
import re
from pathlib import Path
from typing import Any

from docgit.partial_revert import supports_partial_revert


_TAG_RE = re.compile(r"<[^>]+>")
_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_SPAN_TOKEN_RE = re.compile(r"\w+|[^\w\s]+|\s+", re.UNICODE)
_NUM_STRIP_RE = re.compile(r"[,$€£¥%\s]")


def _clean_text(text: str) -> str:
    return " ".join(text.split()).strip()


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    no_tags = _TAG_RE.sub(" ", raw)
    unescaped = html.unescape(no_tags)
    cleaned = _clean_text(unescaped)
    if cleaned.startswith("• "):
        cleaned = cleaned[2:].strip()
    return cleaned


def _norm(text: str) -> str:
    return _clean_text(text).lower()


def _norm_num(text: str) -> str:
    s = _clean_text(text)
    # Strip formula suffix like "46500 [=SUM(B2:B5)]"
    if " [=" in s:
        s = s.split(" [=", 1)[0].strip()
    return _NUM_STRIP_RE.sub("", s).lower()


def _tokens(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


def _short_snippet(text: str, max_len: int = 28) -> str:
    s = _clean_text(text)
    if len(s) <= max_len:
        return s
    return s[: max_len - 1].rstrip() + "…"


def _format_change_label(old_text: str, new_text: str, fallback: str) -> str:
    o = _short_snippet(old_text)
    n = _short_snippet(new_text)
    if o and n and o != n:
        return f'"{o}" → "{n}"'
    if n and not o:
        return f'+ "{n}"'
    if o and not n:
        return f'− "{o}"'
    if n:
        return f'"{n}"'
    return fallback


def _rect_overlap_ratio(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0 = max(ax0, bx0)
    iy0 = max(ay0, by0)
    ix1 = min(ax1, bx1)
    iy1 = min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1e-6, (ax1 - ax0) * (ay1 - ay0))
    return inter / area_a


def _extract_pdf_clip_text(pdf_page: Any | None, rect: Any) -> str:
    if pdf_page is None:
        return ""
    try:
        clipped = rect & pdf_page.rect
        if clipped.is_empty:
            return ""
        # Use word bboxes filtered by substantial vertical overlap so descenders from adjacent lines aren't captured
        words = pdf_page.get_text("words", clip=clipped)
        kept: list[tuple[float, float, str]] = []
        for w in words:
            wx0, wy0, wx1, wy1, text = float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4])
            wh = max(1e-3, wy1 - wy0)
            ww = max(1e-3, wx1 - wx0)
            inter_h = max(0.0, min(wy1, clipped.y1) - max(wy0, clipped.y0))
            inter_w = max(0.0, min(wx1, clipped.x1) - max(wx0, clipped.x0))
            if (inter_h / wh) >= 0.45 and (inter_w / ww) >= 0.35:
                kept.append((round(wy0 / 4.0), wx0, text))
        if kept:
            kept.sort(key=lambda item: (item[0], item[1]))
            return _clean_text(" ".join(item[2] for item in kept))
        return _clean_text(pdf_page.get_text("text", clip=clipped))
    except Exception:
        return ""


def _page_image_rects(pdf_page: Any | None) -> list[tuple[float, float, float, float]]:
    if pdf_page is None:
        return []
    rects: list[tuple[float, float, float, float]] = []
    try:
        for info in pdf_page.get_image_info(xrefs=False):
            bbox = info.get("bbox")
            if bbox and len(bbox) == 4:
                rects.append((float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])))
    except Exception:
        pass
    return rects


def _combine_targets(
    targets: list[dict[str, Any]],
    batch_label: str,
) -> dict[str, Any] | None:
    if not targets:
        return None
    if len(targets) == 1:
        return targets[0]
    return {
        "kind": "batch",
        "targets": targets,
        "label": batch_label,
    }


class VisualTargetResolver:
    """Precomputes document diff candidates once and maps each visual page region to a revert target."""

    def __init__(
        self,
        base_bytes: bytes | None,
        compare_bytes: bytes | None,
        filename: str,
    ) -> None:
        self.filename = filename
        self.ext = Path(filename).suffix.lower()
        self.supported = supports_partial_revert(filename)

        self._docx_text_cands: list[dict[str, Any]] = []
        self._docx_image_cands: list[dict[str, Any]] = []
        self._docx_used_images: set[int] = set()

        self._xlsx_sheets: list[dict[str, Any]] = []
        self._pptx_items_by_slide: dict[int, list[dict[str, Any]]] = {}

        if not self.supported:
            return

        if self.ext == ".docx":
            self._prepare_docx(base_bytes, compare_bytes)
        elif self.ext in (".xlsx", ".xlsm"):
            self._prepare_xlsx(base_bytes, compare_bytes)
        elif self.ext == ".pptx":
            self._prepare_pptx(base_bytes, compare_bytes)

    def _prepare_docx(self, base_bytes: bytes | None, compare_bytes: bytes | None) -> None:
        from docgit.rich_html import compute_rich_html_diff

        try:
            rich = compute_rich_html_diff(base_bytes, compare_bytes, self.filename)
        except Exception:
            return
        if not rich.get("available"):
            return

        for block in rich.get("blocks", []):
            status = block.get("status")
            kind = block.get("kind")
            rev = block.get("revert_target")
            if status == "equal" or not rev:
                continue

            if kind == "image":
                self._docx_image_cands.append(
                    {
                        "id": len(self._docx_image_cands),
                        "kind": "image",
                        "status": status,
                        "label": (
                            "Updated image"
                            if status == "modified"
                            else "Added image"
                            if status == "add"
                            else "Removed image"
                        ),
                        "revert_target": rev,
                    }
                )
            elif kind == "table":
                td = block.get("table_diff")
                if td and status == "modified":
                    for row in td.get("rows", []):
                        r_status = row.get("status")
                        if r_status == "equal":
                            continue
                        row_old = " ".join(c.get("old_text", "") for c in row.get("cells", []) if c.get("old_text"))
                        row_new = " ".join(c.get("new_text", "") for c in row.get("cells", []) if c.get("new_text"))
                        if r_status in ("add", "del") and row.get("revert_target"):
                            self._docx_text_cands.append(
                                {
                                    "kind": "table_row",
                                    "status": r_status,
                                    "old_text": row_old,
                                    "new_text": row_new,
                                    "context_old": row_old,
                                    "context_new": row_new,
                                    "label": f"Table row {row['row_index'] + 1}: "
                                    + _format_change_label(row_old, row_new, f"Row {row['row_index'] + 1}"),
                                    "revert_target": row["revert_target"],
                                }
                            )
                        else:
                            for cell in row.get("cells", []):
                                if cell.get("status") == "modified" and cell.get("revert_target"):
                                    self._docx_text_cands.append(
                                        {
                                            "kind": "table_cell",
                                            "status": "modified",
                                            "old_text": cell.get("old_text", ""),
                                            "new_text": cell.get("new_text", ""),
                                            "context_old": row_old,
                                            "context_new": row_new,
                                            "label": "Table cell: "
                                            + _format_change_label(
                                                cell.get("old_text", ""),
                                                cell.get("new_text", ""),
                                                f"Row {row['row_index'] + 1}",
                                            ),
                                            "revert_target": cell["revert_target"],
                                        }
                                    )
                else:
                    old_t = _strip_html(block.get("left_html", ""))
                    new_t = _strip_html(block.get("right_html", ""))
                    self._docx_text_cands.append(
                        {
                            "kind": "table",
                            "status": status,
                            "old_text": old_t,
                            "new_text": new_t,
                            "context_old": old_t,
                            "context_new": new_t,
                            "label": "Added table" if status == "add" else "Removed table",
                            "revert_target": rev,
                        }
                    )
            else:
                old_t = _strip_html(block.get("left_html", ""))
                new_t = _strip_html(block.get("right_html", ""))
                kind_label = "Heading" if kind == "heading" else "Paragraph"
                self._docx_text_cands.append(
                    {
                        "kind": kind or "paragraph",
                        "status": status,
                        "old_text": old_t,
                        "new_text": new_t,
                        "context_old": old_t,
                        "context_new": new_t,
                        "label": f"{kind_label}: " + _format_change_label(old_t, new_t, kind_label),
                        "revert_target": rev,
                    }
                )

    def _prepare_xlsx(self, base_bytes: bytes | None, compare_bytes: bytes | None) -> None:
        from docgit.diff_engine import diff_raw_bytes

        try:
            diff = diff_raw_bytes(base_bytes, compare_bytes, self.filename)
        except Exception:
            return
        for sheet in diff.get("sheet_diffs") or []:
            sheet_name = sheet["name"]
            all_tokens: set[str] = _tokens(sheet_name)
            changed_rows: list[dict[str, Any]] = []
            for row in sheet.get("rows", []):
                row_num = int(row["row_number"])
                row_old_vals = [c.get("old_value", "") for c in row.get("cells", []) if c.get("old_value")]
                row_new_vals = [c.get("new_value", "") for c in row.get("cells", []) if c.get("new_value")]
                row_ctx_old = " ".join(row_old_vals)
                row_ctx_new = " ".join(row_new_vals)
                all_tokens |= _tokens(row_ctx_old) | _tokens(row_ctx_new)

                if row.get("status") == "equal":
                    continue
                changed_cells: list[dict[str, Any]] = []
                for c in row.get("cells", []):
                    if c.get("status") == "equal":
                        continue
                    col = c["col"]
                    old_v = c.get("old_value", "")
                    new_v = c.get("new_value", "")
                    changed_cells.append(
                        {
                            "sheet": sheet_name,
                            "row": row_num,
                            "col": col,
                            "status": c["status"],
                            "old_value": old_v,
                            "new_value": new_v,
                            "row_ctx_old": row_ctx_old,
                            "row_ctx_new": row_ctx_new,
                            "label": f"{sheet_name}!{col}{row_num}: "
                            + _format_change_label(old_v, new_v, f"{col}{row_num}"),
                            "revert_target": {
                                "kind": "sheet_cell",
                                "sheet": sheet_name,
                                "row": row_num,
                                "col": col,
                            },
                        }
                    )
                if changed_cells:
                    changed_rows.append(
                        {
                            "sheet": sheet_name,
                            "row": row_num,
                            "status": row["status"],
                            "row_ctx_old": row_ctx_old,
                            "row_ctx_new": row_ctx_new,
                            "cells": changed_cells,
                            "revert_target": {
                                "kind": "sheet_row",
                                "sheet": sheet_name,
                                "row": row_num,
                            },
                        }
                    )
            self._xlsx_sheets.append(
                {
                    "name": sheet_name,
                    "tokens": all_tokens,
                    "changed_rows": changed_rows,
                }
            )

    def _prepare_pptx(self, base_bytes: bytes | None, compare_bytes: bytes | None) -> None:
        from docgit.diff_engine import diff_raw_bytes

        try:
            diff = diff_raw_bytes(base_bytes, compare_bytes, self.filename)
        except Exception:
            return

        # Precompute normalized shape bounding boxes per slide from working/base decks
        shape_boxes: dict[tuple[str, int, int], tuple[float, float, float, float]] = {}
        title_boxes: dict[tuple[str, int], tuple[float, float, float, float]] = {}
        try:
            from pptx import Presentation

            for side, raw in (("comp", compare_bytes), ("base", base_bytes)):
                if not raw:
                    continue
                prs = Presentation(io.BytesIO(raw))
                sw = float(prs.slide_width or 1)
                sh = float(prs.slide_height or 1)
                for s_idx, slide in enumerate(prs.slides):
                    if slide.shapes.title is not None:
                        try:
                            t_sh = slide.shapes.title
                            title_boxes[(side, s_idx)] = (
                                float(t_sh.left) / sw,
                                float(t_sh.top) / sh,
                                float(t_sh.left + t_sh.width) / sw,
                                float(t_sh.top + t_sh.height) / sh,
                            )
                        except Exception:
                            pass
                    for sh_idx, shape in enumerate(slide.shapes):
                        try:
                            x0 = float(shape.left) / sw
                            y0 = float(shape.top) / sh
                            x1 = float(shape.left + shape.width) / sw
                            y1 = float(shape.top + shape.height) / sh
                            shape_boxes[(side, s_idx, sh_idx)] = (x0, y0, x1, y1)
                        except Exception:
                            continue
        except Exception:
            pass

        title_strip_re = re.compile(r"^===\s*Slide\s+\d+:\s*(.*?)\s*===$")

        for row in diff.get("side_by_side", []):
            if row.get("status") == "equal":
                continue
            rev = row.get("revert_target")
            if not rev or rev.get("kind") != "pptx_item":
                continue
            s_idx = rev.get("slide_index")
            if s_idx is None:
                continue
            s_idx = int(s_idx)
            sh_idx = rev.get("shape_index")
            b_sh_idx = rev.get("base_shape_index", sh_idx)
            item_kind = rev.get("item_kind", "text")
            norm_box = None
            if item_kind == "title":
                norm_box = title_boxes.get(("comp", s_idx)) or title_boxes.get(("base", s_idx))
            else:
                if sh_idx is not None:
                    norm_box = shape_boxes.get(("comp", s_idx, int(sh_idx)))
                if norm_box is None and b_sh_idx is not None:
                    b_s_idx = int(rev.get("base_slide_index", s_idx))
                    norm_box = shape_boxes.get(("base", b_s_idx, int(b_sh_idx)))

            old_t = row.get("left_text", "")
            new_t = row.get("right_text", "")
            if item_kind == "title":
                m_old = title_strip_re.match(old_t.strip())
                m_new = title_strip_re.match(new_t.strip())
                if m_old:
                    old_t = m_old.group(1)
                if m_new:
                    new_t = m_new.group(1)
            item_label = (
                "Slide title"
                if item_kind == "title"
                else "Slide table"
                if item_kind == "table_row"
                else "Speaker notes"
                if item_kind == "notes"
                else "Slide text"
            )
            self._pptx_items_by_slide.setdefault(s_idx, []).append(
                {
                    "kind": f"pptx_{item_kind}",
                    "status": row["status"],
                    "old_text": old_t,
                    "new_text": new_t,
                    "norm_box": norm_box,
                    "label": f"{item_label}: " + _format_change_label(old_t, new_t, item_label),
                    "revert_target": rev,
                }
            )

    def resolve_page_regions(
        self,
        page_index: int,
        status: str,
        boxes: list[tuple[int, int, int, int]],
        img_w: int,
        img_h: int,
        dpi: int,
        base_pdf_page: Any | None,
        comp_pdf_page: Any | None,
        region_pairs: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """Return (regions_metadata, page_revert_target) for a rendered page."""
        page_num = page_index + 1
        zoom = dpi / 72.0

        if not boxes:
            return [], None

        if self.ext == ".pdf":
            return self._resolve_pdf_page(
                page_index,
                page_num,
                status,
                boxes,
                img_w,
                img_h,
                zoom,
                base_pdf_page,
                comp_pdf_page,
                region_pairs=region_pairs,
            )

        if self.ext == ".docx":
            return self._resolve_docx_page(
                page_index,
                page_num,
                boxes,
                img_w,
                img_h,
                zoom,
                base_pdf_page,
                comp_pdf_page,
                region_pairs=region_pairs,
            )

        if self.ext in (".xlsx", ".xlsm"):
            return self._resolve_xlsx_page(
                page_index,
                page_num,
                boxes,
                img_w,
                img_h,
                zoom,
                base_pdf_page,
                comp_pdf_page,
                region_pairs=region_pairs,
            )

        if self.ext == ".pptx":
            return self._resolve_pptx_page(
                page_index,
                page_num,
                boxes,
                img_w,
                img_h,
                zoom,
                base_pdf_page,
                comp_pdf_page,
                region_pairs=region_pairs,
            )

        # Fallback metadata-only regions for non-revertable visual formats (e.g. .odt/.rtf)
        regions = []
        for r_idx, box in enumerate(boxes):
            rp = region_pairs[r_idx] if (region_pairs and r_idx < len(region_pairs)) else None
            regions.append(
                self._make_region(
                    page_num=page_num,
                    r_idx=r_idx,
                    box=box,
                    img_w=img_w,
                    img_h=img_h,
                    label=f"Changed region {r_idx + 1}",
                    kind="region",
                    revert_target=None,
                    base_box=rp["base_box"] if rp else box,
                    comp_box=rp["comp_box"] if rp else box,
                )
            )
        return regions, None

    def _make_region(
        self,
        page_num: int,
        r_idx: int,
        box: tuple[int, int, int, int],
        img_w: int,
        img_h: int,
        label: str,
        kind: str,
        revert_target: dict[str, Any] | None,
        base_box: tuple[int, int, int, int] | None = None,
        comp_box: tuple[int, int, int, int] | None = None,
    ) -> dict[str, Any]:
        primary = comp_box or box
        x0, y0, x1, y1 = primary
        w = max(1, img_w)
        h = max(1, img_h)
        if base_box is not None and comp_box is not None:
            side = "both"
        elif comp_box is not None:
            side = "compare"
        elif base_box is not None:
            side = "base"
        else:
            side = "both"
            base_box = box

        item: dict[str, Any] = {
            "id": f"p{page_num}-r{r_idx + 1}",
            "index": r_idx,
            "bbox": [int(x0), int(y0), int(x1), int(y1)],
            "x_pct": round((x0 / w) * 100.0, 3),
            "y_pct": round((y0 / h) * 100.0, 3),
            "w_pct": round(((x1 - x0) / w) * 100.0, 3),
            "h_pct": round(((y1 - y0) / h) * 100.0, 3),
            "side": side,
            "label": label,
            "kind": kind,
            "revert_target": revert_target,
        }
        if base_box is not None:
            bx0, by0, bx1, by1 = base_box
            item["base_bbox"] = [int(bx0), int(by0), int(bx1), int(by1)]
            item["base_x_pct"] = round((bx0 / w) * 100.0, 3)
            item["base_y_pct"] = round((by0 / h) * 100.0, 3)
            item["base_w_pct"] = round(((bx1 - bx0) / w) * 100.0, 3)
            item["base_h_pct"] = round(((by1 - by0) / h) * 100.0, 3)
        return item

    def _box_to_pdf_rect(
        self,
        box: tuple[int, int, int, int],
        zoom: float,
        pdf_page: Any | None,
        margin: float = 0.0,
    ) -> Any:
        import pymupdf

        x0, y0, x1, y1 = box
        ox = float(pdf_page.rect.x0) if pdf_page is not None else 0.0
        oy = float(pdf_page.rect.y0) if pdf_page is not None else 0.0
        return pymupdf.Rect(
            ox + x0 / zoom - margin,
            oy + y0 / zoom - margin,
            ox + x1 / zoom + margin,
            oy + y1 / zoom + margin,
        )

    def _resolve_pdf_page(
        self,
        page_index: int,
        page_num: int,
        status: str,
        boxes: list[tuple[int, int, int, int]],
        img_w: int,
        img_h: int,
        zoom: float,
        base_pdf_page: Any | None,
        comp_pdf_page: Any | None,
        region_pairs: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        page_target: dict[str, Any] = {
            "kind": "pdf_page",
            "action": status if status in ("added", "deleted") else "modified",
            "page_index": page_index,
        }

        if status in ("added", "deleted"):
            label = f"Added Page {page_num}" if status == "added" else f"Removed Page {page_num}"
            regions = [
                self._make_region(
                    page_num, 0, boxes[0], img_w, img_h, label=label, kind="pdf_page", revert_target=page_target
                )
            ]
            return regions, page_target

        ref_page = comp_pdf_page or base_pdf_page
        regions: list[dict[str, Any]] = []
        for r_idx, box in enumerate(boxes):
            rp = region_pairs[r_idx] if (region_pairs and r_idx < len(region_pairs)) else None
            b_box = rp["base_box"] if rp is not None else box
            c_box = rp["comp_box"] if rp is not None else box
            clip_b_box = rp.get("raw_base_box", b_box) if rp is not None else b_box
            clip_c_box = rp.get("raw_comp_box", c_box) if rp is not None else c_box
            is_shifted_pair = rp is not None and (clip_b_box != clip_c_box or b_box != c_box)

            clip_margin = 0.5 if rp is not None else 2.0
            b_txt = (
                _extract_pdf_clip_text(
                    base_pdf_page, self._box_to_pdf_rect(clip_b_box, zoom, base_pdf_page or ref_page, margin=clip_margin)
                )
                if clip_b_box is not None
                else ""
            )
            c_txt = (
                _extract_pdf_clip_text(
                    comp_pdf_page, self._box_to_pdf_rect(clip_c_box, zoom, comp_pdf_page or ref_page, margin=clip_margin)
                )
                if clip_c_box is not None
                else ""
            )
            fallback = (
                "Removed image"
                if (rp and rp.get("is_image") and c_box is None)
                else "Added image"
                if (rp and rp.get("is_image") and b_box is None)
                else f"Visual region {r_idx + 1}"
            )
            label = _format_change_label(b_txt, c_txt, fallback)
            rect = self._box_to_pdf_rect(clip_c_box or box, zoom, ref_page, margin=0.0)
            if ref_page is not None:
                rect = rect & ref_page.rect
            # Only offer coordinate-stamp pdf_region revert when base & compare align at the same rect
            target = (
                {
                    "kind": "pdf_region",
                    "page_index": page_index,
                    "rect": [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)],
                    "label": label,
                }
                if not is_shifted_pair
                else None
            )
            regions.append(
                self._make_region(
                    page_num,
                    r_idx,
                    box,
                    img_w,
                    img_h,
                    label=label,
                    kind="pdf_region" if target is not None else "region",
                    revert_target=target,
                    base_box=b_box,
                    comp_box=c_box,
                )
            )
        return regions, page_target

    def _score_docx_candidate(
        self,
        box_base: str,
        box_comp: str,
        strip_base: str,
        strip_comp: str,
        cand: dict[str, Any],
    ) -> float:
        old_n = _norm(cand.get("old_text", ""))
        new_n = _norm(cand.get("new_text", ""))
        ctx_old_n = _norm(cand.get("context_old", old_n))
        ctx_new_n = _norm(cand.get("context_new", new_n))

        bb_n = _norm(box_base)
        bc_n = _norm(box_comp)
        sb_n = _norm(strip_base)
        sc_n = _norm(strip_comp)

        if not bb_n and not bc_n:
            return 0.0

        score = 0.0

        # Exact or near-exact match with table cell / short block
        if old_n and bb_n and (bb_n == old_n or old_n in bb_n or bb_n in old_n):
            score += 4.0 if bb_n == old_n else 2.2
        if new_n and bc_n and (bc_n == new_n or new_n in bc_n or bc_n in new_n):
            score += 4.0 if bc_n == new_n else 2.2

        # Compute changed tokens between old and new so a tiny diff inside a long paragraph matches strongly!
        old_toks = _tokens(old_n)
        new_toks = _tokens(new_n)
        diff_old = old_toks - new_toks
        diff_new = new_toks - old_toks
        bb_toks = _tokens(bb_n)
        bc_toks = _tokens(bc_n)

        if diff_old and bb_toks:
            overlap = len(diff_old & bb_toks)
            if overlap > 0:
                score += 3.0 * (overlap / len(diff_old)) + 1.5 * (overlap / len(bb_toks))
        if diff_new and bc_toks:
            overlap = len(diff_new & bc_toks)
            if overlap > 0:
                score += 3.0 * (overlap / len(diff_new)) + 1.5 * (overlap / len(bc_toks))

        # Check overall token recall of box text inside candidate text
        if old_toks and bb_toks:
            score += 1.5 * (len(old_toks & bb_toks) / len(bb_toks))
        if new_toks and bc_toks:
            score += 1.5 * (len(new_toks & bc_toks) / len(bc_toks))

        # Horizontal strip context disambiguates identical cells or repeated phrases
        ctx_old_toks = _tokens(ctx_old_n)
        ctx_new_toks = _tokens(ctx_new_n)
        sb_toks = _tokens(sb_n)
        sc_toks = _tokens(sc_n)
        if ctx_old_toks and sb_toks:
            score += 1.2 * (len(ctx_old_toks & sb_toks) / max(1, min(len(ctx_old_toks), len(sb_toks))))
        if ctx_new_toks and sc_toks:
            score += 1.2 * (len(ctx_new_toks & sc_toks) / max(1, min(len(ctx_new_toks), len(sc_toks))))

        # Require actual overlap with the changed side(s)
        status = cand.get("status")
        if status == "add":
            if not (bc_toks & new_toks):
                return 0.0
        elif status == "del":
            if not (bb_toks & old_toks):
                return 0.0
        else:
            if not ((bb_toks & old_toks) or (bc_toks & new_toks)):
                return 0.0

        # Slightly prefer granular table_cell over whole table when cell matches cleanly
        if cand.get("kind") == "table_cell" and score >= 4.0:
            score += 0.8

        return score

    def _resolve_docx_page(
        self,
        page_index: int,
        page_num: int,
        boxes: list[tuple[int, int, int, int]],
        img_w: int,
        img_h: int,
        zoom: float,
        base_pdf_page: Any | None,
        comp_pdf_page: Any | None,
        region_pairs: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        import pymupdf

        ref_page = comp_pdf_page or base_pdf_page
        b_img_rects = _page_image_rects(base_pdf_page)
        c_img_rects = _page_image_rects(comp_pdf_page)
        all_img_rects = b_img_rects + c_img_rects

        regions: list[dict[str, Any]] = []
        page_targets: list[dict[str, Any]] = []

        for r_idx, box in enumerate(boxes):
            rp = region_pairs[r_idx] if (region_pairs and r_idx < len(region_pairs)) else None
            b_box = rp["base_box"] if rp is not None else box
            c_box = rp["comp_box"] if rp is not None else box
            clip_b_box = rp.get("raw_base_box", b_box) if rp is not None else b_box
            clip_c_box = rp.get("raw_comp_box", c_box) if rp is not None else c_box
            margin = 0.5 if rp is not None else 3.0

            b_rect = self._box_to_pdf_rect(clip_b_box, zoom, base_pdf_page or ref_page, margin=margin) if clip_b_box else None
            c_rect = self._box_to_pdf_rect(clip_c_box, zoom, comp_pdf_page or ref_page, margin=margin) if clip_c_box else None
            b_txt = _extract_pdf_clip_text(base_pdf_page, b_rect) if b_rect is not None else ""
            c_txt = _extract_pdf_clip_text(comp_pdf_page, c_rect) if c_rect is not None else ""

            # Check if this visual region corresponds to an embedded image / chart
            check_rect = c_rect or b_rect
            img_overlap = (
                max(
                    (
                        _rect_overlap_ratio(
                            (check_rect.x0, check_rect.y0, check_rect.x1, check_rect.y1), ir
                        )
                        for ir in all_img_rects
                    ),
                    default=0.0,
                )
                if check_rect is not None
                else 0.0
            )
            if (img_overlap >= 0.35 or (rp and rp.get("is_image"))) and self._docx_image_cands:
                chosen_img = next(
                    (im for im in self._docx_image_cands if im["id"] not in self._docx_used_images),
                    self._docx_image_cands[0],
                )
                self._docx_used_images.add(chosen_img["id"])
                target = chosen_img["revert_target"]
                page_targets.append(target)
                regions.append(
                    self._make_region(
                        page_num,
                        r_idx,
                        box,
                        img_w,
                        img_h,
                        label=chosen_img["label"],
                        kind="image",
                        revert_target=target,
                        base_box=b_box,
                        comp_box=c_box,
                    )
                )
                continue

            # Horizontal line strip for extra context (using each side's own Y coordinates!)
            if b_rect is not None and base_pdf_page is not None:
                b_strip = pymupdf.Rect(base_pdf_page.rect.x0, b_rect.y0, base_pdf_page.rect.x1, b_rect.y1)
                s_base = _extract_pdf_clip_text(base_pdf_page, b_strip)
            else:
                s_base = ""
            if c_rect is not None and comp_pdf_page is not None:
                c_strip = pymupdf.Rect(comp_pdf_page.rect.x0, c_rect.y0, comp_pdf_page.rect.x1, c_rect.y1)
                s_comp = _extract_pdf_clip_text(comp_pdf_page, c_strip)
            else:
                s_comp = ""

            matched = self._match_docx_box_candidates(b_txt, c_txt, s_base, s_comp)
            if matched:
                refined = [self._narrow_docx_candidate_to_word(m, b_txt, c_txt) for m in matched]
                targets = [m["revert_target"] for m in refined]
                page_targets.extend(targets)
                label = (
                    refined[0]["label"]
                    if len(refined) == 1
                    else f"{len(refined)} changes ({_short_snippet(refined[0]['label'], 32)})"
                )
                kind = refined[0]["kind"] if len(refined) == 1 else "multi"
                combined = _combine_targets(targets, f"Discarded visual region on Page {page_num}: {label}")
            else:
                label = _format_change_label(b_txt, c_txt, f"Visual region {r_idx + 1}")
                kind = "region"
                combined = None

            regions.append(
                self._make_region(
                    page_num,
                    r_idx,
                    box,
                    img_w,
                    img_h,
                    label=label,
                    kind=kind,
                    revert_target=combined,
                    base_box=b_box,
                    comp_box=c_box,
                )
            )

        page_target = _combine_targets(page_targets, f"Discarded visual changes on Page {page_num}")
        return regions, page_target

    def _narrow_docx_candidate_to_word(
        self,
        cand: dict[str, Any],
        box_base: str,
        box_comp: str,
    ) -> dict[str, Any]:
        """If a visual region covers only a subset of word edits inside a modified .docx paragraph,
        narrow the target from whole-paragraph ``docx_block`` to granular ``docx_word``."""
        rev = cand.get("revert_target")
        if (
            not isinstance(rev, dict)
            or rev.get("kind") != "docx_block"
            or rev.get("action") != "modified"
            or rev.get("block_kind") not in ("paragraph", "heading")
            or rev.get("base_body_index") is None
            or rev.get("compare_body_index") is None
        ):
            return cand

        old_text = str(cand.get("old_text") or "").strip()
        new_text = str(cand.get("new_text") or "").strip()
        if not old_text or not new_text:
            return cand

        old_tokens = _SPAN_TOKEN_RE.findall(old_text)
        new_tokens = _SPAN_TOKEN_RE.findall(new_text)
        opcodes = difflib.SequenceMatcher(None, old_tokens, new_tokens, autojunk=False).get_opcodes()
        changed_ops = [
            (op_i, tag, i1, i2, j1, j2)
            for op_i, (tag, i1, i2, j1, j2) in enumerate(opcodes)
            if tag != "equal"
        ]
        if len(changed_ops) < 2:
            return cand

        bb_n = _norm(box_base)
        bc_n = _norm(box_comp)
        bb_words = set(bb_n.split())
        bc_words = set(bc_n.split())
        bb_toks = _tokens(box_base)
        bc_toks = _tokens(box_comp)

        def _chunk_in_box(chunk: str, box_norm: str, box_words: set[str], box_toks: set[str]) -> bool:
            c_n = _norm(chunk)
            if not c_n:
                return False
            if c_n in box_words:
                return True
            c_toks = _tokens(c_n)
            if c_toks and c_toks.issubset(box_toks):
                return True
            if len(c_n) >= 3 and c_n in box_norm:
                return True
            # Handle symbol+short token (e.g. "$8" inside "$8," or "$85")
            if not c_n.isalnum() and any(c_n in w for w in box_words):
                return True
            return False

        matched_ops: list[tuple[int, str, str]] = []
        for op_i, _tag, i1, i2, j1, j2 in changed_ops:
            o_chunk = "".join(old_tokens[i1:i2]).strip()
            n_chunk = "".join(new_tokens[j1:j2]).strip()
            o_hit = _chunk_in_box(o_chunk, bb_n, bb_words, bb_toks) if o_chunk else False
            n_hit = _chunk_in_box(n_chunk, bc_n, bc_words, bc_toks) if n_chunk else False
            if o_hit or n_hit:
                matched_ops.append((op_i, o_chunk, n_chunk))

        if not matched_ops or len(matched_ops) >= len(changed_ops):
            return cand

        op_indices = [m[0] for m in matched_ops]
        o_joined = " ".join(m[1] for m in matched_ops if m[1])
        n_joined = " ".join(m[2] for m in matched_ops if m[2])
        kind_label = "Heading" if rev.get("block_kind") == "heading" else "Paragraph"

        return {
            **cand,
            "kind": "docx_word",
            "label": f"{kind_label}: " + _format_change_label(o_joined, n_joined, kind_label),
            "revert_target": {
                "kind": "docx_word",
                "base_body_index": rev["base_body_index"],
                "compare_body_index": rev["compare_body_index"],
                "op_indices": op_indices,
                "block_kind": rev.get("block_kind", "paragraph"),
            },
        }

    def _match_docx_box_candidates(
        self,
        box_base: str,
        box_comp: str,
        strip_base: str,
        strip_comp: str,
    ) -> list[dict[str, Any]]:
        scored: list[tuple[float, dict[str, Any]]] = []
        bb_n = _norm(box_base)
        bc_n = _norm(box_comp)

        # First check candidates that are completely contained inside a multi-block visual box
        contained: list[dict[str, Any]] = []
        for cand in self._docx_text_cands:
            old_n = _norm(cand.get("old_text", ""))
            new_n = _norm(cand.get("new_text", ""))
            status = cand.get("status")
            is_contained = False
            if status == "add" and new_n and len(new_n) >= 6 and new_n in bc_n:
                is_contained = True
            elif status == "del" and old_n and len(old_n) >= 6 and old_n in bb_n:
                is_contained = True
            elif status == "modified" and (
                (old_n and len(old_n) >= 6 and old_n in bb_n)
                and (new_n and len(new_n) >= 6 and new_n in bc_n)
            ):
                is_contained = True

            if is_contained:
                contained.append(cand)

            sc = self._score_docx_candidate(box_base, box_comp, strip_base, strip_comp, cand)
            if sc >= 2.2:
                scored.append((sc, cand))

        if len(contained) > 1:
            return contained

        if not scored:
            return []

        scored.sort(key=lambda item: item[0], reverse=True)
        best_score, best_cand = scored[0]
        if len(contained) == 1 and contained[0] is not best_cand and best_score < 6.0:
            return contained

        # If a single box spans multiple modified blocks, include secondary candidates whose diff tokens
        # also strongly appear in the box
        selected = [best_cand]
        for sc, cand in scored[1:]:
            if sc < max(3.5, best_score * 0.72):
                continue
            # Avoid adding both table_cell and another unrelated block unless clearly present
            old_n = _norm(cand.get("old_text", ""))
            new_n = _norm(cand.get("new_text", ""))
            if (old_n and old_n in bb_n) or (new_n and new_n in bc_n):
                selected.append(cand)
        return selected

    def _resolve_xlsx_page(
        self,
        page_index: int,
        page_num: int,
        boxes: list[tuple[int, int, int, int]],
        img_w: int,
        img_h: int,
        zoom: float,
        base_pdf_page: Any | None,
        comp_pdf_page: Any | None,
        region_pairs: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        import pymupdf

        ref_page = comp_pdf_page or base_pdf_page
        page_text = (
            (_clean_text(base_pdf_page.get_text("text")) if base_pdf_page else "")
            + " "
            + (_clean_text(comp_pdf_page.get_text("text")) if comp_pdf_page else "")
        )
        page_toks = _tokens(page_text)

        # Rank sheets by token overlap with this PDF page
        sheet_scores: list[tuple[float, dict[str, Any]]] = []
        for sh in self._xlsx_sheets:
            toks = sh["tokens"]
            if not toks:
                continue
            overlap = len(toks & page_toks) / max(1, len(toks))
            sheet_scores.append((overlap, sh))
        sheet_scores.sort(key=lambda x: x[0], reverse=True)
        active_sheets = (
            [sh for sc, sh in sheet_scores if sc >= max(0.2, sheet_scores[0][0] * 0.6)]
            if sheet_scores
            else self._xlsx_sheets
        )
        if not active_sheets:
            active_sheets = self._xlsx_sheets

        regions: list[dict[str, Any]] = []
        page_targets: list[dict[str, Any]] = []

        for r_idx, box in enumerate(boxes):
            rp = region_pairs[r_idx] if (region_pairs and r_idx < len(region_pairs)) else None
            b_box = rp["base_box"] if rp is not None else box
            c_box = rp["comp_box"] if rp is not None else box
            margin = 0.5 if rp is not None else 3.0

            if rp and rp.get("is_image"):
                label = (
                    "Removed image"
                    if c_box is None
                    else "Added image"
                    if b_box is None
                    else "Updated image"
                )
                regions.append(
                    self._make_region(
                        page_num,
                        r_idx,
                        box,
                        img_w,
                        img_h,
                        label=label,
                        kind="image",
                        revert_target=None,
                        base_box=b_box,
                        comp_box=c_box,
                    )
                )
                continue

            clip_b_box = rp.get("raw_base_box", b_box) if rp is not None else b_box
            clip_c_box = rp.get("raw_comp_box", c_box) if rp is not None else c_box
            b_rect = self._box_to_pdf_rect(clip_b_box, zoom, base_pdf_page or ref_page, margin=margin) if clip_b_box else None
            c_rect = self._box_to_pdf_rect(clip_c_box, zoom, comp_pdf_page or ref_page, margin=margin) if clip_c_box else None
            b_txt = _extract_pdf_clip_text(base_pdf_page, b_rect) if b_rect is not None else ""
            c_txt = _extract_pdf_clip_text(comp_pdf_page, c_rect) if c_rect is not None else ""

            if b_rect is not None and base_pdf_page is not None:
                b_strip = pymupdf.Rect(base_pdf_page.rect.x0, b_rect.y0, base_pdf_page.rect.x1, b_rect.y1)
                s_base = _extract_pdf_clip_text(base_pdf_page, b_strip)
            else:
                s_base = ""
            if c_rect is not None and comp_pdf_page is not None:
                c_strip = pymupdf.Rect(comp_pdf_page.rect.x0, c_rect.y0, comp_pdf_page.rect.x1, c_rect.y1)
                s_comp = _extract_pdf_clip_text(comp_pdf_page, c_strip)
            else:
                s_comp = ""

            matched_targets, label, kind = self._match_xlsx_box(
                active_sheets, b_txt, c_txt, s_base, s_comp, r_idx
            )
            page_targets.extend(matched_targets)
            combined = _combine_targets(matched_targets, f"Discarded visual region on Page {page_num}: {label}")
            regions.append(
                self._make_region(
                    page_num,
                    r_idx,
                    box,
                    img_w,
                    img_h,
                    label=label,
                    kind=kind,
                    revert_target=combined,
                    base_box=b_box,
                    comp_box=c_box,
                )
            )

        page_target = _combine_targets(page_targets, f"Discarded visual changes on Page {page_num}")
        return regions, page_target

    def _match_xlsx_box(
        self,
        sheets: list[dict[str, Any]],
        box_base: str,
        box_comp: str,
        strip_base: str,
        strip_comp: str,
        r_idx: int,
    ) -> tuple[list[dict[str, Any]], str, str]:
        bb_n = _norm(box_base)
        bc_n = _norm(box_comp)
        bb_num = _norm_num(box_base)
        bc_num = _norm_num(box_comp)
        strip_toks = _tokens(strip_base) | _tokens(strip_comp)

        matched_cells: list[tuple[float, dict[str, Any]]] = []
        matched_whole_rows: list[tuple[float, dict[str, Any]]] = []

        for sh in sheets:
            for row in sh["changed_rows"]:
                row_toks = _tokens(row["row_ctx_old"]) | _tokens(row["row_ctx_new"])
                row_ctx_overlap = (
                    len(row_toks & strip_toks) / max(1, len(row_toks))
                    if (row_toks and strip_toks)
                    else 0.0
                )

                row_cell_hits: list[tuple[float, dict[str, Any]]] = []
                for cell in row["cells"]:
                    ov = _norm(cell["old_value"])
                    nv = _norm(cell["new_value"])
                    ov_num = _norm_num(cell["old_value"])
                    nv_num = _norm_num(cell["new_value"])

                    hit_old = bool(
                        ov
                        and (
                            (ov in bb_n)
                            or (len(bb_n) >= 12 and bb_n in ov)
                            or (ov_num and ov_num in bb_num)
                        )
                    )
                    hit_new = bool(
                        nv
                        and (
                            (nv in bc_n)
                            or (len(bc_n) >= 12 and bc_n in nv)
                            or (nv_num and nv_num in bc_num)
                        )
                    )

                    status = cell["status"]
                    if status == "modified" and not (hit_old or hit_new):
                        continue
                    if status == "add" and not hit_new:
                        continue
                    if status == "del" and not hit_old:
                        continue

                    sc = 0.0
                    if hit_old:
                        sc += 2.5 if (ov == bb_n or (ov_num and ov_num == bb_num)) else 1.5
                    if hit_new:
                        sc += 2.5 if (nv == bc_n or (nv_num and nv_num == bc_num)) else 1.5
                    sc += 3.0 * row_ctx_overlap
                    row_cell_hits.append((sc, cell))

                # If an entire added/deleted row matched most of its cells in this box, prefer sheet_row
                if (
                    row["status"] in ("add", "del")
                    and len(row_cell_hits) >= max(2, int(len(row["cells"]) * 0.65))
                    and row_ctx_overlap >= 0.55
                ):
                    row_sc = row_ctx_overlap * 4.0 + (len(row_cell_hits) / max(1, len(row["cells"]))) * 2.0
                    matched_whole_rows.append((row_sc, row))
                else:
                    matched_cells.extend(row_cell_hits)

        if matched_whole_rows:
            matched_whole_rows.sort(key=lambda x: x[0], reverse=True)
            best_row_sc = matched_whole_rows[0][0]
            chosen_rows = [r for sc, r in matched_whole_rows if sc >= max(3.5, best_row_sc * 0.85)]
            # If a single row matched cleanly with high context overlap, don't mix in stray shared-value cells from other rows
            if chosen_rows and best_row_sc >= 4.5:
                targets = [r["revert_target"] for r in chosen_rows]
                label = (
                    f"{chosen_rows[0]['sheet']} row {chosen_rows[0]['row']}"
                    if len(chosen_rows) == 1
                    else f"{len(chosen_rows)} spreadsheet rows"
                )
                return targets, label, "sheet_row"

        whole_row_objs = [r for _, r in matched_whole_rows]
        if whole_row_objs and not matched_cells:
            targets = [r["revert_target"] for r in whole_row_objs]
            label = (
                f"{whole_row_objs[0]['sheet']} row {whole_row_objs[0]['row']}"
                if len(whole_row_objs) == 1
                else f"{len(whole_row_objs)} spreadsheet rows"
            )
            return targets, label, "sheet_row"

        if matched_cells:
            matched_cells.sort(key=lambda x: x[0], reverse=True)
            best_sc = matched_cells[0][0]
            # Keep cells that clearly belong to this box (and any whole rows also inside the box)
            chosen_cells = [c for sc, c in matched_cells if sc >= max(2.0, best_sc * 0.72)]
            targets = [r["revert_target"] for r in whole_row_objs] + [c["revert_target"] for c in chosen_cells]
            if len(targets) == 1 and chosen_cells:
                return targets, chosen_cells[0]["label"], "sheet_cell"
            return (
                targets,
                f"{len(targets)} spreadsheet changes ({chosen_cells[0]['sheet']})",
                "sheet_multi",
            )

        return [], _format_change_label(box_base, box_comp, f"Visual region {r_idx + 1}"), "region"

    def _resolve_pptx_page(
        self,
        page_index: int,
        page_num: int,
        boxes: list[tuple[int, int, int, int]],
        img_w: int,
        img_h: int,
        zoom: float,
        base_pdf_page: Any | None,
        comp_pdf_page: Any | None,
        region_pairs: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        ref_page = comp_pdf_page or base_pdf_page
        slide_cands = self._pptx_items_by_slide.get(page_index, [])
        regions: list[dict[str, Any]] = []
        page_targets: list[dict[str, Any]] = []

        w = max(1, img_w)
        h = max(1, img_h)

        for r_idx, box in enumerate(boxes):
            rp = region_pairs[r_idx] if (region_pairs and r_idx < len(region_pairs)) else None
            b_box = rp["base_box"] if rp is not None else box
            c_box = rp["comp_box"] if rp is not None else box
            clip_b_box = rp.get("raw_base_box", b_box) if rp is not None else b_box
            clip_c_box = rp.get("raw_comp_box", c_box) if rp is not None else c_box
            margin = 0.5 if rp is not None else 3.0
            b_rect = self._box_to_pdf_rect(clip_b_box, zoom, base_pdf_page or ref_page, margin=margin) if clip_b_box else None
            c_rect = self._box_to_pdf_rect(clip_c_box, zoom, comp_pdf_page or ref_page, margin=margin) if clip_c_box else None
            b_txt = _extract_pdf_clip_text(base_pdf_page, b_rect) if b_rect is not None else ""
            c_txt = _extract_pdf_clip_text(comp_pdf_page, c_rect) if c_rect is not None else ""
            raw_ref = clip_c_box or clip_b_box or box
            raw_h = max(1.0, float(ref_page.rect.height) * zoom) if ref_page is not None else float(h)
            norm_box = (raw_ref[0] / w, raw_ref[1] / raw_h, raw_ref[2] / w, raw_ref[3] / raw_h)

            scored: list[tuple[float, dict[str, Any]]] = []
            bb_toks = _tokens(b_txt)
            bc_toks = _tokens(c_txt)

            for cand in slide_cands:
                sc = 0.0
                if cand.get("norm_box"):
                    ov = _rect_overlap_ratio(norm_box, cand["norm_box"])
                    if ov > 0.05:
                        sc += 3.0 * ov
                o_toks = _tokens(cand.get("old_text", ""))
                n_toks = _tokens(cand.get("new_text", ""))
                if o_toks and bb_toks:
                    sc += 2.5 * (len(o_toks & bb_toks) / max(1, min(len(o_toks), len(bb_toks))))
                if n_toks and bc_toks:
                    sc += 2.5 * (len(n_toks & bc_toks) / max(1, min(len(n_toks), len(bc_toks))))
                if sc >= 1.2:
                    scored.append((sc, cand))

            if scored:
                scored.sort(key=lambda x: x[0], reverse=True)
                best_sc = scored[0][0]
                chosen = [c for sc, c in scored if sc >= max(1.8, best_sc * 0.72)] or [scored[0][1]]
                targets = [c["revert_target"] for c in chosen]
                page_targets.extend(targets)
                label = (
                    chosen[0]["label"]
                    if len(chosen) == 1
                    else f"{len(chosen)} slide changes"
                )
                kind = chosen[0]["kind"] if len(chosen) == 1 else "pptx_multi"
                combined = _combine_targets(targets, f"Discarded visual region on Slide {page_num}: {label}")
            else:
                label = _format_change_label(b_txt, c_txt, f"Slide region {r_idx + 1}")
                kind = "region"
                combined = None

            regions.append(
                self._make_region(
                    page_num,
                    r_idx,
                    box,
                    img_w,
                    img_h,
                    label=label,
                    kind=kind,
                    revert_target=combined,
                    base_box=b_box,
                    comp_box=c_box,
                )
            )

        # Slide-level discard falls back to all changed slide items on this slide
        all_slide_targets = page_targets or [c["revert_target"] for c in slide_cands]
        page_target = _combine_targets(all_slide_targets, f"Discarded visual changes on Slide {page_num}")
        return regions, page_target
