"""I1 divergence and shortlist (design v0.2 §5.4.4): six lenses generate seeds in parallel, each tied to
gaps, conflicts or evidence of the context pack; the program drops references that do not exist and
seeds left without a source, removes near duplicates, scores the rest on the rubric, and keeps about
twice the requested number of ideas."""
from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel, Field

from .. import papers_bridge
from ..resilience import FATAL, RCError
from ..schemas import now_iso
from ..textutil import clamp
from .common import context_lines, jaccard, toks, valid_ids

LENSES: dict[str, dict[str, str]] = {
    "gap_filling": {"name": "缺口填补", "how": "针对未测设置与规模缺口提出方案", "use": "gaps"},
    "conflict_explaining": {"name": "冲突解释", "how": "为相反或不一致的结论提出可检验的解释变量", "use": "conflicts"},
    "cross_domain": {"name": "跨域迁移", "how": "把相邻领域的方法迁移到本问题，说明迁移的接口与前提", "use": "external"},
    "assumption_inversion": {"name": "假设反转", "how": "找出领域内普遍默认的前提并反转它", "use": "assumptions"},
    "failure_analysis": {"name": "失败分析", "how": "从论文自述的局限与失败案例出发", "use": "limitations"},
    "complement_combining": {"name": "互补组合", "how": "组合互补的方法，并先检查接口是否兼容（输出能否作为输入、粒度与假设是否一致）", "use": "matrix"},
}
RUBRIC = ("novelty", "soundness", "feasibility", "impact", "falsifiability", "cost")
DUP = 0.6


class SeedOut(BaseModel):
    title: str
    insight: str = ""
    gaps: list[str] = Field(default_factory=list)          # G-… / CF-…
    evidence: list[str] = Field(default_factory=list)      # EV-…
    external: list[str] = Field(default_factory=list)      # ids of adjacent-field papers (cross-domain lens)


class SeedsOut(BaseModel):
    seeds: list[SeedOut] = Field(default_factory=list)


class AdjacentOut(BaseModel):
    queries: list[str] = Field(default_factory=list)


class SeedScore(BaseModel):
    id: str
    scores: dict[str, float] = Field(default_factory=dict)


class ScoresOut(BaseModel):
    items: list[SeedScore] = Field(default_factory=list)


LENS_PROMPT = """你是研究构思者，用“%s”视角提出研究想法种子：%s。
每个种子：title（一句话）、insight（核心洞见，一两句）、gaps（来源缺口或冲突 ID）、evidence（支撑的证据 ID）%s。
只能引用给出的 ID；没有出处的想法不要写。提出 %d 个彼此不同的种子。
只输出 JSON：{"seeds":[{"title":"…","insight":"…","gaps":["G-…"],"evidence":["EV-…"]%s}]}"""

ADJ_PROMPT = """给出 2–3 条英文检索式，用来在相邻领域寻找可迁移到本课题的方法（不要检索本领域本身）。
只输出 JSON：{"queries":["…"]}"""

SCORE_PROMPT = """按评分口径给每个研究想法种子打 1–5 分：novelty（新颖性）、soundness（合理性）、feasibility（可行性）、
impact（影响）、falsifiability（可证伪性）、cost（成本，越低分越高）。
只输出 JSON：{"items":[{"id":"S-…","scores":{"novelty":3,"soundness":3,"feasibility":3,"impact":3,"falsifiability":3,"cost":3}}]}"""


def _material(ws: Any, pack: dict, use: str) -> str:
    if use == "gaps":
        return context_lines(ws, {"gaps": pack.get("gaps", [])})
    if use == "conflicts":
        return context_lines(ws, {"conflicts": pack.get("conflicts", []), "gaps": [g for g in pack.get("gaps", []) if g.get("kind") == "unresolved_conflict"]})
    if use in ("assumptions", "limitations"):
        cards = [{"pid": c["pid"], "title": c.get("title", ""), use: c[use]} for c in pack.get("cards", []) if c.get(use)]
        return context_lines(ws, {"cards": cards, "gaps": pack.get("gaps", [])[:10]})
    if use == "matrix":
        cols = "\n".join("矩阵列 %s：%s / %s（%d 种方法）" % (c["id"], c["dataset"], c["metric"], c["methods"]) for c in pack.get("matrix", [])[:30])
        fams = "\n".join("家族 %s：%s" % (f["name"], "、".join(f["papers"][:8])) for f in pack.get("families", []))
        cards = [{"pid": c["pid"], "title": c.get("title", ""), "method": c["method"]} for c in pack.get("cards", []) if c.get("method")]
        return "\n".join([cols, fams, context_lines(ws, {"cards": cards, "gaps": pack.get("gaps", [])[:10]})])
    return context_lines(ws, pack)


async def _adjacent(llm: Any, topic: str) -> tuple[list[dict], list[str]]:
    """Adjacent-field papers for the cross-domain lens (empty when search is unavailable)."""
    try:
        q = await llm.chat_json("planner", [{"role": "system", "content": ADJ_PROMPT}, {"role": "user", "content": topic}], AdjacentOut,
                                max_tokens=300, prompt_id="idea_adjacent@1")
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        return [], []
    found: dict[str, dict] = {}
    for query in q.queries[:3]:
        try:
            res = await papers_bridge.search(query, limit=5)
        except Exception:  # noqa: BLE001  (offline or provider failure: the lens works from the corpus)
            continue
        for p in (res.get("papers") or res.get("results") or [])[:5]:
            pid = str(p.get("doi") or p.get("arxiv_id") or p.get("openalex_id") or p.get("id") or p.get("title", ""))[:120]
            if pid and pid not in found:
                found[pid] = {"id": pid, "title": p.get("title", ""), "year": p.get("year"), "abstract": clamp(p.get("abstract") or "", 400)}
    return list(found.values())[:10], q.queries[:3]


