"""I3 novelty check (design v0.2 §5.4.6): for each idea, queries from its mechanism, the nearest works in
the topic corpus and in the literature APIs (k = 5 by default), their method text, and a contrast table
per dimension (problem, mechanism, data, evaluation, conclusion) with quotes. The program checks every
quote against the neighbour's text, links each novelty claim to its contrast entries, and kills an idea
only when a "done before" verdict rests on at least one verified quote; otherwise it is kept for review."""
from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import BaseModel, Field

from .. import papers_bridge
from ..resilience import FATAL, RCError
from ..retrieval import Retriever
from ..schemas import Idea, Passage, Source, now_iso
from ..survey.common import quote_in
from ..textutil import clamp
from .common import active_ideas, idea_rel, jaccard, toks

DIMS = ("problem", "mechanism", "data", "evaluation", "conclusion")
METHOD_SEC = ("method", "approach", "model", "framework", "algorithm", "方法")


class Queries(BaseModel):
    queries: list[str] = Field(default_factory=list)


class Row(BaseModel):
    dim: Literal["problem", "mechanism", "data", "evaluation", "conclusion"]
    ours: str = ""
    theirs: str = ""
    quote: str = ""


class NeighbourOut(BaseModel):
    ref: str
    rows: list[Row] = Field(default_factory=list)


class ClaimOut(BaseModel):
    claim: str
    neighbours: list[str] = Field(default_factory=list)
    status: Literal["novel", "incremental", "done"] = "incremental"
    why: str = ""


class ContrastOut(BaseModel):
    neighbours: list[NeighbourOut] = Field(default_factory=list)
    claims: list[ClaimOut] = Field(default_factory=list)
    verdict: Literal["novel", "incremental", "done"] = "incremental"
    reason: str = ""


Q_PROMPT = """从研究想法的机制中提取 2–3 条英文检索式，用来查找做法最接近的已有工作（最近邻）。
只输出 JSON：{"queries":["…"]}"""

C_PROMPT = """把研究想法与每篇最近邻工作逐维度对照：problem（问题）、mechanism（机制）、data（数据）、evaluation（评价）、conclusion（结论）。
每格写 ours（本想法）、theirs（该工作），quote 摘自该工作给出文本的原句（逐字）。
再逐条判断想法的新颖点：novel（在检索到的工作中未见：只说明检索范围内没有找到，不判断是否首创，首创由研究者判断）、incremental（有接近工作，差异是增量）、done（检索到的工作已经做过）；neighbours 写依据的工作 ref。
整体 verdict 取三档之一，reason 一句话。
只输出 JSON：{"neighbours":[{"ref":"N1","rows":[{"dim":"mechanism","ours":"…","theirs":"…","quote":"…"}]}],
"claims":[{"claim":"…","neighbours":["N1"],"status":"incremental","why":"…"}],"verdict":"incremental","reason":"…"}"""


def _method_text(ws: Any, pid: str, limit: int = 2400) -> str:
    src = ws.get(pid)
    ps = [p for p in ws.query("passage", pid=pid) if isinstance(p, Passage)]
    meth = [p.text for p in ps if any(k in (p.section or "").lower() for k in METHOD_SEC)]
    body = " ".join(meth[:4]) or " ".join(p.text for p in ps[:3])
    return clamp(((getattr(src, "abstract", "") or "") + "\n" + body).strip(), limit)


def _idea_text(idea: Idea) -> str:
    p = idea.plan
    m = p.get("mechanism") or {}
    me = p.get("minimal_experiment") or {}
    return "\n".join([idea.title, p.get("insight", ""), "机制：%s → %s → %s" % ((m.get("failure") or {}).get("text", ""), m.get("change", ""), m.get("observable", "")),
                      "数据：%s；指标：%s；基线：%s" % (me.get("data", ""), me.get("metrics", []), me.get("baselines", [])),
                      "新颖点：%s" % "；".join(p.get("novelty_claims", []))])


