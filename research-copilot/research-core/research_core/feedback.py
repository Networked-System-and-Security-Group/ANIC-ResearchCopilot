"""Experiment results flow back to the knowledge base (overall plan §3.6, §4.3; implementation plan D2).

After the analysis of an experiment (X7) the program:

1. turns each judged hypothesis into a Claim (origin "experiment", with the metric ids it rests on and
   a strength bounded by the statistics: "show" with ≥3 seeds per arm, else "suggest");
2. looks up literature numbers with the same comparability key — dataset, metric, split, method —
   and records what the experiment does to them (all decided by the program):

   | check | literature | our result | effect |
   |---|---|---|---|
   | value | one paper's number for method A | our arm for A agrees within tolerance | strengthens |
   |  |  | it does not | weakens (never overturns: one re-measurement) |
   | order | one paper reports A better than B | our comparison supports A better | strengthens |
   |  |  | it supports B better | overturns |
   |  |  | no detectable difference and the paper's gap lies outside our 95% interval | weakens |
   | reproduction (C8) | the target cell | reproduced within tolerance | strengthens |
   |  |  | a gap not explained by randomness | weakens |

   Numbers whose recorded setting contradicts our configuration are not compared;
3. records each change on the literature evidence and on the claims citing it (`feedback`), notes the
   survey sentences and gaps resting on it, and flags the researcher's decisions resting on weakened or
   overturned objects — and on a refuted hypothesis's idea — for review (topic memory);
4. writes `.rc/feedback.json` (all changes; `unseen` until shown to the researcher with `rc_feedback`).
"""
from __future__ import annotations

import itertools
from typing import Any, Optional

from .entities import norm_key
from .schemas import Claim, Entity, Evidence, ExperimentSpec, Gap, Hypothesis, Idea, NumberRef, VerifyResult, now_iso
from .textutil import clamp

FEEDBACK = ".rc/feedback.json"
EFFECTS = ("strengthens", "weakens", "overturns")
EFFECT_ZH = {"strengthens": "加强", "weakens": "削弱", "overturns": "推翻"}
METHOD_KEYS = ("method", "model", "approach", "baseline", "system")
DATASET_KEYS = ("dataset", "data", "benchmark")
REL_TOL = 0.02


# ── names and keys ────────────────────────────────────────────────────────
def _names(ws: Any, eid: str) -> set[str]:
    e = ws.get(eid) if eid else None
    if isinstance(e, Entity):
        return {norm_key(x) for x in [e.canonical] + list(e.aliases) if x}
    return {norm_key(eid)} if eid and not eid.startswith("EN-") else set()


def _cfg_value(cfg: dict, keys: tuple[str, ...]) -> str:
    return next((str(cfg[k]) for k in keys if cfg.get(k) not in (None, "")), "")


def _spec_names(ws: Any, items: list[dict], wanted: str) -> set[str]:
    """Normalized names of one spec entry (`datasets` / `metrics`) matching `wanted` (or the only entry)."""
    pick = [d for d in items if norm_key(str(d.get("name") or "")) == norm_key(wanted)] if wanted else []
    if not pick and not wanted and len(items) == 1:
        pick = items
    out = {norm_key(wanted)} if wanted else set()
    for d in pick:
        out |= {norm_key(str(x)) for x in [d.get("name")] + list(d.get("aliases") or []) if x}
        if d.get("entity"):
            out |= _names(ws, str(d["entity"]))
    return {x for x in out if x}


def _lit_index(ws: Any) -> list[tuple[Evidence, NumberRef, set[str], set[str], set[str]]]:
    """Literature numbers with their normalized method, dataset and metric names."""
    cache: dict[str, set[str]] = {}

    def names(eid: str) -> set[str]:
        if eid not in cache:
            cache[eid] = _names(ws, eid)
        return cache[eid]

    out = []
    for e in ws.query("evidence"):
        if not isinstance(e, Evidence) or e.subject == "background":
            continue
        for n in e.numbers:
            if n.method and n.dataset and n.metric:
                out.append((e, n, names(n.method), names(n.dataset), names(n.metric)))
    return out


