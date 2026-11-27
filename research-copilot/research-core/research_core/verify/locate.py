"""Locate a quote in a paper's pages: normalized exact match, cross-page join,
token overlap, then fuzzy window matching (difflib, thresholded)."""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Optional

from ..textutil import normalize, tokenize

FUZZY_MIN_CHARS = 30
FUZZY_RATIO = 0.88
OVERLAP_MIN = 0.85


@dataclass
class Located:
    ok: bool
    page: Optional[int]
    mode: str
    score: float = 0.0


def _overlap(q: str, page: str) -> float:
    toks = [t for t in tokenize(q) if len(t) >= 3 or any("一" <= ch <= "鿿" for ch in t)]
    if not toks:
        return 0.0
    pt = set(tokenize(page))
    return sum(1 for t in toks if t in pt) / len(toks)


def _fuzzy(q: str, page: str) -> float:
    if len(page) < len(q):
        return SequenceMatcher(None, q, page).ratio()
    best = 0.0
    step = max(8, len(q) // 4)
    anchor_tokens = [t for t in q.split() if len(t) >= 5][:3]
    starts = set()
    for t in anchor_tokens:
        i = page.find(t)
        while i >= 0 and len(starts) < 50:
            starts.update(range(max(0, i - len(q)), i + 1, step))
            i = page.find(t, i + 1)
    if not starts:
        starts = set(range(0, max(1, len(page) - len(q) + 1), step))
    for s in sorted(starts):
        sm = SequenceMatcher(None, q, page[s:s + len(q) + 20])
        if sm.real_quick_ratio() < FUZZY_RATIO or sm.quick_ratio() < FUZZY_RATIO:
            continue
        r = sm.ratio()
        if r > best:
            best = r
            if r > 0.99:
                break
    return best


def locate_quote(quote: str, pages: list[str], page_hint: int = 0) -> Located:
    q = normalize(quote)
    if len(q) < 4:
        return Located(False, None, "too_short")
    norms = [normalize(p) for p in pages]
    order = ([page_hint - 1] if 1 <= page_hint <= len(norms) else []) + [i for i in range(len(norms)) if i != page_hint - 1]
    for i in order:
        if q in norms[i]:
            return Located(True, i + 1, "exact", 1.0)
    for i in range(len(norms) - 1):   # quote broken across a page boundary
        joint = norms[i][-600:] + " " + norms[i + 1][:600]
        if q in joint:
            return Located(True, i + 1, "cross_page", 1.0)
    if len(q) < 12:
        return Located(False, None, "miss_short")
    best, best_i = 0.0, None
    for i in order:
        r = _overlap(q, norms[i])
        if r > best:
            best, best_i = r, i
    if best >= OVERLAP_MIN and best_i is not None and len(q) >= 40:
        return Located(True, best_i + 1, "overlap", round(best, 2))
    if len(q) >= FUZZY_MIN_CHARS:
        fb, fi = 0.0, None
        for i in order:
            r = _fuzzy(q, norms[i])
            if r > fb:
                fb, fi = r, i
        if fb >= FUZZY_RATIO and fi is not None:
            return Located(True, fi + 1, "fuzzy", round(fb, 3))
    return Located(False, None, "miss", round(best, 2))
