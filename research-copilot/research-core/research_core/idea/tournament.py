"""I5 ranking (design v0.2 §5.4.6): rubric scores give the initial order; a Swiss-system tournament of
pairwise comparisons follows, each pair judged twice with the positions swapped (two disagreeing
judgements count as a tie, cancelling position bias). Output: `ideas/ranking.json` with the order,
points, rubric scores, every match, and the reasons, for the user's choice at the checkpoint."""
from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..resilience import FATAL, RCError
from ..schemas import Idea, now_iso
from ..textutil import clamp
from .common import active_ideas, plan_text

RUBRIC = ("novelty", "soundness", "feasibility", "impact", "falsifiability", "cost")


class Criterion(BaseModel):
    score: float = 0
    reason: str = ""


class RubricOut(BaseModel):
    scores: dict[str, Criterion] = Field(default_factory=dict)


class PairOut(BaseModel):
    winner: Literal["A", "B", "tie"] = "tie"
    reason: str = ""


RUBRIC_PROMPT = """按评分口径给研究想法打 1–10 分并各写一句理由：novelty（新颖性，参考对照结论）、soundness（合理性）、feasibility（可行性）、
impact（影响）、falsifiability（可证伪性）、cost（成本，越低分越高）。
只输出 JSON：{"scores":{"novelty":{"score":7,"reason":"…"},"soundness":{…},"feasibility":{…},"impact":{…},"falsifiability":{…},"cost":{…}}}"""

PAIR_PROMPT = """比较两个研究想法 A 与 B，哪个更值得优先推进（综合新颖性、合理性、可行性、影响、可证伪性与成本）。
只看内容，不看先后顺序与篇幅。只输出 JSON：{"winner":"A|B|tie","reason":"…"}"""


def _brief(idea: Idea) -> str:
    nov = (idea.plan.get("novelty") or {}).get("verdict", "未对照")
    return "%s\n[新颖性对照]%s\n%s" % (idea.title, nov, clamp(plan_text(idea.plan), 2500))


async def rubric(llm: Any, idea: Idea) -> dict:
    try:
        out = await llm.chat_json("critic", [{"role": "system", "content": RUBRIC_PROMPT}, {"role": "user", "content": _brief(idea)}], RubricOut,
                                  max_tokens=800, prompt_id="idea_rubric@1")
        sc = {k: {"score": max(0.0, min(10.0, float(out.scores[k].score))), "reason": out.scores[k].reason} for k in RUBRIC if k in out.scores}
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        sc = {}
    mean = round(sum(v["score"] for v in sc.values()) / len(sc), 3) if sc else 0.0
    return {"criteria": sc, "mean": mean}


async def judge(llm: Any, a: Idea, b: Idea) -> tuple[str, str]:
    try:
        out = await llm.chat_json("critic", [{"role": "system", "content": PAIR_PROMPT},
                                             {"role": "user", "content": "[A]\n%s\n\n[B]\n%s" % (_brief(a), _brief(b))}], PairOut,
                                  max_tokens=400, prompt_id="idea_pair@1")
        return out.winner, out.reason
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        return "tie", "评判输出无法解析"


def swiss_pairs(order: list[str], points: dict[str, float], played: set[frozenset[str]]) -> tuple[list[tuple[str, str]], str | None]:
    """Pair neighbours in the standings, avoiding rematches; the lowest unpaired idea gets a bye."""
    pool = sorted(order, key=lambda i: (-points[i], order.index(i)))
    pairs: list[tuple[str, str]] = []
    bye = None
    if len(pool) % 2:
        bye = pool.pop()
    while pool:
        a = pool.pop(0)
        j = next((k for k, b in enumerate(pool) if frozenset((a, b)) not in played), 0)
        b = pool.pop(j)
        pairs.append((a, b))
    return pairs, bye


async def run_tournament(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for ranking (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    ideas = {i.id: i for i in active_ideas(ws)}
    if not ideas:
        raise RCError("input", "no active ideas to rank", field_name="ideas")
    scores: dict[str, dict] = {}
    for n, (iid, idea) in enumerate(sorted(ideas.items()), 1):
        ctx.check_cancel()
        ctx.progress("评分口径 %d/%d" % (n, len(ideas)))
        scores[iid] = await rubric(llm, idea)
    order = sorted(ideas, key=lambda i: (-scores[i]["mean"], i))
    points = {i: 0.0 for i in order}
    record = {i: {"wins": 0, "ties": 0, "losses": 0, "byes": 0} for i in order}
    matches: list[dict] = []
    played: set[frozenset[str]] = set()
    n_rounds = int(args.get("rounds") or (min(len(order) - 1, math.ceil(math.log2(len(order))) + 1) if len(order) > 1 else 0))
    for rnd in range(1, n_rounds + 1):
        pairs, bye = swiss_pairs(order, points, played)
        if bye is not None:
            points[bye] += 1.0
            record[bye]["byes"] += 1
        for a, b in pairs:
            ctx.check_cancel()
            ctx.progress("锦标赛第 %d 轮：%s vs %s" % (rnd, a, b))
            first, r1 = await judge(llm, ideas[a], ideas[b])      # a in position A
            second, r2 = await judge(llm, ideas[b], ideas[a])     # swapped: b in position A
            w1 = a if first == "A" else b if first == "B" else None
            w2 = b if second == "A" else a if second == "B" else None
            winner = w1 if w1 is not None and w1 == w2 else None
            if winner is None:
                points[a] += 0.5
                points[b] += 0.5
                record[a]["ties"] += 1
                record[b]["ties"] += 1
            else:
                loser = b if winner == a else a
                points[winner] += 1.0
                record[winner]["wins"] += 1
                record[loser]["losses"] += 1
            played.add(frozenset((a, b)))
            matches.append({"round": rnd, "a": a, "b": b, "first": w1 or "tie", "second": w2 or "tie", "result": winner or "tie",
                            "consistent": w1 == w2, "reasons": [r1, r2]})
    final = sorted(order, key=lambda i: (-points[i], -scores[i]["mean"], i))
    table = [{"id": i, "title": ideas[i].title, "points": points[i], "rubric": scores[i], **record[i]} for i in final]
    ranking = {"at": now_iso(), "order": final, "table": table, "matches": matches, "rounds": n_rounds,
               "position_disagreements": sum(1 for m in matches if not m["consistent"])}
    ws.write_json("ideas/ranking.json", ranking)
    for i in final:
        ideas[i].plan["rank"] = {"position": final.index(i) + 1, "points": points[i], "rubric": scores[i]["mean"]}
        ws.put(ideas[i], by=ctx.by())
    return {"summary": "排序 %d 个想法（%d 轮，%d 场，换位不一致 %d 场）：%s" % (len(final), n_rounds, len(matches), ranking["position_disagreements"],
                                                                   " > ".join(final[:5])), "outputs": final, "file": "ideas/ranking.json"}
