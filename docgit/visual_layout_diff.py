"""Layout-shift-aware visual diff engine for rendered PDF pages.

When a table row expands vertically (e.g. multi-line wrapped text in Excel/Word),
or rows/paragraphs are inserted or deleted, all unchanged content below shifts
vertically on the rendered PDF page. Naive pixel-by-pixel comparison flags every
shifted row as modified and merges the entire table into a giant red/green block.

This module extracts a lightweight, thread-safe structural layout snapshot from
PyMuPDF pages (bordered grid tables, non-table text lines, embedded images, and
non-table vector shapes), aligns rows/lines/images across Base and Compare, and
returns exact per-side highlight boxes + a clean double-vision-free inline
redline overlay whenever vertical layout shift occurs.
"""

from __future__ import annotations

import difflib
from typing import Any

from PIL import Image, ImageChops, ImageDraw


_SHIFT_TOL_PT = 3.0
_WHITE_FILL_THRESHOLD = 0.98


def _normalize_fill(fill: Any) -> tuple[float, ...] | None:
    if not fill:
        return None
    vals = tuple(round(float(v), 2) for v in fill)
    if vals and all(v >= _WHITE_FILL_THRESHOLD for v in vals):
        return None
    return vals


def _cluster_coords(values: list[float], tol: float = 2.5) -> list[float]:
    if not values:
        return []
    vals = sorted(values)
    clusters: list[list[float]] = [[vals[0]]]
    for v in vals[1:]:
        if v - clusters[-1][-1] <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [sum(c) / len(c) for c in clusters]


def _rects_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    pad: float = 0.0,
) -> bool:
    return not (
        a[2] + pad < b[0]
        or b[2] + pad < a[0]
        or a[3] + pad < b[1]
        or b[3] + pad < a[1]
    )


def _merge_overlapping_rects(
    rects: list[tuple[float, float, float, float]],
    pad: float = 4.0,
) -> list[tuple[float, float, float, float]]:
    if len(rects) <= 1:
        return list(rects)
    merged: list[tuple[float, float, float, float]] = list(rects)
    changed = True
    while changed:
        changed = False
        out: list[tuple[float, float, float, float]] = []
        used = [False] * len(merged)
        for i in range(len(merged)):
            if used[i]:
                continue
            cur = merged[i]
            used[i] = True
            for j in range(i + 1, len(merged)):
                if used[j]:
                    continue
                if _rects_overlap(cur, merged[j], pad=pad):
                    cur = (
                        min(cur[0], merged[j][0]),
                        min(cur[1], merged[j][1]),
                        max(cur[2], merged[j][2]),
                        max(cur[3], merged[j][3]),
                    )
                    used[j] = True
                    changed = True
            out.append(cur)
        merged = out
    return merged


def _extract_segments_and_fills(
    page: Any,
) -> tuple[
    list[tuple[float, float, float]],
    list[tuple[float, float, float]],
    list[tuple[float, float, float, float, tuple[float, ...]]],
    list[dict[str, Any]],
]:
    """Extract horizontal/vertical grid segments, cell fills, and residual drawings."""
    h_segs: list[tuple[float, float, float]] = []  # (y, x0, x1)
    v_segs: list[tuple[float, float, float]] = []  # (x, y0, y1)
    fill_rects: list[tuple[float, float, float, float, tuple[float, ...]]] = []
    other_drawings: list[dict[str, Any]] = []

    try:
        drawings = page.get_drawings()
    except Exception:
        return h_segs, v_segs, fill_rects, other_drawings

    for d in drawings:
        r = d.get("rect")
        if r is None:
            continue
        rx0, ry0, rx1, ry1 = float(r.x0), float(r.y0), float(r.x1), float(r.y1)
        rw, rh = rx1 - rx0, ry1 - ry0
        fill = _normalize_fill(d.get("fill"))
        color = _normalize_fill(d.get("color"))
        items = d.get("items") or []

        extracted_any = False
        # Inspect path sub-items so multi-line grid paths (LibreOffice/Word) split cleanly
        for it in items:
            op = it[0]
            if op == "l" and len(it) >= 3:
                p1, p2 = it[1], it[2]
                x0, y0 = float(p1.x), float(p1.y)
                x1, y1 = float(p2.x), float(p2.y)
                if abs(y0 - y1) <= 1.5 and abs(x1 - x0) >= 15.0:
                    h_segs.append(((y0 + y1) / 2.0, min(x0, x1), max(x0, x1)))
                    extracted_any = True
                elif abs(x0 - x1) <= 1.5 and abs(y1 - y0) >= 8.0:
                    v_segs.append(((x0 + x1) / 2.0, min(y0, y1), max(y0, y1)))
                    extracted_any = True
            elif op == "re" and len(it) >= 2:
                rr = it[1]
                ix0, iy0, ix1, iy1 = float(rr.x0), float(rr.y0), float(rr.x1), float(rr.y1)
                iw, ih = ix1 - ix0, iy1 - iy0
                if ih <= 3.0 and iw >= 15.0:
                    h_segs.append(((iy0 + iy1) / 2.0, ix0, ix1))
                    extracted_any = True
                elif iw <= 3.0 and ih >= 8.0:
                    v_segs.append(((ix0 + ix1) / 2.0, iy0, iy1))
                    extracted_any = True
                else:
                    if color is not None and iw >= 12.0 and ih >= 8.0:
                        h_segs.append((iy0, ix0, ix1))
                        h_segs.append((iy1, ix0, ix1))
                        v_segs.append((ix0, iy0, iy1))
                        v_segs.append((ix1, iy0, iy1))
                        extracted_any = True
                    if fill is not None and iw >= 8.0 and ih >= 8.0:
                        fill_rects.append((ix0, iy0, ix1, iy1, fill))
                        extracted_any = True

        if not extracted_any:
            if rh <= 3.0 and rw >= 15.0:
                h_segs.append(((ry0 + ry1) / 2.0, rx0, rx1))
            elif rw <= 3.0 and rh >= 8.0:
                v_segs.append(((rx0 + rx1) / 2.0, ry0, ry1))
            elif rw >= 10.0 and rh >= 10.0:
                if fill is not None:
                    fill_rects.append((rx0, ry0, rx1, ry1, fill))
                if color is not None or fill is not None:
                    other_drawings.append(
                        {
                            "bbox": (rx0, ry0, rx1, ry1),
                            "sig": (round(rw, 1), round(rh, 1), fill, color),
                        }
                    )

    return h_segs, v_segs, fill_rects, other_drawings


