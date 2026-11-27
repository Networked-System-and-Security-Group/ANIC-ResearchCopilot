"""Core papers by role (overall plan §3.5.2; implementation plan C3).

Roles are computed by the program from the lineage graph, not from citation counts alone:

| role | rule (on relations and citations among included papers) |
|---|---|
| founder (开创分支) | earliest paper of a method family that others in the corpus improve, extend or cite |
| baseline (普遍基线) | compared against by at least two other papers |
| bridge (连接分支) | related to papers of at least two families other than its own |
| latest (最新代表) | most recent paper of a family with at least two papers |

Each role carries its basis (relation ids and their evidence, or the year and family). Papers are kept
only when they are relevant to the direction: their R3 screening score (share of satisfied paper
requirements, with quotes) is at least `MIN_RELEVANCE`; the others are listed as filtered with the reason.

The list is a proposal until the researcher confirms it through the R5 decision card. Additions and
removals (`edit`) are the researcher's and go to topic memory; recomputation keeps them."""
from __future__ import annotations

from typing import Any, Optional

from ..memory import Memory
from ..resilience import INPUT, RCError
from ..schemas import Source, now_iso
from ..textutil import clamp

CORE = "analysis/core_papers.json"
ROLES = ("founder", "baseline", "bridge", "latest")
ROLE_LABEL = {"founder": "开创分支", "baseline": "普遍基线", "bridge": "连接分支", "latest": "最新代表"}
MIN_RELEVANCE = 0.5
OTHER = "其他"
BUILD_ON = ("improves", "extends", "combines", "compares", "related", "cites")


def _relevance(ws: Any) -> dict[str, dict]:
    out = {}
    for r in ws.read_jsonl("corpus/screening.jsonl"):
        if r.get("pid") and r.get("decision") == "include":
            reqs = sorted({j.get("rq") for j in r.get("judgements") or [] if j.get("verdict") == "yes" and j.get("quote_ok", True) and j.get("rq")})
            out[r["pid"]] = {"score": float(r.get("score") or 0.0), "requirements": reqs}
    return out


