"""Subject consistency: a sentence that attributes a result to "our"/the paper's
method must not cite evidence whose subject is a baseline or cited work."""
from __future__ import annotations

import re
from typing import Optional

from ..entities import method_name_of_paper, norm_key
from ..schemas import Evidence

SELF_RE = re.compile(r"本文|我们|该方法|作者提出|this paper|our (?:method|approach|model)|we (?:propose|present)|the proposed", re.I)


def check_subject(sentence: str, ev: Evidence, paper_title: str = "", method_names: Optional[dict[str, str]] = None) -> str:
    """Returns ok / mismatch / unknown."""
    s = sentence or ""
    ns = norm_key(s)
    short = method_name_of_paper(paper_title)
    names = method_names or {}
    ev_method = ""
    for n in ev.numbers:
        if n.method:
            ev_method = names.get(n.method, "")
    row = ev.row_header or ev_method
    mentions_row = bool(row) and norm_key(row) in ns
    mentions_paper = bool(short) and norm_key(short) in ns
    if ev.subject in ("baseline", "cited_work"):
        if mentions_row:
            return "ok"
        if SELF_RE.search(s) or mentions_paper:
            return "mismatch"
        return "unknown" if row else "ok"
    if ev.subject == "this_paper":
        if mentions_row or mentions_paper or SELF_RE.search(s):
            return "ok"
        return "unknown"
    return "unknown"
