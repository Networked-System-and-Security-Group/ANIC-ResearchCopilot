"""I4 review (design v0.2 §5.4.5): program cross-part checks plus a critic; every issue must name a plan
field it can be fixed in (unmapped issues are recorded, not acted on). High and medium issues get one
targeted rewrite of that field per round; program issues count as resolved when the re-check no longer
finds them, critic issues when their field was rewritten (the next round's critic sees the new text)."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..resilience import FATAL, RCError
from ..schemas import Idea, now_iso
from ..textutil import clamp
from .common import PLAN_FIELDS, RESULT_WORDS, active_ideas, check_plan, context_lines, fix_field, idea_rel, plan_text, toks


class Issue(BaseModel):
    field: str
    issue: str
    severity: Literal["high", "medium", "low"] = "medium"


class ReviewOut(BaseModel):
    issues: list[Issue] = Field(default_factory=list)


PROMPT = """你是严格的研究想法评审。做跨部分检查：技术路线是否回应研究问题；主指标能否判定贡献；最小实验能否排除对立解释；
资源是否足以执行；是否混用不可比的方法或数字；新颖性声明是否超出对照证据；观察或预期是否被写成已获得的结果。
每条意见必须指向蓝图中一个可改写的字段（%s），给出 severity（high 会推翻想法 / medium / low）。没有问题就输出空列表。
只输出 JSON：{"issues":[{"field":"minimal_experiment","issue":"…","severity":"high"}]}"""


def cross_checks(ws: Any, idea: Idea) -> list[dict]:
    """Program cross-part checks (beyond the structure check)."""
    p = idea.plan
    out = [{"field": x["field"], "issue": x["problem"], "severity": x["severity"], "source": "program"} for x in check_plan(ws, p)]
    me = p.get("minimal_experiment") or {}
    hyps = p.get("hypotheses") or []
    metrics = [m for m in me.get("metrics", []) if str(m).strip()]
    if metrics and hyps:
        text = " ".join("%s %s" % (h.get("prediction", ""), h.get("falsify", "")) for h in hyps).lower()
        if not any(str(m).lower() in text for m in metrics):
            out.append({"field": "hypotheses", "issue": "主指标（%s）没有出现在假设的预测或证伪判据中，无法据此判定贡献" % "、".join(map(str, metrics[:3])),
                        "severity": "medium", "source": "program"})
    controls = [r.get("control", "") for h in hyps for r in h.get("rivals", []) if r.get("control")]
    base = toks(" ".join(map(str, me.get("baselines", []))) + " " + me.get("data", ""))
    if controls and base and not any(toks(c) & base for c in controls):
        out.append({"field": "minimal_experiment", "issue": "最小实验的基线里没有对立对照（%s），无法排除对立解释" % clamp("；".join(controls), 120),
                    "severity": "medium", "source": "program"})
    nov = (p.get("novelty") or {}).get("claims", [])
    over = [c["claim"] for c in nov if c.get("status") in ("done", "unchecked", "needs_check")]
    if over:
        out.append({"field": "novelty_claims", "issue": "新颖性声明超出对照证据：%s" % clamp("；".join(over), 200),
                    "severity": "high" if any(c.get("status") == "done" for c in nov) else "medium", "source": "program"})
    for h in hyps:
        if RESULT_WORDS.search(h.get("prediction", "")):
            out.append({"field": "hypotheses", "issue": "预测写成了已获得的结果", "severity": "medium", "source": "program"})
            break
    return out


def _key(x: dict) -> str:
    return "%s|%s" % (x["field"], re.sub(r"\s+", "", x["issue"])[:60])


async def review_idea(ctx: Any, idea: Idea, pack: dict, rounds: int) -> dict:
    ws, llm = ctx.ws, ctx.llm
    prev = ws.read_json(idea_rel(idea.id, "review.json"), {}) or {}
    issues: list[dict] = prev.get("issues", [])
    start = int(prev.get("rounds", 0))
    material = context_lines(ws, {"gaps": [g for g in pack.get("gaps", []) if g["id"] in idea.source_gaps] or pack.get("gaps", [])[:6],
                                  "cards": pack.get("cards", [])[:8]})
    rewrites: list[dict] = prev.get("rewrites", [])
    last = start
    for rnd in range(start + 1, start + rounds + 1):
        last = rnd
        found = cross_checks(ws, idea)
        try:
            crit = await llm.chat_json("critic", [{"role": "system", "content": PROMPT % "、".join(PLAN_FIELDS)},
                                                  {"role": "user", "content": plan_text(idea.plan)}], ReviewOut, max_tokens=1500, prompt_id="idea_review@1")
            found += [{**i.model_dump(), "source": "critic"} for i in crit.issues]
        except RCError as exc:
            if exc.error_class == FATAL:
                raise
        known = {_key(x): x for x in issues}
        new = []
        for x in found:
            x = {**x, "mapped": x["field"] in PLAN_FIELDS, "round": rnd, "resolved": False}
            if _key(x) in known and not known[_key(x)]["resolved"]:
                continue
            new.append(x)
        issues += new
        open_ = [x for x in issues if not x["resolved"] and x["mapped"] and x["severity"] in ("high", "medium")]
        if not open_:
            break
        changed: list[str] = []
        for field in dict.fromkeys(x["field"] for x in open_):
            value = await fix_field(llm, idea.plan, field, [x["issue"] for x in open_ if x["field"] == field], material, prompt_id="idea_review_fix@1")
            if value is not None and value != idea.plan.get(field):
                idea.plan[field] = value
                changed.append(field)
        rewrites.append({"round": rnd, "fields": changed})
        if changed:
            idea.plan["check"] = {"ok": not [p for p in check_plan(ws, idea.plan) if p["severity"] == "high"], "problems": check_plan(ws, idea.plan), "at": now_iso()}
        still = {_key(x) for x in cross_checks(ws, idea)}
        for x in open_:
            if x["source"] == "program":
                x["resolved"] = _key(x) not in still
            else:
                x["resolved"] = x["field"] in changed
    unresolved_high = [x for x in issues if x["severity"] == "high" and not x["resolved"]]
    if not unresolved_high and idea.status == "draft":
        idea.status = "reviewed"
    ws.put(idea, by=ctx.by())
    ws.write_json(idea_rel(idea.id, "plan.json"), idea.plan)
    review = {"at": now_iso(), "idea": idea.id, "rounds": last, "issues": issues,
              "rewrites": rewrites, "unresolved_high": len(unresolved_high)}
    ws.write_json(idea_rel(idea.id, "review.json"), review)
    return review


async def run_review(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for the idea review (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    pack = ws.read_json("ideas/context.json", {}) or {}
    rounds = max(1, min(2, int(args.get("rounds") or 2)))
    ideas = [i for i in active_ideas(ws) if not args.get("ideas") or i.id in args["ideas"]]
    out = []
    for n, idea in enumerate(ideas, 1):
        ctx.check_cancel()
        ctx.progress("评审 %d/%d：%s" % (n, len(ideas), clamp(idea.title, 40)))
        out.append(await review_idea(ctx, idea, pack, rounds))
    high = sum(r["unresolved_high"] for r in out)
    return {"summary": "评审 %d 个想法：意见 %d 条，未解决的高严重度 %d 条" % (len(out), sum(len(r["issues"]) for r in out), high),
            "outputs": [r["idea"] for r in out]}