def _setting_clash(n: NumberRef, cfg: dict) -> bool:
    return any(k in cfg and norm_key(str(cfg[k])) != norm_key(str(v)) for k, v in (n.setting or {}).items())


def _scale(lit: NumberRef, mean: float) -> tuple[float, bool]:
    """Our fraction against a literature percentage."""
    if (lit.unit == "%" or lit.raw.endswith("%")) and abs(mean) <= 1.0 < abs(lit.value):
        return mean * 100.0, True
    return mean, False


# ── our side ──────────────────────────────────────────────────────────────
def _runs(ws: Any, xid: str, analysis: dict) -> tuple[list, dict]:
    from .exp.registry import metrics_of, runs_of
    every = [r for r in runs_of(ws, xid) if r.status == "done"]
    code = analysis.get("code_sha") or ""
    runs = [r for r in every if r.code_sha == code] if code else every
    return metrics_of(ws, {r.id for r in runs}), {r.id: r for r in runs}


def _seeds(ms: list, by_run: dict, cfg: dict, metric: str, split: str) -> tuple[dict, list[str]]:
    from .exp.report import _match
    vals, ids = {}, []
    for m in ms:
        r = by_run.get(m.run)
        if r is not None and m.name == metric and m.split == split and _match(r.config, cfg):
            vals[r.seed] = m.value
            ids.append(m.id)
    return vals, ids


def _strength(n: int) -> str:
    return "show" if n >= 3 else "suggest"


def _claim(ws: Any, xid: str, key: str, text: str, strength: str, metrics: list[str], links: list[tuple[str, str]],
           existing: dict[str, Claim], hypothesis: str = "") -> Claim:
    from .schemas import Link
    c = existing.get(key) or Claim()
    c.text, c.strength, c.metrics, c.origin = clamp(text, 600), strength, sorted(set(metrics)), "experiment"
    c.verify = VerifyResult(exists=True, locate="metric", numbers="ok", status="verified")
    c.links = [Link(rel=r, dst=d) for r, d in links]
    c.experiment, c.feedback_key = xid, key
    if hypothesis:
        c.hypothesis = hypothesis
    stored = ws.put(c, by={"mode": "experiment", "stage": "X7-feedback"})
    existing[key] = stored
    return stored


# ── checks ────────────────────────────────────────────────────────────────
def _hypothesis_claims(ws: Any, xid: str, analysis: dict, ms: list, by_run: dict, existing: dict) -> list[dict]:
    zh = {"supported": "支持", "refuted": "不支持", "insufficient": "证据不足，不能断言"}
    out = []
    for h in analysis.get("hypotheses") or []:
        cmp = h.get("comparison") or {}
        ids: list[str] = []
        if cmp:
            ids = _seeds(ms, by_run, cmp.get("treatment") or {}, cmp.get("metric", ""), cmp.get("split", ""))[1] + \
                  _seeds(ms, by_run, cmp.get("control") or {}, cmp.get("metric", ""), cmp.get("split", ""))[1]
        n = min(int(cmp.get("n_treatment") or 0), int(cmp.get("n_control") or 0)) if cmp else 0
        strength = "conjecture" if h["verdict"] == "insufficient" else _strength(n)
        c = _claim(ws, xid, "H:%s" % h["id"], "实验 %s 对假设 %s「%s」的判定：%s（%s）" % (xid, h["id"], clamp(h.get("statement", ""), 160),
                   zh.get(h["verdict"], h["verdict"]), clamp(h.get("reason", ""), 160)), strength, ids,
                   [("from_experiment", xid), ("judges", h["id"])], existing, hypothesis=h["id"])
        out.append({"hypothesis": h["id"], "verdict": h["verdict"], "claim": c.id, "strength": strength})
    return out


