"""Conflict detection and handling (design v0.2 §4.4.3).

Numeric conflicts: numbers for the same (method, dataset, metric) that differ
beyond tolerance — decided by the program. Claim conflicts: opposite-polarity
claims about the same entity, judged by the worker model twice with the two
sides swapped; counted only when both judgments agree. Every conflict gets a
cause (setting / version / subject / measurement / unexplained) and is reported
with both sides in parallel, never silently resolved.
"""
from __future__ import annotations

import asyncio
import itertools
import re
from typing import Any, Iterable, Literal, Optional

from pydantic import BaseModel

from .entities import norm_key
from .schemas import Conflict, Evidence, NumberRef
from .textutil import normalize
from .workspace import Workspace

POS = re.compile(r"提升|提高|改善|优于|增加|更好|有效|improv|increas|better|outperform|help|benefit|gain", re.I)
NEG = re.compile(r"下降|降低|变差|劣于|无效|损害|没有提升|未能|hurt|decreas|worse|degrad|no (?:gain|improvement)|fail|harm", re.I)


def _tol(a: float, b: float, abs_tol: float, rel_tol: float) -> bool:
    return abs(a - b) > max(abs_tol, rel_tol * max(abs(a), abs(b)))


def _same_work(ws: Workspace, pa: str, pb: str) -> bool:
    if pa == pb:
        return True
    a, b = ws.get(pa), ws.get(pb)
    if a is None or b is None:
        return False
    ta, tb = norm_key(getattr(a, "title", "")), norm_key(getattr(b, "title", ""))
    return bool(ta) and ta == tb


def classify_cause(ws: Workspace, ea: Evidence, na: NumberRef, eb: Evidence, nb: NumberRef) -> str:
    if na.setting and nb.setting and na.setting != nb.setting:
        return "setting_diff"
    if (na.split and nb.split and na.split != nb.split):
        return "setting_diff"
    if ea.pid != eb.pid and _same_work(ws, ea.pid, eb.pid):
        return "version_diff"
    subj = {ea.subject, eb.subject}
    if "unknown" in subj:
        return "subject_misplaced"
    if "this_paper" in subj and subj & {"baseline", "cited_work"}:
        return "measurement_diff"
    if not (na.setting or nb.setting):
        return "setting_diff" if ea.pid != eb.pid else "unexplained"
    return "unexplained"


def detect_numeric(ws: Workspace, evidence: Optional[Iterable[Evidence]] = None, abs_tol: float = 0.15, rel_tol: float = 0.005,
                   save: bool = True) -> list[Conflict]:
    evs = list(evidence) if evidence is not None else ws.query("evidence")
    groups: dict[tuple[str, str, str], list[tuple[Evidence, NumberRef]]] = {}
    for e in evs:
        for n in e.numbers:
            if n.method and n.dataset and n.metric:
                groups.setdefault((n.method, n.dataset, n.metric), []).append((e, n))
    existing = {tuple(sorted(c.pair)) for c in ws.query("conflict")}
    found: list[Conflict] = []
    for (method, dataset, metric), items in groups.items():
        for (ea, na), (eb, nb) in itertools.combinations(items, 2):
            if ea.id == eb.id or (ea.anchor.table and ea.anchor.table == eb.anchor.table):
                continue
            if (na.unit or "") != (nb.unit or "") and na.unit and nb.unit:
                continue
            if not _tol(na.value, nb.value, abs_tol, rel_tol):
                continue
            pair = tuple(sorted((ea.id, eb.id)))
            if pair in existing:
                continue
            existing.add(pair)
            cause = classify_cause(ws, ea, na, eb, nb)
            found.append(Conflict(pair=list(pair), kind="numeric", values=[na.value, nb.value] if pair[0] == ea.id else [nb.value, na.value],
                                  key={"method": method, "dataset": dataset, "metric": metric, "split": na.split or nb.split or "",
                                       "setting": "unknown" if not (na.setting or nb.setting) else "differs" if na.setting != nb.setting else "same"},
                                  cause=cause, resolution="fix_subject_then_reverify" if cause == "subject_misplaced" else "parallel_report"))
    if save and found:
        found = ws.put_many(found, by={"stage": "conflicts"})
    return found


