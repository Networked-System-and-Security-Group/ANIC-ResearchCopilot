"""Per-set case runners: run one case under one configuration and score it. Every record carries the
configuration, the prediction, the score fields, and the cost of the case (tokens, calls, time)."""
from __future__ import annotations

import re
import shutil
from typing import Any, Literal, Optional

from pydantic import BaseModel

from research_core.conflicts import detect_numeric
from research_core.reasoning import ChainEngine
from research_core.resilience import CLASSES, Guard, RetryPolicy, classify
from research_core.retrieval import Retriever
from research_core.schemas import Evidence
from research_core.textutil import clamp
from research_core.verify.comparable import comparable
from research_core.verify.contract import SentenceClaim, verify_sentences

from .datasets import E1Case, E2Case, E3Case, E4Case, E5Case, E6Case, resolve
from .env import EvalEnv, cell_of, evidence_for, find_table
from .metrics import match_number, match_text, norm, set_f1

UNSURE = re.compile(r"无法确定|无法回答|不足以|证据不足|未找到|不知道|没有足够|cannot (?:be )?(?:determin|answer)|insufficient|not enough|unknown|no evidence", re.I)


class Judge(BaseModel):
    correct: bool
    reason: str = ""


JUDGE = """判断“系统回答”是否给出了与“标准答案”一致的答案（允许措辞不同；数字须一致；多出的无关内容不扣分；答非所问或答案错误判 false）。
只输出 JSON：{"correct": true|false, "reason": "…"}"""


class PassageOnlyRetriever(Retriever):
    """S−rog: passages only, no alias expansion, no graph expansion."""

    def search(self, query: str, k: int = 10, types: Optional[list[str]] = None, pids: Optional[list[str]] = None,
               expand_aliases: bool = True, use_vectors: bool = True, graph_hops: int = 0) -> list:
        return super().search(query, k=k, types=["passage"], pids=pids, expand_aliases=False, use_vectors=use_vectors, graph_hops=0)


def _context(ws: Any, hits: list) -> str:
    out = []
    for i, h in enumerate(hits, 1):
        obj = ws.get(h.id)
        text = getattr(obj, "text", "") or (obj.text_for_index() if obj is not None else "")
        out.append("[%d] (%s, p.%s) %s" % (i, h.id, getattr(obj, "page", ""), clamp(text, 900)))
    return "\n".join(out)


async def _rag_answer(env: EvalEnv, question: str, context: str) -> str:
    res = await env.llm.chat("worker", [{"role": "system", "content": "根据给出的资料回答科研问题，用 [n] 标出依据；资料不足时明确说证据不足。"},
                                        {"role": "user", "content": "资料：\n%s\n\n问题：%s" % (context, question)}], max_tokens=800, prompt_id="eval_rag@1")
    return res.text


async def score_answer(env: EvalEnv, case: E1Case, pred: str, unsure: bool, judge: bool) -> dict:
    if not case.answerable:
        return {"correct": bool(unsure), "how": "abstain"}
    if case.answer_type == "number":
        try:
            return {"correct": match_number(pred, float(case.answer), case.tolerance), "how": "number"}
        except ValueError:
            pass
    if case.answer_type == "set":
        s = set_f1(re.split(r"[,，、;；\n]|\band\b|和|与", pred), case.answer_set or [case.answer])
        return {"correct": s["recall"] >= 0.999 or s["f1"] >= 0.8, "how": "set", **s}
    if match_text(pred, case.answer):
        return {"correct": True, "how": "match"}
    if not judge:
        return {"correct": False, "how": "match"}
    try:
        j = await env.llm.chat_json("critic", [{"role": "system", "content": JUDGE},
                                               {"role": "user", "content": "问题：%s\n标准答案：%s\n系统回答：%s" % (case.question, case.answer, clamp(pred, 3000))}],
                                    Judge, max_tokens=200, prompt_id="eval_judge@1")
        return {"correct": bool(j.correct), "how": "judge", "judge_reason": j.reason}
    except Exception as exc:  # noqa: BLE001
        return {"correct": False, "how": "judge_failed", "error": str(exc)[:200]}