def _extract_span_styles(page: Any) -> list[tuple[float, float, float, float, int, int, float]]:
    """Return list of (cx, cy, x0, y0, color, bold_italic_flags, size) for non-empty text spans."""
    spans_out: list[tuple[float, float, float, float, int, int, float]] = []
    try:
        td = page.get_text("dict")
    except Exception:
        return spans_out
    for blk in td.get("blocks", []):
        if blk.get("type") != 0:
            continue
        for line in blk.get("lines", []):
            for sp in line.get("spans", []):
                txt = str(sp.get("text") or "").strip()
                if not txt:
                    continue
                bbox = sp.get("bbox")
                if not bbox or len(bbox) != 4:
                    continue
                sx0, sy0, sx1, sy1 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
                color = int(sp.get("color", 0))
                flags = int(sp.get("flags", 0)) & 18  # italic (2) | bold (16)
                size = round(float(sp.get("size", 0.0)), 1)
                spans_out.append(((sx0 + sx1) / 2.0, (sy0 + sy1) / 2.0, sx0, sy0, color, flags, size))
    return spans_out


def _extract_grid_tables(
    h_segs: list[tuple[float, float, float]],
    v_segs: list[tuple[float, float, float]],
    fill_rects: list[tuple[float, float, float, float, tuple[float, ...]]],
    all_words: list[tuple[float, float, float, float, str]],
    all_spans: list[tuple[float, float, float, float, int, int, float]],
) -> list[dict[str, Any]]:
    """Cluster touching horizontal & vertical grid segments into independent tables."""
    if not h_segs or not v_segs:
        return []

    tol = 4.0
    n_h = len(h_segs)
    n_v = len(v_segs)
    visited_h = [False] * n_h
    visited_v = [False] * n_v
    raw_tables: list[dict[str, Any]] = []

    for start_h in range(n_h):
        if visited_h[start_h]:
            continue
        comp_h: list[tuple[float, float, float]] = []
        comp_v: list[tuple[float, float, float]] = []
        stack: list[tuple[str, int]] = [("h", start_h)]
        visited_h[start_h] = True
        while stack:
            kind, idx = stack.pop()
            if kind == "h":
                y, x0, x1 = h_segs[idx]
                comp_h.append((y, x0, x1))
                for vi in range(n_v):
                    if visited_v[vi]:
                        continue
                    vx, vy0, vy1 = v_segs[vi]
                    if (x0 - tol <= vx <= x1 + tol) and (vy0 - tol <= y <= vy1 + tol):
                        visited_v[vi] = True
                        stack.append(("v", vi))
            else:
                vx, vy0, vy1 = v_segs[idx]
                comp_v.append((vx, vy0, vy1))
                for hi in range(n_h):
                    if visited_h[hi]:
                        continue
                    hy, hx0, hx1 = h_segs[hi]
                    if (hx0 - tol <= vx <= hx1 + tol) and (vy0 - tol <= hy <= vy1 + tol):
                        visited_h[hi] = True
                        stack.append(("h", hi))

        ys = _cluster_coords([s[0] for s in comp_h], tol=2.5)
        xs = _cluster_coords([s[0] for s in comp_v], tol=2.5)
        if len(ys) < 2 or len(xs) < 2:
            continue
        if (xs[-1] - xs[0]) < 40.0 or (ys[-1] - ys[0]) < 16.0:
            continue
        # Require at least 2 rows OR 2 cols (skip standalone single decorative box)
        if len(ys) == 2 and len(xs) == 2:
            continue

        raw_tables.append(
            {
                "bbox": (xs[0], ys[0], xs[-1], ys[-1]),
                "xs": xs,
                "ys": ys,
                "v_segs": comp_v,
            }
        )

    raw_tables.sort(key=lambda t: (round(t["bbox"][1] / 20.0), t["bbox"][0]))

    tables: list[dict[str, Any]] = []
    for tbl in raw_tables:
        xs = tbl["xs"]
        ys = tbl["ys"]
        tx0, ty0, tx1, ty1 = tbl["bbox"]
        comp_v = tbl["v_segs"]
        n_rows = len(ys) - 1

        # Filter words, spans, and fills inside this table bbox
        t_words = [
            w for w in all_words
            if tx0 - 2.0 <= (w[0] + w[2]) / 2.0 <= tx1 + 2.0
            and ty0 - 2.0 <= (w[1] + w[3]) / 2.0 <= ty1 + 2.0
        ]
        t_spans = [
            sp for sp in all_spans
            if tx0 - 2.0 <= sp[0] <= tx1 + 2.0 and ty0 - 2.0 <= sp[1] <= ty1 + 2.0
        ]
        t_fills = [
            f for f in fill_rects
            if _rects_overlap((tx0, ty0, tx1, ty1), (f[0], f[1], f[2], f[3]), pad=2.0)
        ]

        rows_out: list[dict[str, Any]] = []
        for r in range(n_rows):
            ry0, ry1 = ys[r], ys[r + 1]
            if ry1 - ry0 < 3.0:
                continue

            # Determine active column x-boundaries for this row (handles horizontally merged cells)
            row_xs = [xs[0]]
            for x_val in xs[1:-1]:
                if any(
                    abs(vx - x_val) <= 3.0 and vy0 <= ry0 + 3.0 and vy1 >= ry1 - 3.0
                    for vx, vy0, vy1 in comp_v
                ):
                    row_xs.append(x_val)
            row_xs.append(xs[-1])

            n_cols = len(row_xs) - 1
            row_words = [
                w for w in t_words
                if ry0 - 1.5 <= (w[1] + w[3]) / 2.0 <= ry1 + 1.5
            ]
            row_spans = [
                sp for sp in t_spans
                if ry0 - 1.5 <= sp[1] <= ry1 + 1.5
            ]

            cells_out: list[dict[str, Any]] = []
            row_texts: list[str] = []
            for c in range(n_cols):
                cx0, cx1 = row_xs[c], row_xs[c + 1]
                c_words = [
                    w for w in row_words
                    if cx0 - 1.5 <= (w[0] + w[2]) / 2.0 <= cx1 + 1.5
                ]
                c_words.sort(key=lambda item: (round(item[1] / 3.0), item[0]))
                txt = " ".join(w[4] for w in c_words).strip()
                row_texts.append(txt)

                c_spans = [
                    sp for sp in row_spans
                    if cx0 - 1.5 <= sp[0] <= cx1 + 1.5
                ]
                style_sig = tuple(sorted({(sp[4], sp[5], sp[6]) for sp in c_spans}))

                ccx = (cx0 + cx1) / 2.0
                ccy = (ry0 + ry1) / 2.0
                cell_fill = None
                for fx0, fy0, fx1, fy1, col in t_fills:
                    if fx0 - 1.0 <= ccx <= fx1 + 1.0 and fy0 - 1.0 <= ccy <= fy1 + 1.0:
                        cell_fill = col

                cells_out.append(
                    {
                        "col": c,
                        "bbox": (cx0, ry0, cx1, ry1),
                        "text": txt,
                        "fill": cell_fill,
                        "style": style_sig,
                    }
                )

            rows_out.append(
                {
                    "row": len(rows_out),
                    "bbox": (xs[0], ry0, xs[-1], ry1),
                    "cells": cells_out,
                    "sig": "|".join(row_texts),
                    "non_empty": any(bool(t) for t in row_texts),
                }
            )

        if rows_out:
            tables.append(
                {
                    "bbox": (tx0, ty0, tx1, ty1),
                    "n_cols": len(xs) - 1,
                    "rows": rows_out,
                }
            )

    return tables


