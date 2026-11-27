#!/usr/bin/env python3
"""rc-exp MCP server (design v0.2 §5.3): the experiment contract, sandboxed command execution for
debugging, runs and lineage, registered metrics with their sources, and run diffs. The long stages
(environment, self-test, matrix runs, review, analysis, report) are pipelines started with the rc-corpus
server's `rc_pipeline_start(kind="exp_…")`. Every tool takes `workspace` = the session's working directory."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):  # started as a script: make the package importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "research_core.mcp"

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from .. import __version__  # noqa: E402
from ..exp.executor import Executor  # noqa: E402
from ..exp.layout import exp_rel, expectations, ledger, spec_of  # noqa: E402
from ..exp.registry import create_experiment, diff_runs, metrics_of, mirror, runs_of, snapshot  # noqa: E402
from ..exp.selftest import run_once  # noqa: E402
from ..resilience import INPUT, RCError  # noqa: E402
from ..schemas import ExperimentSpec, Run, now_iso  # noqa: E402
from ..textutil import clamp  # noqa: E402
from .common import safe, ws_for  # noqa: E402

INSTRUCTIONS = """ResearchCopilot experiments. Pass `workspace` = your absolute working directory. The model writes code; the
program owns the contract, execution, numbers and conclusions. rc_exp_create registers the contract (question, hypotheses
with falsification criteria, datasets, baselines incl. a simple alternative, metrics with MDE, fairness, seeds, compute tier).
Code goes in experiments/<X-id>/src (report metrics with rcmetric.rc_metric), the run plan in plan.json. Debug with
rc_exp_exec (sandboxed, no network). Long stages run as pipelines on the rc server: rc_pipeline_start(kind="exp_env" |
"exp_selftest" | "exp_run" | "exp_review" | "exp_analyze" | "exp_report", args={"experiment": "X-…"}). Reports cite numbers only
as metric references ({{M-…}} or {{mean(M:acc, exp=X-…, method=…)}})."""

server = MCPServer("rc-exp", instructions=INSTRUCTIONS, version=__version__, log_level="WARNING")
RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
RW = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


def _status(ws: Any, xid: str) -> dict:
    runs = runs_of(ws, xid, kind="")
    by_kind: dict[str, dict[str, int]] = {}
    for r in runs:
        k = r.config.get("_kind", "main")
        by_kind.setdefault(k, {})
        by_kind[k][r.status] = by_kind[k].get(r.status, 0) + 1
    st = ws.read_json(exp_rel(xid, "selftest.json"), {}) or {}
    rv = ws.read_json(exp_rel(xid, "review.json"), {}) or {}
    an = ws.read_json(exp_rel(xid, "analysis.json"), {}) or {}
    rc = ws.read_json(exp_rel(xid, "report_check.json"), {}) or {}
    env = ws.read_json(exp_rel(xid, "env.json"), {}) or {}
    return {"env": {"ok": env.get("ok"), "runtime": env.get("runtime"), "error": env.get("error")} if env else None,
            "code": snapshot(ws, xid), "runs": by_kind, "selftest": {"passed": st.get("passed"), "problems": st.get("problems")} if st else None,
            "review": {"verdict": rv.get("verdict"), "rounds": rv.get("rounds"), "adopted": len(rv.get("adopted", []))} if rv else None,
            "hypotheses": [{"id": h["id"], "verdict": h["verdict"]} for h in an.get("hypotheses", [])],
            "report": {"traceable": rc.get("traceable"), "untraced": rc.get("untraced")} if rc else None}


@server.tool(annotations=RW)
@safe
def rc_exp_create(workspace: str, spec: dict[str, Any], hypotheses: list[dict[str, Any]], idea: str = "") -> dict:
    """Register an experiment contract. spec: {question, datasets:[{name, version, license, split, test_isolation}],
    baselines:[{name, simple: bool}], metrics:[{name, direction: max|min, mde, mde_basis: paper|resource|pilot, primary}],
    fairness, eval_unit, seeds:[…], compute_tier: A|B|C|D, success_criteria:{supported, refuted, insufficient}, stop_rules:{…},
    tuning:[{method, trials, space, config_source}] (the method under test and every baseline, equal trials),
    evaluation:{path: "eval"} (evaluation code outside src/; locked by hash when the researcher confirms the contract),
    reproduction:{level: cell|table|paper, targets:[{evidence: EV-… of a table cell, metric, split, config:{…}, tolerance | relative}]},
    ablations:[{component, claim, full:{config}, ablated:{config}, metric, split}]};
    hypotheses: [{statement, prediction, falsify, eval_unit, rivals:[…]}]."""
    return create_experiment(ws_for(workspace), spec, hypotheses, idea=idea, by={"stage": "X0-spec"})


@server.tool(annotations=RO)
@safe
def rc_exp_get(workspace: str, experiment: str) -> dict:
    """Contract, hypotheses (with verdicts), run plan, and the status of every stage."""
    ws = ws_for(workspace)
    spec = spec_of(ws, experiment)
    hyps = [h.model_dump(mode="json") for h in ws.get_many(spec.hypotheses)]
    return {"spec": spec.model_dump(mode="json"), "hypotheses": hyps, "plan": ws.read_json(exp_rel(experiment, "plan.json"), None),
            "dir": str(ws.path(exp_rel(experiment))), "status": _status(ws, experiment)}


@server.tool(annotations=RO)
@safe
def rc_exp_list(workspace: str) -> dict:
    """Experiments of the workspace with their question and status."""
    ws = ws_for(workspace)
    return {"experiments": [{"id": x.id, "question": x.question, "compute_tier": x.compute_tier, "status": _status(ws, x.id)}
                            for x in ws.query("experiment") if isinstance(x, ExperimentSpec)]}


@server.tool(annotations=RW)
@safe
async def rc_exp_exec(workspace: str, experiment: str, command: str, timeout_s: int = 120) -> dict:
    """Run one command in the experiment sandbox (cwd = the experiment folder, no network, limits) for debugging.
    Recorded as a 'debug' run with its logs; metrics it prints are registered but excluded from analysis."""
    ws = ws_for(workspace)
    spec = spec_of(ws, experiment)
    env = ws.read_json(exp_rel(experiment, "env.json"), {}) or {}
    ex = Executor.detect(env.get("runtime", ""), env.get("image_built") or env.get("image") or "")
    run, res, ms = await run_once(ws, experiment, ex, command, {}, None, "debug", spec.compute_tier, float(max(1, min(timeout_s, 1800))), {"stage": "debug"})
    return {"run": run.id, "exit_code": res.exit_code, "timed_out": res.timed_out, "ms": res.ms, "runtime": res.runtime,
            "stdout_tail": clamp(res.stdout.read_text(encoding="utf-8", errors="replace")[-3000:], 3000),
            "stderr_tail": clamp(res.stderr.read_text(encoding="utf-8", errors="replace")[-3000:], 3000),
            "metrics": [{"id": m.id, "name": m.name, "value": m.value, "split": m.split} for m in ms]}


@server.tool(annotations=RO)
@safe
def rc_exp_runs(workspace: str, experiment: str, kind: str = "main") -> dict:
    """Runs (kind main | pilot | confirm | debug | all) with config, seed, status, code snapshot, and metrics."""
    ws = ws_for(workspace)
    spec_of(ws, experiment)
    runs = runs_of(ws, experiment, kind="" if kind == "all" else kind)
    ms = metrics_of(ws, {r.id for r in runs})
    return {"runs": [{"id": r.id, "kind": r.config.get("_kind", "main"), "config": {k: v for k, v in r.config.items() if k != "_kind"}, "seed": r.seed,
                      "status": r.status, "exit_code": r.exit_code, "code_sha": r.code_sha, "started_at": r.started_at, "ended_at": r.ended_at,
                      "metrics": {("%s/%s" % (m.name, m.split) if m.split else m.name): m.value for m in ms if m.run == r.id}} for r in runs]}


@server.tool(annotations=RO)
@safe
def rc_exp_logs(workspace: str, run_id: str, stream: str = "stderr", tail: int = 4000) -> dict:
    """Tail of a run's stdout or stderr."""
    ws = ws_for(workspace)
    r = ws.get(run_id)
    if not isinstance(r, Run):
        raise RCError(INPUT, "unknown run %s" % run_id, field_name="run_id")
    p = ws.path(exp_rel(r.experiment, "runs", r.id, "stdout.log" if stream == "stdout" else "stderr.log"))
    text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    return {"run": r.id, "stream": stream, "bytes": len(text), "tail": text[-max(200, min(tail, 20000)):]}