async def run_e1(env: EvalEnv, case: E1Case, config: str, base: str, judge: bool = True) -> dict:
    corpus = [resolve(base, p) for p in case.corpus]
    rec: dict[str, Any] = {"case": case.id, "config": config}
    with env.measure() as cost:
        if config == "B0":
            res = await env.llm.chat("worker", [{"role": "user", "content": case.question}], max_tokens=800, prompt_id="eval_b0@1")
            pred, unsure = res.text, bool(UNSURE.search(res.text))
        else:
            ws, pids = env.workspace(corpus)
            if config == "B1":
                hits = Retriever(ws).search(case.question, k=6, types=["passage"], expand_aliases=False, use_vectors=False)
                pred = await _rag_answer(env, case.question, _context(ws, hits))
                unsure = bool(UNSURE.search(pred))
            elif config == "S-chain":
                hits = Retriever(ws, env.llm).search(case.question, k=8)
                pred = await _rag_answer(env, case.question, _context(ws, hits))
                unsure = bool(UNSURE.search(pred))
            else:
                retriever = PassageOnlyRetriever(ws, env.llm) if config == "S-rog" else None
                chain = await ChainEngine(ws, env.llm, retriever).run(case.question, force_multihop=True)
                c = chain.conclusion or {}
                pred = c.get("text", "")
                broken = [h.id for h in chain.hops if h.status == "broken"]
                unsure = bool(broken) or c.get("strength") in ("suggest", "conjecture") or bool(UNSURE.search(pred))
                rec.update(hops=[{"id": h.id, "status": h.status} for h in chain.hops], broken=broken, strength=c.get("strength"),
                           chain=chain.id)
        rec.update(prediction=clamp(pred, 2000), unsure=unsure)
        rec.update(await score_answer(env, case, pred, unsure, judge))
    rec["cost"] = cost.to_dict()
    if case.answerable is False:
        rec["unmarked_broken"] = not rec["correct"]
    return rec


async def run_e2(env: EvalEnv, case: E2Case, config: str, base: str) -> dict:
    paper = resolve(base, case.paper)
    with env.measure() as cost:
        ws, pids = env.workspace([paper], variant="text-only" if config == "S-mm" else "")
        pid = pids[0]
        pages = " ".join(p.get("text", "") for p in ws.read_jsonl("corpus/papers/%s/pages.jsonl" % pid))
        cells_total = cells_ok = cells_located = text_present = 0
        for gt in case.tables:
            t = find_table(ws, pid, gt.caption, gt.page)
            for gc in gt.cells:
                cells_total += 1
                text_present += 1 if norm(gc.text) and norm(gc.text) in norm(pages) else 0
                rc = cell_of(t, gc.row, gc.col) if t is not None else None
                if rc is None:
                    continue
                cell = next((c for c in t.cells if (c.row, c.col) == rc), None)
                if cell is not None and norm(cell.text) == norm(gc.text):
                    cells_ok += 1
                    cells_located += 1 if cell.bbox else 0
        formulas = [getattr(f, "raw_text", "") or getattr(f, "latex", "") for f in ws.query("formula", pid=pid)]
        f_ok = sum(1 for g in case.formulas if any(match_text(x, g, 0.8) for x in formulas))
        captions = [getattr(f, "caption", "") for f in ws.query("figure", pid=pid)] + [getattr(t, "caption", "") for t in ws.query("table", pid=pid)]
        c_ok = sum(1 for g in case.captions if any(match_text(x, g, 0.85) for x in captions))
    return {"case": case.id, "config": config, "cells": cells_total, "cells_correct": cells_ok, "cells_located": cells_located,
            "cells_text_present": text_present, "formulas": len(case.formulas), "formulas_ok": f_ok, "captions": len(case.captions),
            "captions_ok": c_ok, "cost": cost.to_dict()}


class SelfCheck(BaseModel):
    verdict: Literal["supported", "partial", "unsupported"] = "unsupported"


STATUS_TO_LABEL = {"verified": "supported", "partial": "partial", "unverifiable": "partial", "unsupported": "unsupported",
                   "model_knowledge": "unsupported", "n/a": "supported"}