def _extract_non_table_lines(
    all_words: list[tuple[float, float, float, float, str]],
    all_spans: list[tuple[float, float, float, float, int, int, float]],
    table_bboxes: list[tuple[float, float, float, float]],
) -> list[dict[str, Any]]:
    """Group words outside any detected grid table into horizontal text lines."""
    outside_words: list[tuple[float, float, float, float, str]] = []
    for w in all_words:
        cx = (w[0] + w[2]) / 2.0
        cy = (w[1] + w[3]) / 2.0
        in_table = any(
            tb[0] - 2.0 <= cx <= tb[2] + 2.0 and tb[1] - 2.0 <= cy <= tb[3] + 2.0
            for tb in table_bboxes
        )
        if not in_table:
            outside_words.append(w)

    if not outside_words:
        return []

    outside_words.sort(key=lambda w: (w[1], w[0]))
    line_groups: list[list[tuple[float, float, float, float, str]]] = []

    for w in outside_words:
        wy0, wy1 = w[1], w[3]
        wcy = (wy0 + wy1) / 2.0
        wh = max(2.0, wy1 - wy0)
        placed = False
        for grp in reversed(line_groups[-8:]):
            gy0 = min(item[1] for item in grp)
            gy1 = max(item[3] for item in grp)
            gcy = (gy0 + gy1) / 2.0
            gh = max(2.0, gy1 - gy0)
            if abs(wcy - gcy) <= 0.6 * min(wh, gh):
                grp.append(w)
                placed = True
                break
        if not placed:
            line_groups.append([w])

    lines_out: list[dict[str, Any]] = []
    for grp in line_groups:
        grp.sort(key=lambda item: item[0])
        # Split into horizontal segments if a huge column gap exists (borderless tables / multi-column)
        avg_h = sum(max(4.0, item[3] - item[1]) for item in grp) / len(grp)
        gap_thresh = max(36.0, avg_h * 3.5)
        segments: list[list[tuple[float, float, float, float, str]]] = [[grp[0]]]
        for w in grp[1:]:
            if w[0] - segments[-1][-1][2] > gap_thresh:
                segments.append([w])
            else:
                segments[-1].append(w)

        for seg in segments:
            sx0 = min(w[0] for w in seg)
            sy0 = min(w[1] for w in seg)
            sx1 = max(w[2] for w in seg)
            sy1 = max(w[3] for w in seg)
            txt = " ".join(w[4] for w in seg).strip()
            if not txt:
                continue
            seg_spans = [
                sp for sp in all_spans
                if sx0 - 1.5 <= sp[0] <= sx1 + 1.5 and sy0 - 1.5 <= sp[1] <= sy1 + 1.5
            ]
            style_sig = tuple(sorted({(sp[4], sp[5], sp[6]) for sp in seg_spans}))
            lines_out.append(
                {
                    "bbox": (sx0, sy0, sx1, sy1),
                    "text": txt,
                    "words": seg,
                    "style": style_sig,
                }
            )

    lines_out.sort(key=lambda item: (round(item["bbox"][1] / 4.0), item["bbox"][0]))
    return lines_out


