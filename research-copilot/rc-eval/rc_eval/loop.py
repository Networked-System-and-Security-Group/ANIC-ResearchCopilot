"""E11 idea and experiment measures over research workspaces (overall plan §6; implementation plan D3), no
model calls:

- trial results of ideas (I5 trial): distribution of supported / refuted / insufficient / not run, and how
  often a trial changed the top of the ranking;
- reproduction units (C8): success rate of the targets that ran, distribution of gap causes;
- traceable numbers: share of numbers in experiment reports filled from registered metrics (report check),
  and in the results bundle (export trace);
- rerun consistency: `rerun()` re-executes the formal runs of an experiment on a copy of the workspace (the
  topic workspace is never changed) and compares each metric with the original run of the same
  configuration, seed and code version.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, Iterable, Optional

from .metrics import ratio


def _json(p: Path, default: Any = None) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def trials(ws: Path) -> dict:
    rk = _json(ws / "ideas" / "ranking.json", {}) or {}
    res = ((rk.get("trials") or {}).get("results")) or {}
    by: dict[str, int] = {}
    for r in res.values():
        k = (r or {}).get("result") or "not_run"
        by[k] = by.get(k, 0) + 1
    order = rk.get("order") or []
    top = order[0] if order else ""
    top_refuted = bool(top) and (res.get(top) or {}).get("result") == "refuted"
    return {"ideas_trialled": len(res), "by_result": by, "top_refuted": top_refuted}


def reproduction(ws: Path) -> dict:
    targets: list[dict] = []
    for f in sorted((ws / "experiments").glob("*/reproduction.json")):
        targets += [{**t, "experiment": f.parent.name} for t in (_json(f, {}) or {}).get("targets") or []]
    ran = [t for t in targets if t.get("status") != "not_run"]
    causes: dict[str, int] = {}
    for t in ran:
        if t.get("status") == "gap":
            causes[t.get("cause") or "unknown"] = causes.get(t.get("cause") or "unknown", 0) + 1
    return {"targets": len(targets), "ran": len(ran), "reproduced": sum(1 for t in ran if t.get("status") == "reproduced"),
            "success_rate": ratio(sum(1 for t in ran if t.get("status") == "reproduced"), len(ran)), "gap_causes": causes}


def traceable_numbers(ws: Path) -> dict:
    refs = bad = 0
    reports = 0
    for f in sorted((ws / "experiments").glob("*/report_check.json")):
        rc = _json(f, {}) or {}
        reports += 1
        refs += int(rc.get("metric_refs") or 0)
        bad += len(rc.get("untraced") or []) + len(rc.get("errors") or [])
    exp = _json(ws / "report" / "export" / "latest.json", {}) or {}
    tr = exp.get("trace") or {}
    nb = int(tr.get("numbers") or 0)
    return {"reports": reports, "report_numbers": refs + bad, "report_traceable": ratio(refs, refs + bad),
            "bundle_numbers": nb, "bundle_traceable": ratio(nb - len(tr.get("untraced") or []), nb) if exp else None}


def _key(cfg: dict) -> str:
    return json.dumps({k: v for k, v in sorted(cfg.items()) if k != "_kind"}, sort_keys=True, ensure_ascii=False)


def consistency(ws_path: Path, tol_abs: float = 1e-6, tol_rel: float = 0.01) -> dict:
    """Compare rerun metrics (`_kind == "rerun"`) with the formal runs of the same configuration, seed and code."""
    from research_core.workspace import Workspace
    ws = Workspace(str(ws_path))
    runs = {r.id: r for r in ws.query("run")}
    groups: dict[tuple, dict[str, list[float]]] = {}
    for m in ws.query("metric"):
        r = runs.get(m.run)
        if r is None or r.status != "done":
            continue
        kind = r.config.get("_kind", "main")
        if kind not in ("main", "rerun"):
            continue
        g = groups.setdefault((r.experiment, _key(r.config), r.seed, r.code_sha, m.name, m.split), {"main": [], "rerun": []})
        g[kind].append(float(m.value))
    pairs = []
    for k, g in groups.items():
        if g["main"] and g["rerun"]:
            a, b = g["main"][-1], g["rerun"][-1]
            ok = abs(a - b) <= max(tol_abs, tol_rel * max(abs(a), abs(b)))
            pairs.append({"experiment": k[0], "config": json.loads(k[1]), "seed": k[2], "metric": k[4], "split": k[5], "original": a, "rerun": b, "consistent": ok})
    ws.close()
    return {"pairs": len(pairs), "consistent": sum(1 for p in pairs if p["consistent"]), "rate": ratio(sum(1 for p in pairs if p["consistent"]), len(pairs)),
            "tolerance": {"abs": tol_abs, "rel": tol_rel}, "inconsistent": [p for p in pairs if not p["consistent"]][:20]}


def rerun(ws_path: str | Path, xid: str, out: str | Path) -> dict:
    """Copy the workspace to `out`, re-execute the formal runs of `xid` there (same command, configuration, seed,
    code and executor; recorded as `_kind = rerun`) and return the consistency report."""
    from research_core.exp.executor import Executor
    from research_core.exp.layout import configs_of, exp_rel, fill, plan_of, spec_of
    from research_core.exp.registry import snapshot
    from research_core.exp.selftest import run_once
    from research_core.workspace import Workspace
    dst = Path(out) / ("rerun-" + Path(ws_path).name)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(ws_path, dst, ignore=shutil.ignore_patterns("*.zip"))
    ws = Workspace(str(dst))
    spec, plan = spec_of(ws, xid), plan_of(ws, xid)
    env = ws.read_json(exp_rel(xid, "env.json"), {}) or {}
    ex = Executor.detect(env.get("runtime", ""), env.get("image_built") or env.get("image") or "")
    snapshot(ws, xid)
    seeds = plan.get("seeds") or spec.seeds or [0]
    failed = 0

    async def go() -> None:
        nonlocal failed
        for cfg in configs_of(plan):
            for seed in seeds:
                _, res, _ = await run_once(ws, xid, ex, fill(plan["command"], {**cfg, "seed": seed}), cfg, seed, "rerun", spec.compute_tier,
                                           float(plan.get("timeout_s") or 600), {"mode": "eval", "stage": "rerun"})
                failed += 0 if res.ok else 1
    asyncio.run(go())
    ws.close()
    return {"workspace": str(dst), "experiment": xid, "failed": failed, **consistency(dst)}


def loop_report(workspaces: Iterable[str | Path], reruns: Optional[dict[str, dict]] = None) -> dict:
    per = []
    for w in workspaces:
        ws = Path(w)
        per.append({"workspace": str(ws), "trials": trials(ws), "reproduction": reproduction(ws), "traceable": traceable_numbers(ws),
                    "rerun": (reruns or {}).get(str(ws))})
    rep = [p["reproduction"] for p in per]
    tr = [p["traceable"] for p in per]
    by: dict[str, int] = {}
    causes: dict[str, int] = {}
    for p in per:
        for k, v in p["trials"]["by_result"].items():
            by[k] = by.get(k, 0) + v
        for k, v in p["reproduction"]["gap_causes"].items():
            causes[k] = causes.get(k, 0) + v
    rr = [p["rerun"] for p in per if p["rerun"]]
    return {"workspaces": per, "trial_results": by,
            "reproduction_success": ratio(sum(r["reproduced"] for r in rep), sum(r["ran"] for r in rep)), "gap_causes": causes,
            "report_traceable": ratio(sum(round((t["report_traceable"] or 0) * t["report_numbers"]) for t in tr), sum(t["report_numbers"] for t in tr)),
            "bundle_traceable": ratio(sum(round((t["bundle_traceable"] or 0) * t["bundle_numbers"]) for t in tr), sum(t["bundle_numbers"] for t in tr)),
            "rerun_consistency": ratio(sum(r["consistent"] for r in rr), sum(r["pairs"] for r in rr)) if rr else None}