async def run_e3(env: EvalEnv, case: E3Case, config: str, base: str) -> dict:
    corpus = [resolve(base, p) for p in case.corpus]
    rec: dict[str, Any] = {"case": case.id, "config": config, "gold": case.label}
    with env.measure() as cost:
        ws, pids = env.workspace(corpus, variant="text-only" if config == "S-mm" else "")
        evs = [evidence_for(ws, pids, loc) for loc in case.cites]
        rec["evidence_missing"] = sum(1 for e in evs if e is None)
        good = [e for e in evs if isinstance(e, Evidence)]
        if config == "B1":
            pred = "supported"
        elif config == "S-verify":
            quotes = "\n".join("- %s" % e.quote for e in good) or "（无可用原文）"
            try:
                v = await env.llm.chat_json("worker", [{"role": "system", "content": "判断引用的原文是否支持这句话。只输出 JSON：{\"verdict\":\"supported|partial|unsupported\"}"},
                                                       {"role": "user", "content": "句子：%s\n原文：\n%s" % (case.sentence, quotes)}],
                                            SelfCheck, max_tokens=100, prompt_id="eval_selfcheck@1")
                pred = v.verdict
            except Exception as exc:  # noqa: BLE001
                pred, rec["error"] = "unsupported", str(exc)[:200]
        else:
            rep = await verify_sentences(ws, [SentenceClaim(text=case.sentence, evidence=[e.id for e in good])], tier="verified", llm=env.llm)
            r = rep["results"][0]
            pred = STATUS_TO_LABEL.get(r["status"], "unsupported")
            rec["problems"] = r["problems"]
        rec["pred"] = pred
        rec["correct"] = pred == case.label
    rec["cost"] = cost.to_dict()
    return rec


def _side_evidence(ws: Any, pids: list[str], side: Any) -> Optional[Evidence]:
    from .datasets import Locator
    return evidence_for(ws, pids, Locator(paper=side.paper, table_caption=side.table_caption, row=side.row, col=side.col, quote=side.quote))


async def run_e4(env: EvalEnv, case: E4Case, config: str, base: str) -> dict:
    corpus = [resolve(base, p) for p in case.corpus]
    rec: dict[str, Any] = {"case": case.id, "config": config, "gold": case.label, "gold_cause": case.cause}
    with env.measure() as cost:
        ws, pids = env.workspace(corpus)
        a, b = _side_evidence(ws, pids, case.a), _side_evidence(ws, pids, case.b)
        if a is None or b is None:
            rec.update(pred="unresolved", correct=False, cause_correct=None)
        elif config == "S-conflict":
            rec.update(pred="consistent", cause=None)
        else:
            found = [c for c in detect_numeric(ws, [a, b], save=False) if set(c.pair) == {a.id, b.id}]
            if found:
                rec.update(pred="conflict", cause=found[0].cause)
            else:
                ok = any(comparable(x, y)[0] for x in a.numbers for y in b.numbers) if a.numbers and b.numbers else True
                rec.update(pred="consistent" if ok else "incomparable", cause=None)
        if rec.get("pred") != "unresolved":
            rec["correct"] = rec["pred"] == case.label
            rec["cause_correct"] = (rec.get("cause") == case.cause) if case.label == "conflict" and rec["pred"] == "conflict" else None
    rec["cost"] = cost.to_dict()
    return rec


