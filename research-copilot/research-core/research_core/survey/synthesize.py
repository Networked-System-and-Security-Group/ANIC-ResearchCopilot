"""R5 synthesis (design v0.2 §5.2.4 (5)(6)): method families, timeline, comparability-labelled matrix,
conflicts with causes, and gaps — each a first-class artifact other modes reuse.

The matrix holds only numbers from located table-cell evidence; each column is one comparability key
(dataset, metric, split), so numbers in a column can be compared, and differing settings are labelled.
Gaps come from the program (unresolved conflicts, thinly covered settings) and from recurring
limitations the model groups across papers; every gap cites existing evidence."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ..conflicts import describe, detect_claims, detect_numeric
from ..resilience import FATAL, INPUT, RCError
from ..schemas import Card, Entity, Evidence, Gap, Source, now_iso
from ..textutil import clamp
from .common import depth_of, included
from .relations import PAIRS, build_lineage, extract_relations

OTHER = "其他"


class Family(BaseModel):
    name: str
    description: str = ""
    papers: list[str] = Field(default_factory=list)
    representative: str = ""


class Taxonomy(BaseModel):
    families: list[Family] = Field(default_factory=list)


class LimitGroup(BaseModel):
    description: str
    papers: list[str] = Field(default_factory=list)
    kind: Literal["recurring_limitation", "uncombined_complements", "scale_gap"] = "recurring_limitation"


class LimitGroups(BaseModel):
    groups: list[LimitGroup] = Field(default_factory=list)


TAX_PROMPT = """把下列论文按方法家族分类（3–8 个家族）。每篇论文必须且只能归入一个家族；为每个家族给出 1–2 句描述和一篇代表作。
只输出 JSON：{"families":[{"name":"…","description":"…","papers":["P-…"],"representative":"P-…"}]}"""
LIMIT_PROMPT = """下面是多篇论文自述的局限。找出被至少两篇论文共同承认的局限（recurring_limitation），也可指出互补但未被组合的方法（uncombined_complements）或只在小规模上验证的问题（scale_gap）。
每组列出涉及的论文 ID（只用给出的 ID）。只输出 JSON：{"groups":[{"description":"…","papers":["P-…"],"kind":"recurring_limitation"}]}"""


def _name(ws: Any, eid: str, cache: dict[str, str]) -> str:
    if eid not in cache:
        e = ws.get(eid) if eid else None
        cache[eid] = e.canonical if isinstance(e, Entity) else eid
    return cache[eid]


def build_matrix(ws: Any, pids: set[str], families: dict[str, str]) -> dict:
    names: dict[str, str] = {}
    cols: dict[tuple[str, str, str], dict] = {}
    rows: dict[tuple[str, str], dict] = {}
    for e in ws.query("evidence"):
        if not isinstance(e, Evidence) or e.pid not in pids or e.anchor.kind != "table_cell":
            continue
        if e.verify.status not in ("verified", "unverifiable"):
            continue
        for n in e.numbers:
            if not (n.dataset and n.metric and n.method):
                continue
            ck = (n.dataset, n.metric, n.split or "")
            col = cols.setdefault(ck, {"id": "c%d" % (len(cols) + 1), "dataset": _name(ws, n.dataset, names), "metric": _name(ws, n.metric, names),
                                       "split": n.split or "", "dataset_id": n.dataset, "metric_id": n.metric})
            rk = (n.method, e.pid)
            row = rows.setdefault(rk, {"method": _name(ws, n.method, names), "method_id": n.method, "pid": e.pid,
                                       "family": families.get(e.pid, ""), "subject": e.subject, "cells": []})
            if any(c["col"] == col["id"] for c in row["cells"]):
                continue
            sig = ";".join("%s=%s" % kv for kv in sorted((n.setting or {}).items()))
            row["cells"].append({"col": col["id"], "value": n.value, "raw": n.raw, "unit": n.unit, "evidence": [e.id],
                                 "setting": sig, "status": e.verify.status})
    col_list = sorted(cols.values(), key=lambda c: -sum(1 for r in rows.values() for x in r["cells"] if x["col"] == c["id"]))
    for c in col_list:
        settings = {x["setting"] for r in rows.values() for x in r["cells"] if x["col"] == c["id"]}
        c["methods"] = sum(1 for r in rows.values() for x in r["cells"] if x["col"] == c["id"])
        c["comparable"] = len(settings) <= 1
    return {"columns": col_list, "rows": sorted(rows.values(), key=lambda r: (r["family"], r["method"]))}


async def run_synthesize(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for synthesis (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    rows = included(ws)
    pids = [r["pid"] for r in rows]
    scope = args.get("pids") or args.get("scope")
    if scope:
        keep = {str(p) for p in scope}
        pids = [p for p in pids if p in keep]
        if not pids:
            raise RCError(INPUT, "synthesis scope matches no included paper", field_name="pids")
    srcs = {p: ws.get(p) for p in pids}
    cards = {c.pid: c for c in ws.query("card") if isinstance(c, Card) and c.pid in srcs}
    # 1 taxonomy
    ctx.progress("方法家族分类")
    lines = []
    for p in pids:
        s = srcs[p]
        m = (cards.get(p).fields.get("method", {}) if p in cards else {}).get("text", "") if p in cards else ""
        lines.append("%s | %s | %s | %s" % (p, getattr(s, "year", "") or "", clamp(getattr(s, "title", ""), 140), clamp(m or getattr(s, "abstract", ""), 300)))
    try:
        tax = await llm.chat_json("planner", [{"role": "system", "content": TAX_PROMPT}, {"role": "user", "content": "\n".join(lines)}],
                                  Taxonomy, max_tokens=3000, prompt_id="taxonomy@1")
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        tax = Taxonomy()
    placed: dict[str, str] = {}
    fams = []
    for f in tax.families:
        papers = [p for p in f.papers if p in srcs and p not in placed]
        if not papers:
            continue
        for p in papers:
            placed[p] = f.name
        fams.append({"name": f.name, "description": f.description, "papers": papers,
                     "representative": f.representative if f.representative in papers else papers[0]})
    rest = [p for p in pids if p not in placed]
    if rest:
        fams.append({"name": OTHER, "description": "未能归入以上家族的论文", "papers": rest, "representative": rest[0]})
        for p in rest:
            placed[p] = OTHER
    ws.write_json("analysis/taxonomy.json", {"at": now_iso(), "families": fams})
    # 2 timeline
    timeline = sorted(({"pid": p, "year": getattr(srcs[p], "year", None), "title": getattr(srcs[p], "title", ""), "family": placed[p]} for p in pids),
                      key=lambda x: (x["year"] or 0, x["title"]))
    ws.write_json("analysis/timeline.json", {"items": timeline})
    # 2b relations between included papers and the technical lineage (C2)
    ctx.progress("论文关系与技术脉络")
    rel = await extract_relations(ctx, pids, max_pairs=int(args.get("max_relation_pairs") or PAIRS[depth_of(ctx, args)]))
    lineage = build_lineage(ws, pids, fams)
    # 2c core papers by role, relevant to the direction (C3); a proposal until the researcher confirms it
    from . import core
    core_doc = core.build(ws)
    # 3 matrix
    ctx.progress("对比矩阵")
    matrix = build_matrix(ws, set(pids), placed)
    ws.write_json("analysis/matrix.json", {"at": now_iso(), **matrix})
    # 4 conflicts
    ctx.progress("冲突检测")
    evs = [e for e in ws.query("evidence") if isinstance(e, Evidence) and e.pid in srcs]
    found = detect_numeric(ws, evs)
    if args.get("claims"):
        found += await detect_claims(ws, llm, ids=[e.id for e in evs][:400], max_pairs=int(args.get("max_pairs", 40)))
    conflicts = [describe(ws, c) for c in ws.query("conflict") if any(i in {e.id for e in evs} for i in c.pair)]
    ws.write_json("analysis/conflicts_view.json", {"at": now_iso(), "conflicts": conflicts})
    # 5 gaps
    ctx.progress("研究缺口")
    gaps: list[Gap] = []
    for c in conflicts:
        if c["status"] == "open":
            gaps.append(Gap(kind="unresolved_conflict", description="%s 上 %s 的结果不一致（%s）" % (c["key"].get("dataset", ""), c["key"].get("metric", ""), c["cause_label"]),
                            evidence=[s["id"] for s in c["sides"]], confidence=0.6))
    for col in matrix["columns"]:
        if col["methods"] == 1:
            cell_ev = next((x["evidence"] for r in matrix["rows"] for x in r["cells"] if x["col"] == col["id"]), [])
            gaps.append(Gap(kind="untested_setting", description="只有一种方法在 %s 上报告了 %s，缺少对比" % (col["dataset"], col["metric"]),
                            evidence=cell_ev, confidence=0.4))
    lim = []
    for p, c in cards.items():
        f = c.fields.get("limitations") or {}
        if f.get("text") and f.get("evidence"):
            lim.append((p, f))
    if len(lim) >= 2:
        try:
            groups = await llm.chat_json("worker", [{"role": "system", "content": LIMIT_PROMPT},
                                                    {"role": "user", "content": "\n".join("%s | %s" % (p, clamp(f["text"], 300)) for p, f in lim)}],
                                         LimitGroups, max_tokens=1500, prompt_id="gaps_limits@1")
        except RCError as exc:
            if exc.error_class == FATAL:
                raise
            groups = LimitGroups()
        by_pid = dict(lim)
        for g in groups.groups:
            ps = [p for p in g.papers if p in by_pid]
            if len(ps) < (2 if g.kind == "recurring_limitation" else 1):
                continue
            gaps.append(Gap(kind=g.kind, description=clamp(g.description, 400), evidence=[e for p in ps for e in by_pid[p]["evidence"][:1]],
                            confidence=min(0.9, 0.4 + 0.1 * len(ps))))
    # gaps from the relation graph (C5): uncombined complementary methods, methods never compared directly
    from .relations import relation_gaps
    gaps += relation_gaps(ws)
    old = {(g.kind, g.description) for g in ws.query("gap")}
    stored = ws.put_many([g for g in gaps if (g.kind, g.description) not in old], by=ctx.by()) if gaps else []
    st = lineage["stats"]
    return {"summary": "综合：%d 个方法家族，论文关系 %d（有类型 %d，引用 %d），核心论文 %d（待确认），矩阵 %d 列 × %d 行，冲突 %d，新缺口 %d" % (
        len(fams), st["relations"], st["typed"], rel["citations"], len(core.active(core_doc)), len(matrix["columns"]), len(matrix["rows"]), len(conflicts), len(stored)),
            "outputs": [g.id for g in stored], "lineage": "analysis/lineage.json", "core_papers": "analysis/core_papers.json",
            "core": {"papers": len(core.active(core_doc)), "status": core_doc["status"]}, "proposal": core.proposal(ws, core_doc)}
