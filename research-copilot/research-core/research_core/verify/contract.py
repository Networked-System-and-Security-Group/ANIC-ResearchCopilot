"""Evidence contract: the model writes evidence ids, never citation numbers;
sentences are verified by the seven-step pipeline and get one status:
verified / partial / unsupported / model_knowledge / unverifiable."""
from __future__ import annotations

import asyncio
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional

from ..schemas import Evidence, Metric, VerifyResult
from ..textutil import split_sentences
from ..workspace import Workspace
from . import strength as st
from .comparable import COMPARE_RE, check_comparison
from .entail import entail, entail_double
from .locate import locate_quote
from .numbers import missing_numbers, numbers_of_texts
from .subject import check_subject

MARK = re.compile(r"\s*\[\[\s*((?:EV|M|CL)-[0-9-]+(?:\s*[,，;；]\s*(?:EV|M|CL)-[0-9-]+)*|MK)\s*\]\]")
FACTUAL_HINT = re.compile(r"\d|提出|报告|表明|证明|达到|优于|提升|降低|采用|使用|基于|发现|achiev|report|show|outperform|propos|use|improv|reduc", re.I)
#: Markdown layout that is not part of a sentence: heading marks and list markers ("1." "2、" "-" "(3)").
LAYOUT_PREFIX = re.compile(r"^\s*(?:#{1,6}\s+|>\s*)*(?:(?:[-*+•]|\d{1,3}[.、)）]|[（(]\d{1,3}[)）]|[一二三四五六七八九十]{1,3}、)\s*)?")
EMPHASIS = re.compile(r"\*\*|`")
#: A list item starts a new sentence even when the previous item has no closing punctuation.
LIST_ITEM_BREAK = re.compile(r"\n(?=[ \t]*(?:[-*+•]|\d{1,3}[.、)）])[ \t])")
QUESTION_END = re.compile(r"[?？][\s\"'”’)）\]】」』*_`]*$")


def plain_sentence(text: str) -> str:
    """Sentence text without Markdown layout: list markers, heading marks and emphasis markers."""
    return LAYOUT_PREFIX.sub("", EMPHASIS.sub("", text or "")).strip()


def sentence_kind(text: str, has_marks: bool) -> str:
    """claim / question / transition. A sentence with evidence marks is always a claim; a question asks
    the reader and asserts nothing (mentor turns are mostly questions); list ordinals are not numbers."""
    if has_marks:
        return "claim"
    if QUESTION_END.search(text):
        return "question"
    return "claim" if FACTUAL_HINT.search(text) else "transition"


@dataclass
class SentenceClaim:
    text: str
    evidence: list[str] = field(default_factory=list)
    metrics: list[str] = field(default_factory=list)
    kind: str = "claim"                 # claim / question / transition / definition
    strength: Optional[str] = None
    model_knowledge: bool = False


@dataclass
class SentenceResult:
    index: int
    text: str
    evidence: list[str]
    status: str
    checks: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    allowed_strength: str = "show"
    fix: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def parse_marked_text(text: str) -> list[SentenceClaim]:
    """Split an answer with `[[EV-0001, EV-0002]]` marks (and `[[MK]]` for model knowledge) into sentences."""
    out: list[SentenceClaim] = []
    for block in re.split(r"\n\s*\n", text or ""):
        for para in LIST_ITEM_BREAK.split(block):
            for sent in split_sentences(para):
                ids: list[str] = []
                mk = False
                for m in MARK.finditer(sent):
                    if m.group(1) == "MK":
                        mk = True
                    else:
                        ids += [x.strip() for x in re.split(r"[,，;；]", m.group(1)) if x.strip()]
                clean = plain_sentence(MARK.sub("", sent))
                if not re.search(r"\w", clean):  # only marks, emphasis or closing punctuation left
                    if out and (ids or mk):  # marks on their own after a sentence belong to it
                        out[-1].evidence += [i for i in ids if i.startswith(("EV", "CL"))]
                        out[-1].metrics += [i for i in ids if i.startswith("M-")]
                        out[-1].model_knowledge |= mk
                        if out[-1].kind != "claim" and ids:
                            out[-1].kind = "claim"
                    continue
                out.append(SentenceClaim(text=clean, evidence=[i for i in ids if i.startswith(("EV", "CL"))],
                                         metrics=[i for i in ids if i.startswith("M-")], model_knowledge=mk,
                                         kind=sentence_kind(clean, bool(ids))))
    return out