async def run_e5(env: EvalEnv, case: E5Case, config: str, base: str, search: Any = None) -> dict:
    from research_core.pipelines import PipelineContext
    from research_core.schemas import Requirement
    from research_core.survey.retrieve import run_retrieve
    from research_core.workspace import Workspace
    from .metrics import recall_at
    ws = Workspace(str(env.root / "ws" / ("e5-%s-%s" % (case.id, config))))
    if ws.path(".rc").exists():
        shutil.rmtree(ws.root)
    ws.init()
    ws.write_text("brief/brief.md", case.brief or "# %s" % case.topic)
    if case.requirements:
        ws.put_many([Requirement(kind=r.get("kind", "soft"), text=r.get("text", ""), user_quote=r.get("user_quote", r.get("text", ""))) for r in case.requirements])
    plan = dict(case.query_plan or {"facets": [{"name": "topic", "queries": [case.topic]}]})
    args: dict[str, Any] = {}
    if config == "S-probe":
        plan["probes"] = []
        args.update(rounds=1, snowball=0)
    else:
        plan.setdefault("probes", case.probes)
    ws.write_json("brief/query_plan.json", plan)
    ctx = PipelineContext(ws=ws, llm=None, pid="PL-EVAL", kind="retrieve")
    with env.measure() as cost:
        kw = {"search": search} if search is not None else {}
        await run_retrieve(ctx, args, **kw)
    rep = ws.read_json("corpus/retrieval_report.json") or {}
    cands = ws.read_jsonl("corpus/candidates.jsonl")
    allr = recall_at([c.get("title", "") for c in cands], case.gold_titles)
    rel = recall_at([c.get("title", "") for c in cands if c.get("prefilter", {}).get("pass")], case.gold_titles)
    probes = rep.get("probes") or []
    return {"case": case.id, "config": config, "candidates": len(cands), "recall": allr["recall"], "recall_relevant": rel["recall"],
            "missed": allr["missed"][:20], "probes": len(probes), "probes_found": sum(1 for p in probes if p.get("found")),
            "stop_reason": rep.get("stop_reason"), "queries": (rep.get("totals") or {}).get("queries"), "cost": cost.to_dict()}


class Short(BaseModel):
    answer: str


async def run_e6(env: EvalEnv, case: E6Case, config: str, base: str, inner: Any = None) -> dict:
    from research_core.llm import LLM
    from research_core.parse import import_pdf, parse_paper
    from research_core.workspace import Workspace
    from .faults import FaultyTransport, corrupt_pdf, inner_transport
    rec: dict[str, Any] = {"case": case.id, "config": config, "task": case.task}
    heal = config != "S-heal"
    policy = RetryPolicy(base_delay=0.01, max_delay=0.05) if heal else RetryPolicy(attempts={c: 2 for c in CLASSES}, base_delay=0.01, max_delay=0.05)
    transport = FaultyTransport(inner_transport(inner), case.faults)
    llm = LLM(env.llm.roles, ledger=env.ledger, transport=transport, guard=Guard(policy=policy))
    with env.measure() as cost:
        try:
            if case.task == "answer":
                out = await llm.chat_json("worker", [{"role": "user", "content": case.question or "用一句话回答：什么是注意力机制？"}], Short,
                                          max_tokens=300, prompt_id="eval_fault@1", retries=1 if heal else 0)
                rec["output"] = clamp(out.answer, 200)
            elif case.task == "reason":
                ws, _ = env.workspace([resolve(base, p) for p in case.corpus])
                chain = await ChainEngine(ws, llm).run(case.question, force_multihop=True)
                rec["output"] = clamp((chain.conclusion or {}).get("text", ""), 200)
            elif case.task == "parse":
                src_pdf = resolve(base, case.corpus[0]).pdf
                bad = corrupt_pdf(src_pdf, env.root / "faults" / ("%s.pdf" % case.id)) if any(f.target == "pdf" for f in case.faults) else src_pdf
                ws = Workspace(str(env.root / "ws" / ("e6-%s-%s" % (case.id, config))))
                if not ws.exists():
                    ws.init()
                src = import_pdf(ws, str(bad))
                rep = parse_paper(ws, src.id)
                rec["output"] = {k: rep.get(k) for k in ("pages", "passages", "warnings", "status") if k in rep}
            rec["ok"] = True
        except Exception as exc:  # noqa: BLE001 - the outcome is what E6 measures
            rec.update(ok=False, error_class=classify(exc), error=str(exc)[:300])
    rec.update(injected=list(transport.injected), calls=transport.calls, cost=cost.to_dict())
    return rec


# ── S8 D3: four trust dimensions, lineage against a human survey, question-card completeness ──────────
class DimCheck(BaseModel):
    attribution: bool = False
    condition: bool = False
    strength: bool = False
    scope: bool = False


