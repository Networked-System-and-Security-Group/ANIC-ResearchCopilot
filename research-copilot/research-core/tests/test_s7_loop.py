"""S7 loop and efficiency: handoffs carry trust state and downstream gates use it (D1), experiment
results flow back to the literature claims (D2), and efficiency (B6)."""
from __future__ import annotations

import pytest

from research_core.evidence import evidence_from_passage
from research_core.gates import run_gate
from research_core.idea.common import check_plan, split_basis
from research_core.idea.context import build_context, evidenced_gaps
from research_core.runtime import RunManager
from research_core.schemas import Gap, Idea, Passage, QuestionCard, Source
from research_core import trust

FULL = "We propose tiled attention. It reaches 78.4% accuracy on ImageNet. Memory grows with sequence length."
ABSTRACT = "Low-rank attention assumes attention matrices are low rank. It reports 74.1% accuracy on ImageNet."


@pytest.fixture()
def two_papers(ws):
    """One paper with full text (pages.jsonl), one abstract-only; evidence from each, still pending."""
    a = ws.put(Source(title="Tiled attention", year=2022, abstract=FULL, access="fulltext"))
    pa = ws.put(Passage(pid=a.id, page=1, section="Method", span=[0, len(FULL)], text=FULL))
    ws.write_jsonl("corpus/papers/%s/pages.jsonl" % a.id, [{"page": 1, "text": FULL}])
    b = ws.put(Source(title="Low-rank attention", year=2021, abstract=ABSTRACT, access="abstract_only"))
    pb = ws.put(Passage(pid=b.id, page=1, section="Abstract", span=[0, len(ABSTRACT)], text=ABSTRACT))
    e_full = evidence_from_passage(ws, pa.id, "Memory grows with sequence length", subject="this_paper", category="limitation")
    e_abs = evidence_from_passage(ws, pb.id, "Low-rank attention assumes attention matrices are low rank", subject="this_paper", category="setting")
    g_ok, g_abs = ws.put_many([Gap(kind="scale_gap", description="长序列显存", evidence=[e_full.id], confidence=0.6),
                               Gap(kind="recurring_limitation", description="低秩假设未检验", evidence=[e_abs.id], confidence=0.5)])
    return {"full": e_full.id, "abs": e_abs.id, "g_ok": g_ok.id, "g_abs": g_abs.id, "pa": a.id, "pb": b.id}


def test_trust_states_and_handoff_record(ws, two_papers):
    t = two_papers
    assert ws.get(t["full"]).verify.status == "pending"
    st = {x["id"]: x for x in trust.of_many(ws, [t["full"], t["abs"], t["g_ok"], t["g_abs"]])}
    # pending evidence is located on demand: full text → verified, abstract only → unverifiable
    assert st[t["full"]]["status"] == "verified" and st[t["full"]]["basis"]
    assert st[t["abs"]]["status"] == "unverifiable" and not st[t["abs"]]["basis"]
    assert ws.get(t["full"]).verify.status == "verified"
    assert st[t["g_ok"]]["basis"] and not st[t["g_abs"]]["basis"]
    card = ws.put(QuestionCard(question="长序列注意力的显存", status="draft"))
    ho = RunManager(ws).handoff("research", "idea", [t["g_ok"], t["g_abs"], card.id], "从缺口出发")
    by = {x["id"]: x for x in ho.trust}
    assert by[t["g_ok"]]["basis"] and not by[t["g_abs"]]["basis"]
    assert by[card.id]["status"] == "draft" and not by[card.id]["basis"]
    assert ho.trust_summary["basis"] == 1 and set(ho.trust_summary["not_basis"]) == {t["g_abs"], card.id}
    pending = ws.read_json(".rc/pending_handoff.json")
    assert [x["id"] for x in pending["trust"]] == [t["g_ok"], t["g_abs"], card.id]
    assert any("不可作依据" in line for line in trust.lines(ho.trust))


