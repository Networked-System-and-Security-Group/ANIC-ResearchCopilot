"""Number checks: every factual number in a sentence must appear in the cited
evidence (rounding to the written precision and %↔fraction tolerated), while
enumerations and design values are not treated as facts."""
from __future__ import annotations

import bisect
import re
from typing import Iterable

from ..textutil import extract_numbers, number_key

ENUM_RE = re.compile(r"(?:模块|步骤|阶段|第|假设|消融组|实验组|对照组|表|图|式|H|RQ|M|Table|Figure|Fig\.|Eq\.|Section|Sec\.)\s*-?\(?\d+\)?"
                     r"|[Tt]op-?\s?\d+|[Aa]cc@\d+|@\d+|[A-Za-z]+-\d+(?:\.\d+)?[Bb]?|\b[A-Z]+\d+\b|\[\[[A-Z]+-[\d-]+\]\]|\{\{[^}]*\}\}")
LIST_ENUM_RE = re.compile(r"(?:^|(?<=[。；;：:，,\n\s]))\s*(?:[（(]\d{1,2}[）)]|\d{1,2}[）)、]|[①-⑳])\s*")
DESIGN_RE = re.compile(r"拟|设定|设为|预设|预期|目标|阈值|预算|每组|每轮|种子|置信|判据|上限|下限|不超过|不低于|至少|we set|set to|threshold|budget|seed", re.I)


class NumberSet(set):
    """Membership with tolerance: rounding to the queried precision; percent ↔ fraction."""

    def __init__(self, items: Iterable[str] = ()):
        super().__init__(items)
        vals = []
        for k in self:
            try:
                vals.append(float(k))
            except ValueError:
                pass
        self._vals = sorted(vals)

    def _near(self, lo: float, hi: float) -> bool:
        i = bisect.bisect_left(self._vals, lo)
        return i < len(self._vals) and self._vals[i] <= hi

    def __contains__(self, key) -> bool:  # type: ignore[override]
        if set.__contains__(self, key):
            return True
        try:
            x = float(key)
        except (TypeError, ValueError):
            return False
        s = str(key)
        d = len(s.split(".", 1)[1]) if "." in s else 0
        half = 0.5 * 10 ** (-d) + 1e-9
        if (d >= 1 or abs(x) >= 10) and self._near(x - half, x + half):
            return True
        if 0 < x <= 1 and self._near(100 * x - 100 * half, 100 * x + 100 * half):
            return True
        if 1 < x <= 100 and self._near(x / 100 - half / 100, x / 100 + half / 100):
            return True
        return False


def fact_numbers(sentence: str) -> list[str]:
    text = LIST_ENUM_RE.sub(" ", ENUM_RE.sub(" ", sentence or ""))
    return extract_numbers(text)


def numbers_of_texts(texts: Iterable[str], values: Iterable[float] = ()) -> NumberSet:
    keys = set()
    for t in texts:
        keys.update(number_key(x) for x in extract_numbers(t or ""))
    for v in values:
        keys.add(("%.6f" % v).rstrip("0").rstrip("."))
    return NumberSet(keys)


def missing_numbers(sentence: str, allowed: NumberSet, design_ok: bool = False) -> list[str]:
    if design_ok and DESIGN_RE.search(sentence or ""):
        return []
    return [n for n in fact_numbers(sentence) if number_key(n) not in allowed]


def numbers_diff(a: float, b: float) -> float:
    return abs(a - b)