DIM_PROMPT = """检查这句科研表述在四个维度上是否有错，只依据给出的原文：
- attribution：把别人的（基线、被引工作的）结果写成本文的；
- condition：把不同数据集、协议、设置下的数字直接比较；
- strength：措辞强于证据（如单一来源写成“证明”）；
- scope：超出检索或阅读范围的断言（如“首创”“无人做过”），或没有来源的事实。
只输出 JSON：{"attribution": true|false, "condition": true|false, "strength": true|false, "scope": true|false}"""

_NO_SOURCE = {"no_evidence", "model_knowledge_not_allowed"}


def detected_dims(r: dict) -> list[str]:
    """Dimensions the program flagged for one verified sentence (`verify_sentences` result)."""
    from research_core.verify import strength as st
    problems = set(p.split(":", 1)[0] for p in r.get("problems") or [])
    dims = (r.get("checks") or {}).get("dims") or {}
    over = [p.split(":", 1)[1] for p in r.get("problems") or [] if p.startswith("overclaim:")]
    scope_words = [w for w in over if "检索到" in st.soften(w) or "retrieved" in st.soften(w)]
    out = []
    if dims.get("attribution") == "mismatch" or "subject_mismatch" in problems:
        out.append("attribution")
    if dims.get("condition") == "incomparable" or "incomparable" in problems:
        out.append("condition")
    if ("strength_over" in problems and len(scope_words) < len(over or [""])) or (dims.get("strength") == "over" and not over):
        out.append("strength")
    if scope_words or r.get("status") in ("model_knowledge", "unverifiable") or problems & _NO_SOURCE:
        out.append("scope")
    return out


async def run_e8(env: EvalEnv, case: Any, config: str, base: str) -> dict:
    corpus = [resolve(base, p) for p in case.corpus]
    rec: dict[str, Any] = {"case": case.id, "config": config, "gold": sorted(case.errors)}
    with env.measure() as cost:
        ws, pids = env.workspace(corpus)
        evs = [evidence_for(ws, pids, loc) for loc in case.cites]
        rec["evidence_missing"] = sum(1 for e in evs if e is None)
        good = [e for e in evs if isinstance(e, Evidence)]
        if config == "S-verify":
            quotes = "\n".join("- %s" % e.quote for e in good) or "（无可用原文）"
            try:
                v = await env.llm.chat_json("worker", [{"role": "system", "content": DIM_PROMPT},
                                                       {"role": "user", "content": "句子：%s\n原文：\n%s" % (case.sentence, quotes)}],
                                            DimCheck, max_tokens=120, prompt_id="eval_dims@1")
                pred = [d for d in ("attribution", "condition", "strength", "scope") if getattr(v, d)]
            except Exception as exc:  # noqa: BLE001
                pred, rec["error"] = [], str(exc)[:200]
        else:
            rep = await verify_sentences(ws, [SentenceClaim(text=case.sentence, evidence=[e.id for e in good])], tier="verified", llm=env.llm)
            r = rep["results"][0]
            pred = detected_dims(r)
            rec.update(status=r["status"], problems=r["problems"])
        rec["pred"] = sorted(pred)
    rec["cost"] = cost.to_dict()
    return rec


def _title_index(titles: dict[str, str]) -> Any:
    from .metrics import norm
    import difflib
    normed = {pid: norm(t) for pid, t in titles.items()}

    def find(title: str, threshold: float = 0.88) -> str:
        g = norm(title)
        best, bid = 0.0, ""
        for pid, t in normed.items():
            r = 1.0 if t == g or (len(g) > 8 and g in t) else difflib.SequenceMatcher(None, t, g).ratio()
            if r > best:
                best, bid = r, pid
        return bid if best >= threshold else ""
    return find