def compute(ws: Any) -> dict:
    lin = ws.read_json("analysis/lineage.json", {}) or {}
    nodes = {n["pid"]: n for n in lin.get("nodes", [])}
    fam = {p: n.get("family", "") for p, n in nodes.items()}
    year = {p: n.get("year") or 0 for p, n in nodes.items()}
    edges = [e for e in lin.get("edges", []) if e["src"] in nodes and e["dst"] in nodes]
    cites = [{"src": c["src"], "dst": c["dst"], "kind": "cites", "id": "", "evidence": []} for c in lin.get("cites", [])
             if c["src"] in nodes and c["dst"] in nodes]
    allE = edges + cites
    roles: dict[str, list[dict]] = {}

    def add(pid: str, role: str, text: str, es: list[dict]) -> None:
        rel_ids = [e["id"] for e in es if e.get("id")][:6]
        evs = [x for e in es for x in (e.get("evidence") or [])[:1]][:6]
        roles.setdefault(pid, []).append({"role": role, "label": ROLE_LABEL[role],
                                          "basis": {"text": text, "relations": rel_ids, "evidence": evs}})

    title = {p: (n.get("short") or clamp(n.get("title", ""), 40)) for p, n in nodes.items()}
    for f in lin.get("families", []):
        ps = [p for p in f.get("papers", []) if p in nodes]
        if not ps:
            continue
        # founder: the earliest paper of the family that later papers build on
        for p in sorted(ps, key=lambda x: (year.get(x, 0), x)):
            ins = [e for e in allE if e["dst"] == p and e["kind"] in BUILD_ON and e["src"] != p and year.get(e["src"], 0) >= year.get(p, 0)]
            if ins:
                add(p, "founder", "%s 家族中最早被其他论文沿用、改进或引用的工作（%s 年，%d 篇论文以它为基础）" % (
                    f["name"], year.get(p) or "?", len({e["src"] for e in ins})), ins)
                break
        if len(ps) >= 2 and f["name"] != OTHER:
            p = max(ps, key=lambda x: (year.get(x, 0), sum(1 for e in allE if e["src"] == x)))
            outs = [e for e in edges if e["src"] == p]
            add(p, "latest", "%s 家族中年份最新的工作（%s 年）" % (f["name"], year.get(p) or "?"), outs)
    for p in nodes:
        comp = [e for e in edges if e["dst"] == p and e["kind"] == "compares"]
        if len({e["src"] for e in comp}) >= 2:
            add(p, "baseline", "被 %d 篇论文作为对比对象：%s" % (len({e["src"] for e in comp}), "、".join(sorted({title[e["src"]] for e in comp}))[:200]), comp)
        touch = [e for e in allE if p in (e["src"], e["dst"])]
        other = {fam.get(e["dst"] if e["src"] == p else e["src"], "") for e in touch} - {fam.get(p, ""), "", OTHER}
        if len(other) >= 2:
            add(p, "bridge", "与 %d 个其他方法家族的论文有关系：%s" % (len(other), "、".join(sorted(other))),
                [e for e in touch if fam.get(e["dst"] if e["src"] == p else e["src"], "") in other])
    rel = _relevance(ws)
    papers, filtered = [], []
    for p, rs in roles.items():
        r = rel.get(p, {"score": 0.0, "requirements": []})
        row = {"pid": p, "title": nodes[p].get("title", ""), "year": nodes[p].get("year"), "family": fam.get(p, ""), "roles": rs,
               "relevance": r, "state": "proposed", "by": "program"}
        (papers if r["score"] >= MIN_RELEVANCE else filtered).append(row)
    if filtered:
        for row in filtered:
            row["reason"] = "与方向的相关性不足（筛选符合度 %.2f < %.2f）" % (row["relevance"]["score"], MIN_RELEVANCE)
    order = {r: i for i, r in enumerate(ROLES)}
    papers.sort(key=lambda x: (min(order[r["role"]] for r in x["roles"]), -(x["year"] or 0)))
    return {"papers": papers, "filtered": filtered}


def build(ws: Any) -> dict:
    """Recompute the proposal. The researcher's removals and additions are kept; confirmation is kept only
    while the computed roles are unchanged."""
    old = ws.read_json(CORE, {}) or {}
    prev = {x["pid"]: x for x in old.get("papers", [])}
    fresh = compute(ws)
    changed = {x["pid"]: x["roles"] for x in fresh["papers"]} != {x["pid"]: x.get("roles") for x in old.get("papers", []) if x.get("by") != "researcher"}
    keep_confirmed = old.get("status") == "confirmed" and not changed
    out_papers = []
    for row in fresh["papers"]:
        o = prev.get(row["pid"])
        if o and o.get("state") == "removed":
            row.update(state="removed", reason=o.get("reason", ""))
        elif keep_confirmed and o and o.get("state") == "confirmed":
            row["state"] = "confirmed"
        out_papers.append(row)
    have = {x["pid"] for x in out_papers}
    out_papers += [o for pid, o in prev.items() if o.get("by") == "researcher" and pid not in have]
    out = {"at": now_iso(), "status": "confirmed" if keep_confirmed else "proposed", "papers": out_papers, "filtered": fresh["filtered"],
           "decisions": old.get("decisions", []), "min_relevance": MIN_RELEVANCE, "roles": ROLE_LABEL}
    ws.write_json(CORE, out)
    return out


def active(doc: dict) -> list[dict]:
    return [x for x in doc.get("papers", []) if x.get("state") != "removed"]


