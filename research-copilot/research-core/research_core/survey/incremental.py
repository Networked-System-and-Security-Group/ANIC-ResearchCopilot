"""Incremental re-run (design v0.2 §5.5.2, §4.1): papers that joined the corpus after the synthesis —
newly included by screening, or added by hand with args.pids — get cards and evidence; the synthesis is
redone with the existing cards reused; the report says what changed (new families, matrix columns,
conflicts, gaps) and which survey sections to rewrite (`write` with args.sections)."""
from __future__ import annotations

from typing import Any

from ..resilience import FATAL, INPUT, RCError
from ..schemas import Card, Gap, Source, now_iso
from ..research_map import included_pids, synthesized_pids
from .extract import run_extract
from .synthesize import run_synthesize


def _snapshot(ws: Any) -> dict:
    tax = ws.read_json("analysis/taxonomy.json", {}) or {}
    mx = ws.read_json("analysis/matrix.json", {}) or {}
    cv = ws.read_json("analysis/conflicts_view.json", {}) or {}
    return {"families": {f["name"]: list(f.get("papers", [])) for f in tax.get("families", [])}, "columns": {c["id"] for c in mx.get("columns", [])},
            "conflicts": {c["id"] for c in cv.get("conflicts", [])}, "gaps": {g.id for g in ws.query("gap") if isinstance(g, Gap)}}


async def run_incremental(ctx: Any, args: dict) -> dict:
    ws = ctx.ws
    if ctx.llm is None:
        raise RCError(FATAL, "no model configured for the incremental re-run (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    rows = ws.read_jsonl("corpus/screening.jsonl")
    have = {r.get("pid") for r in rows if r.get("pid")}
    added = []
    for pid in args.get("pids") or []:
        src = ws.get(pid)
        if not isinstance(src, Source):
            raise RCError(INPUT, "unknown paper %s" % pid, field_name="pids")
        if pid not in have:
            rows.append({"key": "manual:%s" % pid, "title": src.title, "year": src.year, "decision": "include", "score": None, "level": 0,
                         "pid": pid, "reason": "manual", "at": now_iso()})
            added.append(pid)
        else:
            for r in rows:
                if r.get("pid") == pid and r.get("decision") != "include":
                    r["decision"], r["reason"] = "include", "manual"
                    added.append(pid)
    if added:
        ws.write_jsonl("corpus/screening.jsonl", rows)
    syn = synthesized_pids(ws)
    fresh = [p for p in included_pids(ws) if p not in syn]
    if not fresh:
        return {"summary": "没有新论文需要增量重跑", "outputs": []}
    before = _snapshot(ws)
    carded = {c.pid for c in ws.query("card") if isinstance(c, Card)}
    todo = [p for p in fresh if p not in carded]
    steps = []
    if todo:
        ctx.progress("增量抽取 %d 篇" % len(todo))
        steps.append((await run_extract(ctx, {**args, "pids": todo}))["summary"])
    ctx.check_cancel()
    ctx.progress("重做综合")
    steps.append((await run_synthesize(ctx, args))["summary"])
    after = _snapshot(ws)
    grown = sorted(f for f, ps in after["families"].items() if any(p in fresh for p in ps))
    outline = ws.read_json("report/outline.json", {}) or {}
    refresh = [s["id"] for s in outline.get("sections", [])
               if s.get("kind") in ("conflicts", "gaps") or any(f and f in (s.get("heading", "") + " ".join(c.get("text", "") for c in s.get("claims", []))) for f in grown)]
    survey = ws.read_json("report/survey.json", None)
    if survey is not None:
        survey["stale"] = {"at": now_iso(), "new_papers": fresh, "sections": refresh}
        ws.write_json("report/survey.json", survey)
    rep = {"at": now_iso(), "new_papers": fresh, "manual": added, "extracted": todo, "steps": steps,
           "new_families": sorted(set(after["families"]) - set(before["families"])), "grown_families": grown,
           "new_columns": sorted(after["columns"] - before["columns"]), "new_conflicts": sorted(after["conflicts"] - before["conflicts"]),
           "new_gaps": sorted(after["gaps"] - before["gaps"]), "sections_to_rewrite": refresh}
    ws.write_json("analysis/incremental.json", rep)
    return {"summary": "增量重跑：新论文 %d（抽取 %d），新增矩阵列 %d、冲突 %d、缺口 %d；建议重写 %d 节" % (
        len(fresh), len(todo), len(rep["new_columns"]), len(rep["new_conflicts"]), len(rep["new_gaps"]), len(refresh)),
        "outputs": rep["new_gaps"], "file": "analysis/incremental.json"}
