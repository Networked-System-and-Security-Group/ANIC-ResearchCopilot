"""Relations between included papers and the technical lineage (overall plan §3.5.2; implementation plan C2).

For each citation between two included papers (B7), the program collects the citing paper's sentences
that cite the other one (numbered marker `[n]`, author–year, or the cited method's short name). The
`worker` role types each relation as improves / compares / extends / refutes / combines / related and
states the condition under which it holds, quoting one of the given sentences. The program checks the
quote against the sentences it gave; a relation whose quote does not match, or whose type is not one of
the five, is recorded as "related" with the program's own sentence. Every relation is supported by an
evidence object anchored to the located sentence, so relation edges in the lineage always have a quote
one can open. Citations without a citing sentence stay plain `cites` edges.

`analysis/lineage.json` is the lineage the survey section, the right-sidebar lineage view and the core
paper roles (C3) read: papers by time and method family, typed relation edges, plain citations, and the
number of branches (method families)."""
from __future__ import annotations

import asyncio
import re
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..citations import link_citations, norm
from ..evidence import evidence_from_passage
from ..resilience import FATAL, RCError
from ..schemas import REL_KINDS, Evidence, Passage, Relation, Source, now_iso
from ..textutil import clamp, normalize
from .common import quote_in

LINEAGE = "analysis/lineage.json"
MAX_SENTENCES = 3
BATCH = 6
PAIRS = {"quick": 40, "standard": 120, "deep": 240}
_BRACKET = re.compile(r"\[([\d,\s–\-]+)\]")
_SENT_SPLIT = re.compile(r"(?<=[.!?。；;])\s+")


class RelItem(BaseModel):
    pair: str
    kind: str = "related"
    condition: str = ""
    quote: str = ""


class RelBatch(BaseModel):
    items: list[RelItem] = Field(default_factory=list)


REL_PROMPT = """判断每组中论文 A 与它引用的论文 B 之间的关系。只根据给出的引用句判断，不用外部知识。
类型只能是：improves（A 改进 B 的方法）、compares（A 与 B 做实验对比，或以 B 为基线）、extends（A 沿用或扩展 B 的方法、设置或数据）、refutes（A 的结果或论证反驳 B 的结论）、combines（A 把 B 与其他方法组合）、related（只是提及，或句子不足以判断）。
"受启发于""参考了"之类含糊的表述判为 related。
condition：关系成立的条件（数据集、设置、规模、预算等），句中没有写就留空。
quote：从给出的句子中原样复制支撑判断的一句。
只输出 JSON：{"items":[{"pair":"R1","kind":"improves","condition":"","quote":"…"}]}"""


