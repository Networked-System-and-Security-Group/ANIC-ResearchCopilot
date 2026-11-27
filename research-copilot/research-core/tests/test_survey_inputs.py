"""R2/R3 input handling: hand-written candidate lists, year window, report-level requirements,
pipeline numbering, and requirement updates through the MCP tool."""
from __future__ import annotations

import asyncio
import json

import pytest

from research_core.llm import FakeLLM
from research_core.pipelines import PipelineContext, last_pipeline_number
from research_core.resilience import RCError
from research_core.schemas import Requirement
from research_core.survey.common import CandidateStore, Prefilter, in_years, normalize_row, paper_requirements, pinned, year_window
from research_core.survey.retrieve import run_retrieve
from research_core.survey.screen import run_screen

# literature-search skill schema (SKILL.md step 5): no `key`, ids only in `id`, found_by may be a string
SKILL_ROWS = [
    {"id": "doi:10.1/a1", "title": "Efficient attention on GPU memory hierarchy, study one", "year": 2023, "venue": "", "venue_type": "",
     "authors": [{"name": "A"}], "abstract": "efficient attention gpu memory hierarchy", "citation_count": 3, "sources": "openalex",
     "found_by": "efficient attention"},
    {"id": "arxiv:2401.00001", "title": "Efficient attention on GPU memory hierarchy, study two", "year": 2024,
     "abstract": "efficient attention gpu memory hierarchy", "found_by": ["refs of X"]},
    {"title": "Short", "year": 2022},
]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Level-2 screening would fetch full texts over the network: keep these tests offline."""
    from research_core.survey import screen

    async def no_fulltext(*a, **k):
        raise ConnectionError("offline test")
    monkeypatch.setattr(screen, "import_external", no_fulltext)


def ctx(ws, llm=None, kind="retrieve"):
    return PipelineContext(ws=ws, llm=llm, pid="PL-T%s" % kind, kind=kind)


def write_rows(ws, rows):
    ws.write_text("corpus/candidates.jsonl", "".join(json.dumps(r) + "\n" for r in rows))


def test_normalize_row_fills_store_schema():
    a, b, c = (normalize_row(dict(r)) for r in SKILL_ROWS)
    assert a["key"] == "doi:10.1/a1" and a["doi"] == "10.1/a1" and a["found_by"] == ["efficient attention"]
    assert a["authors"] == ["A"] and a["sources"] == ["openalex"] and a["imported"] and a["round"] == 0
    assert b["key"].startswith("arxiv:2401.00001") and b["found_by"] == ["refs of X"]
    assert c["key"] == "title:short" and c["found_by"] == ["imported"]
    done = {"key": "doi:x", "found_by": ["q"], "title": "t"}
    assert normalize_row(done) is done and "imported" not in done


def test_store_merges_into_imported_rows(ws):
    write_rows(ws, SKILL_ROWS)
    st = CandidateStore(ws)
    assert all(r.get("key") for r in st.rows)
    row, new = st.add({"title": "Efficient attention on GPU memory hierarchy, study one", "doi": "10.1/A1"}, "q:x", 1)
    assert not new and row["found_by"] == ["efficient attention", "q:x"]


def test_retrieve_over_hand_written_candidates(ws):
    """The R-0001 failure: R2 crashed with KeyError 'key' at the snowball step and lost the round."""
    write_rows(ws, SKILL_ROWS[:2])
    ws.write_json("brief/query_plan.json", {"facets": [{"name": "m", "queries": ["efficient attention gpu"]},
                                                       {"name": "h", "queries": ["attention memory hierarchy"]}],
                                            "probes": ["Efficient attention on GPU memory hierarchy, study two"]})
    n = {"q": 0}

    async def search(q, **kw):
        n["q"] += 1
        return {"results": [{"doi": "10.2/new%d" % n["q"], "title": "New efficient attention gpu paper number %d" % n["q"],
                             "abstract": "efficient attention gpu memory hierarchy", "year": 2024}]}

    async def refs(rid, **kw):
        return {"results": [{"doi": "10.3/old", "title": "An old efficient attention gpu memory hierarchy paper", "year": 1999,
                             "abstract": "efficient attention gpu memory hierarchy"}]}

    out = asyncio.run(run_retrieve(ctx(ws), {"rounds": 1}, search=search, references=refs, citations=refs))
    assert "探针命中 1/1" in out["summary"]
    rows = ws.read_jsonl("corpus/candidates.jsonl")
    assert len(rows) >= 4 and all(r.get("key") and isinstance(r["found_by"], list) for r in rows)
    assert any(r.get("snowballed") for r in rows)


def test_round_saved_before_snowball(ws):
    ws.write_json("brief/query_plan.json", {"facets": [{"name": "m", "queries": ["efficient attention gpu"]}], "probes": []})

    async def search(q, **kw):
        return {"results": [{"doi": "10.2/a", "title": "Efficient attention gpu paper with a long title", "abstract": "efficient attention gpu"}]}

    async def boom(rid, **kw):
        raise KeyError("boom")

    out = asyncio.run(run_retrieve(ctx(ws), {"rounds": 1}, search=search, references=boom, citations=boom))
    assert "候选 1" in out["summary"]
    rep = ws.read_json("corpus/retrieval_report.json")
    assert any("snowball" in e for e in rep["errors"])
    assert len(ws.read_jsonl("corpus/candidates.jsonl")) == 1


def test_year_window_and_prefilter():
    assert year_window({"year_from": 2010, "year_to": "2026"}) == (2010, 2026)
    assert year_window({"year_from": 2010}, {"year_from": 2015}) == (2015, None)
    assert year_window(None) == (None, None)
    assert in_years({"year": 2012}, 2010, 2026) and not in_years({"year": 2009}, 2010, None) and in_years({}, 2010, 2026)
    pf = Prefilter([{"name": "a", "queries": ["efficient attention"]}], [], 2010, 2026)
    old = {"title": "Efficient attention", "year": 1999}
    assert not pf(old)["pass"] and pf(old)["year_out"]
    assert pf(old | {"probe": True})["pass"] and pf(old | {"found_by": ["seed doi:1"]})["pass"]
    assert pinned({"seed": True}) and not pinned({"found_by": ["q:x"]})


def screen_llm(scope=None, yes_for=None):
    """Scripted screening model: every requirement in the prompt is a quoted "yes" (or only those in
    `yes_for`); `scope` maps requirement ids to the applies_to the model returns for req_scope@1."""
    def handler(role, msgs, prompt_id):
        system, user = msgs[0]["content"], msgs[-1]["content"]
        if prompt_id == "req_scope@1":
            handler.scope_calls.append(user)
            if scope is None:
                raise RuntimeError("model unavailable")
            return {"items": [{"rq": k, "applies_to": v, "reason": "test"} for k, v in scope.items()]}
        rqs = re_find(r"(RQ-\d+)", system)
        papers = []
        for block in user.split("\n\n"):
            key = re_find(r"\[key\] (\S+)", block)
            if key:
                papers.append({"key": key[0], "judgements": [
                    {"rq": r, "verdict": "yes", "quote": "efficient attention gpu"} if yes_for is None or r in yes_for
                    else {"rq": r, "verdict": "unclear", "quote": ""} for r in rqs]})
        handler.systems.append(system)
        return {"papers": papers}
    handler.systems = []
    handler.scope_calls = []
    return FakeLLM(handler), handler


def re_find(pattern, text):
    import re
    return re.findall(pattern, text)


def test_screen_uses_paper_requirements_and_years(ws):
    ws.write_json("brief/query_plan.json", {"facets": [{"name": "m", "queries": ["efficient attention"]}], "year_from": 2010, "year_to": 2026})
    paper, report = ws.put_many([
        Requirement(kind="hard", text="efficient attention on GPU", user_quote="要 GPU 注意力", applies_to="paper"),
        Requirement(kind="hard", text="大纲形成后请用户确认", user_quote="大纲先给我看", applies_to="report"),
    ])
    rows = [{"key": "doi:%d" % i, "doi": str(i), "title": "Efficient attention gpu paper %d with a long title" % i, "year": y,
             "abstract": "efficient attention gpu", "found_by": ["q:x"], "prefilter": {"pass": True, "score": 1.0}}
            for i, y in enumerate([2015, 2020, 1998, None])]
    write_rows(ws, rows)
    llm, handler = screen_llm()
    out = asyncio.run(run_screen(ctx(ws, llm, "screen"), {"depth": "quick"}))
    assert "年份外剔除 1" in out["summary"] and "1 条报告类需求未参与筛选" in out["summary"]
    assert all(report.id not in s for s in handler.systems) and all(paper.id in s for s in handler.systems)
    screened = ws.read_jsonl("corpus/screening.jsonl")
    assert {r["year"] for r in screened} == {2015, 2020, None}
    assert sum(1 for r in screened if r["decision"] == "include") == 3
    rep = ws.read_json("corpus/screening_report.json")
    assert rep["report_only"] == [report.id] and rep["year_filtered"] == 1 and rep["year_window"] == [2010, 2026]


def test_screen_refuses_without_paper_requirements(ws):
    ws.put_many([Requirement(kind="hard", text="大纲先确认", user_quote="大纲先给我看", applies_to="report")])
    llm, _ = screen_llm()
    with pytest.raises(RCError) as e:
        asyncio.run(run_screen(ctx(ws, llm, "screen"), {}))
    assert "applies_to" in str(e.value)
    assert paper_requirements(ws) == []


def test_pipeline_numbers_ignore_result_files(ws):
    d = ws.path(".rc/pipelines")
    d.mkdir(parents=True, exist_ok=True)
    for name in ("PL-0001.json", "PL-0002.json", "PL-0002.result.json", "PL-0002.trace.jsonl", "PL-0003.cancel"):
        (d / name).write_text("{}")
    assert last_pipeline_number(ws) == 2


@pytest.mark.asyncio
async def test_add_requirements_sets_and_updates_applies_to(tmp_path):
    import os
    import sys
    from pathlib import Path

    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    root = Path(__file__).resolve().parents[1]
    ws = str(tmp_path / "topic")
    env = {**os.environ, "PYTHONPATH": str(root), "RC_PAPERS_WRITE_ROOT": str(tmp_path)}
    env.pop("RC_LLM_BASE_URL", None)
    params = StdioServerParameters(command=sys.executable, args=["-m", "research_core.mcp.corpus_server"], env=env, cwd=str(tmp_path))

    def payload(res):
        sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
        if sc:
            return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
        return json.loads(res.content[0].text)

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as s:
            await s.initialize()
            await s.call_tool("rc_workspace_init", {"workspace": ws, "topic": "t"})
            added = payload(await s.call_tool("rc_add_requirements", {"workspace": ws, "items": [
                {"kind": "hard", "text": "GPU 注意力", "user_quote": "要 GPU"},
                {"kind": "soft", "text": "大纲先确认", "user_quote": "大纲给我看", "applies_to": "report"}]}))["requirements"]
            assert [r["applies_to"] for r in added] == ["", "report"]
            rid = added[0]["id"]
            upd = payload(await s.call_tool("rc_add_requirements", {"workspace": ws, "items": [{"id": rid, "applies_to": "report"}]}))
            r = upd["requirements"][0]
            assert r["id"] == rid and r["applies_to"] == "report" and r["text"] == "GPU 注意力" and r["rev"] == 2
            assert r["applies_to_by"] == "agent"
            bad = await s.call_tool("rc_add_requirements", {"workspace": ws, "items": [{"id": "RQ-9999", "applies_to": "report"}]})
            assert bad.is_error and "unknown requirement" in bad.content[0].text
            # an update without id used to create an empty requirement on older servers: refused now
            empty = await s.call_tool("rc_add_requirements", {"workspace": ws, "items": [{"applies_to": "report"}]})
            assert empty.is_error and "has no text" in empty.content[0].text
            gone = payload(await s.call_tool("rc_add_requirements", {"workspace": ws, "items": [{"id": added[1]["id"], "remove": True}]}))
            assert gone["removed"] == [added[1]["id"]] and gone["requirements"] == []



def test_screen_decides_scope_of_unmarked_requirements(ws):
    """The R-0001 failure: process requirements (language, confirmations, pipelines, paper count) were judged
    against every paper as hard conditions and nothing was included."""
    ws.write_json("brief/query_plan.json", {"facets": [{"name": "m", "queries": ["efficient attention"]}]})
    topic, lang, count, confirm = ws.put_many([
        Requirement(kind="hard", text="efficient attention on GPU", user_quote="要 GPU 注意力"),
        Requirement(kind="hard", text="报告用中文撰写", user_quote="用中文写"),
        Requirement(kind="hard", text="约 25 篇核心论文", user_quote="25 篇左右"),
        Requirement(kind="hard", text="大纲形成后请用户确认", user_quote="大纲先给我看"),
    ])
    rows = [{"key": "doi:%d" % i, "doi": str(i), "title": "Efficient attention gpu paper %d with a long title" % i, "year": 2020,
             "abstract": "efficient attention gpu", "found_by": ["q:x"], "prefilter": {"pass": True, "score": 1.0}} for i in range(3)]
    write_rows(ws, rows)
    # the model decides; the confirmation requirement it leaves out falls to the rule
    llm, handler = screen_llm(scope={topic.id: "paper", lang.id: "report", count.id: "report"}, yes_for={topic.id})
    out = asyncio.run(run_screen(ctx(ws, llm, "screen"), {"depth": "quick"}))
    assert "纳入 3" in out["summary"] and "3 条报告类需求未参与筛选" in out["summary"]
    got = {r.id: (r.applies_to, r.applies_to_by) for r in ws.query("requirement")}
    assert got == {topic.id: ("paper", "screen:model"), lang.id: ("report", "screen:model"), count.id: ("report", "screen:model"),
                   confirm.id: ("report", "screen:rule")}
    assert all(lang.id not in s for s in handler.systems)
    rep = ws.read_json("corpus/screening_report.json")
    assert set(rep["report_only"]) == {lang.id, count.id, confirm.id} and rep["suspect"] == []
    assert rep["scope_decided"][confirm.id] == {"applies_to": "report", "by": "screen:rule"}
    # decided requirements are not asked again
    llm2, handler2 = screen_llm(scope={}, yes_for={topic.id})
    asyncio.run(run_screen(ctx(ws, llm2, "screen"), {"depth": "quick"}))
    assert handler2.scope_calls == []


def test_screen_scope_falls_back_to_rule_and_flags_suspects(ws):
    ws.write_json("brief/query_plan.json", {"facets": [{"name": "m", "queries": ["efficient attention"]}]})
    topic, other, third = ws.put_many([
        Requirement(kind="hard", text="efficient attention on GPU", user_quote="要 GPU 注意力"),
        Requirement(kind="hard", text="在真实训练集群上部署", user_quote="要真实集群"),
        Requirement(kind="hard", text="给出线上故障案例", user_quote="要线上案例"),
    ])
    rows = [{"key": "doi:%d" % i, "doi": str(i), "title": "Efficient attention gpu paper %d with a long title" % i,
             "abstract": "efficient attention gpu", "found_by": ["q:x"], "prefilter": {"pass": True, "score": 1.0}} for i in range(2)]
    write_rows(ws, rows)
    llm, handler = screen_llm(scope=None, yes_for={topic.id})   # scope call fails → rule
    out = asyncio.run(run_screen(ctx(ws, llm, "screen"), {"depth": "quick"}))
    assert handler.scope_calls and {r.applies_to_by for r in ws.query("requirement")} == {"screen:rule"}
    assert "纳入 0" in out["summary"] and "没有论文满足的硬性需求：%s、%s" % (other.id, third.id) in out["summary"]
    rep = ws.read_json("corpus/screening_report.json")
    assert rep["suspect"] == [other.id, third.id]
    stat = {r["rq"]: r for r in rep["requirements"]}
    assert stat[topic.id]["yes"] == 2 and stat[other.id]["unclear"] == 2

    from research_core.gates import run_gate
    g = run_gate("screening_grounded", ws, {}, {})
    assert not g["ok"] and g["blocking"] and other.id in g["fixes"][0] and "applies_to" in g["fixes"][0]


def test_blocking_gate_keeps_stage_active_and_level_honest(ws):
    from research_core.runtime import RunManager
    rm = RunManager(ws)
    run = rm.start("research", policy="autonomous")["run_id"]
    state = rm.load(run)
    for sid in ("R0-brief", "R1-plan", "R2-retrieve"):
        state["stages"][sid]["status"] = "passed"
    state["stages"]["R3-screen"]["status"] = "active"
    rm.save(state)
    ws.write_jsonl("corpus/screening.jsonl", [{"key": "k", "decision": "exclude", "judgements": []}])
    r = rm.submit("R3-screen", {})
    assert r["status"] == "blocked" and r["fixes"] and r["round"] == 1
    st = rm.load(run)
    assert st["stages"]["R3-screen"]["status"] == "active" and st["stages"]["R4-extract"]["status"] == "pending"
    r = rm.submit("R3-screen", {})       # still nothing: still blocked, whatever the round count
    assert r["status"] == "blocked" and r["round"] == 2
    text = rm.card_text(rm.load(run))
    assert "上次被阻塞" in text and "重跑 rc_pipeline_start(kind=\"screen\", stage=\"R3-screen\")" in text
    fin = rm.finalize(run)
    assert fin["level"] is None and "R3-screen" in fin["missing"]


def test_degradable_stage_still_passes_with_issues(ws):
    from research_core.runtime import RunManager
    rm = RunManager(ws)
    run = rm.start("research", policy="autonomous")["run_id"]
    state = rm.load(run)
    for sid in ("R0-brief", "R1-plan", "R2-retrieve", "R3-screen", "R4-extract"):
        state["stages"][sid]["status"] = "passed"
    state["stages"]["R5-synthesize"]["status"] = "active"
    rm.save(state)
    r = rm.submit("R5-synthesize", {})
    assert r["status"] == "passed_with_issues"
