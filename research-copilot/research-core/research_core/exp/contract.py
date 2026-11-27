"""Evaluation lock and fair tuning (overall plan §3.5.4, §4.2; implementation plan C9).

Evaluation code lives apart from the code under test: `experiments/<xid>/<evaluation.path>` (default
`eval/`, never inside `src/`). Its content hash is recorded when the researcher confirms the contract
(or, when it did not exist yet, the first time it is used by the self-test or a run); the files are made
read-only, containers mount the folder read-only, and the hash is checked before the self-test, before
every run and after every run. A changed evaluation blocks running until the researcher re-confirms.

Tuning budgets are part of the contract: `tuning = [{method, trials, space, config_source}]`, one entry
per compared method (the method under test and every baseline). Unequal trial counts fail the
`tuning_fair` gate unless the researcher accepted the difference at a decision card and the decision is
attached (`tuning_exception`)."""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any, Optional

from ..resilience import INPUT, RCError
from ..schemas import ExperimentSpec, now_iso
from .layout import code_hash, exp_rel, ledger, spec_of

EVAL_DIR = "eval"


def eval_rel(spec: ExperimentSpec) -> str:
    p = str((spec.evaluation or {}).get("path") or EVAL_DIR).strip().strip("/")
    if not p or ".." in Path(p).parts or p == "src" or p.startswith("src/") or Path(p).is_absolute():
        raise RCError(INPUT, "evaluation.path must be a folder of the experiment outside src/ (got %r)" % p, field_name="evaluation.path",
                      example='{"path": "eval"}')
    return p


def eval_dir(ws: Any, xid: str, spec: Optional[ExperimentSpec] = None) -> Path:
    spec = spec or spec_of(ws, xid)
    return ws.path(exp_rel(xid, eval_rel(spec)))


def _has_files(d: Path) -> bool:
    return d.is_dir() and any(p.is_file() for p in d.rglob("*") if "__pycache__" not in p.parts)


def _read_only(d: Path) -> None:
    for p in d.rglob("*"):
        if p.is_file():
            mode = p.stat().st_mode
            os.chmod(p, mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def lock_eval(ws: Any, xid: str, stage: str = "", decision: str = "", by: Optional[dict] = None) -> dict:
    """Record the evaluation code's hash and make it read-only; no-op when there is no evaluation code yet."""
    spec = spec_of(ws, xid)
    d = eval_dir(ws, xid, spec)
    if not _has_files(d):
        return {"locked": False, "reason": "评测代码（experiments/%s/%s）尚不存在，首次自检或运行时锁定" % (xid, eval_rel(spec))}
    sha = code_hash(d)
    _read_only(d)
    spec.evaluation = {**(spec.evaluation or {}), "path": eval_rel(spec), "sha": sha, "locked_at": now_iso(), "locked_stage": stage,
                       **({"decision": decision} if decision else {})}
    ws.put(spec, by=by)
    from .registry import mirror
    mirror(ws, xid)
    ledger(ws, xid, "eval_locked", sha=sha, stage=stage, decision=decision)
    return {"locked": True, "sha": sha, "path": eval_rel(spec)}


def check_eval(ws: Any, xid: str, stage: str = "") -> dict:
    """Lock on first use; afterwards refuse to go on when the evaluation code changed."""
    spec = spec_of(ws, xid)
    ev = spec.evaluation or {}
    if not ev.get("sha"):
        return lock_eval(ws, xid, stage=stage)
    cur = code_hash(eval_dir(ws, xid, spec))
    if cur != ev["sha"]:
        ledger(ws, xid, "eval_tampered", locked=ev["sha"], current=cur, stage=stage)
        raise RCError(INPUT, "evaluation code of %s changed after it was locked (locked %s, now %s): restore it; a deliberate change needs the "
                      "researcher to re-confirm the contract (rc_exp_lock_eval after the decision)" % (xid, ev["sha"], cur),
                      field_name="evaluation", expected="unchanged evaluation code")
    return {"locked": True, "sha": cur, "path": eval_rel(spec)}


def eval_intact(ws: Any, xid: str) -> bool:
    spec = spec_of(ws, xid)
    sha = (spec.evaluation or {}).get("sha")
    return not sha or code_hash(eval_dir(ws, xid, spec)) == sha


# ── fair tuning ───────────────────────────────────────────────────────────
def methods_of(spec: ExperimentSpec) -> list[str]:
    return [str(b.get("name")) for b in spec.baselines if b.get("name")]


def tuning_check(spec: ExperimentSpec) -> dict:
    """{ok, message, fixes, table}: every compared method has a tuning budget; budgets are equal unless excepted."""
    rows = [t for t in spec.tuning or [] if isinstance(t, dict)]
    fixes: list[str] = []
    if not rows:
        return {"ok": False, "message": "契约没有写各方法的调参预算", "table": [],
                "fixes": ["在契约中写 tuning=[{method, trials, space, config_source}]：被测方法与每个基线各一条，试验次数相同"]}
    names = {str(t.get("method") or "") for t in rows}
    missing = [m for m in methods_of(spec) if m not in names]
    if missing:
        fixes.append("补充基线的调参预算：%s" % "、".join(missing))
    if len(names - set(methods_of(spec))) == 0:
        fixes.append("补充被测方法自己的调参预算")
    for t in rows:
        no_tuning = t.get("trials") == 0 and "space" in t
        if (not no_tuning and not str(t.get("space") or "").strip()) or not str(t.get("config_source") or "").strip():
            fixes.append("%s 缺少搜索空间（space）或配置来源（config_source）" % (t.get("method") or "?"))
    trials = {str(t.get("method")): int(t.get("trials") or 0) for t in rows}
    unequal = len(set(trials.values())) > 1
    exc = spec.tuning_exception or {}
    table = [{"method": str(t.get("method")), "trials": int(t.get("trials") or 0), "space": t.get("space", ""), "config_source": t.get("config_source", "")}
             for t in rows]
    if unequal and not exc.get("decision"):
        fixes.append("调参预算不对等（%s）：改为相同的试验次数，或开决策卡请研究者说明理由，研究者同意后 rc_exp_tuning_exception 记录该决定"
                     % "、".join("%s=%d" % kv for kv in trials.items()))
    ok = not fixes
    msg = ("调参预算对等（每个方法 %d 次）" % next(iter(trials.values())) if not unequal else
           "调参预算不对等，研究者已在 %s 说明理由" % exc.get("decision")) if ok else "调参预算未通过：%s" % fixes[0]
    return {"ok": ok, "message": msg, "fixes": fixes, "table": table, "unequal": unequal, "exception": exc or None}


def set_tuning_exception(ws: Any, xid: str, decision_id: str, by: Optional[dict] = None) -> dict:
    """Attach the researcher's decision that accepts unequal tuning budgets."""
    from ..memory import Memory
    try:
        dec = Memory(ws).get(decision_id)
    except RCError:
        raise RCError(INPUT, "unknown decision %s" % decision_id, field_name="decision_id", example="DEC-0003") from None
    if dec.get("status") != "active":
        raise RCError(INPUT, "decision %s is %s" % (decision_id, dec.get("status")), field_name="decision_id")
    spec = spec_of(ws, xid)
    spec.tuning_exception = {"decision": decision_id, "reason": dec.get("reason") or dec.get("chosen", ""), "at": now_iso()}
    ws.put(spec, by=by)
    from .registry import mirror
    mirror(ws, xid)
    ledger(ws, xid, "tuning_exception", decision=decision_id)
    return {"experiment": xid, "tuning_exception": spec.tuning_exception, "check": tuning_check(spec)}