def _arms(spec: ExperimentSpec, analysis: dict, ws: Any) -> list[dict]:
    """Our arms with the names they go by: method (config), dataset (config or the spec's only one), metric."""
    out = []
    for a in analysis.get("arms") or []:
        cfg = a.get("config") or {}
        method = _cfg_value(cfg, METHOD_KEYS)
        if not method or not a.get("n"):
            continue
        ds = _cfg_value(cfg, DATASET_KEYS)
        out.append({**a, "method": method, "m_names": {norm_key(method)},
                    "d_names": _spec_names(ws, spec.datasets, ds), "k_names": _spec_names(ws, spec.metrics, a["metric"]) | {norm_key(a["metric"])}})
    return out


def _direction(spec: ExperimentSpec, metric: str) -> tuple[str, float]:
    for m in spec.metrics:
        if norm_key(str(m.get("name") or "")) == norm_key(metric):
            return ("less" if m.get("direction") == "min" else "greater"), float(m.get("mde", 0) or 0)
    return "greater", 0.0


def _matches(arm: dict, lit: tuple) -> bool:
    e, n, mnames, dnames, knames = lit
    if not (arm["m_names"] & mnames and arm["d_names"] & dnames and arm["k_names"] & knames):
        return False
    if n.split and arm.get("split") and norm_key(n.split) != norm_key(arm["split"]):
        return False
    return not _setting_clash(n, arm.get("config") or {})


def _value_checks(ws: Any, xid: str, spec: ExperimentSpec, arms: list[dict], index: list, ms: list, by_run: dict, existing: dict) -> list[dict]:
    out = []
    for a in arms:
        _, mids = _seeds(ms, by_run, a["config"], a["metric"], a.get("split", ""))
        for lit in index:
            if not _matches(a, lit):
                continue
            e, n = lit[0], lit[1]
            ours, scaled = _scale(n, a["mean"])
            _, mde = _direction(spec, a["metric"])
            tol = max(mde * (100.0 if scaled else 1.0), REL_TOL * abs(n.value))
            lo, hi = a["ci95"] if a.get("ci95") else (a["mean"], a["mean"])
            if scaled:
                lo, hi = lo * 100.0, hi * 100.0
            agree = abs(ours - n.value) <= tol or (a["n"] > 1 and lo - tol <= n.value <= hi + tol)
            effect = "strengthens" if agree else "weakens"
            text = "实验 %s 复测 %s 在 %s 上的 %s：均值 %.4g（%d 个种子%s），文献 %s 报告 %s" % (
                xid, a["method"], ", ".join(sorted(a["d_names"])) or "—", a["metric"], ours, a["n"], "，已按百分比换算" if scaled else "",
                e.pid, n.raw or n.value)
            c = _claim(ws, xid, "V:%s:%s:%s" % (e.id, a["label"], a["metric"]), text, _strength(a["n"]), mids, [("from_experiment", xid), ("remeasures", e.id)], existing)
            out.append({"kind": "value", "effect": effect, "targets": [e.id], "claim": c.id, "strength": _strength(a["n"]),
                        "key": {"method": a["method"], "metric": a["metric"], "split": a.get("split", ""), "dataset": n.dataset},
                        "literature": {"evidence": e.id, "pid": e.pid, "value": n.value, "raw": n.raw, "setting": n.setting},
                        "ours": {"mean": ours, "n": a["n"], "ci95": [lo, hi] if a.get("ci95") else None, "metrics": mids, "scaled": scaled},
                        "reason": ("复测值与文献数值在容差 %.4g 内一致" % tol) if agree else ("复测值与文献数值相差 %.4g，超出容差 %.4g" % (ours - n.value, tol))})
    return out


