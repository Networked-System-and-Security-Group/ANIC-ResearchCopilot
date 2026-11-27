"""S4: citations between papers (B7), typed relations and the technical lineage (C2), core papers (C3),
coverage estimate and prefilter audit (C4), and relation-graph gaps (C5)."""
from __future__ import annotations

import asyncio
import re

from pdfgen import make_paper

from research_core.citations import link_citations, references_of, split_references
from research_core.gates import run_gate
from research_core.llm import FakeLLM
from research_core.parse import import_pdf, parse_paper
from research_core.pipelines import PipelineContext
from research_core.retrieval import Retriever
from research_core.schemas import Source, Table
from research_core.survey.relations import build_lineage, citing_sentences, extract_relations, lineage_sentences


def ctx_for(ws, handler, kind="synthesize"):
    return PipelineContext(ws=ws, llm=FakeLLM(handler), pid="PL-T%s" % kind, kind=kind)


def sub(d: dict, **want) -> bool:
    return all(d.get(k) == v for k, v in want.items())


def rel_handler(role, msgs, prompt_id):
    if prompt_id == "relation@1":
        items = []
        for block in msgs[-1]["content"].split("\n\n"):
            m = re.search(r"\[pair\] (\S+)", block)
            if not m:
                continue
            sents = re.findall(r"^\d+\. (.+)$", block, re.M)
            imp = next((s for s in sents if "improves" in s), None)
            items.append({"pair": m.group(1), "kind": "improves" if imp else "related", "condition": "same training budget", "quote": imp or ""})
        return {"items": items}
    if prompt_id.startswith("entail"):
        return {"verdict": "supported", "reason": ""}
    raise AssertionError("unexpected prompt %s" % prompt_id)


def fastattn(ws, tmp_path):
    pdf = make_paper(tmp_path / "fastattn.pdf")
    a = import_pdf(ws, pdf)
    parse_paper(ws, a.id)
    b = ws.put(Source(title="Linformer: Self-attention with linear complexity", year=2020, authors=["Sinong Wang"]))
    return ws.get(a.id), b


def test_split_references():
    numbered = split_references(["[1] A. Author. Some Paper Title Here. 2020.", "[2] B. Author. Other work on things. arXiv:2101.00001. doi:10.1145/ABC.12."])
    assert [r["n"] for r in numbered] == [1, 2] and numbered[1]["arxiv"] == "2101.00001" and numbered[1]["doi"] == "10.1145/abc.12"
    plain = split_references(["Wang, S., Li, B. Linformer: Self-attention with linear complexity. 2020.\n"
                              "Dao, T. FlashAttention: Fast and memory-efficient exact attention. 2022."])
    assert len(plain) == 2 and "n" not in plain[0]


def test_citations_from_references_and_api(ws, tmp_path):
    a, b = fastattn(ws, tmp_path)
    refs = references_of(ws, a.id)
    assert refs and refs[0]["n"] == 3 and "Linformer" in refs[0]["text"]
    assert not Retriever(ws).graph_expand([a.id], rels=("cites",))       # no cites edges yet: nothing followed
    rows = link_citations(ws, [a.id, b.id])
    assert len(rows) == 1 and sub(rows[0], src=a.id, dst=b.id, how="title", n=3)
    assert ws.index.neighbors(a.id, "cites") == [b.id]
    assert any(ln.rel == "cites" and ln.dst == b.id for ln in ws.get(a.id).links)
    t = ws.put(Table(pid=b.id, caption="Table 2", n_rows=1, n_cols=1))
    assert t.id in Retriever(ws).graph_expand([a.id])                    # graph expansion now follows the citation
    # papers parsed before B7 have no reference list file: it is cut from the page text
    ws.path("corpus/papers/%s/references.jsonl" % a.id).unlink()
    assert references_of(ws, a.id)[0]["n"] == 3
    # citations reported by the search APIs while snowballing
    c = ws.put(Source(title="Performer: Rethinking attention with performers", year=2021))
    ws.write_jsonl("corpus/screening.jsonl", [{"key": "k:a", "pid": a.id, "decision": "include"}, {"key": "k:c", "pid": c.id, "decision": "include"}])
    ws.write_jsonl("corpus/candidates.jsonl", [{"key": "k:c", "found_by": ["refs of k:a"]}, {"key": "k:a", "found_by": ["q:x"]}])
    rows = link_citations(ws, [a.id, b.id, c.id])
    assert any(sub(r, src=a.id, dst=c.id, how="api") for r in rows) and set(ws.index.neighbors(a.id, "cites")) == {b.id, c.id}


