"""R4 parsing and evidence extraction (design v0.2 §5.2.4 (4)).

For every included paper: fetch and parse the open-access full text when only the abstract is held;
register methods, metrics and datasets from its tables and create cell-level evidence for the numeric
result cells; extract a paper card whose every field cites verbatim quotes that the program turns into
passage evidence (subject-aware: this paper / baseline); and verify every evidence item. A field without
located evidence is "not_reported" when the paper never touches its topic and "not_covered" when the
excerpts missed it — the latter gets one targeted re-read and is never written up as a limitation."""
from __future__ import annotations

import asyncio
import hashlib
import re
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..efficiency import log_event
from ..entities import EntityRegistry
from ..evidence import evidence_from_cell, evidence_from_passage, locate_in_passage
from ..papers_bridge import import_external
from ..resilience import FATAL, RCError, classify
from ..retrieval import Retriever
from ..schemas import Card, Evidence, Passage, Source, Table, now_iso
from ..textutil import clamp, normalize
from ..verify.contract import _PageCache, _record, locate_evidence
from .common import external_id, included, scale

FIELDS: dict[str, dict[str, Any]] = {
    "problem": {"q": "problem task challenge motivation 问题 任务 挑战", "hint": r"problem|task|challenge|address|问题|任务|挑战", "cat": "definition", "subject": "this_paper"},
    "method": {"q": "we propose method approach architecture algorithm 方法 提出", "hint": r"propos|method|approach|introduce|方法|提出", "cat": "method", "subject": "this_paper"},
    "datasets": {"q": "dataset benchmark corpus evaluate on 数据集 基准", "hint": r"dataset|benchmark|corpus|数据集|基准", "cat": "setting", "subject": "this_paper"},
    "metrics": {"q": "metric accuracy F1 BLEU evaluation measure 指标", "hint": r"metric|accuracy|f1|bleu|rouge|auc|precision|recall|指标|准确率", "cat": "setting", "subject": "this_paper"},
    "results": {"q": "results outperforms improves achieves state of the art 结果 提升", "hint": r"result|outperform|improv|achiev|结果|提升|优于", "cat": "result", "subject": "this_paper"},
    "baselines": {"q": "baseline compare against prior methods 基线 对比", "hint": r"baseline|compar|prior work|基线|对比", "cat": "setting", "subject": "baseline"},
    "limitations": {"q": "limitation drawback future work fails 局限 不足", "hint": r"limitation|drawback|future work|fail|shortcoming|局限|不足|未来工作", "cat": "limitation", "subject": "this_paper"},
    "assumptions": {"q": "assume assumption requires 假设 前提", "hint": r"assum|require|假设|前提", "cat": "setting", "subject": "this_paper"},
}


class CardField(BaseModel):
    text: str = ""
    quotes: list[str] = Field(default_factory=list)


class CardOut(BaseModel):
    fields: dict[str, CardField] = Field(default_factory=dict)


PROMPT = """从下面的论文节选中整理论文卡片。字段：%s。
规则：
- 每个字段写 1–3 句概括（text），并给出支撑它的原文短句（quotes，逐字摘录自节选，每条 10–200 字符，不要改写或翻译）。
- 节选中没有的信息不要写，留空 text 与 quotes；不要把“节选没提到”写成论文的局限。
- baselines 只写被对比的他人方法；results 只写本文方法的结果。
只输出 JSON：{"fields":{"<字段>":{"text":"…","quotes":["…"]}}}"""


def _passages(ws: Any, pid: str) -> list[Passage]:
    return [p for p in ws.query("passage", pid=pid) if isinstance(p, Passage)]


def _excerpt(ws: Any, pid: str, fields: list[str], per_field: int = 3) -> str:
    rt = Retriever(ws)
    seen: list[str] = []
    for f in fields:
        for oid, _ in rt.bm25(FIELDS[f]["q"], k=per_field, types=["passage"], pids=[pid]):
            if oid not in seen:
                seen.append(oid)
    chunks = []
    for oid in seen[:14]:
        p = ws.get(oid)
        if p is not None:
            chunks.append("[p.%s %s] %s" % (getattr(p, "page", ""), getattr(p, "section", ""), clamp(getattr(p, "text", ""), 900)))
    return "\n---\n".join(chunks)


def _find_passage(passages: list[Passage], quote: str) -> Optional[Passage]:
    for p in passages:
        if locate_in_passage(p, quote) is not None:
            return p
    return None


