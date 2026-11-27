"""Spawn the rc-corpus server over stdio and drive it with a real MCP client."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from pdfgen import make_paper

ROOT = Path(__file__).resolve().parents[1]
PAPERS = ROOT.parent / "mcp-servers" / "papers"
pytestmark = pytest.mark.asyncio


def _payload(res) -> dict:
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if sc:
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    return json.loads(res.content[0].text)


async def test_corpus_server_roundtrip(tmp_path: Path) -> None:
    ws = str(tmp_path / "topic")
    pdf = make_paper(tmp_path / "fast.pdf")
    env = {**os.environ, "PYTHONPATH": str(ROOT), "RC_PAPERS_FIXTURE_DIR": str(PAPERS / "tests" / "fixtures"),
           "RC_PAPERS_CACHE_TTL_S": "0", "RC_PAPERS_WRITE_ROOT": str(tmp_path)}
    env.pop("RC_LLM_BASE_URL", None)
    params = StdioServerParameters(command=sys.executable, args=["-m", "research_core.mcp.corpus_server"], env=env, cwd=str(tmp_path))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as s:
            init = await s.initialize()
            assert "Evidence contract" in (init.instructions or "")
            names = {t.name for t in (await s.list_tools()).tools}
            for n in ("rc_import", "rc_search_corpus", "rc_cite", "rc_verify", "rc_reason", "rc_run_start", "rc_stage_submit", "rc_pipeline_start",
                      "rc_triage", "rc_answer", "rc_answer_get", "rc_evidence_view"):
                assert n in names
            res = await s.call_tool("rc_import", {"workspace": ws, "pdf_paths": [pdf], "ids": ["arxiv:2205.14135"]})
            imp = _payload(res)["imported"]
            assert imp[0]["status"] == "fulltext" and imp[0]["parse"]["tables"] >= 1
            assert imp[1]["status"] == "fulltext" and imp[1]["title"].startswith("FlashAttention")
            hits = _payload(await s.call_tool("rc_search_corpus", {"workspace": ws, "query": "FastAttn accuracy ImageNet", "types": ["table"]}))["hits"]
            t = next(h for h in hits if h["type"] == "table")
            grid = _payload(await s.call_tool("rc_get_table", {"workspace": ws, "table_id": t["id"]}))["grid"]
            r = next(i for i, row in enumerate(grid) if row[0].startswith("FastAttn"))
            ev = _payload(await s.call_tool("rc_cite", {"workspace": ws, "source_id": t["id"], "row": r, "col": 1}))
            assert ev["subject"] == "this_paper"
            bad = await s.call_tool("rc_cite", {"workspace": ws, "source_id": "PS-0001-1", "quote": "this sentence is not in the paper"})
            assert getattr(bad, "is_error", getattr(bad, "isError", False))
            txt = bad.content[0].text
            err = json.loads(txt[txt.index("{"):])
            assert err["error_class"] == "input" and err["field"] == "quote"
            rep = _payload(await s.call_tool("rc_verify", {"workspace": ws, "text": "FastAttn 达到 78.4%% 的准确率[[%s]]。它达到 99%%[[%s]]。" % (ev["id"], ev["id"])}))
            assert [r["status"] for r in rep["results"]] == ["verified", "unsupported"]
            tri = _payload(await s.call_tool("rc_triage", {"workspace": ws, "message": "FastAttn 的准确率是多少？请给出原文出处"}))
            assert tri["tier"] == "verified" and tri["route"] == "corpus"
            run = _payload(await s.call_tool("rc_run_start", {"workspace": ws, "mode": "chat", "policy": "autonomous"}))
            ans = _payload(await s.call_tool("rc_answer", {"workspace": ws, "text": "FastAttn 达到 78.4%% 的准确率[[%s]]。" % ev["id"]}))
            assert ans["answer_id"] == "ANS-0001" and ans["markdown"].startswith("FastAttn 达到 78.4% 的准确率[1]。")
            rec = _payload(await s.call_tool("rc_answer_get", {"workspace": ws, "answer_id": ans["answer_id"]}))
            assert rec["run_id"] == run["run_id"] and Path(rec["evidence"][ev["id"]]["image"]).exists()
            view = _payload(await s.call_tool("rc_evidence_view", {"workspace": ws, "evidence_id": ev["id"]}))
            assert view["kind"] == "table_cell"
            sub = _payload(await s.call_tool("rc_stage_submit", {"workspace": ws, "stage": "C1-answer", "outputs": {"answer_id": ans["answer_id"]}}))
            assert sub["status"] == "passed"
            st = _payload(await s.call_tool("rc_pipeline_start", {"workspace": ws, "kind": "conflicts"}))
            for _ in range(50):
                stat = _payload(await s.call_tool("rc_pipeline_status", {"workspace": ws, "pipeline_id": st["id"]}))
                if stat["status"] != "running":
                    break
                await asyncio.sleep(0.1)
            assert stat["status"] == "done" and Path(st["status_file"]).exists()
            out = _payload(await s.call_tool("rc_trace_export", {"workspace": ws, "run_id": run["run_id"]}))
            assert Path(out["path"]).exists()
            nollm = await s.call_tool("rc_reason", {"workspace": ws, "question": "FastAttn 后来被哪些工作超过？", "wait_s": 20})
            data = _payload(nollm)
            assert data["status"] == "failed" and data["error"]["error_class"] == "fatal"   # no model configured
