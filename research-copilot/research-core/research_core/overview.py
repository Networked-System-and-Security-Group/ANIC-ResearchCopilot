"""Topic overview (overall plan §3.8): one file the overview page and the mode pages read, so the
research loop, pending decisions, memory, trust, outputs and usage are visible outside the chat.

Written to `.rc/overview.json` by `refresh(ws)`, which the MCP servers call after every successful tool
call (throttled) and at the end of every pipeline. Everything here is read from workspace files and the
object index; the page only displays it.

Blocks are filled stage by stage of the implementation plan: S1 loop / decisions / memory / outputs /
usage; S2 trust; S3 the research question card; S4 lineage and core papers; S7 feedback; S8 the results
bundle (`export`: latest bundle, whether the workspace changed since, traceability check).
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Optional

from .buildinfo import build_info
from .memory import Memory
from .schemas import now_iso

OVERVIEW = ".rc/overview.json"
_LAST: dict[str, float] = {}
THROTTLE_S = 1.0

#: Extra blocks contributed by later modules: name -> fn(ws) returning a JSON-able value or None.
CONTRIBUTORS: dict[str, Callable[[Any], Any]] = {}

#: Outputs shown in the overview (label key, workspace file, rc resource kind or "" when only a file).
OUTPUTS: list[tuple[str, str, str, str]] = [
    ("survey", "report/survey.json", "survey", "research"),
    ("outline", "report/outline.json", "outline", "research"),
    ("matrix", "analysis/matrix.json", "matrix", "research"),
    ("conflicts", "analysis/conflicts_view.json", "conflicts", "research"),
    ("protocol", "report/protocol.json", "protocol", "research"),
    ("lineage", "analysis/lineage.json", "lineage", "research"),
    ("core", "analysis/core_papers.json", "core", "research"),
    ("ideas", "ideas/ranking.json", "ideas", "idea"),
    ("map", ".rc/map.json", "map", "idea"),
    ("run_report", "report/run_report.md", "", "research"),
]


def _count(ws: Any, t: str, **where: Any) -> int:
    try:
        return len(ws.query(t, where or None))
    except Exception:  # noqa: BLE001
        return 0


def _objs(ws: Any, t: str) -> list:
    try:
        return ws.query(t)
    except Exception:  # noqa: BLE001
        return []


def _status(started: bool, done: bool, running: bool = False) -> str:
    return "done" if done else "running" if running else "in_progress" if started else "not_started"


def _runs(ws: Any) -> list[dict]:
    d = ws.rc_dir / "runs"
    out = []
    if d.is_dir():
        for p in sorted(d.iterdir()):
            f = p / "state.json"
            if f.exists():
                try:
                    out.append(json.loads(f.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
    return out


def _loop(ws: Any, runs: list[dict]) -> list[dict]:
    active_modes = {r.get("mode") for r in runs if r.get("status") == "active"}
    reqs = _count(ws, "requirement")
    qcards = _objs(ws, "qcard")
    question = {"id": "question", "mode": "chat", "resource": "qcard" if qcards else "",
                "status": _status(bool(qcards) or reqs > 0 or ws.path("brief/brief.md").exists(),
                                  any(getattr(q, "status", "") == "confirmed" for q in qcards), "chat" in active_modes),
                "metrics": {"qcards": len(qcards), "requirements": reqs}}
    included = [r for r in ws.read_jsonl("corpus/screening.jsonl") if r.get("decision") == "include" and r.get("pid")]
    fams = (ws.read_json("analysis/taxonomy.json", {}) or {}).get("families") or []
    lin = ws.read_json("analysis/lineage.json", {}) or {}
    core = ws.read_json("analysis/core_papers.json", {}) or {}
    survey = ws.path("report/survey.json").exists()
    research = {"id": "research", "mode": "research", "resource": "survey" if survey else "",
                "status": _status(bool(included) or _count(ws, "source") > 0, survey, "deep-research" in active_modes or "research" in active_modes),
                "metrics": {"sources": _count(ws, "source"), "included": len(included), "families": len(fams), "gaps": _count(ws, "gap"),
                            "conflicts": _count(ws, "conflict"), "branches": (lin.get("stats") or {}).get("branches", 0),
                            "relations": (lin.get("stats") or {}).get("relations", 0),
                            "core": sum(1 for x in core.get("papers", []) if x.get("state") != "removed"),
                            "core_confirmed": core.get("status") == "confirmed"}}
    ideas = _objs(ws, "idea")
    by: dict[str, int] = {}
    for i in ideas:
        by[getattr(i, "status", "draft")] = by.get(getattr(i, "status", "draft"), 0) + 1
    idea = {"id": "idea", "mode": "idea", "resource": "ideas" if ideas else "",
            "status": _status(bool(ideas), any(s in by for s in ("selected", "testing", "supported", "refuted", "insufficient")), "idea" in active_modes),
            "metrics": {"ideas": len(ideas), "selected": sum(by.get(s, 0) for s in ("selected", "testing", "supported", "refuted", "insufficient")),
                        "killed": by.get("killed", 0)}}
    exps = _objs(ws, "experiment")
    runs_x = _objs(ws, "run")
    exp = {"id": "experiment", "mode": "experiment", "resource": "experiment" if exps else "",
           "target": exps[-1].id if exps else "",
           "status": _status(bool(exps), any(getattr(h, "status", "untested") != "untested" for h in _objs(ws, "hypothesis")),
                             any(getattr(r, "status", "") == "running" for r in runs_x) or "experiment" in active_modes),
           "metrics": {"experiments": len(exps), "runs": len(runs_x), "failed_runs": sum(1 for r in runs_x if getattr(r, "status", "") == "failed")}}
    from .feedback import overview_metrics
    fbm = overview_metrics(ws)
    feedback = {"id": "feedback", "mode": "experiment", "resource": "map", "status": _status(bool(fbm["changes"]), bool(fbm["changes"]) and not fbm["unseen"]),
                "metrics": fbm}
    return [question, research, idea, exp, feedback]


def _pending(runs: list[dict]) -> list[dict]:
    out = []
    for r in runs:
        for c in r.get("checkpoints") or []:
            if c.get("status") == "pending":
                out.append({"id": c["id"], "run_id": r.get("run_id", ""), "mode": r.get("mode", ""), "stage": c.get("stage", ""),
                            "question": c.get("question", ""), "suggestion": c.get("suggestion", ""), "complete": bool(c.get("complete")),
                            "nature": c.get("nature") or [], "created_at": c.get("created_at", "")})
    return out


def _usage(ws: Any) -> Optional[dict]:
    try:
        from .budget import UsageLedger
        s = UsageLedger(ws.rc_dir / "usage.jsonl").summary()
    except Exception:  # noqa: BLE001
        return None
    out = {k: s.get(k) for k in ("calls", "failed", "input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens", "ms", "cache_hit_rate", "cost")}
    # B6: reuse and the comparison with the efficiency baseline (when one was set)
    try:
        from .efficiency import _reuse, compare
        out["reuse"] = _reuse(ws)
        out["baseline"] = compare(ws)
    except Exception:  # noqa: BLE001
        pass
    return out


def build(ws: Any) -> dict:
    runs = _runs(ws)
    active = [r for r in runs if r.get("status") == "active"]
    topic = (ws.read_text("RC.md").splitlines() or [""])[0].lstrip("# ").strip() if ws.path("RC.md").exists() else ""
    out: dict[str, Any] = {
        "at": now_iso(), "workspace": str(ws.root), "topic": topic, "build": build_info(),
        "loop": _loop(ws, runs),
        "runs": [{"run_id": r.get("run_id"), "mode": r.get("mode"), "graph": r.get("graph"), "status": r.get("status"), "level": r.get("level")}
                 for r in runs[-10:]],
        "active_runs": [r.get("run_id") for r in active],
        "pending_decisions": _pending(runs),
        "memory": _memory(ws),
        "outputs": [{"key": k, "path": p, "kind": kind, "mode": mode} for k, p, kind, mode in OUTPUTS if ws.path(p).exists()]
                   + [{"key": "experiment", "path": "experiments/%s/spec.json" % x.id, "kind": "experiment", "mode": "experiment", "id": x.id}
                      for x in _objs(ws, "experiment")]
                   # S8: one entry per novelty contrast and reproduction comparison, and the question card
                   + [{"key": "novelty", "path": "ideas/%s/contrast.json" % i.id, "kind": "novelty", "mode": "idea", "id": i.id}
                      for i in _objs(ws, "idea") if ws.path("ideas/%s/contrast.json" % i.id).exists()]
                   + [{"key": "reproduction", "path": "experiments/%s/reproduction.json" % x.id, "kind": "reproduction", "mode": "experiment", "id": x.id}
                      for x in _objs(ws, "experiment") if ws.path("experiments/%s/reproduction.json" % x.id).exists()]
                   + [{"key": "qcard", "path": "brief/qcards.jsonl", "kind": "qcard", "mode": "chat", "id": q.id} for q in _objs(ws, "qcard")[-1:]],
        "usage": _usage(ws),
        "counts": _safe_counts(ws),
        "trust": _trust(ws), "qcard": _qcard(ws), "lineage": _lineage(ws), "export": _export(ws),
    }
    for name, fn in CONTRIBUTORS.items():
        try:
            out[name] = fn(ws)
        except Exception as exc:  # noqa: BLE001 - one block must not hide the others
            out.setdefault("errors", []).append("%s: %s" % (name, exc))
    return out


def _lineage(ws: Any) -> Optional[dict]:
    """Lineage and core papers (S4): branch and relation counts, core papers by role, coverage estimate."""
    try:
        from .survey import core
        from .survey.relations import lineage_summary
        lin, cp = lineage_summary(ws), core.summary(ws)
    except Exception:  # noqa: BLE001
        return None
    est = (ws.read_json("report/protocol.json", {}) or {}).get("missing_estimate")
    if lin is None and cp is None and not est:
        return None
    return {"lineage": lin, "core": cp, "missing_estimate": est if isinstance(est, dict) else None}


def _export(ws: Any) -> Optional[dict]:
    try:
        from .export import status
        return status(ws)
    except Exception:  # noqa: BLE001
        return None


def _qcard(ws: Any) -> Optional[dict]:
    try:
        from .qcard import overview_block
        return overview_block(ws)
    except Exception:  # noqa: BLE001
        return None


def _trust(ws: Any) -> Optional[dict]:
    """Verification of the latest survey (after R8) or else of the latest checked answer."""
    sv = ws.read_json("report/survey.json", {}) or {}
    ver = sv.get("verification") or {}
    if ver:
        return {"source": "survey", "sentences": ver.get("sentences"), "by_status": ver.get("by_status") or {},
                "downgraded": ver.get("downgraded", 0), "removed": ver.get("removed", 0), "scope": (sv.get("scope") or {}).get("text", "")}
    idx = ws.read_jsonl(".rc/answers/index.jsonl")
    if not idx:
        return None
    rec = ws.read_json(".rc/answers/%s.json" % idx[-1].get("id"), {}) or {}
    summ = rec.get("summary") or {}
    sents = rec.get("sentences") or []
    return {"source": "answer", "answer": rec.get("id"), "sentences": summ.get("sentences"), "by_status": summ.get("by_status") or {},
            "downgraded": sum(1 for x in sents if "strength_over" in (x.get("problems") or [])), "removed": 0,
            "scope": (rec.get("scope") or {}).get("text", "")}


def _memory(ws: Any) -> dict:
    s = Memory(ws).summary(recent=5)
    return {"counts": s["counts"], "recent": s["recent"], "needs_review": s["needs_review"]}


def _safe_counts(ws: Any) -> dict:
    try:
        return ws.index.counts()
    except Exception:  # noqa: BLE001
        return {}


def refresh(ws: Any, force: bool = False) -> Optional[dict]:
    """Rewrite `.rc/overview.json`; at most once per THROTTLE_S per workspace unless forced."""
    key = str(ws.root)
    now = time.monotonic()
    if not force and now - _LAST.get(key, -1e9) < THROTTLE_S:
        return None
    _LAST[key] = now
    try:  # F4: refresh the results bundle when its inputs changed (throttled inside; forced at pipeline ends)
        from .export import maybe_export
        maybe_export(ws, force=force)
    except Exception:  # noqa: BLE001
        pass
    ov = build(ws)
    ws.write_json(OVERVIEW, ov)
    return ov