def from_json(items: list[dict]) -> list[SentenceClaim]:
    return [SentenceClaim(text=i.get("text", ""), evidence=[e for e in i.get("evidence", []) if str(e).startswith(("EV", "CL"))],
                          metrics=[e for e in i.get("evidence", []) + i.get("metrics", []) if str(e).startswith("M-")],
                          kind=i.get("kind", "claim"), strength=i.get("strength"), model_knowledge=bool(i.get("model_knowledge")))
            for i in items]


class _PageCache:
    def __init__(self, ws: Workspace):
        self.ws, self.cache = ws, {}

    def pages(self, pid: str) -> list[str]:
        if pid not in self.cache:
            self.cache[pid] = [p.get("text", "") for p in self.ws.read_jsonl("corpus/papers/%s/pages.jsonl" % pid)]
        return self.cache[pid]


def locate_evidence(ws: Workspace, ev: Evidence, pc: Optional[_PageCache] = None) -> tuple[bool, str]:
    """Step 2 for one evidence item; records the result on the evidence object."""
    pc = pc or _PageCache(ws)
    if ev.anchor.kind == "table_cell" and ev.anchor.table:
        t = ws.get(ev.anchor.table)
        cell = next((c for c in getattr(t, "cells", []) if c.row == ev.anchor.row and c.col == ev.anchor.col), None)
        ok = cell is not None and bool(cell.text) and cell.text in ev.quote
        return ok, "cell" if ok else "cell_mismatch"
    pages = pc.pages(ev.pid)
    if not pages:
        src = ws.get(ev.pid)
        if src is not None and src.abstract:
            loc = locate_quote(ev.quote, [src.abstract])
            return loc.ok, ("abstract:" + loc.mode) if loc.ok else loc.mode
        return False, "no_text"
    loc = locate_quote(ev.quote, pages, ev.anchor.page)
    return loc.ok, loc.mode if loc.score in (0.0, 1.0) else "%s:%s" % (loc.mode, loc.score)