@server.tool(annotations=RO)
@safe
def rc_metric_list(workspace: str, experiment: str, name: str = "") -> dict:
    """Registered metrics of an experiment with their source (log line or file pointer) — the only numbers a report may cite."""
    ws = ws_for(workspace)
    runs = {r.id: r for r in runs_of(ws, experiment, kind="")}
    ms = [m for m in metrics_of(ws, set(runs)) if not name or m.name == name]
    return {"metrics": [{"id": m.id, "name": m.name, "value": m.value, "split": m.split, "seed": m.seed, "run": m.run,
                         "kind": runs[m.run].config.get("_kind", "main"), "config": {k: v for k, v in runs[m.run].config.items() if k != "_kind"},
                         "source": m.source} for m in ms]}


@server.tool(annotations=RO)
@safe
def rc_exp_diff(workspace: str, run_a: str, run_b: str) -> dict:
    """Lineage diff of two runs: code snapshot, config, environment, seed, and metric deltas."""
    return diff_runs(ws_for(workspace), run_a, run_b)


@server.tool(annotations=RW)
@safe
def rc_exp_expectation(workspace: str, experiment: str, test: str, reason: str) -> dict:
    """Mark a confirmation test's hand-computed expectation as wrong: it is never re-checked (no repeated arguments)."""
    ws = ws_for(workspace)
    spec_of(ws, experiment)
    wrong = expectations(ws, experiment)
    wrong[test] = {"input": test, "reason": reason, "at": now_iso(), "by": "agent"}
    ws.write_json(exp_rel(experiment, "expectations.json"), {"wrong": list(wrong.values())})
    ledger(ws, experiment, "expectation_wrong", test=test, reason=reason)
    return {"wrong": sorted(wrong)}