def extract_page_layout(pdf_page: Any | None) -> dict[str, Any] | None:
    """Extract a thread-safe pure-Python structural layout snapshot from a PyMuPDF Page."""
    if pdf_page is None:
        return None
    try:
        rect = pdf_page.rect
        origin = (float(rect.x0), float(rect.y0))
        raw_words = pdf_page.get_text("words")
        all_words = [
            (float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4]))
            for w in raw_words
            if str(w[4]).strip()
        ]
        all_spans = _extract_span_styles(pdf_page)
        h_segs, v_segs, fill_rects, other_drawings = _extract_segments_and_fills(pdf_page)
        tables = _extract_grid_tables(h_segs, v_segs, fill_rects, all_words, all_spans)
        table_bboxes = [t["bbox"] for t in tables]
        lines = _extract_non_table_lines(all_words, all_spans, table_bboxes)

        images: list[dict[str, Any]] = []
        try:
            for info in pdf_page.get_image_info(xrefs=True):
                bbox = info.get("bbox")
                if not bbox or len(bbox) != 4:
                    continue
                ix0, iy0, ix1, iy1 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
                if (ix1 - ix0) < 8.0 or (iy1 - iy0) < 8.0:
                    continue
                digest = info.get("digest")
                digest_hex = digest.hex() if isinstance(digest, (bytes, bytearray)) else str(digest or "")
                images.append(
                    {
                        "bbox": (ix0, iy0, ix1, iy1),
                        "digest": digest_hex,
                        "w": round(ix1 - ix0, 1),
                        "h": round(iy1 - iy0, 1),
                    }
                )
        except Exception:
            pass

        # Keep non-table residual drawings that don't fall inside any table or image
        residual_drawings = [
            d for d in other_drawings
            if not any(_rects_overlap(d["bbox"], tb, pad=2.0) for tb in table_bboxes)
            and not any(_rects_overlap(d["bbox"], im["bbox"], pad=2.0) for im in images)
        ]

        return {
            "origin": origin,
            "word_count": len(all_words),
            "tables": tables,
            "lines": lines,
            "images": images,
            "residual_drawings": residual_drawings,
        }
    except Exception:
        return None


def _row_similarity(ra: dict[str, Any], rb: dict[str, Any]) -> float:
    ca = ra["cells"]
    cb = rb["cells"]
    if not ca or not cb:
        return 0.0
    common = min(len(ca), len(cb))
    score = 0.0
    weight_sum = 0.0
    for i in range(common):
        ta, tb = ca[i]["text"], cb[i]["text"]
        if not ta and not tb:
            continue
        w = 1.6 if i == 0 else 1.0
        weight_sum += w
        if ta == tb:
            score += w
        elif ta and tb:
            score += w * difflib.SequenceMatcher(None, ta, tb).ratio() * 0.8
    if weight_sum == 0.0:
        return 1.0 if len(ca) == len(cb) else 0.0
    return score / weight_sum


def _match_tables(
    b_tables: list[dict[str, Any]],
    c_tables: list[dict[str, Any]],
) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """Pair tables between Base and Compare by X-overlap and text similarity."""
    pairs: list[tuple[int, int]] = []
    used_c: set[int] = set()

    for bi, bt in enumerate(b_tables):
        bx0, _, bx1, _ = bt["bbox"]
        bw = max(1.0, bx1 - bx0)
        best_ci: int | None = None
        best_score = 0.35
        b_sample = " ".join(r["sig"] for r in bt["rows"][:4])
        for ci, ct in enumerate(c_tables):
            if ci in used_c:
                continue
            cx0, _, cx1, _ = ct["bbox"]
            cw = max(1.0, cx1 - cx0)
            x_ov = max(0.0, min(bx1, cx1) - max(bx0, cx0)) / min(bw, cw)
            if x_ov < 0.35:
                continue
            c_sample = " ".join(r["sig"] for r in ct["rows"][:4])
            txt_sim = difflib.SequenceMatcher(None, b_sample, c_sample).ratio() if (b_sample or c_sample) else 0.5
            sc = 0.5 * x_ov + 0.5 * txt_sim
            if sc > best_score:
                best_score = sc
                best_ci = ci
        if best_ci is not None:
            pairs.append((bi, best_ci))
            used_c.add(best_ci)

    unmatched_b = [i for i in range(len(b_tables)) if all(bi != i for bi, _ in pairs)]
    unmatched_c = [j for j in range(len(c_tables)) if j not in used_c]
    return pairs, unmatched_b, unmatched_c