def test_relations_and_lineage(ws, tmp_path):
    a, b = fastattn(ws, tmp_path)
    sents = citing_sentences(ws, a.id, b, 3)
    assert any("[3]" in s for _, s in sents) and any("improves accuracy" in s for _, s in sents)
    out = asyncio.run(extract_relations(ctx_for(ws, rel_handler), [a.id, b.id]))
    rel = ws.get(out["relations"][0])
    assert rel.kind == "improves" and rel.condition == "same training budget" and "improves accuracy" in rel.quote and rel.status == "verified"
    ev = ws.get(rel.evidence[0])
    assert ev.pid == a.id and ev.anchor.passage and ev.category == "relation" and ev.quote == rel.quote
    assert ws.index.neighbors(a.id, "improves") == [b.id]
    lin = build_lineage(ws, [a.id, b.id], [{"name": "IO 感知", "papers": [a.id]}, {"name": "低秩近似", "papers": [b.id]}])
    assert lin["stats"]["branches"] == 2 and lin["stats"]["typed"] == 1 and lin["edges"][0]["quote"] and not lin["cites"]
    assert run_gate("lineage_quoted", ws, {}, {})["ok"]
    s = lineage_sentences(ws)[0]
    assert s["evidence"] == rel.evidence and "改进了" in s["text"] and "same training budget" in s["text"]

    # a quote the program cannot find in the given sentences: recorded as related with the program's sentence
    def made_up(role, msgs, prompt_id):
        pair = re.search(r"\[pair\] (\S+)", msgs[-1]["content"]).group(1)
        return {"items": [{"pair": pair, "kind": "refutes", "quote": "FastAttn proves Linformer wrong in every setting."}]}
    out2 = asyncio.run(extract_relations(ctx_for(ws, made_up), [a.id, b.id]))
    rel2 = ws.get(out2["relations"][0])
    assert rel2.id == rel.id and rel2.rev == 2 and rel2.kind == "related" and "原句" in rel2.note and rel2.quote in [x for _, x in sents]


# ── C3 core papers ────────────────────────────────────────────────────────
def small_graph(ws):
    from research_core.schemas import Relation
    ps = [ws.put(Source(title=t, year=y)) for t, y in (("Base: A first method", 2019), ("Better: Improving the base", 2020),
                                                       ("Other: A second branch", 2021), ("Later: Extending the branch", 2022),
                                                       ("Mix: Combining both", 2022))]
    p1, p2, p3, p4, p5 = [p.id for p in ps]
    rels = [(p2, p1, "improves"), (p3, p1, "compares"), (p4, p1, "compares"), (p4, p3, "extends"), (p5, p2, "combines"), (p5, p3, "extends")]
    ws.put_many([Relation(src=a, dst=b, kind=k, quote="sentence %s %s" % (a, b), evidence=["EV-%04d" % (i + 1)], status="verified")
                 for i, (a, b, k) in enumerate(rels)])
    fams = [{"name": "A", "papers": [p1, p2]}, {"name": "B", "papers": [p3, p4]}, {"name": "C", "papers": [p5]}]
    ws.write_jsonl("corpus/screening.jsonl", [{"pid": p, "key": p, "decision": "include", "score": 0.3 if p == p4 else 0.9,
                                               "judgements": [{"rq": "RQ-0001", "verdict": "yes", "quote_ok": True}]} for p in (p1, p2, p3, p4, p5)])
    build_lineage(ws, [p1, p2, p3, p4, p5], fams)
    return p1, p2, p3, p4, p5


