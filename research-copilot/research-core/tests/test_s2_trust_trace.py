"""S2: double-judged entailment, four trust dimensions, wording guard, scope, search protocol and replay."""
from __future__ import annotations

import asyncio

from research_core.llm import FakeLLM
from research_core.overview import build
from research_core.pipelines import PipelineContext
from research_core.survey.protocol import SEARCH_LOG, build_protocol
from research_core.survey.retrieve import run_retrieve
from research_core.verify import parse_marked_text, verify_sentences
from research_core.verify.entail import entail_double
from research_core.verify.strength import overclaims, soften

from test_verify import setup


def test_entail_double_agrees_and_disagrees():
    def agree(role, messages, pid):
        return {"verdict": "supported", "reason": "ok"}

    llm = FakeLLM(agree)
    v = asyncio.run(entail_double(llm, "A 达到 78.4%", ["A | 78.4"]))
    assert v.verdict == "supported" and [j["role"] for j in v.judgements] == ["worker", "critic"]
    assert [c["prompt_id"] for c in llm.calls] == ["entail@1", "entail_swap@1"]
    assert llm.calls[1]["messages"][0]["content"].index("【证据】") < llm.calls[1]["messages"][0]["content"].index("【论断】")

    def split(role, messages, pid):
        return {"verdict": "supported" if role == "worker" else "unsupported", "reason": role}

    v2 = asyncio.run(entail_double(FakeLLM(split), "A 达到 78.4%", ["A | 78.4"]))
    assert v2.verdict == "partial" and "不一致" in v2.reason


def test_overclaim_guard():
    assert overclaims("本文首创了一种注意力，前所未有地证明了其有效性") == ["首创", "前所未有", "证明了"]
    assert "在检索到的工作中未见" in soften("本文首创了一种方法") and "首创" not in soften("本文首创了一种方法")
    assert overclaims("We are the first to propose this; nobody has done it") and "first" not in soften("We are the first to propose this").split(":")[0][-6:]


def test_four_dims_and_overclaim_in_verification(ws, tmp_path):
    src, ours, lin, txt = setup(ws, tmp_path)
    text = ("FastAttn 在 ImageNet 上达到 78.4%% 的准确率[[%s]]。本文方法达到 74.1%% 的准确率[[%s]]。"
            "FastAttn 优于 Linformer 的 74.1%%[[%s, %s]]。我们首创了这种分块方式。") % (ours.id, lin.id, ours.id, txt.id)
    rep = asyncio.run(verify_sentences(ws, parse_marked_text(text), tier="grounded"))
    dims = [r["checks"].get("dims") for r in rep["results"]]
    assert dims[0]["attribution"] == "ok" and dims[0]["strength"] == "ok"
    assert dims[1]["attribution"] == "mismatch"
    assert dims[2]["condition"] == "incomparable"
    assert dims[3]["overclaims"] == ["首创"] and "首创" not in rep["results"][3]["fix"]


def test_protocol_and_replay(ws):
    ws.write_json("brief/query_plan.json", {"facets": [{"name": "m", "queries": ["efficient attention gpu"]}], "probes": [], "sources": ["openalex"]})
    calls = {"n": 0}

    async def search(q, **kw):
        calls["n"] += 1
        return {"results": [{"doi": "10.9/%d" % i, "title": "Efficient attention gpu paper %d" % i, "abstract": "efficient attention gpu", "year": 2024}
                            for i in range(3)]}

    async def refs(rid, **kw):
        return {"results": [{"doi": "10.8/r", "title": "Efficient attention gpu reference", "abstract": "efficient attention gpu"}]}

    ctx = PipelineContext(ws=ws, llm=None, pid="PL-T", kind="retrieve")
    asyncio.run(run_retrieve(ctx, {"rounds": 1}, search=search, references=refs, citations=refs))
    first = sorted(r["key"] for r in ws.read_jsonl("corpus/candidates.jsonl"))
    log = ws.read_jsonl(SEARCH_LOG)
    assert {r["kind"] for r in log} == {"search", "references", "citations"}
    p = ws.read_json("report/protocol.json")
    assert p["flow"]["identified"] == len(first) and p["channels"]["query"] == 3 and p["snapshot"]["replayable"]
    assert "检索协议" in ws.read_text("report/protocol.md")
    # replay from the snapshot into a fresh candidate list: same candidates, no live search
    ws.write_text("corpus/candidates.jsonl", "")
    asyncio.run(run_retrieve(ctx, {"rounds": 1, "replay": True}, search=search, references=refs, citations=refs))
    assert calls["n"] == 1 and sorted(r["key"] for r in ws.read_jsonl("corpus/candidates.jsonl")) == first
    assert ws.read_json("corpus/retrieval_report.json")["replayed"] is True
    assert len(ws.read_jsonl(SEARCH_LOG)) == len(log)  # a replay does not log again
    assert build_protocol(ws)["flow"]["identified"] == len(first)


def test_trust_block_from_answer(ws, tmp_path):
    from research_core.answer import check_answer
    src, ours, lin, txt = setup(ws, tmp_path)
    out = asyncio.run(check_answer(ws, "FastAttn 在 ImageNet 上达到 78.4%% 的准确率[[%s]]。" % ours.id, tier="grounded", question="q", views=False))
    assert out["scope"].startswith("依据 1 篇论文")
    rec = ws.read_json(".rc/answers/%s.json" % out["answer_id"])
    assert rec["sentences"][0]["dims"]["attribution"] == "ok" and rec["scope"]["papers"] == 1
    trust = build(ws)["trust"]
    assert trust["source"] == "answer" and trust["by_status"].get("verified") == 1 and trust["scope"].startswith("依据 1 篇")
