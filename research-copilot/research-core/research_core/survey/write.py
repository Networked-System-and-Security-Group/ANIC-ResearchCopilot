"""R7 writing (design v0.2 §5.2.4 (7)): section-by-section sentence-level JSON writing, program-rendered
citations, guards and repairs, and coverage notes.

Each body section is written from its outline claims and an evidence pool (the claims' evidence plus the
closest evidence of the included papers). Every sentence goes through the program checks; failing
sentences get their bad ids dropped, over-strong wording downgraded, and one targeted re-read for
missing support; what still fails is deleted and logged. The conflict and gap sections are written by
the program from the conflict and gap objects, so their numbers and quotes are exact."""
from __future__ import annotations

import asyncio
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..resilience import FATAL, RCError
from ..retrieval import Retriever
from ..schemas import Evidence, Gap, Requirement, now_iso
from ..textutil import clamp
from ..verify.contract import SentenceClaim, verify_sentences
from ..verify.guards import apply_fixes, guard_report
from ..verify.render import render_markdown
from .common import included, require_json, requirements


class Sent(BaseModel):
    text: str
    evidence: list[str] = Field(default_factory=list)
    kind: Literal["claim", "transition", "definition"] = "claim"


class SectionOut(BaseModel):
    sentences: list[Sent] = Field(default_factory=list)


PROMPT = """写文献综述中的一节。
规则：
- 输出句子列表。每个事实句在 evidence 中列出支撑它的证据 ID（只能用证据清单里的 ID，可多个）；纯过渡句 kind=transition、evidence 为空。
- 数字必须与证据原文一致；只比较同一数据集、同一指标、同一设置下的数字。
- 证据主体是 baseline 或 cited_work 的，不能写成本文方法的结果。
- 单一来源的结论用“报告/表明”，不要用“证明/证实/显著”。
- 不写参考文献编号、不写论文题名列表；语言：%s。
只输出 JSON：{"sentences":[{"text":"…","evidence":["EV-…"],"kind":"claim"}]}"""


def _ev_lines(ws: Any, ids: list[str]) -> list[str]:
    out = []
    for i in ids:
        e = ws.get(i)
        if isinstance(e, Evidence):
            src = ws.get(e.pid)
            out.append("%s | %s（%s） | %s | %s" % (e.id, clamp(getattr(src, "title", ""), 60), getattr(src, "year", "") or "", e.subject, clamp(e.quote, 220)))
    return out


def section_pool(ws: Any, sec: dict, pids: list[str], k: int = 12) -> list[str]:
    ids = [e for c in sec.get("claims", []) for e in c.get("evidence", [])]
    q = sec.get("heading", "") + " " + " ".join(c.get("text", "") for c in sec.get("claims", []))
    for oid, _ in Retriever(ws).bm25(q, k=k, types=["evidence"], pids=pids):
        if oid not in ids:
            ids.append(oid)
    return [i for i in dict.fromkeys(ids) if isinstance(ws.get(i), Evidence)][: k + 8]


async def check_and_fix(ws: Any, sents: list[SentenceClaim], pool: list[str]) -> tuple[list[SentenceClaim], list[dict], list[dict]]:
    """Verify (grounded), fix once with a re-read inside the pool, verify again, drop what still fails."""
    rep = await verify_sentences(ws, sents, tier="grounded")
    rt = Retriever(ws)
    pool_set = set(pool)

    async def reread(s: SentenceClaim) -> Optional[list[str]]:
        hits = [oid for oid, _ in rt.bm25(s.text, k=6, types=["evidence"]) if oid in pool_set and oid not in s.evidence]
        return hits[:2] or None

    fixed, log = await apply_fixes(sents, rep["results"], reread=reread, delete_unsupported=False)
    rep2 = await verify_sentences(ws, fixed, tier="grounded")
    keep, results = [], []
    for s, r in zip(fixed, rep2["results"]):
        if r["status"] == "unsupported":
            log.append({"action": "delete", "reason": ",".join(r["problems"]) or "unsupported", "text": s.text})
            continue
        keep.append(s)
    if keep:
        results = (await verify_sentences(ws, keep, tier="grounded"))["results"]
    return keep, results, log