def test_idea_sources_must_be_verified_in_full_text(ws, two_papers):
    t = two_papers
    # only the gap with full-text evidence counts for I0, and the context pack says why the other was left out
    assert [g.id for g in evidenced_gaps(ws)] == [t["g_ok"]]
    pack = build_context(ws)
    assert [g["id"] for g in pack["gaps"]] == [t["g_ok"]]
    assert [x["id"] for x in pack["excluded"]] == [t["g_abs"]]
    gate = run_gate("min_gaps", ws, {}, {})
    assert not gate["ok"] and "未经全文核验" in gate["message"]
    plan = {"title": "t", "insight": "x", "source_gaps": [t["g_abs"]], "evidence": [t["abs"]],
            "mechanism": {"failure": {"text": "低秩假设", "evidence": [t["abs"]]}, "change": "c", "observable": "o"},
            "hypotheses": [{"statement": "s", "prediction": "p", "falsify": "f", "rivals": [{"explanation": "e", "control": "c"}]}],
            "minimal_experiment": {"data": "d", "baselines": ["b"], "metrics": ["m"]}, "kill_criteria": ["k"], "novelty_claims": ["n"]}
    probs = {p["field"]: p["problem"] for p in check_plan(ws, plan)}
    assert "source_gaps" in probs and "evidence" in probs and "全文核验" in probs["mechanism"]
    # the blueprint moves abstract-only evidence to the background and drops non-basis gaps
    split_basis(ws, plan)
    assert plan["evidence"] == [] and plan["background_evidence"] == [t["abs"]]
    assert plan["source_gaps"] == [] and plan["excluded_sources"][0]["id"] == t["g_abs"]
    # an idea resting on unverified sources is blocked by the I2 gate
    idea = ws.put(Idea(title="t", plan={**plan, "check": {"ok": not [p for p in check_plan(ws, plan) if p["severity"] == "high"]}}))
    assert not run_gate("plans_structured", ws, {}, {})["ok"]
    assert not trust.of(ws, idea.id)["basis"]
    good = {**plan, "source_gaps": [t["g_ok"]], "evidence": [t["full"]], "background_evidence": [],
            "mechanism": {"failure": {"text": "显存增长", "evidence": [t["full"]]}, "change": "c", "observable": "o"}}
    assert check_plan(ws, good) == []
    idea.plan = {**good, "check": {"ok": True}}
    ws.put(idea)
    assert run_gate("plans_structured", ws, {}, {})["ok"]
    assert trust.of(ws, idea.id)["basis"]


def test_seed_gate_names_unverified_sources(ws, two_papers):
    t = two_papers
    ws.write_jsonl("ideas/seeds.jsonl", [{"id": "S-001", "title": "a", "gaps": [t["g_ok"]], "evidence": []},
                                         {"id": "S-002", "title": "b", "gaps": [], "evidence": [], "not_basis": [{"id": t["abs"], "status": "unverifiable"}]}])
    g = run_gate("seeds_have_sources", ws, {}, {})
    assert not g["ok"] and "S-002" in g["message"] and "未经全文核验" in g["message"]


# ── D2 experiment results flow back ───────────────────────────────────────
@pytest.fixture()
def local(monkeypatch):
    monkeypatch.setenv("RC_EXP_EXECUTOR", "local")