def _order_checks(ws: Any, xid: str, spec: ExperimentSpec, arms: list[dict], index: list, ms: list, by_run: dict, existing: dict) -> list[dict]:
    from .exp.stats import compare, verdict
    out = []
    for a, b in itertools.combinations(arms, 2):
        if a["metric"] != b["metric"] or a.get("split", "") != b.get("split", "") or a["method"] == b["method"]:
            continue
        la = [x for x in index if _matches(a, x)]
        lb = [x for x in index if _matches(b, x)]
        direction, _ = _direction(spec, a["metric"])
        sign = 1.0 if direction == "greater" else -1.0
        for xa, xb in itertools.product(la, lb):
            if xa[0].pid != xb[0].pid or xa[0].id == xb[0].id:
                continue  # one paper's own comparison
            lit_diff = sign * (xa[1].value - xb[1].value)
            if lit_diff == 0:
                continue
            hi_arm, lo_arm, hi_lit, lo_lit = (a, b, xa, xb) if lit_diff > 0 else (b, a, xb, xa)
            sa, ia = _seeds(ms, by_run, hi_arm["config"], hi_arm["metric"], hi_arm.get("split", ""))
            sb, ib = _seeds(ms, by_run, lo_arm["config"], lo_arm["metric"], lo_arm.get("split", ""))
            cmp = compare(sa, sb)
            v, why = verdict(cmp, direction, 0.0)
            gap = abs(lit_diff)
            factor = 100.0 if _scale(hi_lit[1], hi_arm["mean"])[1] else 1.0
            ci = cmp.get("ci95")
            # our interval for "how much better the paper's winner is", in the paper's units
            upper = max(sign * ci[0], sign * ci[1]) * factor if ci else None
            if v == "supported":
                effect = "strengthens"
            elif verdict(compare(sb, sa), direction, 0.0)[0] == "supported":
                effect = "overturns"
            elif upper is not None and min(len(sa), len(sb)) >= 2 and gap > upper:
                effect = "weakens"
            else:
                continue  # inconclusive: no change
            n = min(len(sa), len(sb))
            text = "实验 %s 比较 %s 与 %s（%s%s）：%s；文献 %s 报告前者更好" % (xid, hi_arm["method"], lo_arm["method"], hi_arm["metric"],
                                                                 "/" + hi_arm["split"] if hi_arm.get("split") else "", why, hi_lit[0].pid)
            c = _claim(ws, xid, "O:%s:%s" % (hi_lit[0].id, lo_lit[0].id), text, _strength(n), ia + ib,
                       [("from_experiment", xid), ("tests_order", hi_lit[0].id), ("tests_order", lo_lit[0].id)], existing)
            out.append({"kind": "order", "effect": effect, "targets": [hi_lit[0].id, lo_lit[0].id], "claim": c.id, "strength": _strength(n),
                        "key": {"methods": [hi_arm["method"], lo_arm["method"]], "metric": hi_arm["metric"], "split": hi_arm.get("split", ""),
                                "dataset": hi_lit[1].dataset},
                        "literature": {"pid": hi_lit[0].pid, "better": hi_arm["method"], "values": [hi_lit[1].value, lo_lit[1].value],
                                       "evidence": [hi_lit[0].id, lo_lit[0].id]},
                        "ours": {"diff": cmp.get("diff"), "ci95": ci, "n": n, "metrics": ia + ib, "paired": cmp.get("paired")},
                        "reason": {"strengthens": "本实验也显示 %s 更好" % hi_arm["method"], "overturns": "本实验显示 %s 更好，与文献相反" % lo_arm["method"],
                                   "weakens": "本实验未见差异，且文献的差值不在本实验的 95%% 置信区间内"}[effect]})
    return out


def _reproduction_checks(ws: Any, xid: str, existing: dict) -> list[dict]:
    from .exp.layout import exp_rel
    rep = ws.read_json(exp_rel(xid, "reproduction.json"), None) or {}
    out = []
    for r in rep.get("targets") or []:
        if r.get("status") not in ("reproduced", "gap") or (r.get("status") == "gap" and r.get("cause") == "randomness"):
            continue
        effect = "strengthens" if r["status"] == "reproduced" else "weakens"
        ours = r.get("ours") or {}
        n = int(ours.get("n") or 0)
        text = "实验 %s 复现 %s 的表格单元格（%s）：%s" % (xid, (r.get("paper") or {}).get("pid", ""), r["evidence"],
                                                     "在容差内复现" if effect == "strengthens" else "未在容差内复现（%s）" % r.get("detail", ""))
        c = _claim(ws, xid, "R:%s" % r["evidence"], text, _strength(n), [], [("from_experiment", xid), ("reproduces", r["evidence"])], existing)
        out.append({"kind": "reproduction", "effect": effect, "targets": [r["evidence"]], "claim": c.id, "strength": _strength(n),
                    "key": {"metric": r.get("metric", ""), "split": r.get("split", "")},
                    "literature": {"evidence": r["evidence"], "value": (r.get("paper") or {}).get("value")},
                    "ours": {"mean": ours.get("mean"), "n": n, "diff": r.get("diff"), "tolerance": r.get("tolerance")},
                    "reason": r.get("detail", ""), "cause": r.get("cause", "")})
    return out


