"""Comparability keys (design v0.2 §4.4.3): (task, dataset, split, metric, setting).
Two numbers may be compared only when their keys match and no part is unknown."""
from __future__ import annotations

import re
from typing import Optional

from ..schemas import Evidence, NumberRef

COMPARE_RE = re.compile(r"优于|超过|高于|低于|领先|落后|胜过|不如|提升了|提高了|降低了|outperform|better than|worse than|surpass|exceed|higher than|lower than|beats?|improves? (?:over|upon)|vs\.?", re.I)


def key_of(n: NumberRef, task: str = "") -> dict[str, str]:
    setting = n.setting or {}
    sig = ";".join("%s=%s" % (k, setting[k]) for k in sorted(setting)) if setting else ""
    return {"task": task or getattr(n, "task", "") or "", "dataset": n.dataset or "", "split": n.split or "", "metric": n.metric or "", "setting": sig}


def comparable(a: NumberRef, b: NumberRef, require_split: bool = False) -> tuple[bool, list[str]]:
    ka, kb = key_of(a), key_of(b)
    diffs = []
    for k in ("dataset", "metric"):
        if not ka[k] or not kb[k]:
            diffs.append("%s:unknown" % k)
        elif ka[k] != kb[k]:
            diffs.append(k)
    if require_split or (ka["split"] and kb["split"]):
        if ka["split"] != kb["split"]:
            diffs.append("split")
    if ka["setting"] != kb["setting"]:
        diffs.append("setting")
    if a.unit and b.unit and a.unit != b.unit:
        diffs.append("unit")
    return (not diffs), diffs


def is_comparison(sentence: str) -> bool:
    return bool(COMPARE_RE.search(sentence or ""))


def check_comparison(sentence: str, evidence: list[Evidence]) -> tuple[bool, list[str]]:
    """A comparison sentence passes when every pair of numeric evidence it cites is comparable."""
    if not is_comparison(sentence):
        return True, []
    nums = [n for e in evidence for n in e.numbers]
    if len(nums) < 2:
        return True, []   # qualitative comparison quoted verbatim from one source
    problems: list[str] = []
    for i in range(len(nums)):
        for j in range(i + 1, len(nums)):
            ok, diffs = comparable(nums[i], nums[j])
            if not ok:
                problems.extend(diffs)
    return (not problems), sorted(set(problems))


def key_text(n: NumberRef, names: Optional[dict[str, str]] = None) -> str:
    names = names or {}
    k = key_of(n)
    return " / ".join("%s=%s" % (f, names.get(v, v)) for f, v in k.items() if v)