def _existing(ws: Any, pid: str) -> tuple[set[str], set[tuple[str, int, int]]]:
    quotes, cells = set(), set()
    for e in ws.query("evidence", pid=pid):
        if isinstance(e, Evidence):
            quotes.add(normalize(e.quote))
            if e.anchor.kind == "table_cell":
                cells.add((e.anchor.table, e.anchor.row, e.anchor.col))
    return quotes, cells


async def _card(ctx: Any, src: Source, fields: list[str], body: str, failed: Optional[list] = None) -> CardOut:
    try:
        # B6: the system prompt names every field (the same for all papers and both passes); a re-read names its fields in the user message
        only = "" if list(fields) == list(FIELDS) else "\n[只需整理字段] %s" % "、".join(fields)
        return await ctx.llm.chat_json("worker", [{"role": "system", "content": PROMPT % "、".join(FIELDS)},
                                                  {"role": "user", "content": "[title] %s\n[abstract] %s\n[节选]\n%s%s" % (src.title, clamp(src.abstract, 1500), body, only)}],
                                       CardOut, max_tokens=2500, prompt_id="card@1")
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        if failed is not None:
            failed.append(str(exc)[:160])
        return CardOut()


def fingerprint(ws: Any, src: Source, cells_cap: int) -> str:
    """What an extraction of this paper reads: its parsed PDF (content hash and parser) or its abstract, and the cell budget."""
    rep = ws.read_json("corpus/papers/%s/parse_report.json" % src.id, None) or {}
    if src.access == "fulltext" and rep.get("pdf_sha256"):
        base = "pdf:%s:%s" % (rep["pdf_sha256"][:16], rep.get("parser", ""))
    else:
        base = "abstract:%s" % hashlib.sha1((src.abstract or "").encode("utf-8")).hexdigest()[:16]
    return "%s|cells:%d|fields:%s" % (base, cells_cap, ",".join(FIELDS))


def reusable(ws: Any, pid: str, cells_cap: int) -> Optional[Card]:
    """B6: the paper's card when it was extracted, with a successful model call, from the same input; else None."""
    src = ws.get(pid)
    card = next((c for c in ws.query("card", pid=pid) if isinstance(c, Card)), None)
    if not isinstance(src, Source) or card is None or not card.fingerprint or card.fingerprint != fingerprint(ws, src, cells_cap):
        return None
    return card


