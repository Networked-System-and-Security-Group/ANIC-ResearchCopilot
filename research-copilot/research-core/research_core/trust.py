"""Trust state of handed-over objects (overall plan §3.6, §4.3; implementation plan D1).

Modes hand work to each other by object id. Every handoff carries, for each referenced object, its
trust state as the program knows it — the verification status of evidence and claims, the strength
of a claim, how much of a gap's or a conflict's evidence was located in the full text, whether a
question card was confirmed — and whether the object may serve as a *basis* downstream.

Basis rule (decided by the researcher, 2026-11-16): only evidence located in the paper's full text
(`verify.status == "verified"`) may serve as the source basis of an idea. Evidence located only in the
abstract (`unverifiable`) may be cited as background, never as a basis; unlocated evidence
(`unsupported`) may not be used. A gap or a conflict is a basis when at least one of its evidence
items is verified and none is unsupported; a gap computed from the relation graph is a basis when
every relation it rests on is verified (its citing sentence located by the program). Evidence still `pending` is located on demand (a program
check, no model) before it is judged."""
from __future__ import annotations

from typing import Any, Iterable

from .schemas import Claim, Conflict, Evidence, ExperimentSpec, Gap, Hypothesis, Idea, Metric, QuestionCard, Relation, Source

#: Evidence statuses accepted as a source basis.
BASIS_STATUSES = ("verified",)
#: Label of each evidence / claim status for messages.
STATUS_ZH = {"verified": "全文核验通过", "partial": "部分支持", "unverifiable": "仅摘要", "unsupported": "未能定位",
             "model_knowledge": "模型知识", "pending": "未核验"}


def evidence_status(ws: Any, ev: Evidence, check: bool = True) -> str:
    """Verification status of an evidence item; a pending item is located first (program check)."""
    if check and ev.verify.status == "pending":
        from .verify.contract import _record, locate_evidence
        try:
            _record(ws, ev, locate_evidence(ws, ev))
        except Exception:  # noqa: BLE001 - an unreadable page cache leaves the item pending
            return ev.verify.status
        cur = ws.get(ev.id)
        if isinstance(cur, Evidence):
            return cur.verify.status
    return ev.verify.status


def _ev_counts(ws: Any, ids: Iterable[str], check: bool) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in ws.get_many(list(ids)):
        if isinstance(e, Evidence):
            s = evidence_status(ws, e, check)
            out[s] = out.get(s, 0) + 1
    return out


def _from_evidence(counts: dict[str, int], total: int) -> tuple[str, bool]:
    verified = counts.get("verified", 0)
    basis = verified > 0 and not counts.get("unsupported", 0)
    status = "verified" if total and verified == total else "partial" if verified else "unverified"
    return status, basis


def of(ws: Any, oid: str, check: bool = True) -> dict:
    """Trust state of one object: {id, type, status, basis, …type-specific fields, note}."""
    o = ws.get(oid) if oid else None
    if o is None:
        return {"id": oid, "type": "", "status": "missing", "basis": False, "note": "对象不存在"}
    out: dict[str, Any] = {"id": oid, "type": o.type}
    if isinstance(o, Evidence):
        s = evidence_status(ws, o, check)
        out.update(status=s, basis=s in BASIS_STATUSES, subject=o.subject, pid=o.pid, note=STATUS_ZH.get(s, s))
    elif isinstance(o, Claim):
        s = o.verify.status
        out.update(status=s, strength=o.strength, basis=s in BASIS_STATUSES, origin=o.origin, note=STATUS_ZH.get(s, s))
    elif isinstance(o, (Gap, Conflict)):
        ids = list(o.evidence) if isinstance(o, Gap) else list(o.pair)
        counts = _ev_counts(ws, ids, check)
        status, basis = _from_evidence(counts, len(ids))
        out.update(status=status, basis=basis, evidence=counts, n_evidence=len(ids),
                   note="证据 %d 条，全文核验通过 %d 条%s" % (len(ids), counts.get("verified", 0),
                                                 "，未能定位 %d 条" % counts["unsupported"] if counts.get("unsupported") else ""))
        if isinstance(o, Gap):
            out["confidence"] = o.confidence
            if o.relations:
                # a relation-graph gap (C5) rests on its relations: each citing sentence located by the program
                rels = [r for r in ws.get_many(o.relations) if isinstance(r, Relation)]
                ok = sum(1 for r in rels if r.status == "verified")
                out.update(relations=len(o.relations), relations_verified=ok)
                if rels and ok == len(o.relations):
                    out.update(status="verified", basis=True, note="由 %d 条关系算出，引用原句均已定位" % ok)
                else:
                    out.update(basis=False, note="由 %d 条关系算出，引用原句已定位 %d 条" % (len(o.relations), ok))
    elif isinstance(o, Relation):
        out.update(status=o.status, basis=o.status == "verified", kind=o.kind, note="引用原句已定位" if o.status == "verified" else "引用原句未定位")
    elif isinstance(o, QuestionCard):
        from .qcard import check as qcheck
        c = qcheck(o)
        out.update(status=o.status, basis=o.status == "confirmed" and c["complete"], complete=c["complete"], missing=c["missing"],
                   note=("研究者已确认" if o.status == "confirmed" else "草稿，未经研究者确认") + ("" if c["complete"] else "；缺：%s" % "、".join(c["missing"])))
    elif isinstance(o, Idea):
        src = idea_sources(ws, o, check)
        out.update(status=o.status, basis=src["ok"], novelty=(o.plan.get("novelty") or {}).get("verdict"),
                   first_judgement=(o.plan.get("first_judgement") or {}).get("judgement"), trial=(o.plan.get("trial") or {}).get("result"),
                   sources=src, note="来源依据均经全文核验" if src["ok"] else "来源依据有问题：%s" % "；".join(src["problems"][:3]))
    elif isinstance(o, Hypothesis):
        out.update(status=o.status, basis=o.status == "supported", note={"untested": "未检验", "supported": "支持", "refuted": "反驳",
                                                                         "insufficient": "证据不足"}.get(o.status, o.status))
    elif isinstance(o, ExperimentSpec):
        hs = [h for h in ws.get_many(o.hypotheses) if isinstance(h, Hypothesis)]
        out.update(status=o.status, basis=False, hypotheses={h.id: h.status for h in hs}, note="实验契约 %s" % o.status)
    elif isinstance(o, Metric):
        ok = bool((o.source or {}).get("file"))
        out.update(status="verified" if ok else "unverifiable", basis=ok, note="由程序从运行日志登记" if ok else "没有日志出处")
    elif isinstance(o, Source):
        out.update(status=o.access, basis=o.access == "fulltext", note={"fulltext": "有全文", "abstract_only": "仅摘要"}.get(o.access, o.access))
    else:
        out.update(status=getattr(o, "status", ""), basis=False, note="")
    return out