def _diff_table_rows(
    b_tbl: dict[str, Any],
    c_tbl: dict[str, Any],
) -> tuple[list[dict[str, Any]], int, bool]:
    """Compare two matched tables row-by-row and cell-by-cell.

    Returns (changes, shifted_row_count, row_count_changed).
    """
    b_rows = b_tbl["rows"]
    c_rows = c_tbl["rows"]
    b_sigs = [r["sig"] for r in b_rows]
    c_sigs = [r["sig"] for r in c_rows]
    sm = difflib.SequenceMatcher(None, b_sigs, c_sigs, autojunk=False)

    changes: list[dict[str, Any]] = []
    shifted_rows = 0

    def _compare_paired_row(br: dict[str, Any], cr: dict[str, Any]) -> None:
        nonlocal shifted_rows
        by0, by1 = br["bbox"][1], br["bbox"][3]
        cy0, cy1 = cr["bbox"][1], cr["bbox"][3]
        if abs(by0 - cy0) > _SHIFT_TOL_PT or abs((by1 - by0) - (cy1 - cy0)) > _SHIFT_TOL_PT:
            shifted_rows += 1

        b_cells = br["cells"]
        c_cells = cr["cells"]
        if len(b_cells) == len(c_cells):
            cell_pairs: list[tuple[dict[str, Any] | None, dict[str, Any] | None]] = [
                (b_cells[i], c_cells[i]) for i in range(len(b_cells))
            ]
        else:
            # Match cells by horizontal X-overlap when merged cell layout differs
            cell_pairs = []
            used_cc: set[int] = set()
            for bc in b_cells:
                bx0, _, bx1, _ = bc["bbox"]
                bw = max(1.0, bx1 - bx0)
                best_j = None
                best_ov = 0.4
                for j, cc in enumerate(c_cells):
                    if j in used_cc:
                        continue
                    cx0, _, cx1, _ = cc["bbox"]
                    cw = max(1.0, cx1 - cx0)
                    ov = max(0.0, min(bx1, cx1) - max(bx0, cx0)) / min(bw, cw)
                    if ov > best_ov:
                        best_ov = ov
                        best_j = j
                if best_j is not None:
                    used_cc.add(best_j)
                    cell_pairs.append((bc, c_cells[best_j]))
                else:
                    cell_pairs.append((bc, None))
            for j, cc in enumerate(c_cells):
                if j not in used_cc:
                    cell_pairs.append((None, cc))

        for bc, cc in cell_pairs:
            if bc is None and cc is not None:
                if cc["text"] or cc["fill"] is not None:
                    changes.append(
                        {
                            "kind": "add",
                            "base_rect": None,
                            "comp_rect": cc["bbox"],
                            "base_empty": True,
                            "comp_empty": not bool(cc["text"]),
                            "is_image": False,
                            "pad_px": 0,
                        }
                    )
            elif cc is None and bc is not None:
                if bc["text"] or bc["fill"] is not None:
                    changes.append(
                        {
                            "kind": "del",
                            "base_rect": bc["bbox"],
                            "comp_rect": None,
                            "base_empty": not bool(bc["text"]),
                            "comp_empty": True,
                            "is_image": False,
                            "pad_px": 0,
                        }
                    )
            elif bc is not None and cc is not None:
                text_diff = bc["text"] != cc["text"]
                fill_diff = bc["fill"] != cc["fill"]
                style_diff = bool(bc["text"]) and (bc["style"] != cc["style"])
                if text_diff or fill_diff or style_diff:
                    changes.append(
                        {
                            "kind": "mod",
                            "base_rect": bc["bbox"],
                            "comp_rect": cc["bbox"],
                            "base_empty": not bool(bc["text"]) and bc["fill"] == cc["fill"],
                            "comp_empty": not bool(cc["text"]) and bc["fill"] == cc["fill"],
                            "is_image": False,
                            "pad_px": 0,
                        }
                    )

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                _compare_paired_row(b_rows[i1 + k], c_rows[j1 + k])
        elif tag == "delete":
            for i in range(i1, i2):
                if b_rows[i]["non_empty"]:
                    changes.append(
                        {
                            "kind": "del",
                            "base_rect": b_rows[i]["bbox"],
                            "comp_rect": None,
                            "base_empty": False,
                            "comp_empty": True,
                            "is_image": False,
                            "pad_px": 0,
                        }
                    )
        elif tag == "insert":
            for j in range(j1, j2):
                if c_rows[j]["non_empty"]:
                    changes.append(
                        {
                            "kind": "add",
                            "base_rect": None,
                            "comp_rect": c_rows[j]["bbox"],
                            "base_empty": True,
                            "comp_empty": False,
                            "is_image": False,
                            "pad_px": 0,
                        }
                    )
        elif tag == "replace":
            b_slice = list(range(i1, i2))
            c_slice = list(range(j1, j2))
            # Order-preserving best-similarity pairing
            pairs: dict[int, int] = {}
            used_c: set[int] = set()
            if len(b_slice) == len(c_slice):
                for bi, ci in zip(b_slice, c_slice):
                    if _row_similarity(b_rows[bi], c_rows[ci]) >= 0.40:
                        pairs[bi] = ci
                        used_c.add(ci)
            else:
                last_ci = -1
                for bi in b_slice:
                    best_ci = None
                    best_sim = 0.40
                    for ci in c_slice:
                        if ci in used_c or ci < last_ci:
                            continue
                        sim = _row_similarity(b_rows[bi], c_rows[ci])
                        if sim > best_sim:
                            best_sim = sim
                            best_ci = ci
                    if best_ci is not None:
                        pairs[bi] = best_ci
                        used_c.add(best_ci)
                        last_ci = best_ci

            for bi in b_slice:
                if bi in pairs:
                    _compare_paired_row(b_rows[bi], c_rows[pairs[bi]])
                elif b_rows[bi]["non_empty"]:
                    changes.append(
                        {
                            "kind": "del",
                            "base_rect": b_rows[bi]["bbox"],
                            "comp_rect": None,
                            "base_empty": False,
                            "comp_empty": True,
                            "is_image": False,
                            "pad_px": 0,
                        }
                    )
            for ci in c_slice:
                if ci not in used_c and c_rows[ci]["non_empty"]:
                    changes.append(
                        {
                            "kind": "add",
                            "base_rect": None,
                            "comp_rect": c_rows[ci]["bbox"],
                            "base_empty": True,
                            "comp_empty": False,
                            "is_image": False,
                            "pad_px": 0,
                        }
                    )

    return changes, shifted_rows, (len(b_rows) != len(c_rows))


