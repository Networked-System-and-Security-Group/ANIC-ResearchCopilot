"""R3 two-level screening (design v0.2 §5.2.4 (3)).

Level 1 judges each prefiltered candidate against every requirement from title and abstract (`worker`
role, batches sharing one fixed prefix so gateways can cache it). A "yes" counts only when its quote is
found verbatim in the title or abstract (checked by the program). Level 2 fetches the full text of the
uncertain and most-cited candidates, retrieves the passages closest to each open requirement, and judges
again against those passages. What is still uncertain is not included and goes to a manual-review list.
The number of included papers follows the depth target; partially matching papers fill up by score.

Only paper-level requirements are screening criteria: requirements with `applies_to="report"` (structure,
format, process of the review) cannot be judged from one paper and are left to the outline, writing and
conformity stages. Requirements whose `applies_to` is not set are decided here first (one model call,
else a lexical rule) and the decision is recorded on the requirement. Candidates outside the query
plan's year window are dropped before level 1 (seeds, recall probes, and papers without a year are kept).

`corpus/screening_report.json` counts the verdicts per requirement; a hard requirement that no screened
paper satisfies is listed as suspect, which is what the gate shows when nothing was included."""
from __future__ import annotations

import asyncio
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..papers_bridge import import_external
from ..resilience import FATAL, RCError, classify
from ..retrieval import Retriever
from ..schemas import Requirement, now_iso
from ..textutil import clamp
from .common import (CandidateStore, external_id, in_years, paper_requirements, pinned, quote_in, register_source, requirements, scale,
                     scope_by_rule, year_window)

WEIGHT = {"hard": 2.0, "focus": 1.5, "soft": 1.0}
BATCH = 8


class Judgement(BaseModel):
    rq: str
    verdict: Literal["yes", "no", "unclear"] = "unclear"
    quote: str = ""


class PaperJudgement(BaseModel):
    key: str
    judgements: list[Judgement] = Field(default_factory=list)


class ScreenBatch(BaseModel):
    papers: list[PaperJudgement] = Field(default_factory=list)


class Scope(BaseModel):
    rq: str
    applies_to: Literal["paper", "report"] = "paper"
    reason: str = ""


class ScopeBatch(BaseModel):
    items: list[Scope] = Field(default_factory=list)


SCOPE_SYSTEM = """你在为文献综述的筛选做准备。逐条判断下列需求能否用“单篇论文的内容”来判定。
- paper：论文的主题、问题、方法、任务、数据、场景、年份、论文类型等纳入或排除条件；单篇论文的标题、摘要或正文可以满足或违背它。
- report：对综述报告本身或工作方式的要求，例如报告语言、结构、章节、格式、篇幅、纳入论文的数量、引用与参考文献方式、需要用户确认的环节、使用的工具、流水线或阶段、写作侧重与组织方式；单篇论文无法满足或违背它。
拿不准时选 paper。只输出 JSON：{"items":[{"rq":"RQ-…","applies_to":"paper|report","reason":"一句话"}]}"""


async def resolve_scope(ws: Any, llm: Any, by: dict) -> dict:
    """Decide `applies_to` for requirements that do not have it (one model call, else the lexical rule)
    and record it on each requirement (`applies_to_by`: `screen:model` / `screen:rule`)."""
    open_reqs = [r for r in requirements(ws) if not getattr(r, "applies_to", "")]
    if not open_reqs:
        return {}
    decided: dict[str, tuple[str, str, str]] = {}
    if llm is not None:
        body = "\n".join("- %s（%s）%s｜用户原话：%s" % (r.id, r.kind, r.text, clamp(r.user_quote, 160)) for r in open_reqs)
        try:
            res = await llm.chat_json("worker", [{"role": "system", "content": SCOPE_SYSTEM}, {"role": "user", "content": body}], ScopeBatch,
                                      max_tokens=1500, prompt_id="req_scope@1")
            ids = {r.id for r in open_reqs}
            for it in res.items:
                if it.rq in ids:
                    decided[it.rq] = (it.applies_to, "screen:model", clamp(it.reason, 200))
        except Exception:  # noqa: BLE001 - the rule below decides what the model did not
            pass
    out = []
    for r in open_reqs:
        scope, how, why = decided.get(r.id) or (scope_by_rule(r), "screen:rule", "")
        if r.kind == "exclude":
            scope = "paper"  # an exclusion is always about which papers to keep
        out.append(r.model_copy(update={"applies_to": scope, "applies_to_by": how, "applies_to_reason": why}))
    ws.put_many(out, by=by)
    return {r.id: {"applies_to": r.applies_to, "by": getattr(r, "applies_to_by", "")} for r in out}


