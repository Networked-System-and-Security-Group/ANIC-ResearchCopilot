"""Research map (design v0.2 §5.5.2): the topic's objects across modes and their relations, with
next-step suggestions computed from the workspace by rule. Written to `.rc/map.json` for the map panel.

| signal | suggestion |
|---|---|
| a gap or an open conflict with no idea | diverge on it in Idea |
| a selected idea without an experiment | generate its minimal falsification experiment |
| a hypothesis untested or with insufficient evidence | more seeds or a larger scale |
| unsupported sentences in the survey or an answer, or a broken reasoning chain | targeted re-read, more literature, or revise |
| included papers not yet in the synthesis | incremental re-run |
| experiment results flowed back but not shown to the researcher | rc_feedback |

The map also carries the loop as an object flow (D2): question cards → gaps (when the survey's
requirements came from the card) → ideas → experiments → feedback changes (what each experiment
strengthened, weakened or overturned)."""
from __future__ import annotations

from typing import Any

from .schemas import ExperimentSpec, Gap, Hypothesis, Idea, QuestionCard, ReasoningChain, Source, now_iso
from .textutil import clamp


def included_pids(ws: Any) -> list[str]:
    return [r["pid"] for r in ws.read_jsonl("corpus/screening.jsonl") if r.get("decision") == "include" and r.get("pid")]


def synthesized_pids(ws: Any) -> set[str]:
    tax = ws.read_json("analysis/taxonomy.json", {}) or {}
    return {p for f in tax.get("families", []) for p in f.get("papers", [])}


