"""Deep Research pipelines end to end on the papers fixtures with a scripted model."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from research_core import papers_bridge
from research_core.gates import run_gate
from research_core.llm import FakeLLM
from research_core.pipelines import PipelineContext
from research_core.runtime import FINALIZERS, RunManager
from research_core.schemas import Requirement
from research_core.survey import assemble  # noqa: F401
from research_core.survey.common import CandidateStore, Prefilter
from research_core.survey.extract import run_extract
from research_core.survey.outline import run_outline
from research_core.survey.retrieve import run_retrieve
from research_core.survey.review import run_review
from research_core.survey.screen import decide, run_screen
from research_core.survey.synthesize import build_matrix, run_synthesize
from research_core.survey.write import run_write

PAPERS = Path(__file__).resolve().parents[2] / "mcp-servers" / "papers"


@pytest.fixture()
def fixtures(monkeypatch, tmp_path):
    monkeypatch.setenv("RC_PAPERS_FIXTURE_DIR", str(PAPERS / "tests" / "fixtures"))
    monkeypatch.setenv("RC_PAPERS_CACHE_TTL_S", "0")
    monkeypatch.setenv("RC_PAPERS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("RC_PAPERS_WRITE_ROOT", str(tmp_path))
    papers_bridge.reset_service()
    yield
    papers_bridge.reset_service()


def handler(role, msgs, prompt_id):
    user = msgs[-1]["content"]
    system = msgs[0]["content"]
    if prompt_id in ("screen_l1@1", "screen_l2@1"):
        out = []
        rqs = re.findall(r"(RQ-\d+)", system)
        for block in user.split("\n\n"):
            key = re.search(r"\[key\] (\S+)", block)
            title = re.search(r"\[title\] (.+)", block)
            if not key:
                continue
            t = title.group(1) if title else ""
            if "FlashAttention" in t:
                js = [{"rq": r, "verdict": "yes", "quote": "Memory-Efficient Exact Attention"} for r in rqs]
            else:
                js = [{"rq": r, "verdict": "unclear", "quote": ""} for r in rqs]
            out.append({"key": key.group(1), "judgements": js})
        return {"papers": out}
    if prompt_id == "card@1":
        return {"fields": {"method": {"text": "IO-aware exact attention with tiling.", "quotes": ["We propose an IO-aware exact attention algorithm using tiling."]},
                           "problem": {"text": "Transformers are slow on long sequences.", "quotes": ["Transformers are slow and memory-hungry on long sequences."]}}}
    if prompt_id == "taxonomy@1":
        pids = re.findall(r"^(P-\d+) \|", user, re.M)
        return {"families": [{"name": "IO 感知注意力", "description": "tiling", "papers": pids, "representative": pids[0]}]}
    if prompt_id == "gaps_limits@1":
        return {"groups": []}
    if prompt_id == "outline@1":
        evs = re.findall(r"^(EV-\d+) \|", user, re.M)
        rqs = re.findall(r"^(RQ-\d+) ", user, re.M)
        return {"title": "高效注意力综述", "sections": [{"id": "s1", "heading": "IO 感知的精确注意力", "requirements": rqs[:1],
                                                       "claims": [{"text": "FlashAttention 用分块实现 IO 感知", "evidence": evs[:2] + ["EV-9999"]}]}]}
    if prompt_id == "write_section@1":
        lines = re.findall(r"^(EV-\d+) \| .*? \| (\w+) \| (.+)$", user, re.M)
        sents = [{"text": q.strip(), "evidence": [e], "kind": "claim"} for e, _, q in lines[:2]]
        sents.append({"text": "该方法在所有基准上都提升了 99.9 分。", "evidence": [lines[0][0]] if lines else [], "kind": "claim"})
        return {"sentences": sents}
    if prompt_id.startswith("entail"):
        return {"verdict": "supported", "reason": ""}
    if prompt_id == "conformity@1":
        rqs = re.findall(r"^(RQ-\d+)（", user, re.M)
        return {"items": [{"rq": r, "status": "satisfied", "locations": ["S1.1", "S9.9"], "note": "第一节回应"} for r in rqs]}
    raise AssertionError("unexpected prompt %s" % prompt_id)


def ctx_for(ws, llm, kind, run_id=""):
    return PipelineContext(ws=ws, llm=llm, pid="PL-T%s" % kind, kind=kind, run_id=run_id)


def test_decide_rules():
    reqs = [Requirement(id="RQ-0001", kind="hard", text="a"), Requirement(id="RQ-0002", kind="soft", text="b"),
            Requirement(id="RQ-0003", kind="exclude", text="c")]
    yes = lambda r, ok=True: {"rq": r, "verdict": "yes", "quote_ok": ok}  # noqa: E731
    assert decide([yes("RQ-0001"), yes("RQ-0002")], reqs)[0] == "include"
    assert decide([yes("RQ-0001", ok=False)], reqs)[0] == "uncertain"      # a yes without its quote is unclear
    assert decide([{"rq": "RQ-0001", "verdict": "no"}], reqs)[0] == "exclude"
    assert decide([yes("RQ-0001"), yes("RQ-0003")], reqs)[0] == "exclude"
    assert decide([yes("RQ-0002")], [reqs[1]])[0] == "include"


def test_prefilter_and_store(ws):
    pf = Prefilter([{"name": "a", "queries": ["efficient attention"]}, {"name": "b", "queries": ["GPU memory"]}],
                   [Requirement(kind="exclude", text="survey paper")])
    assert pf({"title": "Efficient attention on GPU", "abstract": ""})["pass"]
    assert not pf({"title": "Image segmentation", "abstract": ""})["pass"]
    assert not pf({"title": "Efficient attention survey paper", "abstract": "GPU"})["pass"]
    st = CandidateStore(ws)
    _, new = st.add({"title": "A Long Enough Title For Matching Purposes", "doi": "10.1/X"}, "q:a", 1)
    row, new2 = st.add({"title": "A long enough title for matching purposes!", "arxiv_id": "2101.00001v2"}, "q:b", 1)
    assert new and not new2 and row["found_by"] == ["q:a", "q:b"] and row["arxiv_id"] == "2101.00001v2"


def test_deep_research_pipelines(ws, fixtures):
    llm = FakeLLM(handler)
    rm = RunManager(ws)
    run = rm.start("research", policy="autonomous", depth="quick")["run_id"]
    ws.write_text("brief/brief.md", "# 高效注意力\n\n研究问题：如何降低注意力的显存与 IO。范围：2020–2024 年。纳入：精确注意力加速。排除：近似注意力。分面：方法、硬件。" * 2)
    ws.put_many([Requirement(kind="hard", text="精确注意力的加速方法 exact attention", user_quote="只要精确注意力"),
                 Requirement(kind="soft", text="讨论 GPU 显存 IO", user_quote="关注显存")])
    ws.write_json("brief/query_plan.json", {
        "facets": [{"name": "method", "queries": ["efficient exact attention"]}, {"name": "hardware", "queries": ["IO-aware memory attention"]}],
        "sources": ["openalex", "arxiv"], "probes": ["FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness",
                                                     "A Paper About Quantum Cats That Does Not Exist"], "seeds": []})
    res = asyncio.run(run_retrieve(ctx_for(ws, llm, "retrieve", run), {}))
    assert "检索" in res["summary"]
    rep = ws.read_json("corpus/retrieval_report.json")
    assert rep["stop_reason"] in ("saturated", "budget", "max_rounds") and rep["rounds"][0]["new"] >= 1
    assert rep["probes"][0]["found"] and not rep["probes"][1]["found"] and "补检" in rep["probes"][1]["analysis"]
    cands = ws.read_jsonl("corpus/candidates.jsonl")
    assert any("FlashAttention" in c["title"] for c in cands) and all(c["found_by"] for c in cands)
    assert run_gate("recall_probes_found", ws, {}, {})["ok"] and run_gate("saturation_or_budget", ws, {}, {})["ok"]

    asyncio.run(run_screen(ctx_for(ws, llm, "screen", run), {}))
    rows = ws.read_jsonl("corpus/screening.jsonl")
    inc = [r for r in rows if r["decision"] == "include"]
    assert inc and all(r["pid"].startswith("P-") for r in inc)
    assert run_gate("screening_grounded", ws, {}, {})["ok"]

    asyncio.run(run_extract(ctx_for(ws, llm, "extract", run), {}))
    xr = ws.read_json("corpus/extract_report.json")
    flash = next(p for p in xr["papers"] if "FlashAttention" in p["title"])
    assert flash["access"] == "fulltext" and flash["fields"]["method"] == "ok" and flash["fields"]["limitations"] in ("not_reported", "not_covered")
    assert run_gate("evidence_located", ws, {}, {})["ok"]

    asyncio.run(run_synthesize(ctx_for(ws, llm, "synthesize", run), {}))
    assert run_gate("every_paper_classified", ws, {}, {})["ok"] and run_gate("matrix_numbers_verified", ws, {}, {})["ok"]

    asyncio.run(run_outline(ctx_for(ws, llm, "outline", run), {}))
    outline = ws.read_json("report/outline.json")
    assert "EV-9999" not in json.dumps(outline) and run_gate("requirements_covered", ws, {}, {})["ok"]

    asyncio.run(run_write(ctx_for(ws, llm, "write", run), {}))
    survey = ws.read_json("report/survey.json")
    body = survey["sections"][0]
    assert body["sentences"] and not any("99.9" in s["text"] for s in body["sentences"])
    assert any(l["action"] == "delete" for l in body["log"])
    assert run_gate("guards_passed", ws, {}, {})["ok"]
    assert "[1]" in ws.read_text("report/survey.md")

    asyncio.run(run_review(ctx_for(ws, llm, "review", run), {}))
    survey = ws.read_json("report/survey.json")
    assert survey["stage"] == "review" and survey["evidence"] and run_gate("no_unsupported_claims", ws, {}, {})["ok"]
    conf = ws.read_json("report/conformity.json")
    assert conf["items"][0]["locations"] == ["S1.1"] and conf["counts"]["satisfied"] >= 1
    assert "需求对照表" in ws.read_text("report/survey.md") and "@inproceedings" in ws.read_text("report/references.bib")

    out = FINALIZERS["assemble_survey"](ws, {"level": "L5-reviewed-survey", "stages": {"R8-review": {"status": "passed"}}})
    assert out["deliverable_level"] == "L5-reviewed-survey" and "需求对照表" in ws.read_text("report/deliverable.md")
    for level, marker in (("L3-card-draft", "卡片整理稿"), ("L2-evidence-digest", "原文摘录稿"), ("L1-screened-list", "纳入论文"), ("", "尚未达到")):
        FINALIZERS["assemble_survey"](ws, {"level": level, "stages": {}})
        assert marker in ws.read_text("report/deliverable.md")


def test_matrix_and_conflict_section(ws, tmp_path):
    from test_verify import setup
    from research_core.survey.write import write_conflicts
    from research_core.conflicts import describe, detect_numeric
    from research_core.evidence import evidence_from_cell
    src, ours, lin, txt = setup(ws, tmp_path)
    t = ws.query("table", pid=src.id)[0]
    for c in t.cells:
        if c.row >= t.header_rows and c.col == 1 and c.value is not None and c.row not in (ours.anchor.row, lin.anchor.row):
            evidence_from_cell(ws, t.id, c.row, c.col)
    from research_core.verify.contract import _PageCache, _record, locate_evidence
    pc = _PageCache(ws)
    for e in ws.query("evidence"):
        _record(ws, e, locate_evidence(ws, e, pc))
    m = build_matrix(ws, {src.id}, {src.id: "F"})
    assert m["columns"] and m["rows"] and all(x["evidence"] for r in m["rows"] for x in r["cells"])
    assert m["columns"][0]["methods"] >= 2 and m["columns"][0]["comparable"]
    # a conflicting report of the same number by another "paper" gives a programmatic conflict sentence
    detect_numeric(ws)
    ws.write_json("analysis/conflicts_view.json", {"conflicts": [describe(ws, c) for c in ws.query("conflict")]})
    sec = asyncio.run(write_conflicts(ws, {"id": "conflicts", "heading": "冲突", "kind": "conflicts"}))
    assert isinstance(sec["sentences"], list)
