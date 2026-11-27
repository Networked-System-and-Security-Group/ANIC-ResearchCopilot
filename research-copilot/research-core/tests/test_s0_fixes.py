"""S0 fixes: pipelines orphaned by a restart are marked interrupted; the candidate budget is
checked after every query, not only at the end of a round."""
from __future__ import annotations

import asyncio
import json

from research_core.pipelines import PipelineContext, PipelineRunner
from research_core.survey.retrieve import run_retrieve


def test_orphaned_pipeline_marked_interrupted(ws):
    # status file left behind by a server process that no longer exists
    ws.write_json(".rc/pipelines/PL-0001.json", {"id": "PL-0001", "kind": "retrieve", "status": "running", "instance": "1-dead",
                                                "server_pid": 2 ** 22 + 7})
    ws.write_json(".rc/pipelines/PL-0002.json", {"id": "PL-0002", "kind": "retrieve", "status": "done"})
    r = PipelineRunner()
    assert r.sweep(ws) == ["PL-0001"]
    st = r.status(ws, "PL-0001")
    assert st["status"] == "failed" and st["interrupted"] and st["error"]["error_class"] == "interrupted"
    assert r.status(ws, "PL-0002")["status"] == "done"
    assert r.sweep(ws) == []  # idempotent


def test_status_of_legacy_running_file_without_owner(ws):
    ws.write_json(".rc/pipelines/PL-0003.json", {"id": "PL-0003", "kind": "x", "status": "running"})
    assert PipelineRunner().status(ws, "PL-0003")["status"] == "failed"


def test_candidate_budget_checked_inside_round(ws):
    ws.write_json("brief/query_plan.json", {"facets": [{"name": "m", "queries": ["efficient attention gpu %d" % i for i in range(6)]}],
                                            "probes": []})
    calls = {"q": 0, "refs": 0}

    async def search(q, **kw):
        calls["q"] += 1
        return {"results": [{"doi": "10.9/%d-%d" % (calls["q"], i), "title": "Efficient attention gpu paper %d %d" % (calls["q"], i),
                             "abstract": "efficient attention gpu"} for i in range(5)]}

    async def refs(rid, **kw):
        calls["refs"] += 1
        return {"results": []}

    ctx = PipelineContext(ws=ws, llm=None, pid="PL-T", kind="retrieve")
    out = asyncio.run(run_retrieve(ctx, {"rounds": 2, "max_candidates": 10}, search=search, references=refs, citations=refs))
    rep = ws.read_json("corpus/retrieval_report.json")
    assert calls["q"] == 2 and calls["refs"] == 0, calls  # stopped after the query that crossed the budget, no snowball
    assert rep["stop_reason"] == "budget" and len(ws.read_jsonl("corpus/candidates.jsonl")) == 10, json.dumps(out)[:300]