def test_core_papers_roles_relevance_and_confirmation(ws):
    from research_core.memory import Memory
    from research_core.runtime import RunManager
    from research_core.survey import core
    p1, p2, p3, p4, p5 = small_graph(ws)
    doc = core.build(ws)
    roles = {x["pid"]: {r["role"] for r in x["roles"]} for x in doc["papers"]}
    assert {"founder", "baseline"} <= roles[p1] and "latest" in roles[p2] and "founder" in roles[p3] and "bridge" in roles[p5]
    assert p4 not in roles and doc["filtered"][0]["pid"] == p4 and "相关性" in doc["filtered"][0]["reason"]
    base = next(r for r in next(x for x in doc["papers"] if x["pid"] == p1)["roles"] if r["role"] == "baseline")
    assert len(base["basis"]["relations"]) == 2 and base["basis"]["evidence"] and doc["status"] == "proposed"
    # the R5 decision card is built by the program; approving confirms the list and records the decision
    rm = RunManager(ws)
    rm.start("research", graph="deep-research", policy="standard", depth="quick")
    st = rm.load()
    for sid in ("R0-brief", "R1-plan", "R2-retrieve", "R3-screen", "R4-extract"):
        st["stages"][sid]["status"] = "passed"
    st["stages"]["R5-synthesize"]["status"] = "active"
    rm.save(st)
    res = rm.submit("R5-synthesize", {})
    cp = res["checkpoint"]
    assert res["status"] == "checkpoint" and "核心论文" in cp["suggestion"] and cp["alternatives"] and cp["evidence"]
    out = rm.resolve(cp["id"], "approve", reason="符合方向")
    doc = ws.read_json(core.CORE)
    assert doc["status"] == "confirmed" and out["decision"]["id"] in doc["decisions"] and all(x["state"] == "confirmed" for x in doc["papers"])
    # researcher edits go to memory; recomputation keeps them
    core.edit(ws, "remove", p5, "组合方法不是我们的方向")
    core.edit(ws, "add", p4, "虽然符合度低，但是我们的直接基线")
    doc = core.build(ws)
    assert next(x for x in doc["papers"] if x["pid"] == p5)["state"] == "removed" and any(x["pid"] == p4 and x["by"] == "researcher" for x in doc["papers"])
    assert sum(1 for d in Memory(ws).decisions() if d["question"].startswith("核心论文")) == 2
    assert core.summary(ws)["papers"] == len(core.active(doc))


# ── C4 coverage ───────────────────────────────────────────────────────────
def test_capture_recapture_estimate():
    from research_core.survey.coverage import chapman, estimate
    rows = [{"key": "k%d" % i, "found_by": (["q:a"] if i < 20 else []) + (["refs of x"] if 10 <= i < 25 else [])} for i in range(25)]
    est = estimate(rows, lambda r: True, "测试")
    assert est["estimable"] and est["n1"] == 20 and est["n2"] == 15 and est["overlap"] == 10 and est["found"] == 25
    assert abs(est["total"] - chapman(20, 15, 10)["total"]) < 1e-9 and 4 <= est["missed"] <= 5 and est["missed_low"] <= est["missed"] <= est["missed_high"]
    assert "独立" in est["text"] and est["assumptions"] and est["pairs"][0]["routes"] == ["keywords", "references"]
    one = estimate([{"key": "a", "found_by": ["q:a"]}], lambda r: True, "测试")
    assert not one["estimable"] and "无法" in one["text"]