async def verify_sentences(ws: Workspace, sentences: list[SentenceClaim], tier: str = "grounded", llm: Any = None,
                           allow_model_knowledge: bool = True, record: bool = True,
                           entail_fn: Optional[Callable[..., Any]] = None) -> dict:
    """Run the evidence checks. tier: grounded (steps 1–4, 6, 7; no model) or verified (all seven)."""
    pc = _PageCache(ws)
    ev_cache: dict[str, Optional[Evidence]] = {}
    located: dict[str, tuple[bool, str]] = {}
    names = {e.id: e.canonical for e in ws.query("entity")}
    results: list[SentenceResult] = []
    entail_jobs: list[tuple[SentenceResult, list[str]]] = []
    seen_text: set[str] = set()
    for i, s in enumerate(sentences):
        r = SentenceResult(index=i, text=s.text, evidence=list(s.evidence), status="verified")
        if s.text.strip().lower() in seen_text:
            r.problems.append("duplicate_sentence")
        seen_text.add(s.text.strip().lower())
        if s.model_knowledge:
            r.status = "model_knowledge" if allow_model_knowledge else "unsupported"
            if not allow_model_knowledge:
                r.problems.append("model_knowledge_not_allowed")
            results.append(r)
            continue
        if not s.evidence and not s.metrics:
            if s.kind == "question" or (s.kind in ("transition", "definition") and not missing_numbers(s.text, numbers_of_texts([]))):
                r.status = "n/a"
            else:
                r.status = "unsupported"
                r.problems.append("no_evidence")
            results.append(r)
            continue
        # 1 exists
        evs: list[Evidence] = []
        quotes: list[str] = []
        metric_vals: list[float] = []
        for eid in s.evidence:
            if eid.startswith("CL-"):
                cl = ws.get(eid)
                ids = list(getattr(cl, "evidence", []) or []) if cl else []
            else:
                ids = [eid]
            for x in ids:
                if x not in ev_cache:
                    o = ws.get(x)
                    ev_cache[x] = o if isinstance(o, Evidence) else None
                if ev_cache[x] is None:
                    r.problems.append("nonexistent:%s" % x)
                else:
                    evs.append(ev_cache[x])  # type: ignore[arg-type]
        for mid in s.metrics:
            m = ws.get(mid)
            if isinstance(m, Metric):
                metric_vals.append(m.value)
            else:
                r.problems.append("nonexistent:%s" % mid)
        r.checks["exists"] = not any(p.startswith("nonexistent") for p in r.problems)
        if not evs and not metric_vals:
            r.status = "unsupported"
            results.append(r)
            continue
        # 2 locate
        good: list[Evidence] = []
        abstract_only = False
        for ev in evs:
            if ev.id not in located:
                located[ev.id] = locate_evidence(ws, ev, pc)
                if record:
                    _record(ws, ev, located[ev.id])
            ok, mode = located[ev.id]
            if ok:
                good.append(ev)
                abstract_only |= mode.startswith("abstract")
            else:
                r.problems.append("not_located:%s" % ev.id)
        r.checks["locate"] = {e.id: located[e.id][1] for e in evs}
        if not good and not metric_vals:
            r.status = "unsupported"
            results.append(r)
            continue
        quotes = [e.quote for e in good]
        # 3 numbers
        allowed = numbers_of_texts(quotes, [n.value for e in good for n in e.numbers] + metric_vals)
        miss = missing_numbers(s.text, allowed)
        r.checks["numbers"] = "ok" if not miss else "missing:%s" % ",".join(miss)
        if miss:
            r.problems.append("unverified_numbers:%s" % ",".join(miss))
        # 4 subject
        subj = {}
        for e in good:
            src = ws.get(e.pid)
            subj[e.id] = check_subject(s.text, e, src.title if src else "", names)
        r.checks["subject"] = subj
        if good and all(v == "mismatch" for v in subj.values()):
            r.problems.append("subject_mismatch")
        # 6 strength
        pids = {e.pid for e in good}
        r.allowed_strength = st.allowed_strength(len(pids) if not metric_vals else max(1, len(pids)), any_abstract_only=abstract_only)
        written = s.strength or st.wording_strength(s.text)
        r.checks["strength"] = {"written": written, "allowed": r.allowed_strength}
        if st.exceeds(written, r.allowed_strength):
            r.problems.append("strength_over")
            r.fix = st.downgrade(s.text, r.allowed_strength)
        over = st.overclaims(s.text)
        if over:
            r.problems += ["overclaim:%s" % w for w in over]
            if "strength_over" not in r.problems:
                r.problems.append("strength_over")
            r.fix = st.soften(r.fix or s.text)
        # 7 comparable
        ok_cmp, diffs = check_comparison(s.text, good)
        r.checks["comparable"] = "ok" if ok_cmp else "not_comparable:%s" % ",".join(diffs)
        if not ok_cmp:
            r.problems.append("incomparable")
        r.checks["dims"] = dims_of(r, subj, s.text)
        hard = [p for p in r.problems if p.startswith(("unverified_numbers", "subject_mismatch", "incomparable"))]
        if hard:
            r.status = "unsupported"
        elif abstract_only and len(good) == len(evs):
            r.status = "unverifiable"
        elif any(p.startswith(("not_located", "nonexistent")) for p in r.problems):
            r.status = "partial"
        if tier == "verified" and r.status in ("verified", "partial") and quotes and (llm is not None or entail_fn is not None):
            entail_jobs.append((r, quotes))
        results.append(r)
    # 5 entailment (only for sentences that passed the cheap checks)
    if entail_jobs:
        fn = entail_fn or (lambda claim, qs: entail_double(llm, claim, qs))
        verdicts = await asyncio.gather(*(fn(r.text, qs) for r, qs in entail_jobs), return_exceptions=True)
        for (r, _), v in zip(entail_jobs, verdicts):
            if isinstance(v, BaseException):
                r.checks["entail"] = "error"
                r.status = "unverifiable"
                r.problems.append("semantic_check_failed")
                continue
            r.checks["entail"] = v.verdict
            if getattr(v, "judgements", None):
                r.checks["entail_judgements"] = v.judgements
            if v.verdict == "unsupported":
                r.status = "unsupported"
                r.problems.append("entail_unsupported")
            elif v.verdict == "partial" and r.status == "verified":
                r.status = "partial"
    # wording guard for every sentence (also transitions and model-knowledge sentences)
    for r in results:
        if tier == "verified" and r.status in ("verified", "partial") and r.evidence and r.checks.get("entail") not in ("supported", "partial"):
            r.status = "unverifiable"
            r.problems.append("semantic_check_not_completed")
        if not any(p.startswith("overclaim:") for p in r.problems):
            over = st.overclaims(r.text)
            if over:
                r.problems += ["overclaim:%s" % w for w in over]
                if "strength_over" not in r.problems:
                    r.problems.append("strength_over")
                r.fix = st.soften(r.fix or r.text)
                r.checks.setdefault("dims", {"attribution": "n/a", "condition": "n/a", "strength": "over", "overclaims": []})["overclaims"] = over
    return {"results": [r.to_dict() for r in results], "summary": summarize(results)}