async def run_lenses(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for idea generation (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    pack = ws.read_json("ideas/context.json", None)
    if pack is None:
        raise RCError("input", "ideas/context.json is missing: run idea_context first", field_name="ideas/context.json")
    count = int(args.get("count") or 3)
    per_lens = int(args.get("per_lens") or 3)
    topic = str(args.get("topic") or pack.get("topic") or "；".join(g["description"] for g in pack.get("gaps", [])[:3]))
    lenses = [k for k in (args.get("lenses") or list(LENSES)) if k in LENSES]
    external: list[dict] = []
    adj_queries: list[str] = []
    if "cross_domain" in lenses:
        external, adj_queries = await _adjacent(llm, topic)
    ext_ids = {e["id"] for e in external}

    async def one(key: str) -> list[dict]:
        lens = LENSES[key]
        ctx.check_cancel()
        mat = _material(ws, pack, lens["use"])
        extra_field, extra_json = "", ""
        if key == "cross_domain":
            mat += "\n[相邻领域论文]\n" + "\n".join("%s | %s（%s）| %s" % (e["id"], e["title"], e.get("year") or "", e["abstract"]) for e in external)
            extra_field, extra_json = "、external（借鉴的相邻领域论文 ID）", ',"external":["…"]'
        try:
            out = await llm.chat_json("planner", [{"role": "system", "content": LENS_PROMPT % (lens["name"], lens["how"], extra_field, per_lens, extra_json)},
                                                  {"role": "user", "content": "[课题]%s\n[材料]\n%s" % (topic, clamp(mat, 9000))}],
                                      SeedsOut, max_tokens=2000, temperature=0.7, prompt_id="idea_lens_%s@1" % key)
        except RCError as exc:
            if exc.error_class == FATAL:
                raise
            return []
        return [{"lens": key, **s.model_dump()} for s in out.seeds]

    ctx.progress("六视角发散")
    raw = [s for group in await asyncio.gather(*(one(k) for k in lenses)) for s in group]
    seeds: list[dict] = []
    from ..trust import basis_evidence, basis_sources
    for s in raw:
        # D1: only gaps / conflicts / evidence verified in the full text count as a source basis
        s["gaps"], bad_g = basis_sources(ws, valid_ids(ws, s.get("gaps", []), ("G-", "CF-")))
        s["evidence"], bad_e = basis_evidence(ws, valid_ids(ws, s.get("evidence", []), ("EV-",)))
        if bad_g or bad_e:
            s["not_basis"] = bad_g + bad_e
        s["external"] = [x for x in s.get("external", []) if x in ext_ids]
        s["title"], s["insight"] = clamp(s.get("title", "").strip(), 200), clamp(s.get("insight", "").strip(), 600)
        if not s["title"]:
            continue
        s["id"] = "S-%03d" % (len(seeds) + 1)
        s["sourced"] = bool(s["gaps"] or s["evidence"])
        seeds.append(s)
    # semantic de-duplication
    kept: list[dict] = []
    for s in seeds:
        t = toks(s["title"] + " " + s["insight"])
        dup = next((k for k in kept if jaccard(t, k["_t"]) >= DUP), None)
        if dup is not None:
            s["dup_of"] = dup["id"]
            dup["lenses"] = sorted(set(dup.get("lenses", [dup["lens"]])) | {s["lens"]})
            continue
        s["_t"] = t
        kept.append(s)
    cands = [s for s in kept if s["sourced"]]
    # rubric scores
    scores: dict[str, float] = {}
    if cands:
        ctx.progress("初筛打分 %d 个种子" % len(cands))
        try:
            sc = await llm.chat_json("worker", [{"role": "system", "content": SCORE_PROMPT},
                                                {"role": "user", "content": "\n".join("%s | %s | %s" % (s["id"], s["title"], s["insight"]) for s in cands)}],
                                     ScoresOut, max_tokens=2000, prompt_id="idea_seed_score@1")
            for it in sc.items:
                vals = [float(it.scores.get(k, 0) or 0) for k in RUBRIC]
                if any(vals):
                    scores[it.id] = round(sum(min(5.0, max(0.0, v)) for v in vals) / len(RUBRIC), 3)
        except RCError as exc:
            if exc.error_class == FATAL:
                raise
    for s in cands:
        # unscored seeds fall back to how well they are sourced
        s["score"] = scores.get(s["id"], round(min(5.0, 1.0 + len(s["gaps"]) + 0.5 * len(s["evidence"])), 3))
        s["lenses"] = s.get("lenses", [s["lens"]])
    shortlist = [s["id"] for s in sorted(cands, key=lambda s: (-s["score"], s["id"]))[: 2 * count]]
    for s in seeds:
        s.pop("_t", None)
        s["shortlisted"] = s["id"] in shortlist
    ws.write_jsonl("ideas/seeds.jsonl", seeds)
    ws.write_json("ideas/shortlist.json", {"at": now_iso(), "count": count, "shortlist": shortlist, "external": external, "adjacent_queries": adj_queries,
                                           "by_lens": {k: sum(1 for s in seeds if s["lens"] == k) for k in lenses}})
    return {"summary": "发散：%d 个视角产出 %d 个种子，去重后 %d，有出处 %d，入围 %d" % (len(lenses), len(seeds), len(kept), len(cands), len(shortlist)),
            "outputs": shortlist, "file": "ideas/seeds.jsonl"}