def of_many(ws: Any, ids: Iterable[str], check: bool = True) -> list[dict]:
    return [of(ws, i, check) for i in dict.fromkeys(ids)]


def summarize(items: list[dict]) -> dict:
    by: dict[str, int] = {}
    for t in items:
        by[t.get("status", "")] = by.get(t.get("status", ""), 0) + 1
    return {"objects": len(items), "basis": sum(1 for t in items if t.get("basis")), "by_status": by,
            "not_basis": [t["id"] for t in items if not t.get("basis")]}


def basis_evidence(ws: Any, ids: Iterable[str], check: bool = True) -> tuple[list[str], list[dict]]:
    """Split evidence ids into those usable as a basis and the rest ({id, status})."""
    ok, rest = [], []
    for i in dict.fromkeys(ids or []):
        e = ws.get(i)
        if not isinstance(e, Evidence):
            continue
        s = evidence_status(ws, e, check)
        (ok.append(i) if s in BASIS_STATUSES else rest.append({"id": i, "status": s}))
    return ok, rest


def basis_sources(ws: Any, ids: Iterable[str], check: bool = True) -> tuple[list[str], list[dict]]:
    """Split gap / conflict ids into bases and the rest ({id, status, note})."""
    ok, rest = [], []
    for i in dict.fromkeys(ids or []):
        o = ws.get(i)
        if not isinstance(o, (Gap, Conflict)):
            continue
        t = of(ws, i, check)
        (ok.append(i) if t["basis"] else rest.append({"id": i, "status": t["status"], "note": t["note"]}))
    return ok, rest


def idea_sources(ws: Any, idea: Idea, check: bool = True) -> dict:
    """Whether an idea's source basis (source gaps, supporting evidence, the failure evidence of its
    mechanism) rests on full-text-verified evidence."""
    p = idea.plan or {}
    gaps_ok, gaps_bad = basis_sources(ws, list(p.get("source_gaps") or idea.source_gaps), check)
    ev_ok, ev_bad = basis_evidence(ws, list(p.get("evidence") or []), check)
    fail = ((p.get("mechanism") or {}).get("failure") or {}).get("evidence") or []
    fail_ok, fail_bad = basis_evidence(ws, list(fail), check)
    problems = []
    if not gaps_ok:
        problems.append("没有可作依据的来源缺口或冲突")
    if ev_bad:
        problems.append("证据 %s 未经全文核验" % "、".join("%s（%s）" % (x["id"], STATUS_ZH.get(x["status"], x["status"])) for x in ev_bad[:4]))
    if fail and not fail_ok:
        problems.append("机制链的失败原因没有经全文核验的证据")
    return {"ok": not problems, "problems": problems, "gaps": gaps_ok, "evidence": ev_ok, "failure_evidence": fail_ok,
            "not_basis": gaps_bad + ev_bad + fail_bad}


def lines(items: list[dict], limit: int = 8) -> list[str]:
    """Short lines for state cards: one per referenced object."""
    out = []
    for t in items[:limit]:
        extra = " · %s" % t["strength"] if t.get("strength") else ""
        out.append("%s %s%s：%s%s" % (t["id"], t.get("status", ""), extra, t.get("note", ""), "" if t.get("basis") else "（不可作依据）"))
    return out


def handoff_block(ws: Any, refs: list[str], check: bool = True) -> tuple[list[dict], dict]:
    items = of_many(ws, refs, check)
    return items, summarize(items)