def _literature(ws):
    """One paper reports baseline 70.1% and simple 65.0% on toy (so baseline > simple); a claim, a gap, an
    idea and a researcher's decision rest on the simple number; a survey sentence cites it."""
    from research_core.memory import Memory
    from research_core.schemas import Anchor, Claim, Entity, Evidence, NumberRef
    p = ws.put(Source(title="Toy benchmark study", year=2022, access="fulltext"))
    en = {k: ws.put(Entity(kind=kind, canonical=name, aliases=al)).id for k, kind, name, al in
          (("b", "method", "baseline", []), ("s", "method", "simple", ["Simple-Net"]), ("toy", "dataset", "toy", []), ("acc", "metric", "accuracy", ["acc"]))}

    def num(m, v):
        return NumberRef(value=v, raw="%s%%" % v, unit="%", method=en[m], dataset=en["toy"], metric=en["acc"], split="test")
    e_b = ws.put(Evidence(pid=p.id, anchor=Anchor(kind="text_span"), quote="baseline reaches 70.1% on toy", numbers=[num("b", 70.1)], subject="this_paper"))
    e_s = ws.put(Evidence(pid=p.id, anchor=Anchor(kind="text_span"), quote="simple reaches 65.0% on toy", numbers=[num("s", 65.0)], subject="baseline"))
    cl = ws.put(Claim(text="简单方法在 toy 上明显不如基线", evidence=[e_b.id, e_s.id], strength="show", origin="answer"))
    g = ws.put(Gap(kind="untested_setting", description="简单方法的弱点未被解释", evidence=[e_s.id]))
    idea = ws.put(Idea(title="解释简单方法为何弱", source_gaps=[g.id], status="selected"))
    dec = Memory(ws).record(question="推进哪个想法？", chosen=idea.id, chosen_kind="suggestion", refs=[idea.id], mode="idea")
    other = Memory(ws).record(question="综述范围", chosen="近五年", refs=["P-9999"], mode="research")
    ws.write_json("report/survey.json", {"sections": [{"heading": "对比", "sentences": [{"text": "简单方法比基线低约 5 个点。", "evidence": [e_s.id]},
                                                                                     {"text": "无关句子。", "evidence": []}]}]})
    return {"e_b": e_b.id, "e_s": e_s.id, "cl": cl.id, "g": g.id, "idea": idea.id, "dec": dec["id"], "other": other["id"]}


def test_experiment_results_flow_back_to_literature(ws, local):
    import asyncio
    from test_exp import HYPS, MAIN, PY, SPEC, ctx_for
    from research_core.exp.layout import exp_rel
    from research_core.exp.registry import create_experiment
    from research_core.exp.report import analyze
    from research_core.feedback import notification
    from research_core.memory import Memory
    from research_core.overview import build
    from research_core.pipelines import PIPELINES
    from research_core.research_map import build_map
    lit = _literature(ws)
    xid = create_experiment(ws, SPEC, HYPS)["experiment"]
    ws.path(exp_rel(xid, "src", "main.py")).write_text(MAIN, encoding="utf-8")
    hids = ws.get(xid).hypotheses
    ws.write_json(exp_rel(xid, "plan.json"), {"command": "%s src/main.py --method {method} --seed {seed}" % PY,
                                               "matrix": {"method": ["baseline", "simple", "ours"]}, "seeds": [0, 1, 2], "timeout_s": 60,
                                               "tests": [{"hypothesis": hids[0], "metric": "acc", "split": "test", "treatment": {"method": "ours"},
                                                          "control": {"method": "baseline"}, "direction": "greater"}]})
    asyncio.run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": xid}))
    a = analyze(ws, xid)
    fb = a["feedback"]
    # the hypothesis verdict becomes an experiment claim resting on metric ids
    h1 = next(c for c in fb["claims"] if c["hypothesis"] == hids[0])
    claim = ws.get(h1["claim"])
    assert h1["verdict"] == "supported" and claim.origin == "experiment" and claim.strength == "show" and len(claim.metrics) == 6
    doc = ws.read_json(".rc/feedback.json")
    by = {(c["kind"], tuple(c["targets"])): c for c in doc["changes"]}
    # value checks: our baseline re-measures 70.1% within tolerance; our simple (72%) is far from 65.0%
    assert by[("value", (lit["e_b"],))]["effect"] == "strengthens" and by[("value", (lit["e_b"],))]["ours"]["scaled"]
    weak = by[("value", (lit["e_s"],))]
    assert weak["effect"] == "weakens"
    # order check: the paper has baseline > simple; our three seeds show simple > baseline
    over = by[("order", (lit["e_b"], lit["e_s"]))]
    assert over["effect"] == "overturns" and over["literature"]["better"] == "baseline"
    assert fb["counts"] == {"strengthens": 1, "weakens": 1, "overturns": 1}
    # propagation: the literature claim, the gap, the idea and the survey sentence resting on the simple number
    assert lit["cl"] in over["claims"] and lit["g"] in weak["gaps"] and lit["idea"] in weak["ideas"]
    assert weak["survey"][0]["sentence"] == 0 and weak["survey"][0]["heading"] == "对比"
    ev = ws.get(lit["e_s"])
    assert {f["effect"] for f in ev.feedback} == {"weakens", "overturns"} and all(f["experiment"] == xid for f in ev.feedback)
    assert {f["effect"] for f in ws.get(lit["cl"]).feedback} == {"strengthens", "weakens", "overturns"}
    assert ws.index.neighbors(lit["e_s"], "overturns", direction="in")
    # the researcher's decision resting on the idea needs review; an unrelated one does not
    mem = Memory(ws)
    assert mem.get(lit["dec"])["status"] == "needs_review" and xid in mem.get(lit["dec"])["review_reason"]
    assert mem.get(lit["other"])["status"] == "active"
    assert lit["dec"] in fb["decisions_flagged"]
    # the loop: overview count, map flow and the unseen notification
    loop = {n["id"]: n for n in build(ws)["loop"]}
    assert loop["feedback"]["metrics"]["changes"] == 3 and loop["feedback"]["metrics"]["overturns"] == 1 and loop["feedback"]["status"] == "in_progress"
    m = build_map(ws)
    assert {n["id"] for n in m["nodes"]["feedback"]} == {c["id"] for c in doc["changes"]}
    assert any(e["from"] == xid and e["kind"] == "feeds_back" for e in m["edges"])
    assert any(s["signal"] == "feedback_unseen" for s in m["suggestions"])
    from research_core.runtime import RunManager
    rm = RunManager(ws)
    rm.start("experiment", policy="standard", inputs={"experiment": xid})
    assert "3 处文献结论变化尚未告知研究者" in rm.card_text(rm.load())
    note = notification(ws)
    assert len(note["changes"]) == 3 and lit["dec"] in note["decisions"] and note["unseen_left"] == 0
    assert notification(ws)["changes"] == []
    # a re-analysis keeps the ids and the seen state; nothing is recorded twice
    ids = sorted(c["id"] for c in doc["changes"])
    analyze(ws, xid)
    doc2 = ws.read_json(".rc/feedback.json")
    assert sorted(c["id"] for c in doc2["changes"]) == ids and doc2["unseen"] == []
    assert len(ws.get(lit["e_s"]).feedback) == 2
    assert len([c for c in ws.query("claim") if c.origin == "experiment"]) == len({c.feedback_key for c in ws.query("claim") if c.origin == "experiment"})
    # the pipeline result carries the notification for the chat
    res = asyncio.run(PIPELINES["exp_analyze"][0](ctx_for(ws, None, "exp_analyze"), {"experiment": xid}))
    assert "推翻 1" in res["summary"] and len(res["feedback"]["changes"]) == 3