def proposal(ws: Any, doc: Optional[dict] = None) -> dict:
    """Decision card for confirming the core papers (R5 checkpoint)."""
    doc = doc or ws.read_json(CORE, {}) or {}
    ps = active(doc)
    lines = ["%s《%s》：%s" % (x["pid"], clamp(x["title"], 50), "、".join(r["label"] for r in x["roles"])) for x in ps[:12]]
    evs = [e for x in ps for r in x["roles"] for e in r["basis"].get("evidence", [])][:12]
    return {"suggestion": "确认 %d 篇核心论文：%s" % (len(ps), "；".join(lines)) if ps else "当前关系图谱中没有算出核心论文",
            "reason": "按角色计算（开创分支、普遍基线、连接分支、最新代表），依据为论文关系与引用原句；只保留筛选符合度不低于 %.1f 的论文" % MIN_RELEVANCE,
            "evidence": evs,
            "alternatives": [{"option": "增删核心论文（rc_core_papers action=add/remove）", "impact": "按你的判断调整，决定与理由写入课题记忆"},
                             {"option": "暂不确认", "impact": "核心论文保持为建议，后续交接与综述照常使用但标注未确认"}],
            "judge": ["这些论文是否符合你的研究方向", "是否遗漏了你认为必须纳入的核心工作"]}


def confirm(ws: Any, decision_id: str = "") -> dict:
    doc = ws.read_json(CORE, None)
    if not isinstance(doc, dict):
        return {}
    doc["status"] = "confirmed"
    doc["confirmed_at"] = now_iso()
    for x in doc.get("papers", []):
        if x.get("state") == "proposed":
            x["state"] = "confirmed"
    if decision_id:
        doc.setdefault("decisions", []).append(decision_id)
    ws.write_json(CORE, doc)
    return doc


def edit(ws: Any, action: str, pid: str, reason: str, run: str = "") -> dict:
    """The researcher adds or removes a core paper; the change and its reason go to topic memory."""
    if action not in ("add", "remove"):
        raise RCError(INPUT, "action must be add or remove", field_name="action")
    if not str(reason or "").strip():
        raise RCError(INPUT, "say why (the researcher's reason is recorded)", field_name="reason")
    src = ws.get(pid)
    if not isinstance(src, Source):
        raise RCError(INPUT, "unknown paper %s" % pid, field_name="pid", example="P-0003")
    doc = ws.read_json(CORE, None) or {"status": "proposed", "papers": [], "filtered": [], "decisions": []}
    row = next((x for x in doc["papers"] if x["pid"] == pid), None)
    if action == "add":
        if row is None:
            doc["papers"].append({"pid": pid, "title": src.title, "year": src.year, "family": "", "state": "confirmed", "by": "researcher",
                                  "roles": [{"role": "researcher", "label": "研究者指定", "basis": {"text": clamp(reason, 300), "relations": [], "evidence": []}}],
                                  "relevance": _relevance(ws).get(pid, {"score": 0.0, "requirements": []}), "reason": clamp(reason, 300)})
        else:
            row.update(state="confirmed", reason=clamp(reason, 300))
    else:
        if row is None:
            raise RCError(INPUT, "%s is not in the core paper list" % pid, field_name="pid")
        row.update(state="removed", reason=clamp(reason, 300))
    dec = Memory(ws).record(question="核心论文：%s《%s》" % ("加入" if action == "add" else "移除", clamp(src.title, 60)),
                            chosen="%s %s" % ("加入" if action == "add" else "移除", pid), chosen_kind="edit", reason=reason, refs=[pid],
                            run=run, stage="R5-synthesize", mode="research", nature=["evidence"])
    doc.setdefault("decisions", []).append(dec["id"])
    doc["at"] = now_iso()
    ws.write_json(CORE, doc)
    return {"core": doc, "decision": dec}


def summary(ws: Any) -> Optional[dict]:
    doc = ws.read_json(CORE, None)
    if not isinstance(doc, dict):
        return None
    ps = active(doc)
    return {"status": doc.get("status"), "papers": len(ps), "by_role": {r: sum(1 for x in ps for y in x["roles"] if y["role"] == r) for r in ROLES},
            "confirmed": doc.get("status") == "confirmed"}