async def write_body(ctx: Any, sec: dict, pids: list[str], reqs: dict[str, Requirement], lang: str) -> dict:
    ws, llm = ctx.ws, ctx.llm
    pool = section_pool(ws, sec, pids)
    body = "[本节]%s\n[回应的需求]\n%s\n[关键论断]\n%s\n[证据清单]\n%s" % (
        sec.get("heading", ""), "\n".join("- %s" % reqs[r].text for r in sec.get("requirements", []) if r in reqs) or "（无）",
        "\n".join("- %s %s" % (c.get("text", ""), c.get("evidence", [])) for c in sec.get("claims", [])) or "（无）",
        "\n".join(_ev_lines(ws, pool)))
    try:
        out = await llm.chat_json("writer", [{"role": "system", "content": PROMPT % lang}, {"role": "user", "content": body}], SectionOut,
                                  max_tokens=3000, prompt_id="write_section@1")
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        out = SectionOut()
    sents = [SentenceClaim(text=s.text.strip(), evidence=[e for e in s.evidence if e.startswith(("EV-", "CL-"))], kind=s.kind)
             for s in out.sentences if s.text.strip()]
    keep, results, log = await check_and_fix(ws, sents, pool)
    return {**sec, "sentences": [s.__dict__ for s in keep], "results": results, "log": log, "pool": pool}


async def write_conflicts(ws: Any, sec: dict) -> dict:
    view = ws.read_json("analysis/conflicts_view.json", {}) or {}
    sents = []
    for c in view.get("conflicts", [])[:12]:
        sides = c.get("sides", [])
        if len(sides) < 2:
            continue
        a, b = sides[0], sides[1]
        vals = c.get("values") or []
        key = c.get("key", {})
        where = "、".join(x for x in (key.get("dataset", ""), key.get("metric", "")) if x)
        if len(vals) >= 2:
            text = "在%s上，《%s》的数据为 %s，而《%s》的数据为 %s；分歧成因判定为%s。" % (
                where or "同一设置", clamp(a.get("title", ""), 40), vals[0], clamp(b.get("title", ""), 40), vals[1], c.get("cause_label", ""))
        else:
            text = "《%s》与《%s》在%s上的结论不一致，成因判定为%s。" % (clamp(a.get("title", ""), 40), clamp(b.get("title", ""), 40), where or "该问题", c.get("cause_label", ""))
        sents.append(SentenceClaim(text=text, evidence=[a["id"], b["id"]], kind="claim"))
    keep, results, log = await check_and_fix(ws, sents, [s for c in view.get("conflicts", []) for s in [x["id"] for x in c.get("sides", [])]])
    return {**sec, "sentences": [s.__dict__ for s in keep], "results": results, "log": log}


async def write_lineage(ws: Any, sec: dict) -> dict:
    """Technical lineage section: one sentence per typed relation, citing only the relation's evidence."""
    from .relations import lineage_sentences
    rows = lineage_sentences(ws)
    sents = [SentenceClaim(text=r["text"], evidence=r["evidence"], kind="claim") for r in rows]
    keep, results, log = await check_and_fix(ws, sents, [e for r in rows for e in r["evidence"]])
    rel_of = {r["text"]: r["relation"] for r in rows}
    return {**sec, "sentences": [s.__dict__ for s in keep], "relations": [rel_of.get(s.text, "") for s in keep], "results": results, "log": log}


async def write_gaps(ws: Any, sec: dict) -> dict:
    sents = []
    for g in ws.query("gap"):
        if isinstance(g, Gap) and g.evidence:
            sents.append(SentenceClaim(text=g.description.rstrip("。.") + "。", evidence=list(g.evidence[:3]), kind="claim"))
    keep, results, log = await check_and_fix(ws, sents[:15], [e for s in sents for e in s.evidence])
    return {**sec, "sentences": [s.__dict__ for s in keep], "results": results, "log": log}