SYSTEM = """你在为一篇文献综述筛选论文。逐条判断每篇论文是否满足下列需求。
规则：
- verdict 只能是 yes / no / unclear。只有当给出的文本明确支持时才写 yes；明确违背写 no；信息不足写 unclear。
- 每个 yes 或 no 都要给 quote：从所给文本中逐字摘录的一句或短语（不要改写、不要翻译）。
- “排除”类需求：论文属于被排除的情形时写 yes。
- 只输出 JSON：{"papers":[{"key":"…","judgements":[{"rq":"RQ-…","verdict":"yes|no|unclear","quote":"…"}]}]}

需求：
%s"""


def _req_lines(reqs: list[Requirement]) -> str:
    kinds = {"hard": "硬性", "soft": "软性", "focus": "重点", "exclude": "排除"}
    return "\n".join("- %s（%s）%s" % (r.id, kinds.get(r.kind, r.kind), r.text) for r in reqs)


def effective(j: dict) -> str:
    """A "yes" without a verified quote counts as unclear."""
    v = j.get("verdict", "unclear")
    return "unclear" if v == "yes" and not j.get("quote_ok") else v


def decide(judgements: list[dict], reqs: list[Requirement]) -> tuple[str, float, str]:
    """(decision, score, reason) from checked judgements."""
    by = {j["rq"]: j for j in judgements}
    verdict = {r.id: effective(by[r.id]) if r.id in by else "unclear" for r in reqs}
    for r in reqs:
        if r.kind == "exclude" and verdict[r.id] == "yes":
            return "exclude", 0.0, "命中排除条件 %s" % r.id
        if r.kind == "hard" and verdict[r.id] == "no":
            return "exclude", 0.0, "不满足硬性需求 %s" % r.id
    scored = [r for r in reqs if r.kind != "exclude"]
    total = sum(WEIGHT.get(r.kind, 1.0) for r in scored) or 1.0
    score = round(sum(WEIGHT.get(r.kind, 1.0) for r in scored if verdict[r.id] == "yes") / total, 3)
    hard = [r for r in scored if r.kind == "hard"]
    if hard and all(verdict[r.id] == "yes" for r in hard):
        return "include", score, "硬性需求均有原文依据"
    if not hard and any(verdict[r.id] == "yes" for r in scored):
        return "include", score, "满足 %d 条需求" % sum(1 for r in scored if verdict[r.id] == "yes")
    return "uncertain", score, "信息不足：%s" % "、".join(r.id for r in hard if verdict[r.id] == "unclear")


def _check(raw: list[Judgement], reqs: list[Requirement], texts: list[str], source: str) -> list[dict]:
    ids = {r.id for r in reqs}
    out = []
    for j in raw:
        if j.rq not in ids:
            continue
        ok = quote_in(j.quote, *texts) if j.quote else False
        out.append({"rq": j.rq, "verdict": j.verdict, "quote": clamp(j.quote, 400), "quote_ok": ok, "source": source})
    return out


async def _level1(llm: Any, rows: list[dict], reqs: list[Requirement], ctx: Any) -> dict[str, list[dict]]:
    system = SYSTEM % _req_lines(reqs)
    out: dict[str, list[dict]] = {}
    batches = [rows[i:i + BATCH] for i in range(0, len(rows), BATCH)]
    done = 0

    async def one(batch: list[dict]) -> None:
        nonlocal done
        body = "\n\n".join("[key] %s\n[title] %s\n[abstract] %s" % (r["key"], r["title"], clamp(r.get("abstract") or "（无摘要）", 1500))
                           for r in batch)
        try:
            res = await llm.chat_json("worker", [{"role": "system", "content": system}, {"role": "user", "content": body}], ScreenBatch,
                                      max_tokens=2500, prompt_id="screen_l1@1")
        except RCError as exc:
            if exc.error_class == FATAL:
                raise
            res = ScreenBatch()
        keys = {r["key"]: r for r in batch}
        for p in res.papers:
            r = keys.get(p.key)
            if r is not None:
                out[p.key] = _check(p.judgements, reqs, [r.get("title", ""), r.get("abstract", "")], "abstract")
        done += len(batch)
        ctx.progress("第一级筛选 %d/%d" % (done, len(rows)))

    await asyncio.gather(*(one(b) for b in batches))
    return out


