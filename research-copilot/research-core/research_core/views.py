"""Evidence views for the UI: one JSON record per evidence (paper, location, quote, table cell, verify
status) plus a PNG crop of the PDF page with the evidence highlighted. The client reads both from the
workspace (`.rc/views/<EV>.json|png`), so panels never need a tool call to show where a sentence came from.

Rendering falls back gracefully: no PDF → no image; quote not found on the page → the whole page band
around the table/figure, or the page top, without a highlight."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from .schemas import Evidence, Source, Table
from .textutil import clamp, normalize
from .workspace import Workspace

log = logging.getLogger(__name__)

VIEW_DIR = ".rc/views"
ZOOM = 2.0
BAND = 110.0          # points above and below the highlight kept in the crop
HIGHLIGHT = (1.0, 0.85, 0.2)


def _source(ws: Workspace, pid: str) -> Optional[Source]:
    s = ws.get(pid)
    return s if isinstance(s, Source) else None


def evidence_details(ws: Workspace, ev: Evidence, src: Optional[Source] = None) -> dict[str, Any]:
    """Display record of one evidence (no image)."""
    src = src or _source(ws, ev.pid)
    a = ev.anchor
    d: dict[str, Any] = {
        "id": ev.id, "pid": ev.pid, "kind": a.kind, "page": a.page, "quote": ev.quote, "subject": ev.subject,
        "category": ev.category, "status": ev.verify.status, "locate": ev.verify.locate,
        "numbers": [n.model_dump(exclude_defaults=True) for n in ev.numbers],
    }
    if src is not None:
        d.update({"title": src.title, "authors": src.authors[:6], "year": src.year, "venue": src.venue,
                  "doi": src.external_ids.get("doi", ""), "arxiv": src.external_ids.get("arxiv", ""),
                  "access": src.access, "pdf": str(ws.root / src.pdf_path) if src.pdf_path else ""})
    if a.kind == "table_cell":
        t = ws.get(a.table)
        d.update({"table": a.table, "row": a.row, "col": a.col, "row_header": ev.row_header, "col_header": ev.col_header})
        if isinstance(t, Table):
            d["caption"] = clamp(t.caption, 300)
            grid = t.grid()
            # a small window of the table around the cell for the panel
            r0, r1 = max(t.header_rows, a.row - 2), min(t.n_rows, a.row + 3)
            d["table_window"] = {"header": [grid[r] for r in range(min(t.header_rows, t.n_rows))],
                                 "rows": [{"row": r, "cells": grid[r]} for r in range(r0, r1)], "col": a.col, "row": a.row}
    elif a.passage:
        d["passage"] = a.passage
    return d


def _find_rect(page: Any, ev: Evidence, ws: Workspace) -> Optional[Any]:
    import pymupdf
    a = ev.anchor
    if a.bbox and len(a.bbox) == 4:
        return pymupdf.Rect(a.bbox)
    quote = normalize(ev.quote)
    if not quote:
        return None
    for n in (80, 50, 30, 18):
        probe = quote[:n].strip()
        if len(probe) < 8:
            break
        hits = page.search_for(probe)
        if hits:
            rect = hits[0]
            # extend over the rest of the quote when it is longer than the probe
            if len(quote) > n:
                tail = quote[-min(len(quote), 40):].strip()
                more = page.search_for(tail) if len(tail) >= 8 else []
                for h in more:
                    if h.y0 >= rect.y0 - 2:
                        rect = rect | h
                        break
            return rect
    if a.table:
        t = ws.get(a.table)
        if isinstance(t, Table) and t.bbox:
            return pymupdf.Rect(t.bbox)
    return None


def render_evidence_image(ws: Workspace, ev: Evidence, src: Optional[Source], out: Path) -> Optional[dict]:
    """Write a highlighted page crop; returns {page, rect, highlighted} or None when no PDF/page."""
    if src is None or not src.pdf_path:
        return None
    pdf = ws.root / src.pdf_path
    if not pdf.exists() or ev.anchor.page < 1:
        return None
    import pymupdf
    doc = pymupdf.open(str(pdf))
    try:
        if ev.anchor.page > doc.page_count:
            return None
        page = doc[ev.anchor.page - 1]
        rect = _find_rect(page, ev, ws)
        full = page.rect
        if rect is not None:
            hl = pymupdf.Rect(rect.x0 - 2, rect.y0 - 2, rect.x1 + 2, rect.y1 + 2)
            page.draw_rect(hl, color=HIGHLIGHT, fill=HIGHLIGHT, fill_opacity=0.32, width=0.8, overlay=True)
            clip = pymupdf.Rect(full.x0, max(full.y0, hl.y0 - BAND), full.x1, min(full.y1, hl.y1 + BAND))
        else:
            clip = pymupdf.Rect(full.x0, full.y0, full.x1, min(full.y1, full.y0 + 2 * BAND + 80))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), clip=clip)
        out.parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(out))
        return {"page": ev.anchor.page, "rect": [round(x, 1) for x in rect] if rect is not None else [],
                "highlighted": rect is not None, "clip": [round(x, 1) for x in clip]}
    finally:
        doc.close()


def evidence_view(ws: Workspace, ev_id: str, *, image: bool = True, refresh: bool = False) -> dict[str, Any]:
    """Build (or reuse) `.rc/views/<EV>.json` and its PNG; returns the record with absolute paths."""
    ev = ws.get(ev_id)
    if not isinstance(ev, Evidence):
        return {"id": ev_id, "missing": True}
    rel_json = "%s/%s.json" % (VIEW_DIR, ev.id)
    cached = ws.read_json(rel_json, None)
    if cached and not refresh and cached.get("rev") == ev.rev and (not image or "image" in cached or cached.get("no_image")):
        return cached
    src = _source(ws, ev.pid)
    rec = evidence_details(ws, ev, src)
    rec["rev"] = ev.rev
    if image:
        png = ws.path("%s/%s.png" % (VIEW_DIR, ev.id))
        try:
            info = render_evidence_image(ws, ev, src, png)
        except Exception as exc:  # noqa: BLE001 - a broken PDF must not break answering
            log.warning("evidence view %s: %s", ev.id, exc)
            info = None
        if info:
            rec.update({"image": str(png), **{"image_" + k: v for k, v in info.items()}})
        else:
            rec["no_image"] = True
    rec["file"] = str(ws.path(rel_json))
    ws.write_json(rel_json, rec)
    return rec


def evidence_views(ws: Workspace, ids: list[str], *, limit: int = 30, image: bool = True) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in ids:
        if i in out or not i.startswith("EV-"):
            continue
        out[i] = evidence_view(ws, i, image=image and len(out) < limit)
    return out