class Judgement(BaseModel):
    relation: Literal["contradict", "compatible", "unrelated"]
    reason: str = ""


JUDGE = """判断两条论断是否互相矛盾（同一对象、同一条件下结论相反）。只依据给出的文字。
输出 JSON：{"relation": "contradict|compatible|unrelated", "reason": "一句话"}

论断甲：{a}
论断乙：{b}"""


def polarity(text: str) -> int:
    p, n = bool(POS.search(text or "")), bool(NEG.search(text or ""))
    return 0 if p == n else (1 if p else -1)


def claim_candidates(items: list[tuple[str, str, set[str]]]) -> list[tuple[int, int]]:
    """items: (id, text, entity keys). Pairs that share an entity and have opposite polarity."""
    out = []
    for i, j in itertools.combinations(range(len(items)), 2):
        a, b = items[i], items[j]
        if a[2] & b[2] and polarity(a[1]) * polarity(b[1]) == -1:
            out.append((i, j))
    return out


async def detect_claims(ws: Workspace, llm: Any, ids: Optional[list[str]] = None, save: bool = True, max_pairs: int = 40) -> list[Conflict]:
    objs = ws.get_many(ids) if ids else ws.query("evidence") + ws.query("claim")
    names = [(e.id, [e.canonical] + e.aliases) for e in ws.query("entity")]
    items = []
    for o in objs:
        text = getattr(o, "quote", "") or getattr(o, "text", "")
        nt = normalize(text)
        keys = {eid for eid, ns in names if any(n and normalize(n) in nt for n in ns)}
        if keys:
            items.append((o.id, text, keys))
    pairs = claim_candidates(items)[:max_pairs]
    existing = {tuple(sorted(c.pair)) for c in ws.query("conflict")}

    async def judge(i: int, j: int) -> Optional[Conflict]:
        a, b = items[i], items[j]
        if tuple(sorted((a[0], b[0]))) in existing:
            return None
        r1, r2 = await asyncio.gather(
            llm.chat_json("worker", [{"role": "user", "content": JUDGE.replace("{a}", a[1]).replace("{b}", b[1])}], Judgement, max_tokens=200, prompt_id="conflict@1"),
            llm.chat_json("worker", [{"role": "user", "content": JUDGE.replace("{a}", b[1]).replace("{b}", a[1])}], Judgement, max_tokens=200, prompt_id="conflict@1"))
        if r1.relation == r2.relation == "contradict":
            return Conflict(pair=sorted([a[0], b[0]]), kind="claim", key={"entities": ",".join(sorted(a[2] & b[2]))},
                            cause="unexplained", resolution="parallel_report", values=[a[1], b[1]])
        return None

    found = [c for c in await asyncio.gather(*(judge(i, j) for i, j in pairs)) if c is not None]
    if save and found:
        found = ws.put_many(found, by={"stage": "conflicts"})
    return found


def conflicts_touching(ws: Workspace, ids: Iterable[str]) -> list[Conflict]:
    s = set(ids)
    return [c for c in ws.query("conflict") if s & set(c.pair)]


def describe(ws: Workspace, c: Conflict) -> dict:
    """Both sides with quotes and sources, for answers, survey sections and the conflict panel."""
    sides = []
    for eid in c.pair:
        e = ws.get(eid)
        src = ws.get(getattr(e, "pid", "")) if e else None
        sides.append({"id": eid, "quote": getattr(e, "quote", "") or getattr(e, "text", ""), "pid": getattr(e, "pid", ""),
                      "title": getattr(src, "title", ""), "page": getattr(getattr(e, "anchor", None), "page", 0),
                      "subject": getattr(e, "subject", "")})
    names = {k: (getattr(ws.get(v), "canonical", v) if str(v).startswith("EN-") else v) for k, v in c.key.items()}
    label = {"setting_diff": "设置差异", "version_diff": "版本差异", "subject_misplaced": "主体错置", "measurement_diff": "测量差异",
             "unexplained": "未解释分歧"}.get(c.cause, c.cause)
    return {"id": c.id, "kind": c.kind, "key": names, "values": c.values, "cause": c.cause, "cause_label": label, "sides": sides, "status": c.status}
