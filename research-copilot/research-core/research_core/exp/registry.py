"""Experiment registry and lineage (design v0.2 §5.3.3 (8)): the contract (ExperimentSpec + Hypothesis
objects), runs with their code snapshot, configuration, environment and seed, and run-to-run diffs."""
from __future__ import annotations

import platform
import sys
from typing import Optional

from ..resilience import INPUT, RCError
from ..schemas import ExperimentSpec, Hypothesis, Metric, Run, now_iso
from ..workspace import Workspace
from .executor import Executor
from .layout import code_hash, exp_rel, spec_of

TIERS = ("A", "B", "C", "D")


def create_experiment(ws: Workspace, spec: dict, hypotheses: list[dict], *, idea: str = "", by: Optional[dict] = None) -> dict:
    """Register the contract. hypotheses = [{statement, prediction, falsify, eval_unit, rivals}]."""
    if not str(spec.get("question", "")).strip():
        raise RCError(INPUT, "spec.question is required", field_name="question")
    tier = str(spec.get("compute_tier", "A")).upper()
    if tier not in TIERS:
        raise RCError(INPUT, "compute_tier must be one of A/B/C/D", field_name="compute_tier")
    hs = ws.put_many([Hypothesis(statement=h.get("statement", ""), prediction=h.get("prediction", ""), falsify=h.get("falsify", ""),
                                 eval_unit=h.get("eval_unit", ""), rivals=list(h.get("rivals") or []), idea=idea) for h in hypotheses], by=by)
    keep = {k: spec[k] for k in ("question", "datasets", "baselines", "metrics", "fairness", "eval_unit", "seeds", "success_criteria", "stop_rules",
                                 "evaluation", "tuning", "reproduction", "ablations") if k in spec}
    if keep.get("reproduction"):
        from .reproduce import normalize_targets
        keep["reproduction"] = normalize_targets(ws, keep["reproduction"])
    if keep.get("evaluation"):
        keep["evaluation"] = {"path": str((keep["evaluation"] or {}).get("path") or "eval")}
    x = ws.put(ExperimentSpec(**keep, compute_tier=tier, hypotheses=[h.id for h in hs]), by=by)
    from .contract import eval_rel
    eval_rel(x)   # validates evaluation.path (outside src/)
    for sub in ("src", "runs", "data", eval_rel(x)):
        ws.path(exp_rel(x.id, sub)).mkdir(parents=True, exist_ok=True)
    from .metrics import install_helper
    install_helper(ws.path(exp_rel(x.id, "src")))
    mirror(ws, x.id)
    if idea:
        from ..idea.lifecycle import mark_testing
        mark_testing(ws, idea, x.id, by=by)
    return {"experiment": x.id, "hypotheses": [h.id for h in hs], "dir": str(ws.path(exp_rel(x.id))),
            "next": "写 experiments/%s/protocol.md 与 plan.json（command、matrix、seeds、tests），代码放在 src/，评测代码放在 %s/（研究者确认契约时锁定）" % (x.id, eval_rel(x))}


def mirror(ws: Workspace, xid: str) -> None:
    spec = spec_of(ws, xid)
    hyps = [h.model_dump(mode="json") for h in ws.get_many(spec.hypotheses)]
    ws.write_json(exp_rel(xid, "spec.json"), {**spec.model_dump(mode="json"), "hypothesis_objects": hyps})


def snapshot(ws: Workspace, xid: str) -> dict:
    src = ws.path(exp_rel(xid, "src"))
    files = sorted(str(p.relative_to(src)) for p in src.rglob("*") if p.is_file() and "__pycache__" not in p.parts) if src.is_dir() else []
    return {"code_sha": code_hash(src), "files": files[:200], "n_files": len(files)}


def env_manifest(executor: Executor, extra: Optional[dict] = None) -> dict:
    import os
    m = {"at": now_iso(), **executor.describe(), "python": sys.version.split()[0], "platform": platform.platform(),
         "machine": platform.machine(), "cpus": os.cpu_count()}
    try:
        import importlib.metadata as md
        m["packages"] = sorted("%s==%s" % (d.metadata["Name"], d.version) for d in md.distributions() if d.metadata["Name"])[:400]
    except Exception:  # noqa: BLE001
        pass
    return {**m, **(extra or {})}


def new_run(ws: Workspace, xid: str, config: dict, seed: Optional[int], cmd: str, env: dict, by: Optional[dict] = None, kind: str = "main") -> Run:
    snap = snapshot(ws, xid)
    return ws.put(Run(experiment=xid, code_sha=snap["code_sha"], config={**config, "_kind": kind}, env={k: env.get(k) for k in ("runtime", "image", "python", "platform")},
                      seed=seed, cmd=cmd, status="queued"), by=by)  # type: ignore[return-value]


def runs_of(ws: Workspace, xid: str, kind: str = "main") -> list[Run]:
    return [r for r in ws.query("run") if isinstance(r, Run) and r.experiment == xid and (not kind or r.config.get("_kind", "main") == kind)]


def metrics_of(ws: Workspace, run_ids: set[str]) -> list[Metric]:
    return [m for m in ws.query("metric") if isinstance(m, Metric) and m.run in run_ids]


def diff_runs(ws: Workspace, a: str, b: str) -> dict:
    ra, rb = ws.get(a), ws.get(b)
    if not isinstance(ra, Run) or not isinstance(rb, Run):
        raise RCError(INPUT, "both ids must be runs", field_name="runs")
    ma = {(m.name, m.split): m.value for m in metrics_of(ws, {a})}
    mb = {(m.name, m.split): m.value for m in metrics_of(ws, {b})}
    keys = sorted(set(ma) | set(mb))
    return {
        "code": {"a": ra.code_sha, "b": rb.code_sha, "same": ra.code_sha == rb.code_sha},
        "config": {k: [ra.config.get(k), rb.config.get(k)] for k in sorted(set(ra.config) | set(rb.config)) if ra.config.get(k) != rb.config.get(k)},
        "env": {k: [ra.env.get(k), rb.env.get(k)] for k in sorted(set(ra.env) | set(rb.env)) if ra.env.get(k) != rb.env.get(k)},
        "seed": [ra.seed, rb.seed],
        "metrics": [{"name": n, "split": s, "a": ma.get((n, s)), "b": mb.get((n, s)),
                     "delta": (mb[(n, s)] - ma[(n, s)]) if (n, s) in ma and (n, s) in mb else None} for n, s in keys],
    }