async def _level2(ctx: Any, llm: Any, row: dict, reqs: list[Requirement], previous: list[dict]) -> Optional[list[dict]]:
    ws = ctx.ws
    src = register_source(ws, row, by=ctx.by())
    row["pid"] = src.id
    if src.access != "fulltext":
        rid = external_id(src)
        if not rid:
            return None
        try:
            await import_external(ws, rid, by=ctx.by())
        except Exception as exc:  # noqa: BLE001 - paywalls and dead links are expected
            row["fulltext_error"] = "%s: %s" % (classify(exc), str(exc)[:160])
            return None
        src = ws.get(src.id)
        if src is None or src.access != "fulltext":
            return None
    settled = {j["rq"] for j in previous if effective(j) != "unclear"}
    open_reqs = [r for r in reqs if r.id not in settled] or reqs
    rt = Retriever(ws)
    passages: dict[str, str] = {}
    for r in open_reqs:
        for oid, _ in rt.bm25(r.text, k=3, types=["passage"], pids=[src.id]):
            p = ws.get(oid)
            if p is not None and oid not in passages:
                passages[oid] = getattr(p, "text", "")
    if not passages:
        return None
    # B6: the system prompt lists every requirement (the same for all papers, so the gateway can reuse the
    # cached prefix); the requirements still open for this paper go in the user message
    body = "[只需判定] %s\n[key] %s\n[title] %s\n[全文节选]\n%s" % ("、".join(r.id for r in open_reqs), row["key"], row["title"],
                                                             "\n---\n".join(clamp(t, 1200) for t in list(passages.values())[:10]))
    try:
        res = await llm.chat_json("worker", [{"role": "system", "content": SYSTEM % _req_lines(reqs)}, {"role": "user", "content": body}],
                                  ScreenBatch, max_tokens=1500, prompt_id="screen_l2@1")
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        return None
    got = next((p for p in res.papers if p.key == row["key"]), res.papers[0] if res.papers else None)
    if got is None:
        return None
    fresh = _check(got.judgements, open_reqs, list(passages.values()) + [row.get("title", ""), row.get("abstract", "")], "fulltext")
    merged = {j["rq"]: j for j in previous}
    for j in fresh:
        merged[j["rq"]] = j
    return list(merged.values())


def requirement_stats(rows: list[dict], reqs: list[Requirement]) -> list[dict]:
    """Effective verdict counts per screening requirement over all screened rows."""
    out = []
    for r in reqs:
        c = {"yes": 0, "no": 0, "unclear": 0}
        for x in rows:
            j = next((j for j in x.get("judgements", []) if j.get("rq") == r.id), None)
            v = effective(j) if j is not None else "unclear"
            c[v if v in c else "unclear"] += 1
        out.append({"rq": r.id, "kind": r.kind, "text": clamp(r.text, 120), **c})
    return out


