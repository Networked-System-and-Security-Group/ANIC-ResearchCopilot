"""Metric functions (pure; no model calls)."""
from __future__ import annotations

import difflib
import math
import re
import unicodedata
from typing import Any, Iterable, Optional, Sequence

_NUM = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def norm(s: Any) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    s = re.sub(r"[\s　]+", " ", s)
    return re.sub(r"[^\w一-鿿%. ]+", "", s).strip()


def numbers(s: Any) -> list[float]:
    out = []
    for m in _NUM.finditer(str(s or "")):
        try:
            out.append(float(m.group(0).replace(",", "")))
        except ValueError:
            continue
    return out


def match_number(pred: Any, gold: float, tol: float = 0.0) -> bool:
    """A predicted text matches a numeric gold when one of its numbers is within `tol` (absolute)."""
    return any(abs(x - gold) <= max(tol, 1e-9) for x in numbers(pred))


def match_text(pred: Any, gold: str, threshold: float = 0.85) -> bool:
    p, g = norm(pred), norm(gold)
    if not g:
        return False
    return g in p or difflib.SequenceMatcher(None, p, g).ratio() >= threshold


def set_f1(pred: Iterable[str], gold: Iterable[str], threshold: float = 0.85) -> dict[str, float]:
    """Soft set match by normalized string similarity."""
    p, g = [norm(x) for x in pred if norm(x)], [norm(x) for x in gold if norm(x)]
    used: set[int] = set()
    tp = 0
    for x in p:
        best, bi = 0.0, -1
        for i, y in enumerate(g):
            if i in used:
                continue
            r = 1.0 if x == y or (len(y) > 3 and y in x) else difflib.SequenceMatcher(None, x, y).ratio()
            if r > best:
                best, bi = r, i
        if bi >= 0 and best >= threshold:
            used.add(bi)
            tp += 1
    prec = tp / len(p) if p else 0.0
    rec = tp / len(g) if g else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4), "tp": tp}


def ratio(num: int, den: int) -> Optional[float]:
    return round(num / den, 4) if den else None


def prf(tp: int, fp: int, fn: int) -> dict[str, Optional[float]]:
    p = ratio(tp, tp + fp)
    r = ratio(tp, tp + fn)
    f = round(2 * p * r / (p + r), 4) if p and r else (0.0 if p is not None and r is not None else None)
    return {"precision": p, "recall": r, "f1": f, "tp": tp, "fp": fp, "fn": fn}


def percentile(values: Sequence[float], q: float) -> Optional[float]:
    v = sorted(values)
    if not v:
        return None
    k = (len(v) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 3)


def mean(values: Iterable[Optional[float]]) -> Optional[float]:
    v = [x for x in values if x is not None]
    return round(sum(v) / len(v), 4) if v else None


def bootstrap_ci(values: Sequence[float], iters: int = 1000, alpha: float = 0.05, seed: int = 7) -> Optional[list[float]]:
    """Percentile bootstrap CI of the mean (deterministic seed)."""
    import random
    v = list(values)
    if len(v) < 2:
        return None
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(v) for _ in v) / len(v) for _ in range(iters))
    return [round(means[int(iters * alpha / 2)], 4), round(means[int(iters * (1 - alpha / 2)) - 1], 4)]


def recall_at(found_titles: Sequence[str], gold_titles: Sequence[str], threshold: float = 0.88) -> dict[str, Any]:
    """Share of gold references found among the candidate titles (title similarity)."""
    fn = [norm(t) for t in found_titles]
    hit, missed = 0, []
    for g in gold_titles:
        ng = norm(g)
        if any(x == ng or difflib.SequenceMatcher(None, x, ng).ratio() >= threshold for x in fn):
            hit += 1
        else:
            missed.append(g)
    return {"recall": ratio(hit, len(gold_titles)), "hit": hit, "gold": len(gold_titles), "missed": missed[:50]}