def test_prefilter_audit_and_semantic_rescue(ws):
    from research_core.schemas import Requirement
    from research_core.survey.common import CandidateStore
    from research_core.survey.screen import run_screen

    ws.put(Requirement(kind="hard", text="attention kernels", applies_to="paper"))
    ws.write_json("brief/query_plan.json", {"facets": [{"name": "m", "queries": ["attention kernel"]}]})
    st = CandidateStore(ws)
    for i, (title, ok) in enumerate([("Fast attention kernel A", True), ("Fast attention kernel B", True), ("Sparse attention kernel C", False),
                                     ("Tiled attention kernel D", False), ("Image segmentation E", False), ("Graph coloring F", False)]):
        row, _ = st.add({"title": title, "abstract": "", "doi": "10.1000/x%d" % i}, "q:attention kernel", 1)
        row["prefilter"] = {"pass": ok, "score": 1.0 if ok else 0.0}
    st.save()

    def handler(role, msgs, prompt_id):
        assert prompt_id == "screen_l1@1"
        out = []
        for block in msgs[-1]["content"].split("\n\n"):
            key, title = re.search(r"\[key\] (\S+)", block).group(1), re.search(r"\[title\] (.+)", block).group(1)
            rq = re.findall(r"(RQ-\d+)", msgs[0]["content"])[0]
            out.append({"key": key, "judgements": [{"rq": rq, "verdict": "yes", "quote": "attention kernel"} if "attention" in title
                                                   else {"rq": rq, "verdict": "no", "quote": ""}]})
        return {"papers": out}

    res = asyncio.run(run_screen(ctx_for(ws, handler, "screen"), {"audit": 4, "include": 5}))
    rep = ws.read_json("corpus/screening_report.json")["prefilter_audit"]
    assert rep["failed"] == 4 and rep["sampled"] == 4 and rep["would_include"] == 2 and rep["estimated_missed"] == 2 and "抽检" in res["summary"]
    assert len(ws.read_json("corpus/pending_manual.json")["items"]) == 2
    proto = ws.read_json("report/protocol.json")
    assert proto["prefilter_audit"]["would_include"] == 2 and isinstance(proto["missing_estimate"], dict)
    assert "初筛召回抽检" in ws.read_text("report/protocol.md")

    # with an embedding model, dropped candidates close to the facet queries pass (lexical or semantic)
    class EmbedLLM(FakeLLM):
        async def embed(self, texts):
            return [[1.0, 0.0] if "attention" in t.lower() else [0.0, 1.0] for t in texts]
    ctx = PipelineContext(ws=ws, llm=EmbedLLM(handler), pid="PL-Tscreen2", kind="screen")
    asyncio.run(run_screen(ctx, {"audit": 4, "include": 5}))
    rep = ws.read_json("corpus/screening_report.json")["prefilter_audit"]
    assert rep["semantic_rescued"] == 2 and rep["remaining"] == 2 and rep["would_include"] == 0
    rows = {r["title"]: r for r in ws.read_jsonl("corpus/screening.jsonl")}
    assert rows["Sparse attention kernel C"]["decision"] == "include"


# ── C5 relation-graph gaps ────────────────────────────────────────────────
def test_relation_gaps_feed_idea_context(ws):
    from research_core.idea.context import evidenced_gaps
    from research_core.research_map import build_map
    from research_core.schemas import Relation
    from research_core.survey.relations import relation_gaps
    p1, p2, p3, p4, p5 = small_graph(ws)
    p6 = ws.put(Source(title="Six: Another branch-B method", year=2023)).id
    ws.put(Relation(src=p6, dst=p1, kind="compares", quote="q", evidence=["EV-0099"], status="verified"))
    fams = [{"name": "A", "papers": [p1, p2]}, {"name": "B", "papers": [p3, p4, p6]}, {"name": "C", "papers": [p5]}]
    build_lineage(ws, [p1, p2, p3, p4, p5, p6], fams)
    gaps = relation_gaps(ws)
    kinds = {(g.kind, tuple(sorted(g.relations))) for g in gaps}
    assert any(k == "uncombined_complements" for k, _ in kinds)            # P4 (B) and P5 (C) both extend P3, never combined
    comp = [g for g in gaps if g.kind == "uncompared_methods"]
    assert len(comp) == 2 and all("Six" in g.description for g in comp)   # P3 / P4 and P6 compare with P1, not with each other
    assert all(g.origin == "relations" and len(g.evidence) == 2 and "未见" in g.description for g in gaps)
    stored = ws.put_many(gaps)
    assert {g.id for g in stored} <= {g.id for g in evidenced_gaps(ws)}
    assert ws.index.neighbors(stored[0].id, "suggests", direction="in")
    m = build_map(ws)
    assert all(n["origin"] == "relations" and n["relations"] for n in m["nodes"]["gaps"])