def _numbers(group: str) -> set[int]:
    out: set[int] = set()
    for part in re.split(r"[,\s]+", group.strip()):
        m = re.fullmatch(r"(\d+)\s*[–\-]\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if 0 < b - a < 50:
                out.update(range(a, b + 1))
        elif part.isdigit():
            out.add(int(part))
    return out


def short_name(title: str) -> str:
    """The method name a title starts with ("FlashAttention: Fast and …" → "FlashAttention"), if any."""
    head = (title or "").split(":", 1)[0].strip()
    if ":" in (title or "") and 3 <= len(head) <= 30 and len(head.split()) <= 2:
        return head
    return ""


def markers(cited: Source, n: Optional[int]) -> list[re.Pattern]:
    pats: list[re.Pattern] = []
    name = short_name(cited.title)
    if name:
        pats.append(re.compile(r"(?<![\w\-])%s(?![\w\-])" % re.escape(name)))
    if cited.authors and cited.year:
        last = re.sub(r"[^\w\-']", "", str(cited.authors[0]).split()[-1]) if str(cited.authors[0]).split() else ""
        if len(last) >= 2:
            pats.append(re.compile(r"\b%s\b(?:\s+et\s+al\.?|\s+(?:and|&)\s+\w+)?[\s,(]*%d" % (re.escape(last), cited.year)))
    return pats


def citing_sentences(ws: Any, src: str, cited: Source, n: Optional[int], k: int = MAX_SENTENCES) -> list[tuple[str, str]]:
    """(passage id, sentence) pairs of `src` that cite `cited`: numbered marker first, then names."""
    pats = markers(cited, n)
    numbered: list[tuple[str, str]] = []
    named: list[tuple[str, str]] = []
    for p in ws.query("passage", pid=src):
        if not isinstance(p, Passage):
            continue
        for s in _SENT_SPLIT.split(p.text.replace("\n", " ")):
            s = s.strip()
            if len(s) < 20 or len(s) > 600:
                continue
            if n is not None and any(n in _numbers(m.group(1)) for m in _BRACKET.finditer(s)):
                numbered.append((p.id, s))
            elif any(pt.search(s) for pt in pats):
                named.append((p.id, s))
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for pid, s in numbered + named:
        key = normalize(s)
        if key not in seen:
            seen.add(key)
            out.append((pid, s))
    return out[:k]


def _relation_index(ws: Any) -> dict[tuple[str, str], Relation]:
    return {(r.src, r.dst): r for r in ws.query("relation") if isinstance(r, Relation)}


async def extract_relations(ctx: Any, pids: list[str], max_pairs: int = 120, concurrency: int = 3) -> dict:
    """Citations among `pids` → typed relations with located citing sentences."""
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for relation extraction (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    cites = link_citations(ws, pids, by=ctx.by())
    inside = set(pids)
    srcs = {p: ws.get(p) for p in pids}
    work: list[dict] = []
    for c in cites:
        if c["src"] in inside and c["dst"] in inside and isinstance(srcs.get(c["dst"]), Source):
            sents = citing_sentences(ws, c["src"], srcs[c["dst"]], c.get("n"))
            if sents:
                work.append({**c, "sents": sents})
    work = work[:max_pairs]
    for i, w in enumerate(work):
        w["pair"] = "R%d" % (i + 1)
    answers: dict[str, RelItem] = {}
    sem = asyncio.Semaphore(concurrency)

    async def one(batch: list[dict]) -> None:
        blocks = []
        for w in batch:
            a, b = srcs[w["src"]], srcs[w["dst"]]
            blocks.append("[pair] %s\n[A] %s %s\n[B] %s %s\n[sentences]\n%s" % (
                w["pair"], w["src"], clamp(a.title, 120), w["dst"], clamp(b.title, 120),
                "\n".join("%d. %s" % (j + 1, s) for j, (_, s) in enumerate(w["sents"]))))
        async with sem:
            ctx.check_cancel()
            try:
                out = await llm.chat_json("worker", [{"role": "system", "content": REL_PROMPT}, {"role": "user", "content": "\n\n".join(blocks)}],
                                          RelBatch, max_tokens=1500, prompt_id="relation@1")
            except RCError as exc:
                if exc.error_class == FATAL:
                    raise
                return
        for it in out.items:
            answers[it.pair] = it

    batches = [work[i:i + BATCH] for i in range(0, len(work), BATCH)]
    for i in range(0, len(batches), concurrency):
        ctx.progress("论文关系 %d/%d" % (min(len(work), (i + concurrency) * BATCH), len(work)))
        await asyncio.gather(*(one(b) for b in batches[i:i + concurrency]))
    existing = _relation_index(ws)
    stored: list[Relation] = []
    counts: dict[str, int] = {}
    skipped = 0
    for w in work:
        it = answers.get(w["pair"])
        kind = (it.kind if it else "related").strip().lower()
        note = ""
        chosen: Optional[tuple[str, str]] = None
        if it and it.quote.strip():
            chosen = next(((pid, s) for pid, s in w["sents"] if quote_in(it.quote, s, min_len=12)), None)
        if kind not in REL_KINDS:
            kind, note = "related", "类型不在五类之内，记为相关"
        if chosen is None:
            if it is None:
                note = "模型未给出判断，记为相关"
            elif kind != "related":
                note = "引用原句未核对上，记为相关"
            kind = "related"
            chosen = w["sents"][0]
        pid_, sent = chosen
        quote = it.quote.strip() if it and it.quote.strip() and len(it.quote.strip()) >= 20 and normalize(it.quote) in normalize(sent) else sent
        try:
            ev = evidence_from_passage(ws, pid_, quote, subject="cited_work", category="relation", save=False)
        except RCError:
            # The model's sentence may have come from another passage (or was paraphrased); a
            # relation without a locatable quote is recorded as a plain mention instead of
            # failing the whole synthesis run.
            try:
                ev = evidence_from_passage(ws, pid_, sent, subject="cited_work", category="relation", save=False)
                quote = sent
            except RCError:
                skipped += 1
                continue
        ev.verify.locate, ev.verify.status = "exact", "verified"
        ev = ws.put(ev, by=ctx.by())
        old = existing.get((w["src"], w["dst"]))
        rel = Relation(id=old.id if old else "", src=w["src"], dst=w["dst"], kind=kind, condition=clamp((it.condition if it else "") or "", 300),
                       quote=quote, evidence=[ev.id], status="verified", by="model" if it else "rule", note=note)
        stored.append(rel)
        counts[kind] = counts.get(kind, 0) + 1
    if stored:
        stored = ws.put_many(stored, by=ctx.by())
    return {"citations": len(cites), "with_sentences": len(work), "relations": [r.id for r in stored], "by_kind": counts, "skipped": skipped}


def build_lineage(ws: Any, pids: list[str], families: list[dict]) -> dict:
    """`analysis/lineage.json`: papers by year and family, typed relation edges, plain citations."""
    inside = set(pids)
    fam_of = {p: f["name"] for f in families for p in f.get("papers", [])}
    nodes = []
    for p in pids:
        s = ws.get(p)
        if isinstance(s, Source):
            nodes.append({"pid": p, "title": s.title, "short": short_name(s.title), "year": s.year, "family": fam_of.get(p, "")})
    rels = [r for r in ws.query("relation") if isinstance(r, Relation) and r.src in inside and r.dst in inside]
    edges = [{"id": r.id, "src": r.src, "dst": r.dst, "kind": r.kind, "condition": r.condition, "quote": r.quote, "evidence": r.evidence,
              "status": r.status, "note": r.note} for r in rels]
    with_rel = {(r.src, r.dst) for r in rels}
    from ..citations import citations
    plain = [{"src": c["src"], "dst": c["dst"], "how": c.get("how", "")} for c in citations(ws)
             if c.get("src") in inside and c.get("dst") in inside and (c["src"], c["dst"]) not in with_rel]
    by_kind: dict[str, int] = {}
    for e in edges:
        by_kind[e["kind"]] = by_kind.get(e["kind"], 0) + 1
    year = {n["pid"]: n["year"] or 0 for n in nodes}
    fams = []
    for f in families:
        ps = [p for p in f.get("papers", []) if p in inside]
        if not ps:
            continue
        ordered = sorted(ps, key=lambda p: (year.get(p, 0), p))
        fams.append({"name": f["name"], "papers": ordered, "first": ordered[0], "latest": ordered[-1]})
    branches = sum(1 for f in fams if f["name"] != "其他") or len(fams)
    out = {"at": now_iso(), "families": fams, "nodes": sorted(nodes, key=lambda n: (n["year"] or 0, n["pid"])), "edges": edges, "cites": plain,
           "stats": {"papers": len(nodes), "relations": len(edges), "typed": sum(1 for e in edges if e["kind"] != "related"), "by_kind": by_kind,
                     "cites": len(plain) + len(edges), "branches": branches}}
    ws.write_json(LINEAGE, out)
    return out


VERB = {"improves": "改进了", "compares": "与{b}进行了对比", "extends": "沿用并扩展了", "refutes": "对{b}的结论提出了反驳",
        "combines": "把{b}与其他方法组合"}


def lineage_sentences(ws: Any, limit: int = 20) -> list[dict]:
    """Sentences of the survey's lineage section: one per typed relation, citing the relation's evidence."""
    lin = ws.read_json(LINEAGE, {}) or {}
    titles = {n["pid"]: (n.get("short") or clamp(n.get("title", ""), 40)) for n in lin.get("nodes", [])}
    year = {n["pid"]: n.get("year") or 0 for n in lin.get("nodes", [])}
    edges = sorted([e for e in lin.get("edges", []) if e.get("kind") in VERB and e.get("evidence")],
                   key=lambda e: (year.get(e["src"], 0), e["src"]))
    out = []
    for e in edges[:limit]:
        a, b = "《%s》" % titles.get(e["src"], e["src"]), "《%s》" % titles.get(e["dst"], e["dst"])
        verb = VERB[e["kind"]]
        text = "%s%s" % (a, verb.format(b=b)) if "{b}" in verb else "%s%s%s" % (a, verb, b)
        if e.get("condition"):
            text += "（条件：%s）" % e["condition"].rstrip("。.")
        out.append({"text": text + "。", "evidence": list(e["evidence"][:1]), "relation": e["id"]})
    return out


BUILD = ("improves", "extends")


def relation_gaps(ws: Any, limit: int = 6) -> list[Any]:
    """Gaps computed from the relation graph (C5), each citing the relations' evidence:

    - uncombined_complements: two papers of different families both improve or extend the same work, and
      no relation or citation connects them (no combination of the two was found);
    - uncompared_methods: two papers of the same family both compare with the same work but are not
      compared (or otherwise related) with each other."""
    from ..schemas import Gap
    lin = ws.read_json(LINEAGE, {}) or {}
    nodes = {n["pid"]: n for n in lin.get("nodes", [])}
    name = lambda p: "《%s》" % (nodes[p].get("short") or clamp(nodes[p].get("title", ""), 40))  # noqa: E731
    linked = {(e["src"], e["dst"]) for e in lin.get("edges", [])} | {(c["src"], c["dst"]) for c in lin.get("cites", [])}
    near = lambda a, b: (a, b) in linked or (b, a) in linked  # noqa: E731
    by_dst: dict[tuple[str, str], list[dict]] = {}
    for e in lin.get("edges", []):
        if e["src"] in nodes and e["dst"] in nodes and e.get("evidence"):
            group = "build" if e["kind"] in BUILD else e["kind"]
            by_dst.setdefault((group, e["dst"]), []).append(e)
    out: list[Gap] = []
    seen: set[tuple[str, str, str]] = set()
    for (group, dst), es in sorted(by_dst.items(), key=lambda kv: -max(nodes[e["src"]].get("year") or 0 for e in kv[1])):
        if group not in ("build", "compares"):
            continue
        for i in range(len(es)):
            for j in range(i + 1, len(es)):
                x, y = es[i], es[j]
                a, b = sorted((x["src"], y["src"]))
                fa, fb = nodes[a].get("family", ""), nodes[b].get("family", "")
                if a == b or near(a, b):
                    continue
                if group == "build" and fa != fb:
                    kind = "uncombined_complements"
                    text = "%s与%s都在%s的基础上改进或扩展（分别属于%s、%s），检索到的工作中未见二者的组合" % (name(a), name(b), name(dst), fa or "未归类", fb or "未归类")
                elif group == "compares" and fa == fb:
                    kind = "uncompared_methods"
                    text = "%s与%s都与%s做了对比（同属%s），但检索到的工作中未见二者之间的直接对比" % (name(a), name(b), name(dst), fa or "同一家族")
                else:
                    continue
                if (kind, a, b) in seen:
                    continue
                seen.add((kind, a, b))
                out.append(Gap(kind=kind, description=text, evidence=[x["evidence"][0], y["evidence"][0]], relations=[x["id"], y["id"]],
                               origin="relations", confidence=0.5))
    per: dict[str, int] = {}
    keep = []
    for g in out:
        per[g.kind] = per.get(g.kind, 0) + 1
        if per[g.kind] <= limit:
            keep.append(g)
    return keep


def relation_evidence(ws: Any, rid: str) -> list[Evidence]:
    r = ws.get(rid)
    return [e for e in ws.get_many(r.evidence)] if isinstance(r, Relation) else []


def lineage_summary(ws: Any) -> Optional[dict]:
    lin = ws.read_json(LINEAGE, None)
    if not isinstance(lin, dict):
        return None
    return {"papers": lin["stats"]["papers"], "branches": lin["stats"]["branches"], "relations": lin["stats"]["relations"],
            "typed": lin["stats"]["typed"], "by_kind": lin["stats"]["by_kind"]}


__all__ = ["build_lineage", "extract_relations", "lineage_sentences", "lineage_summary", "norm", "short_name"]