def _diff_non_table_lines(
    b_lines: list[dict[str, Any]],
    c_lines: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Align and diff non-table text lines across Base and Compare."""
    if not b_lines and not c_lines:
        return [], 0

    b_texts = [ln["text"] for ln in b_lines]
    c_texts = [ln["text"] for ln in c_lines]
    sm = difflib.SequenceMatcher(None, b_texts, c_texts, autojunk=False)

    changes: list[dict[str, Any]] = []
    shifted_lines = 0

    def _compare_paired_line(bl: dict[str, Any], cl: dict[str, Any]) -> None:
        nonlocal shifted_lines
        if abs(bl["bbox"][1] - cl["bbox"][1]) > _SHIFT_TOL_PT:
            shifted_lines += 1

        if bl["text"] == cl["text"]:
            if bl["style"] != cl["style"]:
                changes.append(
                    {
                        "kind": "mod",
                        "base_rect": bl["bbox"],
                        "comp_rect": cl["bbox"],
                        "base_empty": False,
                        "comp_empty": False,
                        "is_image": False,
                        "pad_px": 4,
                    }
                )
            return

        # Tighten to changed word spans when only part of a line changed
        bw = bl["words"]
        cw = cl["words"]
        wsm = difflib.SequenceMatcher(
            None,
            [w[4] for w in bw],
            [w[4] for w in cw],
            autojunk=False,
        )
        word_ops = [op for op in wsm.get_opcodes() if op[0] != "equal"]
        changed_ratio = sum((i2 - i1) + (j2 - j1) for _, i1, i2, j1, j2 in word_ops) / max(1, len(bw) + len(cw))
        if word_ops and changed_ratio < 0.7:
            for tag, i1, i2, j1, j2 in word_ops:
                b_rect = (
                    (
                        min(w[0] for w in bw[i1:i2]),
                        min(w[1] for w in bw[i1:i2]),
                        max(w[2] for w in bw[i1:i2]),
                        max(w[3] for w in bw[i1:i2]),
                    )
                    if i2 > i1
                    else None
                )
                c_rect = (
                    (
                        min(w[0] for w in cw[j1:j2]),
                        min(w[1] for w in cw[j1:j2]),
                        max(w[2] for w in cw[j1:j2]),
                        max(w[3] for w in cw[j1:j2]),
                    )
                    if j2 > j1
                    else None
                )
                kind = "mod" if (b_rect and c_rect) else ("add" if c_rect else "del")
                changes.append(
                    {
                        "kind": kind,
                        "base_rect": b_rect,
                        "comp_rect": c_rect,
                        "base_empty": b_rect is None,
                        "comp_empty": c_rect is None,
                        "is_image": False,
                        "pad_px": 4,
                    }
                )
        else:
            changes.append(
                {
                    "kind": "mod",
                    "base_rect": bl["bbox"],
                    "comp_rect": cl["bbox"],
                    "base_empty": False,
                    "comp_empty": False,
                    "is_image": False,
                    "pad_px": 4,
                }
            )

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                _compare_paired_line(b_lines[i1 + k], c_lines[j1 + k])
        elif tag == "delete":
            for i in range(i1, i2):
                changes.append(
                    {
                        "kind": "del",
                        "base_rect": b_lines[i]["bbox"],
                        "comp_rect": None,
                        "base_empty": False,
                        "comp_empty": True,
                        "is_image": False,
                        "pad_px": 4,
                    }
                )
        elif tag == "insert":
            for j in range(j1, j2):
                changes.append(
                    {
                        "kind": "add",
                        "base_rect": None,
                        "comp_rect": c_lines[j]["bbox"],
                        "base_empty": True,
                        "comp_empty": False,
                        "is_image": False,
                        "pad_px": 4,
                    }
                )
        elif tag == "replace":
            b_slice = list(range(i1, i2))
            c_slice = list(range(j1, j2))
            pairs: dict[int, int] = {}
            used_c: set[int] = set()
            last_ci = -1
            for bi in b_slice:
                best_ci = None
                best_sim = 0.45
                for ci in c_slice:
                    if ci in used_c or ci < last_ci:
                        continue
                    sim = difflib.SequenceMatcher(None, b_lines[bi]["text"], c_lines[ci]["text"]).ratio()
                    if sim > best_sim:
                        best_sim = sim
                        best_ci = ci
                if best_ci is not None:
                    pairs[bi] = best_ci
                    used_c.add(best_ci)
                    last_ci = best_ci

            for bi in b_slice:
                if bi in pairs:
                    _compare_paired_line(b_lines[bi], c_lines[pairs[bi]])
                else:
                    changes.append(
                        {
                            "kind": "del",
                            "base_rect": b_lines[bi]["bbox"],
                            "comp_rect": None,
                            "base_empty": False,
                            "comp_empty": True,
                            "is_image": False,
                            "pad_px": 4,
                        }
                    )
            for ci in c_slice:
                if ci not in used_c:
                    changes.append(
                        {
                            "kind": "add",
                            "base_rect": None,
                            "comp_rect": c_lines[ci]["bbox"],
                            "base_empty": True,
                            "comp_empty": False,
                            "is_image": False,
                            "pad_px": 4,
                        }
                    )

    return changes, shifted_lines


def _diff_embedded_images(
    b_imgs: list[dict[str, Any]],
    c_imgs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Match embedded images by digest and spatial proximity."""
    if not b_imgs and not c_imgs:
        return [], 0

    used_b: set[int] = set()
    used_c: set[int] = set()
    shifted_imgs = 0
    changes: list[dict[str, Any]] = []

    # 1. Exact digest matches (nearest y if same digest occurs multiple times)
    for bi, bim in enumerate(b_imgs):
        if not bim["digest"]:
            continue
        best_ci = None
        best_dy = float("inf")
        for ci, cim in enumerate(c_imgs):
            if ci in used_c or cim["digest"] != bim["digest"]:
                continue
            if abs(bim["w"] - cim["w"]) <= 4.0 and abs(bim["h"] - cim["h"]) <= 4.0:
                dy = abs(bim["bbox"][1] - cim["bbox"][1])
                if dy < best_dy:
                    best_dy = dy
                    best_ci = ci
        if best_ci is not None:
            used_b.add(bi)
            used_c.add(best_ci)
            if best_dy > _SHIFT_TOL_PT:
                shifted_imgs += 1

    # 2. Pair remaining overlapping images as modified
    rem_b = [i for i in range(len(b_imgs)) if i not in used_b]
    rem_c = [j for j in range(len(c_imgs)) if j not in used_c]
    for bi in list(rem_b):
        for ci in list(rem_c):
            if _rects_overlap(b_imgs[bi]["bbox"], c_imgs[ci]["bbox"], pad=12.0):
                changes.append(
                    {
                        "kind": "mod",
                        "base_rect": b_imgs[bi]["bbox"],
                        "comp_rect": c_imgs[ci]["bbox"],
                        "base_empty": False,
                        "comp_empty": False,
                        "is_image": True,
                        "pad_px": 2,
                    }
                )
                rem_b.remove(bi)
                rem_c.remove(ci)
                break

    # 3. Merge overlapping deleted-only / added-only image placements (e.g. Excel dual image layers)
    del_rects = _merge_overlapping_rects([b_imgs[i]["bbox"] for i in rem_b], pad=8.0)
    for r in del_rects:
        changes.append(
            {
                "kind": "del",
                "base_rect": r,
                "comp_rect": None,
                "base_empty": False,
                "comp_empty": True,
                "is_image": True,
                "pad_px": 2,
            }
        )

    add_rects = _merge_overlapping_rects([c_imgs[j]["bbox"] for j in rem_c], pad=8.0)
    for r in add_rects:
        changes.append(
            {
                "kind": "add",
                "base_rect": None,
                "comp_rect": r,
                "base_empty": True,
                "comp_empty": False,
                "is_image": True,
                "pad_px": 2,
            }
        )

    return changes, shifted_imgs


def _diff_residual_drawings(
    b_draws: list[dict[str, Any]],
    c_draws: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Detect added/deleted non-table vector shapes (e.g. standalone charts/callouts)."""
    if not b_draws and not c_draws:
        return []
    used_c: set[int] = set()
    used_b: set[int] = set()
    for bi, bd in enumerate(b_draws):
        for ci, cd in enumerate(c_draws):
            if ci in used_c:
                continue
            if bd["sig"] == cd["sig"] and abs(bd["bbox"][0] - cd["bbox"][0]) <= 8.0:
                used_b.add(bi)
                used_c.add(ci)
                break

    changes: list[dict[str, Any]] = []
    del_rects = _merge_overlapping_rects(
        [b_draws[i]["bbox"] for i in range(len(b_draws)) if i not in used_b], pad=8.0
    )
    add_rects = _merge_overlapping_rects(
        [c_draws[j]["bbox"] for j in range(len(c_draws)) if j not in used_c], pad=8.0
    )
    for r in del_rects:
        changes.append(
            {
                "kind": "del",
                "base_rect": r,
                "comp_rect": None,
                "base_empty": False,
                "comp_empty": True,
                "is_image": False,
                "pad_px": 2,
            }
        )
    for r in add_rects:
        changes.append(
            {
                "kind": "add",
                "base_rect": None,
                "comp_rect": r,
                "base_empty": True,
                "comp_empty": False,
                "is_image": False,
                "pad_px": 2,
            }
        )
    return changes


def _pdf_rect_to_px_box(
    rect: tuple[float, float, float, float] | None,
    origin: tuple[float, float],
    zoom: float,
    img_w: int,
    img_h: int,
    pad_px: int = 0,
) -> tuple[int, int, int, int] | None:
    if rect is None:
        return None
    ox, oy = origin
    x0 = max(0, min(img_w - 1, int(round((rect[0] - ox) * zoom)) - pad_px))
    y0 = max(0, min(img_h - 1, int(round((rect[1] - oy) * zoom)) - pad_px))
    x1 = max(x0 + 1, min(img_w - 1, int(round((rect[2] - ox) * zoom)) + pad_px))
    y1 = max(y0 + 1, min(img_h - 1, int(round((rect[3] - oy) * zoom)) + pad_px))
    return (x0, y0, x1, y1)


def compute_layout_aware_changes(
    base_layout: dict[str, Any] | None,
    comp_layout: dict[str, Any] | None,
    img_w: int,
    img_h: int,
    zoom: float,
) -> dict[str, Any] | None:
    """Compute layout-shift-aware diff regions when vertical reflow is detected.

    Returns ``None`` when no vertical shift occurred (caller should keep standard
    pixel-level diffing for maximum visual fidelity on unshifted pages).
    """
    if base_layout is None or comp_layout is None:
        return None
    if base_layout["word_count"] < 5 or comp_layout["word_count"] < 5:
        return None

    b_tables = base_layout["tables"]
    c_tables = comp_layout["tables"]
    table_pairs, unmatched_b_tbls, unmatched_c_tbls = _match_tables(b_tables, c_tables)

    all_changes: list[dict[str, Any]] = []
    total_shifted_items = 0
    any_table_row_count_changed = False

    for bi, ci in table_pairs:
        t_changes, t_shifted, row_cnt_changed = _diff_table_rows(b_tables[bi], c_tables[ci])
        all_changes.extend(t_changes)
        total_shifted_items += t_shifted
        if row_cnt_changed:
            any_table_row_count_changed = True

    for bi in unmatched_b_tbls:
        all_changes.append(
            {
                "kind": "del",
                "base_rect": b_tables[bi]["bbox"],
                "comp_rect": None,
                "base_empty": False,
                "comp_empty": True,
                "is_image": False,
                "pad_px": 0,
            }
        )
    for ci in unmatched_c_tbls:
        all_changes.append(
            {
                "kind": "add",
                "base_rect": None,
                "comp_rect": c_tables[ci]["bbox"],
                "base_empty": True,
                "comp_empty": False,
                "is_image": False,
                "pad_px": 0,
            }
        )

    line_changes, shifted_lines = _diff_non_table_lines(base_layout["lines"], comp_layout["lines"])
    all_changes.extend(line_changes)
    total_shifted_items += shifted_lines

    img_changes, shifted_imgs = _diff_embedded_images(base_layout["images"], comp_layout["images"])
    all_changes.extend(img_changes)
    total_shifted_items += shifted_imgs

    draw_changes = _diff_residual_drawings(
        base_layout["residual_drawings"], comp_layout["residual_drawings"]
    )
    all_changes.extend(draw_changes)

    # Check if a table grew/shrank into another changed element (e.g. added row overlapping deleted image)
    table_overlap_change = False
    if any_table_row_count_changed and (img_changes or line_changes or draw_changes):
        for bi, ci in table_pairs:
            bt_box = b_tables[bi]["bbox"]
            ct_box = c_tables[ci]["bbox"]
            for ch in (*img_changes, *line_changes, *draw_changes):
                r = ch["base_rect"] or ch["comp_rect"]
                if r is not None and (
                    _rects_overlap(bt_box, r, pad=10.0) or _rects_overlap(ct_box, r, pad=10.0)
                ):
                    table_overlap_change = True
                    break

    # Activate only when genuine vertical layout shift or overlapping table resize occurred
    if total_shifted_items < 2 and not table_overlap_change:
        return None

    # Safety fallback: if layout diff found 0 changes despite pixel diffs (e.g. pure visual
    # chart/border tweak not represented in text/fill/images), fall back to standard pixel diff
    if not all_changes:
        return None

    b_origin = base_layout["origin"]
    c_origin = comp_layout["origin"]

    region_pairs: list[dict[str, Any]] = []
    base_boxes: list[tuple[int, int, int, int]] = []
    comp_boxes: list[tuple[int, int, int, int]] = []
    changed_area = 0

    # Sort changes top-to-bottom, left-to-right (preferring compare coords, then base coords)
    def _sort_key(item: dict[str, Any]) -> tuple[float, float]:
        r = item["comp_rect"] or item["base_rect"]
        return (round(r[1] / 6.0), r[0]) if r else (0.0, 0.0)

    all_changes.sort(key=_sort_key)

    for ch in all_changes:
        pad = int(ch.get("pad_px", 0))
        b_box = _pdf_rect_to_px_box(ch["base_rect"], b_origin, zoom, img_w, img_h, pad_px=pad)
        c_box = _pdf_rect_to_px_box(ch["comp_rect"], c_origin, zoom, img_w, img_h, pad_px=pad)
        if b_box is None and c_box is None:
            continue
        if b_box is not None:
            base_boxes.append(b_box)
        if c_box is not None:
            comp_boxes.append(c_box)
        ref = c_box or b_box
        if ref is not None:
            changed_area += max(1, (ref[2] - ref[0]) * (ref[3] - ref[1]))
        region_pairs.append(
            {
                "kind": ch["kind"],
                "base_box": b_box,
                "comp_box": c_box,
                "base_empty": bool(ch.get("base_empty", False)),
                "comp_empty": bool(ch.get("comp_empty", False)),
                "is_image": bool(ch.get("is_image", False)),
            }
        )

    if not region_pairs:
        return None

    changed_pct = round(min(100.0, (changed_area / max(1, img_w * img_h)) * 100.0), 2)
    return {
        "region_pairs": region_pairs,
        "base_boxes": base_boxes,
        "comp_boxes": comp_boxes,
        "changed_pct": changed_pct,
    }


def _is_mostly_blank(img_crop: Image.Image) -> bool:
    gray = img_crop.convert("L")
    hist = gray.histogram()
    total = max(1, img_crop.width * img_crop.height)
    bright = sum(hist[245:256])
    return (bright / total) >= 0.975


def _tint_deleted_crop(crop: Image.Image) -> Image.Image:
    gray = crop.convert("L")
    return Image.merge(
        "RGB",
        (
            gray.point(lambda v: min(255, int(225 + (v / 255.0) * 30))),
            gray.point(lambda v: int(55 + (v / 255.0) * 165)),
            gray.point(lambda v: int(70 + (v / 255.0) * 155)),
        ),
    )


def build_layout_aware_inline_overlay(
    b_norm: Image.Image,
    c_norm: Image.Image,
    region_pairs: list[dict[str, Any]],
    redline_fn: Any,
) -> Image.Image:
    """Build a crisp inline redline overlay without ghosting shifted unchanged rows."""
    white = Image.new("RGB", c_norm.size, (255, 255, 255))
    canvas = Image.blend(c_norm, white, 0.12).convert("RGBA")
    overlay = Image.new("RGBA", c_norm.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    for rp in region_pairs:
        kind = rp["kind"]
        b_box = rp["base_box"]
        c_box = rp["comp_box"]

        if kind == "add" and c_box is not None:
            draw.rounded_rectangle(c_box, radius=4, fill=(16, 185, 129, 48), outline=(5, 150, 105, 210), width=2)
        elif kind == "del" and b_box is not None:
            # Show deleted element in crimson if destination area is blank; otherwise mark subtly
            c_under = c_norm.crop(b_box)
            if _is_mostly_blank(c_under):
                b_crop = b_norm.crop(b_box)
                tinted = _tint_deleted_crop(b_crop).convert("RGBA")
                canvas.paste(tinted, (b_box[0], b_box[1]))
                draw.rounded_rectangle(b_box, radius=4, fill=(244, 63, 94, 24), outline=(225, 29, 72, 210), width=2)
            elif rp.get("is_image"):
                draw.rounded_rectangle(b_box, radius=4, fill=(244, 63, 94, 24), outline=(225, 29, 72, 180), width=2)
            else:
                # Avoid smearing text onto unrelated shifted content
                y_line = max(2, min(c_norm.height - 3, b_box[1]))
                draw.rectangle((b_box[0], y_line - 2, b_box[2], y_line + 2), fill=(225, 29, 72, 180))
        elif kind == "mod" and c_box is not None:
            if rp.get("base_empty"):
                # Previously empty cell now populated -> highlight cleanly in emerald green
                draw.rounded_rectangle(c_box, radius=4, fill=(16, 185, 129, 48), outline=(5, 150, 105, 210), width=2)
            elif rp.get("comp_empty") and b_box is not None:
                b_crop = b_norm.crop(b_box)
                cw, ch = max(1, c_box[2] - c_box[0]), max(1, c_box[3] - c_box[1])
                if b_crop.width > cw or b_crop.height > ch:
                    b_crop = b_crop.resize((min(b_crop.width, cw), min(b_crop.height, ch)), Image.Resampling.LANCZOS)
                tinted = _tint_deleted_crop(b_crop).convert("RGBA")
                px = c_box[0] + max(0, (cw - tinted.width) // 2)
                py = c_box[1] + max(0, (ch - tinted.height) // 2)
                canvas.paste(tinted, (px, py))
                draw.rounded_rectangle(c_box, radius=4, fill=(244, 63, 94, 28), outline=(225, 29, 72, 210), width=2)
            elif b_box is not None:
                # Both sides had content -> run local aligned redline inside c_box
                b_crop = b_norm.crop(b_box)
                c_crop = c_norm.crop(c_box)
                cw, ch = c_crop.size
                # Align base crop to compare crop size (center small cells, top-left tall multi-line cells)
                bg_color = c_crop.getpixel((min(2, cw - 1), min(2, ch - 1)))
                b_aligned = Image.new("RGB", (cw, ch), bg_color)
                bw, bh = b_crop.size
                if bw > cw or bh > ch:
                    fit = b_crop.crop((0, 0, min(bw, cw), min(bh, ch)))
                    b_aligned.paste(fit, (0, 0))
                elif ch <= 70 and cw <= 220:
                    b_aligned.paste(b_crop, ((cw - bw) // 2, (ch - bh) // 2))
                else:
                    b_aligned.paste(b_crop, (0, 0))
                local_redline = redline_fn(b_aligned, c_crop).convert("RGBA")
                canvas.paste(local_redline, (c_box[0], c_box[1]))
                draw.rounded_rectangle(c_box, radius=4, fill=(0, 0, 0, 0), outline=(245, 158, 11, 200), width=2)

    return Image.alpha_composite(canvas, overlay).convert("RGB")