# ── B6 efficiency ─────────────────────────────────────────────────────────
def _r2(ws, concurrency, delay=0.05):
    import asyncio
    import time
    from research_core.pipelines import PipelineContext
    from research_core.survey.retrieve import run_retrieve
    ws.write_json("brief/query_plan.json", {"facets": [{"name": "m", "queries": ["efficient attention gpu %d" % i for i in range(6)]}], "probes": []})
    hosts: list[float] = []

    async def search(q, **kw):
        hosts.append(time.monotonic())
        await asyncio.sleep(delay)
        k = q.rsplit(" ", 1)[-1]
        return {"results": [{"doi": "10.9/%s-%d" % (k, i), "title": "Efficient attention gpu paper %s %d" % (k, i), "abstract": "efficient attention gpu"}
                            for i in range(3)] + [{"doi": "10.9/shared", "title": "Efficient attention gpu shared", "abstract": "efficient attention gpu"}]}

    async def refs(rid, **kw):
        return {"results": []}

    ctx = PipelineContext(ws=ws, llm=None, pid="PL-T", kind="retrieve")
    t0 = time.monotonic()
    asyncio.run(run_retrieve(ctx, {"rounds": 1, "max_candidates": 500, "concurrency": concurrency}, search=search, references=refs, citations=refs))
    return time.monotonic() - t0, [(r["key"], r.get("found_by")) for r in ws.read_jsonl("corpus/candidates.jsonl")], ws.read_json("corpus/retrieval_report.json")