async def run_screen(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for screening (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    if not requirements(ws):
        raise RCError("input", "no requirements; add them with rc_add_requirements first", field_name="requirements")
    ctx.progress("判定需求适用范围")
    scoped = await resolve_scope(ws, llm, ctx.by())
    all_reqs = requirements(ws)
    reqs = paper_requirements(ws)
    if not [r for r in reqs if r.kind != "exclude"]:
        raise RCError("input", "every requirement is marked applies_to=report; at least one must describe which papers to include",
                      field_name="requirements", expected="rc_add_requirements(items=[{id, applies_to: \"paper\"}])")
    paper_ids = {r.id for r in reqs}
    report_only = [r.id for r in all_reqs if r.id not in paper_ids]
    y0, y1 = year_window(ws.read_json("brief/query_plan.json", None), args)
    store = CandidateStore(ws)
    passed = [r for r in store.rows if r.get("prefilter", {}).get("pass")]
    # prefilter recall (C4): semantic rescue when embeddings are configured, then a sampled audit below
    from .coverage import audit_text, sample, semantic_rescue
    dropped = [r for r in store.rows if not (r.get("prefilter") or {}).get("pass") and in_years(r, y0, y1)
               and not (r.get("prefilter") or {}).get("excluded")]
    rescued: list[dict] = []
    semantic_error = ""
    try:
        rescued = await semantic_rescue(llm, (ws.read_json("brief/query_plan.json", {}) or {}).get("facets") or [], passed, dropped)
    except Exception as exc:  # noqa: BLE001 - the semantic pass is optional; the sampled audit still runs
        if isinstance(exc, RCError) and exc.error_class == FATAL:
            raise
        semantic_error = "%s: %s" % (classify(exc), str(exc)[:160])
    if rescued:
        store.save()
        passed += rescued
        dropped = [r for r in dropped if not r["prefilter"].get("pass")]
    pool = [r for r in passed if pinned(r) or in_years(r, y0, y1)]
    year_out = len(passed) - len(pool)
    pool.sort(key=lambda r: (-(1 if r.get("probe") else 0), -r["prefilter"].get("score", 0), -(r.get("citation_count") or 0)))
    pool = pool[:scale(ctx, args, "screen_max")]
    target = scale(ctx, args, "include")
    l1 = await _level1(llm, pool, reqs, ctx)
    rows: list[dict] = []
    for r in pool:
        js = l1.get(r["key"], [])
        decision, score, reason = decide(js, reqs)
        rows.append({"key": r["key"], "title": r["title"], "year": r.get("year"), "decision": decision, "score": score, "level": 1,
                     "judgements": js, "reason": reason, "citation_count": r.get("citation_count"), "_row": r})
    # level 2: uncertain first, then the most cited of the rest of the pool that is still open
    deep = sorted([x for x in rows if x["decision"] == "uncertain"], key=lambda x: (-x["score"], -(x.get("citation_count") or 0)))
    deep = deep[:scale(ctx, args, "deep_read")]
    for i, x in enumerate(deep):
        ctx.check_cancel()
        ctx.progress("第二级精读 %d/%d：%s" % (i + 1, len(deep), clamp(x["title"], 50)))
        js = await _level2(ctx, llm, x["_row"], reqs, x["judgements"])
        x["pid"] = x["_row"].get("pid")
        if js is None:
            x["reason"] += "；全文不可得" if "fulltext_error" in x["_row"] or not x.get("pid") else "；全文中未找到相关段落"
            continue
        x["judgements"], x["level"] = js, 2
        x["decision"], x["score"], x["reason"] = decide(js, reqs)
    # quota: keep the best includes, top up with partial matches
    inc = sorted([x for x in rows if x["decision"] == "include"], key=lambda x: (-x["score"], -(x.get("citation_count") or 0)))
    for x in inc[target:]:
        x["decision"], x["reason"] = "reserve", x["reason"] + "；超出纳入数量，作为备选"
    if len(inc) < target:
        partial = sorted([x for x in rows if x["decision"] == "uncertain" and x["score"] >= 0.5], key=lambda x: -x["score"])
        for x in partial[:target - len(inc)]:
            x["decision"], x["reason"] = "include", "部分符合（符合度 %.2f），按分数补足" % x["score"]
    k = int(args["audit"]) if args.get("audit") is not None else scale(ctx, args, "audit")
    sampled = sample(dropped, k)
    would: list[dict] = []
    if sampled:
        ctx.progress("抽检初筛淘汰的候选 %d 篇" % len(sampled))
        la = await _level1(llm, sampled, reqs, ctx)
        for r in sampled:
            d, sc, why = decide(la.get(r["key"], []), reqs)
            if d == "include":
                would.append({"key": r["key"], "title": r["title"], "score": sc, "reason": "初筛淘汰，抽检判定符合需求：" + why})
    rate = len(would) / len(sampled) if sampled else 0.0
    audit = {"failed": len(dropped) + len(rescued), "semantic_rescued": len(rescued), "remaining": len(dropped), "sampled": len(sampled),
             "would_include": len(would), "rate": round(rate, 3), "estimated_missed": round(rate * len(dropped)), "items": would,
             "method": "语义补回 + 抽样复核" if rescued else "抽样复核", **({"semantic_error": semantic_error} if semantic_error else {})}
    audit["text"] = audit_text(audit)
    manual = [{"key": w["key"], "title": w["title"], "reason": w["reason"]} for w in would]
    for x in rows:
        if x["decision"] == "uncertain":
            x["decision"] = "exclude"
            x["reason"] += "；仍不确定，未纳入，列入待人工判断"
            manual.append({"key": x["key"], "title": x["title"], "reason": x["reason"]})
        if x["decision"] == "include" and not x.get("pid"):
            x["pid"] = register_source(ws, x["_row"], by=ctx.by()).id
    for x in rows:
        x.pop("_row", None)
    ws.write_jsonl("corpus/screening.jsonl", rows)
    ws.write_json("corpus/pending_manual.json", {"at": now_iso(), "items": manual})
    n_inc = sum(1 for x in rows if x["decision"] == "include")
    per_req = requirement_stats(rows, reqs)
    suspect = [r["rq"] for r in per_req if r["kind"] == "hard" and r["yes"] == 0 and rows]
    ws.write_json("corpus/screening_report.json", {
        "at": now_iso(), "criteria": [r.id for r in reqs], "report_only": report_only, "scope_decided": scoped,
        "year_window": [y0, y1], "year_filtered": year_out, "pool": len(pool),
        "counts": {d: sum(1 for x in rows if x["decision"] == d) for d in ("include", "reserve", "exclude")},
        "requirements": per_req, "suspect": suspect, "prefilter_audit": audit,
    })
    from .protocol import build_protocol
    build_protocol(ws)
    extra = "；年份外剔除 %d" % year_out if year_out else ""
    extra += "；%d 条报告类需求未参与筛选" % len(report_only) if report_only else ""
    extra += "；没有论文满足的硬性需求：%s" % "、".join(suspect) if suspect else ""
    extra += "；初筛抽检 %d 篇，%d 篇符合" % (len(sampled), len(would)) if sampled else ""
    return {"summary": "筛选 %d 篇：纳入 %d（目标 %d），精读 %d，待人工判断 %d%s" % (len(rows), n_inc, target, len(deep), len(manual), extra),
            "outputs": [x["pid"] for x in rows if x["decision"] == "include"], "report": "corpus/screening_report.json"}