# ── propagation ───────────────────────────────────────────────────────────
def _survey_sentences(ws: Any, targets: set[str], claims: set[str]) -> list[dict]:
    sv = ws.read_json("report/survey.json", {}) or {}
    out = []
    for i, sec in enumerate(sv.get("sections") or []):
        for j, s in enumerate(sec.get("sentences") or []):
            ev = set(s.get("evidence") or [])
            if ev & (targets | claims):
                out.append({"section": i, "heading": sec.get("heading", ""), "sentence": j, "text": clamp(s.get("text", ""), 160)})
    return out[:20]


def _record_on(ws: Any, oid: str, entry: dict) -> None:
    o = ws.get(oid)
    if o is None:
        return
    rows = [x for x in (getattr(o, "feedback", None) or []) if x.get("experiment") != entry["experiment"] or x.get("change") != entry["change"]]
    rows.append(entry)
    setattr(o, "feedback", rows[-20:])  # Evidence.feedback / Claim.feedback
    ws.put(o, by={"mode": "experiment", "stage": "X7-feedback"})


def _clear_experiment(ws: Any, xid: str, ids: set[str]) -> None:
    for oid in ids:
        o = ws.get(oid)
        if o is None:
            continue
        rows = getattr(o, "feedback", None) or []
        keep = [x for x in rows if x.get("experiment") != xid]
        if len(keep) != len(rows):
            setattr(o, "feedback", keep)
            ws.put(o, by={"mode": "experiment", "stage": "X7-feedback"})