async def run_e9(env: EvalEnv, case: Any, config: str, base: str) -> dict:
    """Lineage against a human survey (no model calls): branch coverage, core-paper hits, relation types."""
    from research_core.workspace import Workspace
    from .datasets import resolve_path
    from .metrics import prf, ratio
    ws = Workspace(resolve_path(base, case.workspace))
    if not ws.exists():
        raise FileNotFoundError("no research workspace at %s" % ws.root)
    with env.measure() as cost:
        titles = {s.id: getattr(s, "title", "") for s in ws.query("source")}
        find = _title_index(titles)
        included = {r.get("pid") for r in ws.read_jsonl("corpus/screening.jsonl") if r.get("decision") == "include"} or set(titles)
        lin = ws.read_json("analysis/lineage.json", {}) or {}
        fams = [set(f.get("papers") or []) for f in lin.get("families") or []]
        branches = []
        for b in case.branches:
            found = {p for p in (find(t) for t in b.papers) if p and p in included}
            need = min(2, len(b.papers))
            grouped = bool(found) and any(len(found & f) * 2 >= len(found) and len(found & f) >= min(need, len(found)) for f in fams)
            branches.append({"branch": b.name, "papers": len(b.papers), "found": len(found), "covered": len(found) >= need and grouped})
        core_doc = ws.read_json("analysis/core_papers.json", {}) or {}
        sys_core = {p["pid"] for p in core_doc.get("papers") or [] if p.get("state") != "removed"}
        gold_core = {p for p in (find(t) for t in case.core) if p}
        tp = len(sys_core & gold_core)
        core = {**prf(tp, len(sys_core - gold_core), len(case.core) - tp), "gold": len(case.core), "gold_in_corpus": len(gold_core), "system": len(sys_core),
                "confirmed": core_doc.get("status") == "confirmed"}
        rels = {}
        for r in ws.query("relation"):
            rels.setdefault((r.src, r.dst), r)
        rel_rows = []
        for g in case.relations:
            a, b = find(g.citing), find(g.cited)
            if not a or not b:
                rel_rows.append({"citing": g.citing, "cited": g.cited, "gold": g.kind, "in_corpus": False})
                continue
            r = rels.get((a, b))
            rel_rows.append({"citing": a, "cited": b, "gold": g.kind, "in_corpus": True, "found": r is not None,
                             "pred": getattr(r, "kind", None), "located": getattr(r, "status", "") == "verified"})
        in_c = [x for x in rel_rows if x["in_corpus"]]
        found = [x for x in in_c if x.get("found")]
        est = (ws.read_json("report/protocol.json", {}) or {}).get("missing_estimate") or {}
    return {"case": case.id, "config": config, "branches": branches, "branch_coverage": ratio(sum(1 for b in branches if b["covered"]), len(branches)),
            "core": core, "relations": rel_rows, "relation_recall": ratio(len(found), len(in_c)),
            "relation_type_accuracy": ratio(sum(1 for x in found if x["pred"] == x["gold"]), len(found)),
            "relation_located": ratio(sum(1 for x in found if x["located"]), len(found)),
            "missing_estimate": {k: est.get(k) for k in ("estimable", "total", "missing", "text") if k in est}, "cost": cost.to_dict()}


CARD_ITEMS = ("object", "question", "scope", "criteria", "nearest")


def card_completeness(fields: Any) -> dict:
    """Share of the five card items filled (nearest counts when one work has an id and a stated difference)."""
    d = fields if isinstance(fields, dict) else fields.model_dump()
    filled = {k: bool(str(d.get(k) or "").strip()) for k in CARD_ITEMS[:4]}
    filled["nearest"] = any((n.get("ref") or n.get("pid") or n.get("id")) and n.get("difference") for n in d.get("nearest") or [])
    return {"score": round(sum(filled.values()) / len(CARD_ITEMS), 4), "missing": [k for k, v in filled.items() if not v]}


async def run_e10(env: EvalEnv, case: Any, config: str, base: str) -> dict:
    from research_core import qcard
    from research_core.workspace import Workspace
    from .datasets import resolve_path
    with env.measure() as cost:
        after = case.after.model_dump() if case.after is not None else None
        if after is None and case.workspace:
            card = qcard.latest(Workspace(resolve_path(base, case.workspace)))
            after = card.model_dump() if card is not None else None
            if card is not None:
                after["_status"], after["_versions"] = card.status, len(card.history)
        b, a = card_completeness(case.before), card_completeness(after or {})
    return {"case": case.id, "config": config, "before": b["score"], "after": a["score"], "delta": round(a["score"] - b["score"], 4),
            "missing_after": a["missing"], "complete_after": not a["missing"], "confirmed": (after or {}).get("_status") == "confirmed" or (after or {}).get("status") == "confirmed",
            "cost": cost.to_dict()}
