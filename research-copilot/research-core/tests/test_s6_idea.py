"""S6: novelty routes and scope, the researcher's first-of-its-kind judgement (C6b), trial runs in screening (C7)."""
from __future__ import annotations

import asyncio

import pytest

from research_core import papers_bridge
from research_core.exp.layout import exp_rel
from research_core.idea.common import PLAN_FIELDS
from research_core.idea.novelty import neighbours
from research_core.idea.trial import collect_trials, judge_first, plan_trials, selection_proposal
from research_core.llm import FakeLLM
from research_core.memory import Memory
from research_core.pipelines import PipelineContext
from research_core.resilience import RCError
from research_core.runtime import RunManager
from research_core.schemas import ExperimentSpec, Idea, Link, Passage, Source


def handler(role, msgs, prompt_id):
    if prompt_id == "novelty_queries@1":
        return {"queries": ["tiled attention memory"]}
    raise AssertionError(prompt_id)


class EmbedLLM(FakeLLM):
    async def embed(self, texts):
        return [[1.0, 0.0] if "attention" in t.lower() else [0.0, 1.0] for t in texts]


def test_novelty_routes_and_scope(ws, monkeypatch):
    b = ws.put(Source(title="Blockwise kernels for transformers", year=2021))
    a = ws.put(Source(title="Tiled attention memory reduction", year=2022, external_ids={"doi": "10.1000/tiled"}, links=[Link(rel="cites", dst=b.id)]))
    ws.put(Passage(pid=a.id, page=1, section="Method", text="We tile attention to reduce memory traffic."))
    ws.put(Passage(pid=b.id, page=1, section="Method", text="Blockwise kernels reorder computation."))
    s = ws.put(Source(title="Kernel fusion survey", year=2020))
    ws.put(Passage(pid=s.id, page=1, section="Method", text="A study of attention kernels on GPUs."))

    async def search(q, **kw):
        return {"results": [{"title": "External tiled attention study", "doi": "10.1000/ext", "abstract": "tiled attention on accelerators", "year": 2023}]}

    async def refs(rid, **kw):
        assert rid == "doi:10.1000/tiled"
        return {"results": [{"title": "A referenced attention baseline", "abstract": "attention baseline method", "year": 2019}]}

    async def cites(rid, **kw):
        return {"results": [{"paper": {"title": "A citing attention follow-up", "abstract": "follow-up on tiled attention", "year": 2024}}]}
    monkeypatch.setattr(papers_bridge, "search", search)
    monkeypatch.setattr(papers_bridge, "references", refs)
    monkeypatch.setattr(papers_bridge, "citations", cites)
    idea = ws.put(Idea(title="Tiled attention with memory budget", plan={"insight": "tile attention under a memory budget"}))
    ctx = PipelineContext(ws=ws, llm=EmbedLLM(handler), pid="PL-Tn", kind="novelty")
    near, queries, scope = asyncio.run(neighbours(ctx, idea, k=8))
    r = scope["routes"]
    assert r["corpus_keywords"] >= 1 and r["api_keywords"] == 1 and r["citation_neighbours"] >= 2 and scope["semantic"]
    assert any("citation_neighbours" in c["routes"] for c in near) and queries == ["tiled attention memory"]
    assert "引用邻居" in scope["text"] and scope["papers_seen"] >= len(near)


def test_first_judgement_only_through_a_decision(ws):
    i = ws.put(Idea(title="Tiled attention with memory budget", plan={"novelty": {"verdict": "novel", "scope": "检索途径：……"}}))
    assert "first_judgement" not in PLAN_FIELDS                     # rc_idea_update cannot set it
    with pytest.raises(RCError):
        judge_first(ws, i.id, "DEC-0001", "first_in_scope")
    other = Memory(ws).record(question="选哪个想法", chosen="I-0099", refs=["I-0099"])
    with pytest.raises(RCError):
        judge_first(ws, i.id, other["id"], "first_in_scope")
    dec = Memory(ws).record(question="%s 是否首创" % i.id, chosen="在我所知范围内是首创", reason="领域内没见过", refs=[i.id], nature=["direction"])
    out = judge_first(ws, i.id, dec["id"], "first_in_scope")["first_judgement"]
    assert out["by"] == "researcher" and out["decision"] == dec["id"] and "研究者判断" in out["label"] and out["scope"]


def test_trials_feed_the_selection_card(ws):
    ideas = [ws.put(Idea(title="Idea %s" % n, plan={"insight": "x", "minimal_experiment": {"metrics": ["acc"], "baselines": ["base"], "hypothesis": "H1"},
                                                     "hypotheses": [{"statement": "ours beats base", "prediction": "≥0.02", "falsify": "<0.02"}]}))
             for n in "ABC"]
    ws.write_json("ideas/ranking.json", {"order": [i.id for i in ideas], "table": [{"id": i.id, "title": i.title, "points": 3 - k} for k, i in enumerate(ideas)]})
    planned = plan_trials(ws, k=2)
    assert len(planned) == 2 and all(p["new"] for p in planned)
    x1 = ws.get(planned[0]["experiment"])
    assert isinstance(x1, ExperimentSpec) and x1.compute_tier == "A" and x1.stop_rules["trial_for"] == ideas[0].id
    assert plan_trials(ws, k=2)[0]["new"] is False                                   # reused
    ws.write_json(exp_rel(x1.id, "analysis.json"), {"hypotheses": [{"id": x1.hypotheses[0], "verdict": "refuted", "reason": "上界低于最小有意义差"}]})
    res = collect_trials(ws, k=2)
    assert res[ideas[0].id]["result"] == "refuted" and res[ideas[1].id]["result"] == "not_run" and "未" in res[ideas[1].id]["reason"]
    assert ws.get(ideas[0].id).plan["trial"]["result"] == "refuted"
    table = ws.read_json("ideas/ranking.json")["table"]
    assert table[0]["trial"]["result"] == "refuted"
    card = selection_proposal(ws)
    assert ideas[1].id in card["suggestion"] and "试跑推翻" in card["reason"] and card["alternatives"]
    # the I5 decision card is built by the program when the agent submits without one
    rm = RunManager(ws)
    rm.start("idea", policy="standard")
    st = rm.load()
    for sid in ("I0-context", "I1-diverge", "I2-blueprint", "I3-novelty", "I4-review"):
        st["stages"][sid]["status"] = "passed"
    st["stages"]["I5-rank"]["status"] = "active"
    rm.save(st)
    cp = rm.submit("I5-rank")["checkpoint"]
    assert "试跑推翻" in cp["reason"] and cp["complete"]