def feed_back(ws: Any, xid: str, analysis: dict) -> dict:
    """Run after the analysis of experiment `xid`; returns the block added to analysis.json."""
    from .exp.layout import spec_of
    from .memory import Memory
    spec = spec_of(ws, xid)
    doc = ws.read_json(FEEDBACK, {}) or {}
    old = [c for c in doc.get("changes") or [] if c.get("experiment") == xid]
    _clear_experiment(ws, xid, {t for c in old for t in c.get("targets", []) + c.get("claims", [])})
    existing = {getattr(c, "feedback_key", ""): c for c in ws.query("claim") if isinstance(c, Claim) and getattr(c, "experiment", "") == xid}
    ms, by_run = _runs(ws, xid, analysis)
    hyps = _hypothesis_claims(ws, xid, analysis, ms, by_run, existing)
    index = _lit_index(ws)
    arms = _arms(spec, analysis, ws)
    found = _value_checks(ws, xid, spec, arms, index, ms, by_run, existing) + _order_checks(ws, xid, spec, arms, index, ms, by_run, existing) \
        + _reproduction_checks(ws, xid, existing)
    keep = [c for c in doc.get("changes") or [] if c.get("experiment") != xid]
    n0 = max([int(str(c.get("id", "FB-0"))[3:] or 0) for c in doc.get("changes") or []] + [0])
    # a re-analysis keeps the id (and the seen state) of a change it finds again
    same = {(c.get("kind"), tuple(c.get("targets") or []), c.get("effect")): c["id"] for c in old}
    was_unseen = set(doc.get("unseen") or [])
    lit_claims = [c for c in ws.query("claim") if isinstance(c, Claim) and c.origin != "experiment"]
    gaps = [g for g in ws.query("gap") if isinstance(g, Gap)]
    ideas = [i for i in ws.query("idea") if isinstance(i, Idea)]
    mem = Memory(ws)
    at = now_iso()
    changes = []
    fresh_ids: list[str] = []
    for ch in found:
        tg = set(ch["targets"])
        cites = [c.id for c in lit_claims if tg & set(c.evidence)]
        gap_ids = [g.id for g in gaps if tg & set(g.evidence)]
        idea_ids = [i.id for i in ideas if tg & set((i.plan or {}).get("evidence") or []) or set(gap_ids) & set(i.source_gaps)]
        prev = same.get((ch["kind"], tuple(ch["targets"]), ch["effect"]))
        if prev is None:
            n0 += 1
            prev = "FB-%04d" % n0
            fresh_ids.append(prev)
        elif prev in was_unseen:
            fresh_ids.append(prev)
        ch.update(id=prev, experiment=xid, at=at, claims=cites, gaps=gap_ids, ideas=idea_ids,
                  survey=_survey_sentences(ws, tg, set(cites)), decisions=[])
        if ch["effect"] in ("weakens", "overturns"):
            ch["decisions"] = mem.flag_for_review(list(tg) + cites + gap_ids + idea_ids,
                                                  "实验 %s %s了文献 %s：%s" % (xid, EFFECT_ZH[ch["effect"]], "、".join(ch["targets"]), ch["reason"]))
        entry = {"experiment": xid, "change": ch["id"], "effect": ch["effect"], "kind": ch["kind"], "claim": ch["claim"], "at": at}
        for oid in list(tg) + cites:
            _record_on(ws, oid, entry)
        changes.append(ch)
    refuted_flags = []
    for h in hyps:
        hyp = ws.get(h["hypothesis"])
        if h["verdict"] == "refuted" and isinstance(hyp, Hypothesis) and hyp.idea:
            refuted_flags += mem.flag_for_review([hyp.idea, hyp.id], "实验 %s 不支持假设 %s（想法 %s）" % (xid, hyp.id, hyp.idea))
    unseen = [c for c in doc.get("unseen") or [] if not any(o["id"] == c for o in old)] + fresh_ids
    counts = {e: sum(1 for c in keep + changes if c["effect"] == e) for e in EFFECTS}
    ws.write_json(FEEDBACK, {"at": at, "changes": keep + changes, "unseen": unseen, "counts": counts})
    block = {"claims": hyps, "changes": [c["id"] for c in changes], "counts": {e: sum(1 for c in changes if c["effect"] == e) for e in EFFECTS},
             "decisions_flagged": sorted(set(d for c in changes for d in c["decisions"]) | set(refuted_flags))}
    return block


def summary_line(block: dict) -> str:
    c = block.get("counts") or {}
    if not block.get("changes") and not block.get("decisions_flagged"):
        return "回流：没有找到可比的文献数值"
    return "回流：加强 %d、削弱 %d、推翻 %d%s" % (c.get("strengthens", 0), c.get("weakens", 0), c.get("overturns", 0),
                                          "；需复议决定 %s" % "、".join(block["decisions_flagged"]) if block.get("decisions_flagged") else "")


def notification(ws: Any, experiment: str = "", mark_seen: bool = True, limit: int = 30) -> dict:
    """The feedback the researcher has not seen (or all of one experiment's), and mark it seen."""
    doc = ws.read_json(FEEDBACK, {}) or {}
    changes = doc.get("changes") or []
    unseen = set(doc.get("unseen") or [])
    rows = [c for c in changes if c.get("experiment") == experiment] if experiment else [c for c in changes if c["id"] in unseen]
    if mark_seen and rows:
        doc["unseen"] = [i for i in doc.get("unseen") or [] if i not in {c["id"] for c in rows}]
        ws.write_json(FEEDBACK, doc)
    out = rows[-limit:]
    return {"changes": out, "counts": {e: sum(1 for c in out if c["effect"] == e) for e in EFFECTS},
            "decisions": sorted({d for c in out for d in c.get("decisions") or []}), "total": len(changes),
            "unseen_left": len(doc.get("unseen") or [])}


def overview_metrics(ws: Any) -> dict:
    doc = ws.read_json(FEEDBACK, {}) or {}
    changes = doc.get("changes") or []
    return {"changes": len(changes), **{e: sum(1 for c in changes if c.get("effect") == e) for e in EFFECTS}, "unseen": len(doc.get("unseen") or []),
            "experiments": len({c.get("experiment") for c in changes})}