def dims_of(r: SentenceResult, subj: dict, text: str) -> dict:
    """The four trust dimensions of one sentence (overall plan §3.3): attribution (whose result), condition
    (comparable settings), strength (wording within the evidence), and the over-claims found. Scope is a
    property of the whole answer (see verify/scope.py)."""
    vals = set(subj.values())
    attribution = "mismatch" if "subject_mismatch" in r.problems else "ok" if "ok" in vals else "unknown" if vals else "n/a"
    cmp = r.checks.get("comparable", "ok")
    condition = "incomparable" if "incomparable" in r.problems else ("ok" if COMPARE_RE.search(text or "") else "n/a") if cmp == "ok" else "incomparable"
    strength = "over" if "strength_over" in r.problems else "ok"
    return {"attribution": attribution, "condition": condition, "strength": strength,
            "overclaims": [p.split(":", 1)[1] for p in r.problems if p.startswith("overclaim:")]}


def _record(ws: Workspace, ev: Evidence, res: tuple[bool, str]) -> None:
    ok, mode = res
    status = "verified" if ok and not mode.startswith("abstract") else ("unverifiable" if ok else "unsupported")
    if ev.verify.locate == mode and ev.verify.status == status:
        return
    ev.verify = VerifyResult(exists=True, locate=mode, status=status, numbers=ev.verify.numbers, subject=ev.verify.subject)
    ws.put(ev)


def summarize(results: list[SentenceResult]) -> dict:
    counts: dict[str, int] = {}
    problems: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
        for p in r.problems:
            k = p.split(":", 1)[0]
            problems[k] = problems.get(k, 0) + 1
    factual = sum(v for k, v in counts.items() if k != "n/a")
    supported = counts.get("verified", 0) + counts.get("partial", 0)
    return {"sentences": len(results), "factual": factual, "by_status": counts, "problems": problems,
            "supported_ratio": round(supported / factual, 3) if factual else None,
            "unsupported": [r.index for r in results if r.status == "unsupported"]}
