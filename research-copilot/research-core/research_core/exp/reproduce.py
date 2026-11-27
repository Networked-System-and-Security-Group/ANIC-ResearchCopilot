"""Progressive reproduction (overall plan §3.5.4, §4.2; implementation plan C8) and ablations (C10).

Reproduction target: `spec.reproduction = {level, targets}`; each target cites a table-cell evidence of
the knowledge base (paper, table, row, column, value, dataset, metric, split) and says which of our
metrics and configurations reproduce it. Levels grow with what can be implemented: one cell → one table
(≥2 cells of one table) → the paper (cells from ≥2 tables of one paper).

Details the paper leaves open go to `assumptions.json` (detail, value used, basis). After the runs the
program compares our mean with the paper's value per target; beyond the tolerance it records a gap
with a cause the program can support: randomness (the paper's value lies within our seeds' spread),
setting (recorded assumptions may explain it), version (a version the target names differs from the
environment), else unknown. Output: `experiments/<xid>/reproduction.json`.

Ablations: `spec.ablations = [{component, claim, full, ablated, metric, split}]`; `full` and `ablated`
select runs of the configuration matrix. Each is a comparison arm judged by the same statistics as the
hypotheses: removing the component lowers the metric (the component matters), does not, or the evidence
is insufficient."""
from __future__ import annotations

from typing import Any, Optional

from ..resilience import INPUT, RCError
from ..schemas import Entity, Evidence, Source, Table, now_iso
from ..textutil import clamp
from .layout import exp_rel, ledger, spec_of
from .stats import compare, verdict

LEVELS = ("cell", "table", "paper")
DEFAULT_RELATIVE = 0.02
ASSUMPTIONS = "assumptions.json"


def _name(ws: Any, eid: str) -> str:
    e = ws.get(eid) if eid else None
    return e.canonical if isinstance(e, Entity) else eid


def cell_of(ws: Any, evidence_id: str) -> dict:
    ev = ws.get(evidence_id)
    if not isinstance(ev, Evidence) or ev.anchor.kind != "table_cell" or not ev.numbers:
        raise RCError(INPUT, "%s is not a table-cell evidence with a number" % evidence_id, field_name="reproduction.targets[].evidence",
                      expected="EV-… created from a table cell (rc_cite with row/col)")
    n = ev.numbers[0]
    t = ws.get(ev.anchor.table)
    src = ws.get(ev.pid)
    return {"evidence": ev.id, "pid": ev.pid, "title": src.title if isinstance(src, Source) else "", "table": ev.anchor.table,
            "caption": t.caption if isinstance(t, Table) else "", "row": ev.anchor.row, "col": ev.anchor.col, "value": n.value, "raw": n.raw,
            "unit": n.unit, "dataset": _name(ws, n.dataset), "metric": _name(ws, n.metric), "method": _name(ws, n.method), "split": n.split,
            "row_header": ev.row_header, "col_header": list(ev.col_header)}


def normalize_targets(ws: Any, rep: dict) -> dict:
    """Validate the reproduction target against the evidence and its level."""
    level = str(rep.get("level") or "cell")
    if level not in LEVELS:
        raise RCError(INPUT, "reproduction.level must be cell / table / paper", field_name="reproduction.level")
    targets = []
    for t in rep.get("targets") or []:
        if not isinstance(t, dict) or not t.get("evidence"):
            raise RCError(INPUT, "each reproduction target needs evidence (EV-… of a table cell)", field_name="reproduction.targets")
        cell = cell_of(ws, str(t["evidence"]))
        if not t.get("metric"):
            raise RCError(INPUT, "target %s: name our metric that reproduces it (metric)" % t["evidence"], field_name="reproduction.targets[].metric")
        targets.append({"evidence": cell["evidence"], "metric": str(t["metric"]), "split": str(t.get("split") or ""), "config": dict(t.get("config") or {}),
                        **({"tolerance": float(t["tolerance"])} if t.get("tolerance") is not None else {}),
                        **({"relative": float(t["relative"])} if t.get("relative") is not None else {}),
                        **({"versions": dict(t["versions"])} if t.get("versions") else {}), "paper": cell})
    if not targets:
        raise RCError(INPUT, "reproduction needs at least one target", field_name="reproduction.targets")
    tables = {t["paper"]["table"] for t in targets}
    papers = {t["paper"]["pid"] for t in targets}
    if level == "cell" and len(targets) != 1:
        raise RCError(INPUT, "level cell reproduces exactly one cell", field_name="reproduction.level")
    if level == "table" and (len(targets) < 2 or len(tables) != 1):
        raise RCError(INPUT, "level table needs ≥2 cells of one table", field_name="reproduction.level")
    if level == "paper" and (len(papers) != 1 or len(tables) < 2):
        raise RCError(INPUT, "level paper needs cells from ≥2 tables of one paper", field_name="reproduction.level")
    return {"level": level, "targets": targets}


def add_assumption(ws: Any, xid: str, detail: str, value: str, basis: str) -> dict:
    """A detail the paper leaves open: what we used and why (an evidence id, the authors' code, a default…)."""
    spec_of(ws, xid)
    if not detail.strip() or not str(value).strip() or not basis.strip():
        raise RCError(INPUT, "an assumption needs detail, value and basis", field_name="detail")
    doc = ws.read_json(exp_rel(xid, ASSUMPTIONS), {}) or {"items": []}
    row = {"id": "A%d" % (len(doc["items"]) + 1), "detail": clamp(detail, 300), "value": clamp(str(value), 200), "basis": clamp(basis, 300), "at": now_iso()}
    doc["items"].append(row)
    ws.write_json(exp_rel(xid, ASSUMPTIONS), doc)
    ledger(ws, xid, "assumption", id=row["id"])
    return row


