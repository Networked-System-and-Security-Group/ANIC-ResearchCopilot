"""Evidence builders: turn located text spans and table cells into Evidence objects
with anchors, numbers and a subject guess (design v0.2 §4.3.2, §4.4)."""
from __future__ import annotations

import re
from typing import Optional

from .entities import OURS_RE, EntityRegistry, METRIC_RE, method_name_of_paper, norm_key
from .resilience import INPUT, RCError
from .schemas import Anchor, Evidence, NumberRef, Passage, Table
from .textutil import extract_numbers, normalize, to_float
from .workspace import Workspace


def subject_of_row(row_header: str, paper_title: str, table: Table) -> str:
    if OURS_RE.search(row_header or ""):
        return "this_paper"
    short = method_name_of_paper(paper_title)
    if short and norm_key(short) and norm_key(short) in norm_key(row_header):
        return "this_paper"
    has_ours = any(OURS_RE.search(table.row_header(i) or "") or (short and norm_key(short) in norm_key(table.row_header(i) or ""))
                   for i in range(table.header_rows, table.n_rows))
    return "baseline" if has_ours else "unknown"


def evidence_from_cell(ws: Workspace, table_id: str, row: int, col: int, *, registry: Optional[EntityRegistry] = None,
                       by: Optional[dict] = None, save: bool = True) -> Evidence:
    t = ws.get(table_id)
    if t is None or t.type != "table":
        raise RCError(INPUT, "unknown table %s" % table_id, field_name="table_id")
    cell = next((c for c in t.cells if c.row == row and c.col == col), None)
    if cell is None or not cell.text:
        raise RCError(INPUT, "empty cell %s[%d,%d]" % (table_id, row, col), field_name="row/col")
    src = ws.get(t.pid)
    reg = registry or EntityRegistry(ws)
    rh = t.row_header(row)
    ch = t.col_header(col)
    metric_name = next((h for h in ch if METRIC_RE.search(h)), "")
    ds_names = [h for h in ch if not METRIC_RE.search(h)]
    numbers = []
    if cell.value is not None:
        n = NumberRef(value=cell.value, raw=cell.text, unit=cell.unit or ("%" if "%" in " ".join(ch) else ""))
        if metric_name:
            n.metric = reg.resolve(re.sub(r"\(.*?\)", "", metric_name).strip() or metric_name, "metric", t.id).id
        if ds_names:
            n.dataset = reg.resolve(ds_names[0], "dataset", t.id).id
        elif t.caption:
            from .entities import DATASET_IN_CAPTION
            m = DATASET_IN_CAPTION.search(t.caption)
            if m:
                n.dataset = reg.resolve(m.group(1), "dataset", t.id).id
        if rh:
            n.method = reg.resolve(rh, "method", t.id).id
        numbers.append(n)
    quote = "%s | %s: %s" % (rh, " / ".join(ch) or "col %d" % col, cell.text)
    ev = Evidence(pid=t.pid, anchor=Anchor(kind="table_cell", page=t.page, table=t.id, row=row, col=col, bbox=cell.bbox),
                  quote=quote, row_header=rh, col_header=ch, numbers=numbers,
                  subject=subject_of_row(rh, src.title if src else "", t), category="result")
    return ws.put(ev, by=by) if save else ev


def locate_in_passage(p: Passage, quote: str) -> Optional[tuple[int, int]]:
    i = p.text.find(quote)
    if i >= 0:
        return p.span[0] + i, p.span[0] + i + len(quote)
    nq, nt = normalize(quote), normalize(p.text)
    j = nt.find(nq)
    if j >= 0:  # approximate span in the normalized text
        return p.span[0] + j, p.span[0] + j + len(nq)
    return None


def evidence_from_passage(ws: Workspace, passage_id: str, quote: str, *, subject: str = "unknown", category: str = "result",
                          by: Optional[dict] = None, save: bool = True) -> Evidence:
    p = ws.get(passage_id)
    if p is None or p.type != "passage":
        raise RCError(INPUT, "unknown passage %s" % passage_id, field_name="passage_id")
    span = locate_in_passage(p, quote)
    if span is None:
        raise RCError(INPUT, "quote not found in %s" % passage_id, field_name="quote", expected="a verbatim sentence from the passage")
    nums = [NumberRef(value=v, raw=tok, unit="%" if tok.endswith("%") else "") for tok in extract_numbers(quote) if (v := to_float(tok)) is not None]
    ev = Evidence(pid=p.pid, anchor=Anchor(kind="text_span", page=p.page, passage=p.id, span=list(span)), quote=quote,
                  numbers=nums, subject=subject, category=category)
    return ws.put(ev, by=by) if save else ev
