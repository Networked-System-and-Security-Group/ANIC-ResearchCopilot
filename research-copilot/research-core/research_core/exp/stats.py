"""Statistics for X7 (design v0.2 §5.3.3 (9)): per-arm mean and 95% CI over seeds, paired (by seed) or
Welch differences, effect size, a sign-flip / permutation p-value, and the three-way hypothesis verdict
against the minimum meaningful difference (MDE). Single-seed arms are never "supported"."""
from __future__ import annotations

import itertools
import math
import random
import statistics
from typing import Any, Optional

T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179,
       13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086, 25: 2.060, 30: 2.042}


def t_crit(df: float) -> float:
    if df < 1:
        return float("nan")
    keys = sorted(T95)
    for k in keys:
        if df <= k:
            return T95[k]
    return 1.96


def describe(values: list[float]) -> dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"n": 0}
    m = statistics.fmean(values)
    sd = statistics.stdev(values) if n > 1 else None
    half = t_crit(n - 1) * sd / math.sqrt(n) if sd is not None else None
    return {"n": n, "mean": m, "sd": sd, "ci95": [m - half, m + half] if half is not None else None, "min": min(values), "max": max(values)}


def _perm_p(diffs: list[float], seed: int = 7, iters: int = 5000) -> Optional[float]:
    """Two-sided sign-flip p-value of the mean paired difference."""
    n = len(diffs)
    if n < 2:
        return None
    obs = abs(sum(diffs))
    if n <= 12:
        signs = itertools.product((1, -1), repeat=n)
        cnt = tot = 0
        for s in signs:
            tot += 1
            cnt += 1 if abs(sum(a * b for a, b in zip(s, diffs))) >= obs - 1e-12 else 0
        return cnt / tot
    rng = random.Random(seed)
    cnt = sum(1 for _ in range(iters) if abs(sum(d * rng.choice((1, -1)) for d in diffs)) >= obs - 1e-12)
    return (cnt + 1) / (iters + 1)


def compare(treat: dict[Any, float], ctrl: dict[Any, float]) -> dict[str, Any]:
    """treat / ctrl: seed → value. Paired by seed when the seed sets overlap in ≥2 seeds."""
    common = sorted(set(treat) & set(ctrl), key=str)
    if len(common) >= 2:
        diffs = [treat[s] - ctrl[s] for s in common]
        d = describe(diffs)
        sd = d.get("sd") or 0.0
        return {"paired": True, "n": len(diffs), "diff": d["mean"], "ci95": d["ci95"], "effect_size": (d["mean"] / sd) if sd else None,
                "p_value": _perm_p(diffs)}
    a, b = list(treat.values()), list(ctrl.values())
    da, db = describe(a), describe(b)
    diff = (da["mean"] - db["mean"]) if a and b else None
    if len(a) < 2 or len(b) < 2 or diff is None:
        return {"paired": False, "n": min(len(a), len(b)), "diff": diff, "ci95": None, "effect_size": None, "p_value": None}
    va, vb = da["sd"] ** 2 / len(a), db["sd"] ** 2 / len(b)
    se = math.sqrt(va + vb)
    df = (va + vb) ** 2 / ((va ** 2) / (len(a) - 1) + (vb ** 2) / (len(b) - 1)) if va + vb > 0 else len(a) + len(b) - 2
    half = t_crit(df) * se
    pooled = math.sqrt(((len(a) - 1) * da["sd"] ** 2 + (len(b) - 1) * db["sd"] ** 2) / (len(a) + len(b) - 2)) or None
    return {"paired": False, "n": min(len(a), len(b)), "diff": diff, "ci95": [diff - half, diff + half],
            "effect_size": diff / pooled if pooled else None, "p_value": None}


def verdict(cmp: dict[str, Any], direction: str = "greater", mde: float = 0.0) -> tuple[str, str]:
    """supported / refuted / insufficient, with the reason."""
    sign = 1.0 if direction in ("greater", "max", "higher") else -1.0
    ci = cmp.get("ci95")
    if cmp.get("diff") is None:
        return "insufficient", "缺少一侧的结果"
    if ci is None:
        return "insufficient", "每组少于 2 个种子，无法估计不确定性"
    lo, hi = sorted((sign * ci[0], sign * ci[1]))
    d = sign * cmp["diff"]
    if lo > 0 and d >= mde:
        return "supported", "差值 %.4g 的 95%% 置信区间不含 0，且达到最小有意义差 %.4g" % (d, mde)
    if hi < mde:
        return "refuted", "差值的 95%% 置信区间上界 %.4g 低于最小有意义差 %.4g" % (hi, mde)
    return "insufficient", "置信区间跨过 0 或最小有意义差（%.4g ~ %.4g），需要更多种子或更大规模" % (lo, hi)
