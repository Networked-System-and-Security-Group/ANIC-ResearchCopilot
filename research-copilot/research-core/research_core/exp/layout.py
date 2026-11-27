"""Experiment folder layout and shared helpers.

    experiments/<X-id>/
      spec.json          mirror of the ExperimentSpec (+ hypotheses)
      protocol.md        plan (X1)
      plan.json          command, config matrix, seeds, timeouts, pilot, tests (statistical plan)
      src/               code (X3); its content hash is the code snapshot
      env.json           environment manifest (X2)
      runs/<RUN-id>/     stdout.log, stderr.log, config.json, metrics.json (optional)
      selftest.json      X4   review.json X6   analysis.json X7   REPORT.md + report_check.json X8
      expectations.json  inputs whose hand-computed expectation was judged wrong (never re-checked)
      ledger.jsonl       decisions not adopted, retries, stops
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Optional

from ..resilience import INPUT, RCError
from ..schemas import ExperimentSpec
from ..workspace import Workspace

SKIP_DIRS = {"__pycache__", ".git", ".venv", "node_modules", ".ipynb_checkpoints"}


def exp_rel(xid: str, *parts: str) -> str:
    return "/".join(["experiments", xid, *parts])


def spec_of(ws: Workspace, xid: str) -> ExperimentSpec:
    spec = ws.get(xid) if xid else None
    if not isinstance(spec, ExperimentSpec):
        raise RCError(INPUT, "unknown experiment %s" % (xid or "(none)"), field_name="experiment", example="X-0001")
    return spec


def xid_of(ctx: Any, args: dict) -> str:
    xid = args.get("experiment") or ""
    if not xid and getattr(ctx, "run_id", ""):
        from ..runtime import RunManager
        try:
            xid = (RunManager(ctx.ws).load(ctx.run_id).get("inputs") or {}).get("experiment", "")
        except RCError:
            xid = ""
    if not xid:
        raise RCError(INPUT, "which experiment? pass args.experiment (X-id) or start the run with inputs.experiment", field_name="experiment")
    return xid


def plan_of(ws: Workspace, xid: str) -> dict:
    plan = ws.read_json(exp_rel(xid, "plan.json"), None)
    if not plan or not plan.get("command"):
        raise RCError(INPUT, "experiments/%s/plan.json needs a command" % xid, field_name="plan.json",
                      example='{"command":"python src/main.py --method {method} --seed {seed}","matrix":{"method":["baseline","ours"]},"seeds":[0,1,2]}')
    return plan


def code_hash(src: Path) -> str:
    """Content hash of the code tree (paths + bytes), ignoring caches."""
    h = hashlib.sha256()
    if not src.is_dir():
        return ""
    for p in sorted(src.rglob("*")):
        if p.is_file() and not any(part in SKIP_DIRS for part in p.parts):
            h.update(str(p.relative_to(src)).encode())
            h.update(b"\0")
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def ledger(ws: Workspace, xid: str, event: str, **fields: Any) -> None:
    from ..schemas import now_iso
    ws.append_jsonl(exp_rel(xid, "ledger.jsonl"), [{"at": now_iso(), "event": event, **fields}])


def expectations(ws: Workspace, xid: str) -> dict[str, dict]:
    return {e["input"]: e for e in (ws.read_json(exp_rel(xid, "expectations.json"), {}) or {}).get("wrong", [])}


def fill(template: str, values: dict[str, Any]) -> str:
    out = template
    for k, v in values.items():
        out = out.replace("{%s}" % k, str(v))
    return out


def configs_of(plan: dict) -> list[dict]:
    """Cartesian product of plan.matrix (dict of lists) → list of config dicts."""
    import itertools
    matrix: dict[str, list] = plan.get("matrix") or {}
    keys = sorted(matrix)
    if not keys:
        return [{}]
    return [dict(zip(keys, combo)) for combo in itertools.product(*(matrix[k] for k in keys))]


def opt(d: Optional[dict], k: str, default: Any = None) -> Any:
    return (d or {}).get(k, default)