async def neighbours(ctx: Any, idea: Idea, k: int) -> tuple[list[dict], list[str], dict]:
    """Nearest works by several routes (C6b): keywords over the topic corpus and the literature APIs, the
    references and citations of the closest works (citation neighbours), and semantic neighbours when an
    embedding model is configured. Returns the neighbours, the queries and the search scope."""
    ws, llm = ctx.ws, ctx.llm
    text = _idea_text(idea)
    queries: list[str] = []
    try:
        q = await llm.chat_json("worker", [{"role": "system", "content": Q_PROMPT}, {"role": "user", "content": clamp(text, 2000)}], Queries,
                                max_tokens=300, prompt_id="novelty_queries@1")
        queries = [x for x in q.queries if x.strip()][:3]
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
    queries = queries or [" ".join(sorted(toks(idea.title + " " + idea.plan.get("insight", "")))[:8])]
    cands: dict[str, dict] = {}
    routes: dict[str, int] = {"corpus_keywords": 0, "api_keywords": 0, "citation_neighbours": 0, "semantic": 0}
    errors: list[str] = []

    def add_corpus(pid: str, route: str) -> None:
        src = ws.get(pid) if pid else None
        if not isinstance(src, Source):
            return
        if pid in cands:
            if route not in cands[pid]["routes"]:
                cands[pid]["routes"].append(route)
            return
        cands[pid] = {"pid": pid, "title": src.title, "year": src.year, "origin": "corpus", "routes": [route], "text": _method_text(ws, pid)}
        routes[route] += 1

    def add_external(p: dict, route: str) -> None:
        ext = str(p.get("doi") or p.get("arxiv_id") or p.get("openalex_id") or p.get("id") or "")
        title = p.get("title", "")
        if not title:
            return
        same = next((c for c in cands.values() if jaccard(toks(title), toks(c["title"])) >= 0.8), None)
        if same is not None:
            if route not in same["routes"]:
                same["routes"].append(route)
            return
        cands["ext:" + (ext or title[:60])] = {"external_id": ext, "title": title, "year": p.get("year"), "origin": "external", "routes": [route],
                                                "text": clamp(p.get("abstract") or "", 1500)}
        routes[route] += 1

    rt = Retriever(ws)
    for qy in queries + [idea.title]:
        for oid, _ in rt.bm25(qy, k=12, types=["source", "passage", "card"]):
            obj = ws.get(oid)
            add_corpus(oid if isinstance(obj, Source) else getattr(obj, "pid", ""), "corpus_keywords")
    for qy in queries:
        try:
            res = await papers_bridge.search(qy, limit=5)
        except Exception as exc:  # noqa: BLE001  (offline: corpus neighbours only)
            errors.append("api_keywords: %s" % str(exc)[:120])
            continue
        for p in (res.get("results") or res.get("papers") or [])[:5]:
            add_external(p, "api_keywords")
    # semantic neighbours (embedding model configured)
    if "embed" in getattr(llm, "roles", {}):
        try:
            for oid, _ in await rt.vector(text, k=12, types=["source", "passage", "card"]):
                obj = ws.get(oid)
                add_corpus(oid if isinstance(obj, Source) else getattr(obj, "pid", ""), "semantic")
        except Exception as exc:  # noqa: BLE001
            errors.append("semantic: %s" % str(exc)[:120])
    # citation neighbours of the closest works found so far: corpus citations, then the APIs
    it = toks(text)
    top = sorted(cands.values(), key=lambda c: -jaccard(it, toks(c["title"] + " " + c["text"])))[:2]
    for c in top:
        if c.get("pid"):
            for nb in set(ws.index.neighbors(c["pid"], "cites")) | set(ws.index.neighbors(c["pid"], "cites", direction="in")):
                add_corpus(nb, "citation_neighbours")
        rid = c.get("external_id") or ""
        if not rid and c.get("pid"):
            from ..survey.common import external_id
            rid = external_id(ws.get(c["pid"]))
        if not rid:
            continue
        rid = rid if ":" in rid else ("doi:%s" % rid if rid.startswith("10.") else rid)
        for fn in (papers_bridge.references, papers_bridge.citations):
            try:
                res = await fn(rid, source="openalex", limit=10)
            except Exception as exc:  # noqa: BLE001
                errors.append("citation_neighbours: %s" % str(exc)[:120])
                continue
            for p in (res.get("results") or res.get("references") or res.get("citations") or [])[:10]:
                paper = p.get("paper", p) if isinstance(p, dict) else None
                if isinstance(paper, dict):
                    add_external(paper, "citation_neighbours")
    ranked = sorted(cands.values(), key=lambda c: -jaccard(it, toks(c["title"] + " " + c["text"])))
    near = [c for c in ranked if c["text"].strip()][:k]
    scope = {"at": now_iso(), "queries": queries, "routes": routes, "semantic": "embed" in getattr(llm, "roles", {}),
             "papers_seen": len(cands), "compared": len(near), "errors": errors[:6],
             "text": "检索途径：课题语料关键词 %d 篇、学术 API 关键词 %d 篇、引用邻居 %d 篇、语义近邻 %s；共见到 %d 篇，逐项对照最相近的 %d 篇" % (
                 routes["corpus_keywords"], routes["api_keywords"], routes["citation_neighbours"],
                 "%d 篇" % routes["semantic"] if "embed" in getattr(llm, "roles", {}) else "未配置向量模型", len(cands), len(near))}
    return near, queries, scope


