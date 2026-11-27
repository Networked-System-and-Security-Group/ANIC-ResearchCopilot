"""I0 context (design v0.2 §5.4.2): load the gaps, open conflicts, comparison matrix, method families and
paper cards into `ideas/context.json`. With fewer than three evidenced gaps the pipeline builds them:
from the included papers when a survey corpus exists (extraction of papers without cards, then
synthesis), otherwise from a quick-depth Deep Research subset on the topic (query plan, retrieval,
screening, extraction, synthesis)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..resilience import FATAL, INPUT, RCError
from ..schemas import Card, Gap, Requirement, now_iso
from ..textutil import clamp
from ..survey.common import included, requirements

MIN_GAPS = 3


class Facet(BaseModel):
    name: str
    queries: list[str] = Field(default_factory=list)


class QuickPlan(BaseModel):
    facets: list[Facet] = Field(default_factory=list)


PLAN_PROMPT = """为研究课题生成快速文献检索计划：2–4 个分面，每个分面 1–3 条英文检索式（同义词展开）。
只输出 JSON：{"facets":[{"name":"…","queries":["…"]}]}"""


def _topic(ctx: Any, args: dict) -> str:
    t = args.get("topic") or ""
    if not t and getattr(ctx, "run_id", ""):
        from ..runtime import RunManager
        try:
            inputs = RunManager(ctx.ws).load(ctx.run_id).get("inputs") or {}
            t = inputs.get("topic") or inputs.get("question") or ""
        except RCError:
            t = ""
    return str(t).strip()


def evidenced_gaps(ws: Any) -> list[Gap]:
    """Gaps that may serve as an idea's source basis (D1): at least one evidence item verified in the
    full text and none unlocated."""
    from ..trust import of
    return [g for g in ws.query("gap") if isinstance(g, Gap) and g.evidence and of(ws, g.id)["basis"]]


async def _bootstrap(ctx: Any, args: dict) -> dict:
    """Build gaps when there are too few: synthesize the included corpus, or a quick Deep Research subset."""
    from ..survey.extract import run_extract
    from ..survey.retrieve import run_retrieve
    from ..survey.screen import run_screen
    from ..survey.synthesize import run_synthesize
    ws, llm = ctx.ws, ctx.llm
    steps: list[str] = []
    if llm is None:
        raise RCError(FATAL, "no model configured to build gaps (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    if not included(ws):
        topic = _topic(ctx, args)
        if not topic:
            raise RCError(INPUT, "fewer than %d evidenced gaps and no survey corpus: pass args.topic (or start the run with inputs.topic) "
                                 "for a quick Deep Research subset, or run Deep Research first" % MIN_GAPS, field_name="topic")
        if ws.read_json("brief/query_plan.json", None) is None:
            ctx.progress("快速检索计划")
            try:
                plan = await llm.chat_json("planner", [{"role": "system", "content": PLAN_PROMPT}, {"role": "user", "content": topic}], QuickPlan,
                                           max_tokens=800, prompt_id="idea_quick_plan@1")
                facets = [f.model_dump() for f in plan.facets if f.queries]
            except RCError as exc:
                if exc.error_class == FATAL:
                    raise
                facets = []
            ws.write_json("brief/query_plan.json", {"facets": facets or [{"name": "topic", "queries": [topic]}], "sources": [], "probes": [],
                                                    "seeds": [], "note": "Idea I0 快速子集"})
        if not requirements(ws):
            ws.put(Requirement(kind="hard", text=topic, user_quote=topic), by=ctx.by())
        quick = {**args, "depth": "quick"}
        for name, fn in (("检索", run_retrieve), ("筛选", run_screen)):
            ctx.check_cancel()
            ctx.progress("快速子集：%s" % name)
            steps.append((await fn(ctx, quick))["summary"])
    pids = [r["pid"] for r in included(ws)]
    # Honor an explicit evidence scope (args.pids / args.scope). Without this the bootstrap
    # extracted and synthesized every included paper, so a caller's scope was silently ignored.
    scope = args.get("pids") or args.get("scope")
    if scope:
        keep = {str(p) for p in scope}
        pids = [p for p in pids if p in keep]
    carded = {c.pid for c in ws.query("card") if isinstance(c, Card)}
    todo = [p for p in pids if p not in carded]
    if todo:
        ctx.check_cancel()
        ctx.progress("抽取 %d 篇未建卡片的论文" % len(todo))
        steps.append((await run_extract(ctx, {**args, "depth": args.get("depth") or "quick", "pids": todo}))["summary"])
    if pids:
        ctx.check_cancel()
        ctx.progress("综合：缺口与冲突")
        steps.append((await run_synthesize(ctx, {**args, "pids": pids}))["summary"])
    return {"steps": steps, "papers": len(pids)}


def build_context(ws: Any) -> dict:
    """The context pack lists only sources that may serve as a basis (D1): gaps and conflicts with
    full-text-verified evidence, and card evidence verified in the full text. The rest is listed under
    `excluded` with its trust state, so the researcher sees why it was left out."""
    from ..trust import basis_evidence, of
    basis = evidenced_gaps(ws)
    keep = {g.id for g in basis}
    gaps = [{"id": g.id, "kind": g.kind, "description": g.description, "evidence": basis_evidence(ws, g.evidence)[0], "confidence": g.confidence}
            for g in sorted(basis, key=lambda g: -g.confidence)]
    excluded = [{"id": g.id, "description": clamp(g.description, 160), **{k: v for k, v in of(ws, g.id).items() if k in ("status", "note")}}
                for g in ws.query("gap") if isinstance(g, Gap) and g.evidence and g.id not in keep]
    view = ws.read_json("analysis/conflicts_view.json", {}) or {}
    conflicts = []
    for c in view.get("conflicts", []):
        if c.get("status") != "open":
            continue
        t = of(ws, c["id"])
        if not t["basis"]:
            excluded.append({"id": c["id"], "description": "冲突", "status": t["status"], "note": t["note"]})
            continue
        key = c.get("key") or {}
        conflicts.append({"id": c["id"], "summary": "%s %s：%s" % (key.get("dataset", ""), key.get("metric", ""), " vs ".join(str(v) for v in c.get("values", [])[:2])),
                          "cause": c.get("cause_label", ""), "evidence": [s["id"] for s in c.get("sides", [])]})
    matrix = ws.read_json("analysis/matrix.json", {}) or {}
    cols = [{"id": c["id"], "dataset": c.get("dataset", ""), "metric": c.get("metric", ""), "methods": c.get("methods", 0)} for c in matrix.get("columns", [])]
    fams = [{"name": f["name"], "papers": f["papers"], "description": f.get("description", "")} for f in (ws.read_json("analysis/taxonomy.json", {}) or {}).get("families", [])]
    pids = {r["pid"] for r in included(ws)}
    cards = []
    for c in ws.query("card"):
        if not isinstance(c, Card) or (pids and c.pid not in pids):
            continue
        src = ws.get(c.pid)
        row: dict[str, Any] = {"pid": c.pid, "title": getattr(src, "title", ""), "year": getattr(src, "year", None)}
        for f in ("problem", "method", "assumptions", "limitations", "datasets", "metrics"):
            v = c.fields.get(f) or {}
            if v.get("text"):
                row[f] = {"text": clamp(v["text"], 400), "evidence": basis_evidence(ws, list(v.get("evidence") or []))[0][:3]}
        cards.append(row)
    return {"at": now_iso(), "gaps": gaps, "conflicts": conflicts, "matrix": cols, "families": fams, "cards": cards, "excluded": excluded,
            "basis_rule": "只有经全文核验的证据可作想法的来源依据；仅摘要的证据只能作背景"}


async def run_context(ctx: Any, args: dict) -> dict:
    ws = ctx.ws
    boot: dict = {}
    if len(evidenced_gaps(ws)) < MIN_GAPS and not args.get("no_bootstrap"):
        boot = await _bootstrap(ctx, args)
    pack = build_context(ws)
    pack["bootstrap"] = boot
    ws.write_json("ideas/context.json", pack)
    return {"summary": "语境：缺口 %d、未解冲突 %d、矩阵 %d 列、卡片 %d%s%s" % (len(pack["gaps"]), len(pack["conflicts"]), len(pack["matrix"]), len(pack["cards"]),
                                                                "；证据未经全文核验而未纳入 %d 项" % len(pack["excluded"]) if pack["excluded"] else "",
                                                                "；补建：%s" % "；".join(boot.get("steps", [])) if boot.get("steps") else ""),
            "outputs": [g["id"] for g in pack["gaps"]], "file": "ideas/context.json"}
