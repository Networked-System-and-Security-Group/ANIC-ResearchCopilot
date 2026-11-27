"""Command line:

    python -m rc_eval validate --set E1 --data datasets/E1/cases.jsonl
    python -m rc_eval run --set E1 --data datasets/E1/cases.jsonl [--configs S,B1] [--out results] [--no-judge] [--limit N]
    python -m rc_eval usage <workspace> [<workspace> …]
    python -m rc_eval loop <workspace> [<workspace> …] [--rerun X-0001]          # E11 trials, reproduction, traceability, rerun
    python -m rc_eval blind make|score …                                      # expert blind review (human.py)
    python -m rc_eval timing make|score …                                     # researcher verification time (human.py)
    python -m rc_eval first --out first-results/<dir>                         # framework check on synthetic data

`run` needs the model gateway (RC_LLM_BASE_URL / RC_LLM_API_KEY / RC_LLM_MODELS) for every set except E2,
E4 and E5; E5 also needs network access to the literature APIs."""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from . import __version__
from .configs import pick
from .datasets import load
from .env import EvalEnv
from .report import write

RUNNERS = {"E1": "run_e1", "E2": "run_e2", "E3": "run_e3", "E4": "run_e4", "E5": "run_e5", "E6": "run_e6", "E8": "run_e8", "E9": "run_e9", "E10": "run_e10"}


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=Path(__file__).parent, timeout=5).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def default_llm(ledger: Any) -> Any:
    from research_core.llm import LLM
    return LLM(ledger=ledger)


async def run(set_id: str, data: str, configs: Optional[list[str]] = None, out: str = "results", judge: bool = True,
              limit: int = 0, llm_factory: Any = None, run_id: str = "", **runner_kw: Any) -> tuple[Path, dict]:
    from . import runners
    cases = load(set_id, data)[: limit or None]
    cfgs = pick(set_id, configs)
    run_id = run_id or time.strftime("%Y%m%d-%H%M%S") + "-" + set_id
    out_dir = Path(out) / run_id
    env = EvalEnv(root=out_dir / "work", llm_factory=llm_factory or default_llm)
    fn = getattr(runners, RUNNERS[set_id])
    meta: dict[str, Any] = {"run_id": run_id, "set": set_id, "data": str(data), "cases": len(cases), "configs": cfgs,
                            "rc_eval": __version__, "commit": _commit(), "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    rows: list[dict] = []
    for case in cases:
        for cfg in cfgs:
            kw = dict(runner_kw)
            if set_id == "E1":
                kw["judge"] = judge
            try:
                rows.append(await fn(env, case, cfg, data, **kw))
            except Exception as exc:  # noqa: BLE001 - a broken case is recorded, not fatal for the run
                rows.append({"case": case.id, "config": cfg, "skipped": True, "error": "%s: %s" % (type(exc).__name__, str(exc)[:300])})
            print("%s %s %s" % (case.id, cfg, "skipped" if rows[-1].get("skipped") else "done"), file=sys.stderr)
    roles = getattr(env._llm, "roles", {}) if env._llm is not None else {}
    meta.update(ended=time.strftime("%Y-%m-%dT%H:%M:%S"), models={r: getattr(c, "model", "") for r, c in roles.items()})
    return out_dir, write(out_dir, meta, rows)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="rc_eval", description="ResearchCopilot evaluation harness")
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="check a dataset file")
    v.add_argument("--set", required=True)
    v.add_argument("--data", required=True)
    r = sub.add_parser("run", help="run a dataset under configurations")
    r.add_argument("--set", required=True)
    r.add_argument("--data", required=True)
    r.add_argument("--configs", default="")
    r.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "results"))
    r.add_argument("--no-judge", action="store_true")
    r.add_argument("--limit", type=int, default=0)
    u = sub.add_parser("usage", help="E7: usage and traceability of research workspaces")
    u.add_argument("workspaces", nargs="+")
    lp = sub.add_parser("loop", help="E11: trials, reproduction, traceable numbers, rerun consistency")
    lp.add_argument("workspaces", nargs="+")
    lp.add_argument("--rerun", default="", help="experiment id to re-execute on a copy of each workspace")
    lp.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "results"))
    b = sub.add_parser("blind", help="expert blind review: make packets / score ratings")
    bs = b.add_subparsers(dest="action", required=True)
    bm = bs.add_parser("make")
    bm.add_argument("--items", required=True)
    bm.add_argument("--out", required=True)
    bm.add_argument("--seed", type=int, default=7)
    bk = bs.add_parser("score")
    bk.add_argument("--key", required=True)
    bk.add_argument("--ratings", nargs="+", required=True)
    tm = sub.add_parser("timing", help="researcher verification time: make tasks / score a filled sheet")
    ts = tm.add_subparsers(dest="action", required=True)
    tmk = ts.add_parser("make")
    tmk.add_argument("workspace")
    tmk.add_argument("--n", type=int, default=20)
    tmk.add_argument("--out", required=True)
    tmk.add_argument("--seed", type=int, default=7)
    tsc = ts.add_parser("score")
    tsc.add_argument("tasks")
    fr = sub.add_parser("first", help="run the S8 measures on synthetic data with a scripted model (framework check only)")
    fr.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "loop":
        from .loop import loop_report, rerun
        reruns = {str(Path(w)): rerun(w, a.rerun, a.out) for w in a.workspaces} if a.rerun else None
        print(json.dumps(loop_report(a.workspaces, reruns), ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "blind":
        from .human import blind_make, blind_score
        res = blind_make(a.items, a.out, a.seed) if a.action == "make" else blind_score(a.key, a.ratings)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "timing":
        from .human import timing_make, timing_score
        res = timing_make(a.workspace, a.out, a.n, a.seed) if a.action == "make" else timing_score(a.tasks)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "first":
        from .first import first_results
        print(json.dumps(first_results(a.out), ensure_ascii=False, indent=2)[:4000])
        return 0
    if a.cmd == "validate":
        cases = load(a.set, a.data)
        print("%d cases OK" % len(cases))
        return 0
    if a.cmd == "usage":
        from .usage import usage_report
        print(json.dumps(usage_report(a.workspaces), ensure_ascii=False, indent=2))
        return 0
    out_dir, summary = asyncio.run(run(a.set, a.data, [c for c in a.configs.split(",") if c] or None, a.out, not a.no_judge, a.limit))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("report: %s" % (out_dir / "report.md"))
    return 0