async def contrast_idea(ctx: Any, idea: Idea, k: int) -> dict:
    llm = ctx.llm
    near, queries, scope = await neighbours(ctx, idea, k)
    refs = {"N%d" % (i + 1): n for i, n in enumerate(near)}
    out = ContrastOut()
    if near:
        body = "[研究想法]\n%s\n\n[最近邻工作]\n%s" % (_idea_text(idea), "\n\n".join(
            "%s | %s（%s）\n%s" % (r, n["title"], n.get("year") or "", n["text"]) for r, n in refs.items()))
        try:
            out = await llm.chat_json("critic", [{"role": "system", "content": C_PROMPT}, {"role": "user", "content": body}], ContrastOut,
                                      max_tokens=3500, prompt_id="novelty_contrast@1")
        except RCError as exc:
            if exc.error_class == FATAL:
                raise
            out = ContrastOut(reason="对照输出无法解析")
    rows_by: dict[str, list[dict]] = {}
    for nb in out.neighbours:
        n = refs.get(nb.ref)
        if n is None:
            continue
        rows_by[nb.ref] = [{**r.model_dump(), "quote_ok": quote_in(r.quote, n["text"], n["title"])} for r in nb.rows]
    table = [{"ref": r, **{k: v for k, v in n.items() if k != "text"}, "rows": rows_by.get(r, [])} for r, n in refs.items()]
    claims = []
    for c in out.claims:
        backed = [r for r in c.neighbours if any(x["quote_ok"] for x in rows_by.get(r, []))]
        claims.append({**c.model_dump(), "neighbours": [r for r in c.neighbours if r in refs], "backed_by": backed,
                       "status": c.status if (c.status != "done" or backed) else "needs_check"})
    for claim in idea.plan.get("novelty_claims", []):
        if not any(jaccard(toks(claim), toks(c["claim"])) >= 0.5 or claim in c["claim"] for c in claims):
            claims.append({"claim": claim, "neighbours": [], "backed_by": [], "status": "unchecked", "why": "对照中没有这条新颖点"})
    done_backed = [c for c in claims if c["status"] == "done"]
    verdict = out.verdict
    if verdict == "done" and not done_backed and not any(x["quote_ok"] for rows in rows_by.values() for x in rows):
        verdict = "needs_check"          # a kill must rest on a verified quote
    if done_backed:
        verdict = "done"
    return {"at": now_iso(), "idea": idea.id, "queries": queries, "scope": scope, "neighbours": table, "claims": claims, "verdict": verdict, "reason": out.reason,
            "quotes": {"total": sum(len(v) for v in rows_by.values()), "verified": sum(1 for v in rows_by.values() for x in v if x["quote_ok"])}}


async def run_novelty(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for the novelty check (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    k = int(args.get("k") or 5)
    ideas = [i for i in active_ideas(ws) if not args.get("ideas") or i.id in args["ideas"]]
    sem = asyncio.Semaphore(int(args.get("concurrency") or 2))
    killed, n = [], 0

    async def one(idea: Idea) -> None:
        nonlocal n
        async with sem:
            ctx.check_cancel()
            res = await contrast_idea(ctx, idea, k)
            ws.write_json(idea_rel(idea.id, "contrast.json"), res)
            idea.plan["novelty"] = {"verdict": res["verdict"], "claims": [{"claim": c["claim"], "status": c["status"], "neighbours": c["neighbours"]} for c in res["claims"]],
                                    "scope": res["scope"]["text"]}
            if res["verdict"] == "done":
                idea.status = "killed"
                ref = next((c["backed_by"][0] for c in res["claims"] if c["status"] == "done" and c["backed_by"]), "")
                nb = next((x for x in res["neighbours"] if x["ref"] == ref), {})
                idea.kill_reason = clamp("已有人做过：%s%s" % (nb.get("title", ""), "（%s）" % res["reason"] if res["reason"] else ""), 300)
                killed.append(idea.id)
            ws.put(idea, by=ctx.by())
            n += 1
            ctx.progress("新颖性对照 %d/%d" % (n, len(ideas)))

    await asyncio.gather(*(one(i) for i in ideas))
    return {"summary": "新颖性对照 %d 个想法；淘汰（已有人做）%d：%s" % (len(ideas), len(killed), "、".join(killed) or "无"),
            "outputs": [i.id for i in ideas]}