def test_r2_queries_run_concurrently_with_the_same_result(ws, tmp_path):
    from research_core.workspace import Workspace
    other = Workspace(tmp_path / "serial")
    other.init("串行")
    try:
        t_serial, serial, rep1 = _r2(other, 1)
        t_conc, conc, rep3 = _r2(ws, 3)
    finally:
        other.close()
    assert conc == serial and len(conc) == 19                     # same candidates, same order, same found_by (shared paper: first query)
    assert rep3["params"]["concurrency"] == 3 and rep1["params"]["concurrency"] == 1
    assert rep3["elapsed_s"] < rep1["elapsed_s"] and t_conc < t_serial * 0.75, (t_conc, t_serial)
    assert rep3["totals"] == rep1["totals"]


def test_repeated_runs_do_not_reparse_or_reextract(ws):
    import asyncio
    from pdfgen import make_paper
    from research_core.efficiency import prompt_audit, set_baseline, compare, report
    from research_core.llm import FakeLLM
    from research_core.parse import import_pdf, parse_paper
    from research_core.pipelines import PipelineContext
    from research_core.survey.extract import run_extract
    path = make_paper(ws.root.parent / "paper.pdf", with_image=False)
    src = import_pdf(ws, path)
    r1 = parse_paper(ws, src.id, render_images=False)
    assert not r1.get("reused") and r1["pdf_sha256"]
    again = import_pdf(ws, path)                                   # the same PDF imported again: same source, not parsed again
    assert again.id == src.id
    r2 = parse_paper(ws, src.id, render_images=False)
    assert r2["reused"] and r2["passages"] == r1["passages"]
    r3 = parse_paper(ws, src.id, render_images=False, force=True)  # rc_parse forces it
    assert not r3.get("reused")
    ws.write_jsonl("corpus/screening.jsonl", [{"pid": src.id, "key": "k", "decision": "include"}])

    def handler(role, messages, prompt_id):
        return {"fields": {"method": {"text": "a method", "quotes": []}}}
    llm = FakeLLM(handler)
    ctx = PipelineContext(ws=ws, llm=llm, pid="PL-X", kind="extract")
    asyncio.run(run_extract(ctx, {}))
    n_calls = len(llm.calls)
    assert n_calls >= 1
    set_baseline(ws, "首次运行")
    out = asyncio.run(run_extract(ctx, {}))
    assert len(llm.calls) == n_calls and "沿用" in out["summary"]   # same parse, same budget: no model call
    assert ws.read_json("corpus/extract_report.json")["totals"]["reused"] == 1
    asyncio.run(run_extract(ctx, {"force": True}))
    assert len(llm.calls) > n_calls
    rep = report(ws)
    reuse = rep["snapshot"]["reuse"]
    assert reuse["parse"]["reused"] == 1 and reuse["parse"]["reparsed"] == 0 and reuse["extract"]["reused"] == 1
    cmp = compare(ws)
    assert cmp["extract_reused"] == {"baseline": 0, "current": 1}
    # the prompt audit sees every call's prefix statistics
    audit = {a["prompt_id"]: a for a in prompt_audit(ws, llm.ledger.read())}
    assert audit["card@1"]["calls"] == len(llm.calls) and audit["card@1"]["system_variants"] == 1 and not audit["card@1"]["findings"]


def test_prompt_audit_flags_variable_system_prompts():
    from research_core.efficiency import prompt_audit
    from research_core.llm import FakeLLM
    import asyncio
    llm = FakeLLM(lambda r, m, p: {"ok": True})

    async def go():
        stable = "固定的长指令。" * 50
        for i in range(4):
            await llm.chat("worker", [{"role": "system", "content": stable}, {"role": "user", "content": "论文 %d" % i}], prompt_id="good@1")
            await llm.chat("worker", [{"role": "system", "content": "需求 %d：" % i + stable}, {"role": "user", "content": "x"}], prompt_id="bad@1")
    asyncio.run(go())
    a = {x["prompt_id"]: x for x in prompt_audit(None, llm.ledger.read())}
    assert a["good@1"]["findings"] == [] and a["good@1"]["shared_prefix_ratio"] > 0.9
    assert a["bad@1"]["system_variants"] == 4 and any("系统提示" in f for f in a["bad@1"]["findings"])
    assert any("固定内容" in f for f in a["bad@1"]["findings"])
