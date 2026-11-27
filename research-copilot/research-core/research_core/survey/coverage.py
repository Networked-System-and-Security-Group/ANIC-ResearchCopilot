"""Coverage measures of the search (overall plan §3.5.2, §4.2; implementation plan C4).

Missed-paper estimate: relevant papers found by keyword search and by citation snowballing (references
and citations) are treated as two captures; the Chapman form of the Lincoln–Petersen estimator gives
the total N̂ = (n1+1)(n2+1)/(m+1) − 1 with its variance, and the missed count is N̂ minus the papers
found. Pairwise estimates per route (keywords, references, citations) are reported too. The estimate
assumes the routes are independent and every paper is equally findable; snowballing starts from papers
the keywords found and highly cited papers are easier to find by both, so the routes are positively
dependent and the estimate is a lower bound. Both are stated with every estimate.

Prefilter recall (R3): when an embedding model is configured, a candidate the lexical prefilter dropped
passes when its similarity to the facet queries reaches the lower quartile of the passed candidates
(lexical or semantic). The remaining dropped candidates are sampled and judged like level 1; the share
judged as matching estimates how many the prefilter lost."""
from __future__ import annotations

import math
from typing import Any, Callable, Iterable, Optional

ROUTES = {"keywords": ("query",), "references": ("references",), "citations": ("citations",)}
ASSUMPTIONS = [
    "两条途径相互独立：实际上滚雪球从关键词命中的论文出发，被引多的论文两条途径都更容易命中，两者正相关，估计值偏低（是漏检的下界）",
    "每篇相关论文被找到的概率相同：冷门、新近或用词不同的论文更难被找到，同样使估计偏低",
    "相关性以当前判定为准：初筛通过（R2）或筛选纳入（R3）",
]


def _route_of(found_by: str) -> str:
    from .protocol import _channel
    ch = _channel(found_by)
    for r, chs in ROUTES.items():
        if ch in chs:
            return r
    return ""


def chapman(n1: int, n2: int, m: int) -> dict:
    n_hat = (n1 + 1) * (n2 + 1) / (m + 1) - 1
    var = (n1 + 1) * (n2 + 1) * (n1 - m) * (n2 - m) / ((m + 1) ** 2 * (m + 2))
    sd = math.sqrt(max(var, 0.0))
    return {"n1": n1, "n2": n2, "overlap": m, "total": round(n_hat, 1), "low": round(max(n1 + n2 - m, n_hat - 1.96 * sd), 1),
            "high": round(n_hat + 1.96 * sd, 1), "reliable": m >= 3}


def estimate(rows: Iterable[dict], relevant: Callable[[dict], bool], basis: str) -> dict:
    """Missed-paper estimate over candidate rows; `relevant` selects the rows counted as relevant."""
    sets: dict[str, set[str]] = {r: set() for r in ROUTES}
    found: set[str] = set()
    for row in rows:
        if not relevant(row):
            continue
        key = row.get("key") or row.get("pid") or row.get("title", "")
        found.add(key)
        for fb in row.get("found_by") or []:
            r = _route_of(str(fb))
            if r:
                sets[r].add(key)
    a, b = sets["keywords"], sets["references"] | sets["citations"]
    out: dict[str, Any] = {"basis": basis, "found": len(found), "routes": {k: len(v) for k, v in sets.items()},
                           "method": "capture-recapture (Chapman)", "assumptions": ASSUMPTIONS}
    pairs = []
    names = list(ROUTES)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            x, y = sets[names[i]], sets[names[j]]
            if x and y:
                pairs.append({"routes": [names[i], names[j]], **chapman(len(x), len(y), len(x & y))})
    out["pairs"] = pairs
    if not a or not b:
        out.update(estimable=False, text="%s：只有一条检索途径命中相关论文（关键词 %d 篇、引用滚雪球 %d 篇），无法用途径重叠估计漏检" % (basis, len(a), len(b)))
        return out
    est = chapman(len(a), len(b), len(a & b))
    seen = len(found)
    miss = max(0.0, est["total"] - seen)
    lo, hi = max(0.0, est["low"] - seen), max(0.0, est["high"] - seen)
    out.update(estimable=True, **est, missed=round(miss, 1), missed_low=round(lo, 1), missed_high=round(hi, 1))
    out["text"] = ("%s：关键词检索命中 %d 篇、引用滚雪球命中 %d 篇、两者重叠 %d 篇；按捕获—再捕获（Chapman）估计相关论文约 %.0f 篇"
                   "（95%% 区间 %.0f–%.0f），已找到 %d 篇，估计漏检约 %.0f 篇（区间 %.0f–%.0f）。前提：两条途径相互独立、每篇论文同样容易被找到；"
                   "两条途径实际正相关，估计偏低%s") % (basis, len(a), len(b), len(a & b), est["total"], est["low"], est["high"], seen, miss, lo, hi,
                                           "" if est["reliable"] else "；重叠少于 3 篇，估计不稳定")
    return out


def sample(rows: list[dict], k: int) -> list[dict]:
    """Deterministic, evenly spread sample (by key order) of at most k rows."""
    if k <= 0 or not rows:
        return []
    rows = sorted(rows, key=lambda r: str(r.get("key", "")))
    if len(rows) <= k:
        return rows
    step = len(rows) / k
    return [rows[int(i * step)] for i in range(k)]


async def semantic_rescue(llm: Any, facets: list[dict], passed: list[dict], failed: list[dict]) -> list[dict]:
    """Dropped candidates semantically as close to the facet queries as the passed ones (lower quartile)."""
    if llm is None or "embed" not in getattr(llm, "roles", {}) or not failed or not passed:
        return []
    qs = [q for f in facets for q in f.get("queries", [])][:24]
    if not qs:
        return []
    text = lambda r: ("%s. %s" % (r.get("title") or "", r.get("abstract") or ""))[:1500]  # noqa: E731
    qv = await llm.embed(qs)
    pv = await llm.embed([text(r) for r in passed[:200]])
    fv = await llm.embed([text(r) for r in failed[:400]])

    def cos(a: list[float], b: list[float]) -> float:
        na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
        return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0

    best = lambda v: max(cos(v, q) for q in qv)  # noqa: E731
    ref = sorted(best(v) for v in pv)
    cut = ref[len(ref) // 4] if ref else 1.0
    out = []
    for r, v in zip(failed[:400], fv):
        s = best(v)
        if s >= cut:
            r["prefilter"] = {**(r.get("prefilter") or {}), "pass": True, "semantic": round(s, 3), "semantic_cut": round(cut, 3)}
            out.append(r)
    return out


def audit_text(a: dict) -> str:
    if not a.get("sampled"):
        return "初筛淘汰 %d 篇，未抽检" % a.get("failed", 0)
    return "初筛淘汰 %d 篇%s；抽检 %d 篇，其中 %d 篇判定符合需求（%.0f%%），估计初筛漏掉约 %d 篇" % (
        a["failed"], "（其中 %d 篇经语义相似度补回）" % a["semantic_rescued"] if a.get("semantic_rescued") else "", a["sampled"], a["would_include"],
        100 * a["rate"], a["estimated_missed"])


def estimate_text(est: Optional[dict]) -> str:
    return (est or {}).get("text", "") if isinstance(est, dict) else ""