@server.tool(annotations=RW)
@safe
def rc_exp_refresh(workspace: str, experiment: str) -> dict:
    """Rewrite experiments/<X-id>/spec.json from the registry (after editing the contract)."""
    ws = ws_for(workspace)
    mirror(ws, experiment)
    return {"spec": exp_rel(experiment, "spec.json")}


@server.tool(annotations=RW)
@safe
def rc_exp_lock_eval(workspace: str, experiment: str) -> dict:
    """Lock the evaluation code (hash + read-only). Done automatically when the researcher confirms the contract and on
    first use; call it again only after the researcher approved a change of the evaluation code at a decision card."""
    from ..exp.contract import lock_eval
    ws = ws_for(workspace)
    x = ws.get(experiment)
    if x is not None and x.type == "experiment" and (x.evaluation or {}).get("sha"):
        x.evaluation = {k: v for k, v in x.evaluation.items() if k not in ("sha", "locked_at", "locked_stage", "decision")}
        ws.put(x)
    return lock_eval(ws, experiment, stage="relock")


@server.tool(annotations=RW)
@safe
def rc_exp_tuning_exception(workspace: str, experiment: str, decision_id: str) -> dict:
    """Attach the researcher's decision (DEC-…, from a decision card) that accepts unequal tuning budgets."""
    from ..exp.contract import set_tuning_exception
    return set_tuning_exception(ws_for(workspace), experiment, decision_id)


@server.tool(annotations=RW)
@safe
def rc_exp_assumption(workspace: str, experiment: str, detail: str, value: str, basis: str) -> dict:
    """Record a detail the reproduced paper leaves open: what value we use and why (evidence id, authors' code, default…).
    Gaps to the paper's numbers are analysed against these assumptions."""
    from ..exp.reproduce import add_assumption
    return add_assumption(ws_for(workspace), experiment, detail, value, basis)


@server.tool(annotations=RO)
@safe
def rc_exp_reproduction(workspace: str, experiment: str) -> dict:
    """Reproduction comparison written by X7: per target the paper's cell (evidence), our mean, the difference, tolerance,
    status (reproduced / gap / not_run) and the cause the program can support (randomness / setting / version / unknown)."""
    ws = ws_for(workspace)
    rep = ws.read_json(exp_rel(experiment, "reproduction.json"), None)
    if rep is None:
        raise RCError(INPUT, "no reproduction comparison yet (needs reproduction targets in the contract and X7 analysis)", field_name="experiment")
    return rep


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