def render_survey(ws: Any, title: str, sections: list[dict], drop: tuple[str, ...] = ()) -> dict:
    secs = [{"heading": s.get("heading", ""), "level": 2, "sentences": [SentenceClaim(**x) for x in s.get("sentences", [])],
             "results": s.get("results", [])} for s in sections]
    out = render_markdown(ws, secs, drop_status=drop)
    md = ("# %s\n\n" % title if title else "") + out["markdown"]
    return {**out, "markdown": md}


async def run_write(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for writing (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    outline = require_json(ws, "report/outline.json", '{"sections":[{"id":"s1","heading":"…","requirements":["RQ-…"],"claims":[…]}]}')
    pids = [r["pid"] for r in included(ws)]
    reqs = {r.id: r for r in requirements(ws)}
    lang = args.get("language") or "中文"
    only = set(args.get("sections") or [])
    previous = {s["id"]: s for s in (ws.read_json("report/survey.json", {}) or {}).get("sections", [])}
    sem = asyncio.Semaphore(int(args.get("concurrency") or 3))
    secs = outline.get("sections", [])
    done = 0

    async def one(sec: dict) -> dict:
        nonlocal done
        if only and sec["id"] not in only and sec["id"] in previous:
            return previous[sec["id"]]
        async with sem:
            ctx.check_cancel()
            kind = sec.get("kind", "body")
            res = await (write_conflicts(ws, sec) if kind == "conflicts" else write_gaps(ws, sec) if kind == "gaps"
                         else write_lineage(ws, sec) if kind == "lineage" else write_body(ctx, sec, pids, reqs, lang))
            done += 1
            ctx.progress("写作 %d/%d：%s" % (done, len(secs), clamp(sec.get("heading", ""), 40)))
            return res

    written = await asyncio.gather(*(one(s) for s in secs))
    all_results = [r for s in written for r in s.get("results", [])]
    summary = _summary(all_results)
    guards = guard_report(all_results)
    cited = {e for s in written for x in s.get("sentences", []) for e in x.get("evidence", [])}
    tax = ws.read_json("analysis/taxonomy.json", {}) or {}
    notes = []
    for f in tax.get("families", []):
        rep = f.get("representative")
        if rep and not any(isinstance(ws.get(e), Evidence) and ws.get(e).pid == rep for e in cited):
            notes.append({"family": f.get("name"), "pid": rep, "note": "方法家族的代表作未被引用：纳入或在正文说明理由"})
    title = outline.get("title", "")
    rendered = render_survey(ws, title, written)
    survey = {"at": now_iso(), "title": title, "sections": written, "verification": summary, "guards": guards, "coverage_notes": notes,
              "stage": "write"}
    ws.write_json("report/survey.json", survey)
    ws.write_text("report/survey.md", rendered["markdown"])
    ws.write_json("report/evidence_map.json", rendered["evidence_map"])
    ws.write_json("report/guards.json", {**guards, "deleted": sum(1 for s in written for l in s.get("log", []) if l.get("action") == "delete")})
    n = sum(len(s.get("sentences", [])) for s in written)
    return {"summary": "写作 %d 节 %d 句；守卫%s；删除 %d 句；覆盖提示 %d 条" % (len(written), n, "通过" if guards["passed"] else "未通过",
                                                                   sum(1 for s in written for l in s.get("log", []) if l.get("action") == "delete"), len(notes)),
            "outputs": [], "file": "report/survey.md"}


def _summary(results: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    factual = sum(v for k, v in counts.items() if k != "n/a")
    supported = counts.get("verified", 0) + counts.get("partial", 0)
    return {"sentences": len(results), "factual": factual, "by_status": counts,
            "supported_ratio": round(supported / factual, 3) if factual else None,
            "unsupported": [i for i, r in enumerate(results) if r["status"] == "unsupported"]}