async def extract_paper(ctx: Any, pid: str, cells_cap: int) -> dict:
    ws = ctx.ws
    src = ws.get(pid)
    if not isinstance(src, Source):
        return {"pid": pid, "error": "unknown source"}
    rep: dict[str, Any] = {"pid": pid, "title": src.title}
    if src.access != "fulltext":
        rid = external_id(src)
        if rid:
            try:
                await import_external(ws, rid, by=ctx.by())
            except Exception as exc:  # noqa: BLE001
                rep["fulltext_error"] = "%s: %s" % (classify(exc), str(exc)[:160])
            src = ws.get(pid) or src
    rep["access"] = src.access
    passages = _passages(ws, pid)
    have_quotes, have_cells = _existing(ws, pid)
    by = ctx.by()
    # tables → entities and cell evidence
    reg = EntityRegistry(ws)
    n_cells = 0
    for t in ws.query("table", pid=pid):
        if not isinstance(t, Table) or not t.reliable:
            continue
        reg.from_table(t, src.title)
        for c in t.cells:
            if n_cells >= cells_cap:
                break
            if c.row < t.header_rows or c.col == 0 or c.value is None or (t.id, c.row, c.col) in have_cells:
                continue
            try:
                evidence_from_cell(ws, t.id, c.row, c.col, registry=reg, by=by)
                n_cells += 1
            except RCError:
                continue
    rep["cell_evidence"] = n_cells
    # card fields with passage evidence
    names = list(FIELDS)
    card_fields: dict[str, dict] = {}
    fulltext = "\n".join(p.text for p in passages)
    failed: list[str] = []
    out = await _card(ctx, src, names, _excerpt(ws, pid, names) if passages else "（仅有摘要）", failed)

    def apply(o: CardOut) -> None:
        for name in names:
            f = o.fields.get(name)
            if f is None or not f.text.strip():
                continue
            evs = []
            for q in f.quotes[:3]:
                if normalize(q) in have_quotes:
                    evs += [e.id for e in ws.query("evidence", pid=pid) if normalize(e.quote) == normalize(q)][:1]
                    continue
                p = _find_passage(passages, q)
                if p is None:
                    continue
                try:
                    ev = evidence_from_passage(ws, p.id, q, subject=FIELDS[name]["subject"], category=FIELDS[name]["cat"], by=by)
                except RCError:
                    continue
                have_quotes.add(normalize(q))
                evs.append(ev.id)
            if evs or src.access != "fulltext":
                card_fields[name] = {"text": clamp(f.text.strip(), 600), "evidence": evs, **({"abstract_only": True} if src.access != "fulltext" else {})}

    apply(out)
    missing = [n for n in names if n not in card_fields]
    reread = [n for n in missing if passages and re.search(FIELDS[n]["hint"], fulltext, re.I)]
    if reread:
        apply(await _card(ctx, src, reread, _excerpt(ws, pid, reread, per_field=5), failed))
    for n in names:
        if n not in card_fields:
            covered = bool(passages) and re.search(FIELDS[n]["hint"], fulltext, re.I)
            card_fields[n] = {"text": "", "evidence": [], "missing": "not_covered" if covered else "not_reported"}
    old = next((c for c in ws.query("card", pid=pid)), None)
    # a card whose model call failed carries no fingerprint, so the next run extracts it again
    card = Card(pid=pid, fields=card_fields, fingerprint="" if failed else fingerprint(ws, ws.get(pid) or src, cells_cap))
    if old is not None:
        card.id = old.id
    ws.put(card, by=by)
    # verify every evidence item of the paper
    pc = _PageCache(ws)
    ok = total = 0
    for e in ws.query("evidence", pid=pid):
        if isinstance(e, Evidence):
            res = locate_evidence(ws, e, pc)
            _record(ws, e, res)
            total += 1
            ok += 1 if res[0] else 0
    rep.update(evidence=total, located=ok, fields={n: ("ok" if card_fields[n].get("evidence") or card_fields[n].get("abstract_only") else card_fields[n].get("missing")) for n in names})
    q = ws.read_json("corpus/papers/%s/parse_report.json" % pid, None)
    if q:
        rep["parse"] = {k: q.get(k) for k in ("pages", "passages", "tables", "reliable_tables", "figures", "formulas", "ocr_pages", "warnings") if k in q}
    return rep


async def run_extract(ctx: Any, args: dict) -> dict:
    ws = ctx.ws
    if ctx.llm is None:
        raise RCError(FATAL, "no model configured for extraction (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    rows = included(ws)
    pids = list(args.get("pids") or [r["pid"] for r in rows])
    cap = scale(ctx, args, "cells_per_paper")
    sem = asyncio.Semaphore(int(args.get("concurrency") or 3))
    reports: list[dict] = []
    done = 0

    reused: list[str] = []

    async def one(pid: str) -> None:
        nonlocal done
        async with sem:
            ctx.check_cancel()
            card = None if args.get("force") else reusable(ws, pid, cap)
            if card is not None:
                # B6: same parse, same budget: keep the card and its evidence, no model call
                evs = [e for e in ws.query("evidence", pid=pid) if isinstance(e, Evidence)]
                src = ws.get(pid)
                reports.append({"pid": pid, "title": getattr(src, "title", ""), "access": getattr(src, "access", ""), "reused": True,
                                "evidence": len(evs), "located": sum(1 for e in evs if e.verify.status in ("verified", "unverifiable"))})
                reused.append(pid)
                log_event(ws, "extract", pid=pid, reused=True)
            else:
                reports.append(await extract_paper(ctx, pid, cap))
                log_event(ws, "extract", pid=pid, reused=False)
            done += 1
            ctx.progress("证据抽取 %d/%d" % (done, len(pids)))

    await asyncio.gather(*(one(p) for p in pids))
    reports.sort(key=lambda r: r.get("pid", ""))
    tot = sum(r.get("evidence", 0) for r in reports)
    loc = sum(r.get("located", 0) for r in reports)
    fulltext = sum(1 for r in reports if r.get("access") == "fulltext")
    ws.write_json("corpus/extract_report.json", {"at": now_iso(), "papers": reports,
                                                 "totals": {"papers": len(reports), "fulltext": fulltext, "evidence": tot, "located": loc, "reused": len(reused)}})
    return {"summary": "抽取 %d 篇（全文 %d）：证据 %d 条，定位 %d 条%s" % (len(reports), fulltext, tot, loc,
                                                                "；%d 篇沿用此前的抽取（同一解析结果，未调用模型）" % len(reused) if reused else ""), "outputs": pids}