def _arm(analysis: dict, t: dict) -> Optional[dict]:
    from .report import _match
    for a in analysis.get("arms", []):
        if a["metric"] == t["metric"] and a["split"] == t.get("split", "") and _match(a["config"], t.get("config") or {}) and a.get("n"):
            return a
    return None


def _packages(env: dict) -> dict[str, str]:
    out = {}
    for p in env.get("packages") or []:
        if "==" in str(p):
            k, v = str(p).split("==", 1)
            out[k.lower()] = v
    return out


def compare_reproduction(ws: Any, xid: str, analysis: dict) -> Optional[dict]:
    spec = spec_of(ws, xid)
    rep = spec.reproduction or {}
    if not rep.get("targets"):
        return None
    assumptions = (ws.read_json(exp_rel(xid, ASSUMPTIONS), {}) or {}).get("items", [])
    pkgs = _packages(ws.read_json(exp_rel(xid, "env.json"), {}) or {})
    rows = []
    for t in rep["targets"]:
        paper = t["paper"]
        a = _arm(analysis, t)
        row: dict[str, Any] = {"evidence": t["evidence"], "paper": paper, "metric": t["metric"], "split": t.get("split", ""), "config": t.get("config") or {}}
        if a is None:
            rows.append({**row, "status": "not_run", "cause": "", "detail": "没有与目标对应的运行结果（指标、划分或配置不匹配）"})
            continue
        tol = t["tolerance"] if "tolerance" in t else abs(paper["value"]) * t.get("relative", DEFAULT_RELATIVE)
        diff = a["mean"] - paper["value"]
        row.update(ours={"mean": a["mean"], "ci95": a.get("ci95"), "n": a["n"], "min": a.get("min"), "max": a.get("max"), "label": a["label"]},
                   diff=diff, tolerance=tol)
        if abs(diff) <= tol:
            rows.append({**row, "status": "reproduced", "cause": "", "detail": "差值在容差内"})
            continue
        spread = (a.get("max", a["mean"]) - a.get("min", a["mean"])) if a["n"] > 1 else 0.0
        lo, hi = (a["ci95"] if a.get("ci95") else [a["mean"], a["mean"]])
        version_diff = {k: (v, pkgs.get(k.lower())) for k, v in (t.get("versions") or {}).items() if pkgs.get(k.lower()) and pkgs.get(k.lower()) != str(v)}
        if a["n"] > 1 and (lo - spread <= paper["value"] <= hi + spread):
            cause, detail = "randomness", "原文数值落在我们多种子结果的波动范围内（%d 个种子）" % a["n"]
        elif version_diff:
            cause, detail = "version", "版本与原文不同：%s" % "；".join("%s 原文 %s / 本次 %s" % (k, v[0], v[1]) for k, v in version_diff.items())
        elif assumptions:
            cause, detail = "setting", "论文未写清的细节按假设取值（%s），可能造成差距" % "、".join(x["id"] for x in assumptions)
        else:
            cause, detail = "unknown", "没有程序能支持的原因；需要人工分析"
        rows.append({**row, "status": "gap", "cause": cause, "detail": detail, "assumptions": [x["id"] for x in assumptions] if cause == "setting" else []})
    out = {"at": now_iso(), "level": rep.get("level", "cell"), "targets": rows, "assumptions": assumptions,
           "summary": {"targets": len(rows), "reproduced": sum(1 for r in rows if r["status"] == "reproduced"),
                       "gaps": sum(1 for r in rows if r["status"] == "gap"), "not_run": sum(1 for r in rows if r["status"] == "not_run")}}
    ws.write_json(exp_rel(xid, "reproduction.json"), out)
    return out


ABLATION_READING = {"supported": "移除后指标变差：该组件起作用", "refuted": "移除后指标未变差：未见该组件的作用",
                    "insufficient": "证据不足，不能判断该组件的作用"}


def ablations(ws: Any, xid: str, ms: list, by_run: dict) -> list[dict]:
    from .report import _match
    spec = spec_of(ws, xid)
    dirs = {m.get("name"): (float(m.get("mde", 0) or 0), m.get("direction", "max")) for m in spec.metrics}
    out = []
    for i, ab in enumerate(spec.ablations or []):
        metric, split = str(ab.get("metric") or ""), str(ab.get("split") or "")

        def seeds_of(filt: dict) -> dict:
            vals: dict = {}
            for m in ms:
                r = by_run.get(m.run)
                if r is not None and m.name == metric and m.split == split and _match(r.config, filt):
                    vals[r.seed] = m.value
            return vals
        full, abl = seeds_of(ab.get("full") or {}), seeds_of(ab.get("ablated") or {})
        row = {"id": "AB%d" % (i + 1), "component": ab.get("component", ""), "claim": ab.get("claim", ""), "metric": metric, "split": split,
               "full": ab.get("full") or {}, "ablated": ab.get("ablated") or {}, "n_full": len(full), "n_ablated": len(abl)}
        if not full or not abl:
            out.append({**row, "verdict": "not_run", "reason": "消融或完整配置没有运行结果（配置需在 plan.json 的矩阵中）", "comparison": None})
            continue
        cmp = compare(full, abl)
        mde, direction = dirs.get(metric, (0.0, "max"))
        v, why = verdict(cmp, "greater" if direction == "max" else "less", float(ab.get("mde", mde) or 0))
        out.append({**row, "verdict": v, "reason": why, "reading": ABLATION_READING[v], "comparison": cmp})
    return out