def build_map(ws: Any) -> dict:
    sources = [s for s in ws.query("source") if isinstance(s, Source)]
    inc = included_pids(ws)
    gaps = [g for g in ws.query("gap") if isinstance(g, Gap)]
    conflicts = [c for c in ws.query("conflict") if getattr(c, "status", "") == "open"]
    ideas = [i for i in ws.query("idea") if isinstance(i, Idea)]
    specs = [x for x in ws.query("experiment") if isinstance(x, ExperimentSpec)]
    hyps = {h.id: h for h in ws.query("hypothesis") if isinstance(h, Hypothesis)}
    chains = [c for c in ws.query("chain") if isinstance(c, ReasoningChain)]
    exp_of_idea: dict[str, list[str]] = {}
    for x in specs:
        for hid in x.hypotheses:
            h = hyps.get(hid)
            if h is not None and h.idea:
                exp_of_idea.setdefault(h.idea, [])
                if x.id not in exp_of_idea[h.idea]:
                    exp_of_idea[h.idea].append(x.id)
    for i in ideas:
        for xid in i.plan.get("experiments", []) or []:
            exp_of_idea.setdefault(i.id, [])
            if xid not in exp_of_idea[i.id]:
                exp_of_idea[i.id].append(xid)
    nodes = {
        "sources": [{"id": s.id, "label": clamp(s.title, 80), "included": s.id in inc} for s in sources[:400]],
        "gaps": [{"id": g.id, "label": clamp(g.description, 120), "kind": g.kind, "evidence": len(g.evidence),
                  "origin": g.origin or ("matrix" if g.kind == "untested_setting" else "conflicts" if g.kind == "unresolved_conflict" else "limitations"),
                  "relations": list(g.relations)} for g in gaps],
        "conflicts": [{"id": c.id, "label": " vs ".join(str(v) for v in getattr(c, "values", [])[:2]) or c.id, "key": getattr(c, "key", {})} for c in conflicts],
        "ideas": [{"id": i.id, "label": clamp(i.title, 100), "status": i.status, "novelty": (i.plan.get("novelty") or {}).get("verdict"),
                   "kill_reason": i.kill_reason} for i in ideas],
        "experiments": [{"id": x.id, "label": clamp(x.question, 100), "hypotheses": [{"id": h, "status": getattr(hyps.get(h), "status", "untested"),
                                                                                    "statement": clamp(getattr(hyps.get(h), "statement", ""), 100)} for h in x.hypotheses]}
                        for x in specs],
    }
    # D2: the loop as an object flow — question card → gaps → ideas → experiments → feedback
    from .feedback import EFFECT_ZH, FEEDBACK
    qcards = sorted([q for q in ws.query("qcard") if isinstance(q, QuestionCard)], key=lambda q: q.updated_at)[-3:]
    fb = ws.read_json(FEEDBACK, {}) or {}
    changes = (fb.get("changes") or [])[-40:]
    unseen = set(fb.get("unseen") or [])
    nodes["qcards"] = [{"id": q.id, "label": clamp(q.question or q.object, 100), "status": q.status} for q in qcards]
    nodes["feedback"] = [{"id": c["id"], "label": "%s %s" % (EFFECT_ZH.get(c.get("effect", ""), c.get("effect", "")), "、".join(c.get("targets") or [])),
                          "effect": c.get("effect"), "kind": c.get("kind"), "experiment": c.get("experiment"), "targets": c.get("targets") or [],
                          "claim": c.get("claim"), "decisions": c.get("decisions") or [], "unseen": c["id"] in unseen} for c in changes]
    edges: list[dict] = []
    framed = {q.id for q in qcards if any(getattr(r.created_by, "from", None) == q.id for r in ws.query("requirement"))}
    for q in framed:
        for g in gaps:
            edges.append({"from": q, "to": g.id, "kind": "frames"})
    for c in changes:
        if c.get("experiment"):
            edges.append({"from": c["experiment"], "to": c["id"], "kind": "feeds_back"})
        for g in c.get("gaps") or []:
            edges.append({"from": c["id"], "to": g, "kind": c.get("effect", "")})
    for i in ideas:
        for g in i.source_gaps:
            edges.append({"from": g, "to": i.id, "kind": "inspires"})
        for xid in exp_of_idea.get(i.id, []):
            edges.append({"from": i.id, "to": xid, "kind": "tested_by"})
    ev_pid: dict[str, str] = {}
    for g in gaps:
        for e in g.evidence[:3]:
            if e not in ev_pid:
                ev_pid[e] = getattr(ws.get(e), "pid", "")
            if ev_pid[e]:
                edges.append({"from": ev_pid[e], "to": g.id, "kind": "evidence"})
    sug: list[dict] = []
    used = {g for i in ideas for g in i.source_gaps}
    open_gaps = [g.id for g in gaps if g.evidence and g.id not in used]
    open_cf = [c.id for c in conflicts if c.id not in used]
    if open_gaps or open_cf:
        sug.append({"signal": "gap_without_idea", "mode": "idea", "refs": (open_gaps + open_cf)[:12],
                    "text": "%d 个缺口、%d 个未解冲突还没有想法：在 Idea 中针对它们发散" % (len(open_gaps), len(open_cf))})
    lonely = [i.id for i in ideas if i.status == "selected" and not exp_of_idea.get(i.id)]
    if lonely:
        sug.append({"signal": "selected_idea_without_experiment", "mode": "experiment", "refs": lonely,
                    "text": "已选中但还没有实验的想法：用 rc_idea_handoff 生成最小证伪实验"})
    weak = [h.id for h in hyps.values() if h.status in ("untested", "insufficient")]
    if weak:
        sug.append({"signal": "hypothesis_untested_or_insufficient", "mode": "experiment", "refs": weak[:12],
                    "text": "%d 个假设未检验或证据不足：增加种子或扩大规模后重跑 exp_run / exp_analyze" % len(weak)})
    survey = ws.read_json("report/survey.json", {}) or {}
    uns = (survey.get("verification") or {}).get("by_status", {}).get("unsupported", 0)
    answers = [a for a in ws.read_jsonl(".rc/answers/index.jsonl")]
    owed = []
    for a in answers[-50:]:
        rec = ws.read_json(".rc/answers/%s.json" % a["id"], {}) or {}
        if rec.get("needs_revision"):
            owed.append(a["id"])
    broken = [c.id for c in chains if (c.conclusion or {}).get("broken_hops")]
    if uns or owed or broken:
        parts = (["综述 %d 句未获支持" % uns] if uns else []) + (["回答 %s 待修订" % "、".join(owed[:5])] if owed else []) + \
                (["推理链 %s 有断链" % "、".join(broken[:5])] if broken else [])
        sug.append({"signal": "unsupported_or_broken", "mode": "research" if uns else "chat", "refs": owed[:5] + broken[:5],
                    "text": "；".join(parts) + "：定点补读、补充文献或删改"})
    if unseen:
        sug.append({"signal": "feedback_unseen", "mode": "experiment", "refs": sorted(unseen)[:12],
                    "text": "%d 条实验结果回流还没有告知研究者：用 rc_feedback 展示加强、削弱或推翻了哪些文献论断" % len(unseen)})
    syn = synthesized_pids(ws)
    fresh = [p for p in inc if syn and p not in syn]
    if fresh:
        sug.append({"signal": "new_papers_not_synthesized", "mode": "research", "refs": fresh[:12],
                    "text": "%d 篇纳入论文还没进入综合：运行 incremental 流水线增量重跑" % len(fresh)})
    counts = {"sources": len(sources), "included": len(inc), "gaps": len(gaps), "open_conflicts": len(conflicts), "ideas": len(ideas),
              "ideas_by_status": {s: sum(1 for i in ideas if i.status == s) for s in sorted({i.status for i in ideas})},
              "experiments": len(specs), "hypotheses_by_status": {s: sum(1 for h in hyps.values() if h.status == s) for s in sorted({h.status for h in hyps.values()})},
              "answers": len(answers), "chains": len(chains), "survey": bool(survey), "feedback": len(fb.get("changes") or [])}
    out = {"at": now_iso(), "counts": counts, "nodes": nodes, "edges": edges, "suggestions": sug}
    ws.write_json(".rc/map.json", out)
    return out
