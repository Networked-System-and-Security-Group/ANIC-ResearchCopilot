import asyncio

from pdfgen import make_paper

from research_core.entities import EntityRegistry, norm_key
from research_core.evidence import evidence_from_cell, evidence_from_passage
from research_core.llm import FakeLLM
from research_core.parse import import_pdf, parse_paper
from research_core.retrieval import Retriever, rrf


def _paper(ws, tmp_path):
    src = import_pdf(ws, make_paper(tmp_path / "p.pdf"))
    parse_paper(ws, src.id)
    return src


def test_norm_key_and_registry(ws):
    assert norm_key("ImageNet-1K") == norm_key("imagenet 1k")
    assert norm_key("Top-1 Acc") == norm_key("top1 accuracy")
    reg = EntityRegistry(ws)
    a = reg.resolve("ImageNet-1K", "dataset", "T-0001-1")
    b = reg.resolve("imagenet 1k", "dataset", "T-0002-1")
    assert a.id == b.id and "imagenet 1k" in b.aliases and len(b.occurrences) == 2
    c = reg.resolve("ILSVRC-2012", "dataset")
    merged = reg.merge([a.id, c.id], canonical="ImageNet-1K", reason="same benchmark")
    assert "ILSVRC-2012" in merged.aliases and ws.get(c.id) is None
    m = reg.resolve("Accuracy", "metric")
    import pytest
    from research_core.resilience import RCError
    with pytest.raises(RCError):
        reg.merge([merged.id, m.id])
    new = reg.split(merged.id, ["ILSVRC-2012"])
    assert new.canonical == "ILSVRC-2012"


def test_cell_evidence_and_subject(ws, tmp_path):
    src = _paper(ws, tmp_path)
    t = ws.query("table", pid=src.id)[0]
    reg = EntityRegistry(ws)
    found = reg.from_table(t, src.title)
    assert found["method"] and found["metric"] and found["dataset"]
    ours_row = next(c.row for c in t.cells if c.col == 1 and c.value == 78.4)
    ev = evidence_from_cell(ws, t.id, ours_row, 1)
    assert ev.anchor.kind == "table_cell" and ev.subject == "this_paper" and ev.numbers[0].value == 78.4
    assert ws.get(ev.numbers[0].dataset).canonical == "ImageNet"
    base_row = next(c.row for c in t.cells if c.col == 1 and c.value == 74.1)
    assert evidence_from_cell(ws, t.id, base_row, 1).subject == "baseline"
    p = next(p for p in ws.query("passage", pid=src.id) if "Linformer reports" in p.text)
    ev2 = evidence_from_passage(ws, p.id, "Prior work such as Linformer reports 74.1% accuracy on ImageNet")
    assert ev2.anchor.span and ev2.numbers[0].value == 74.1


def test_search_hybrid_and_graph(ws, tmp_path):
    src = _paper(ws, tmp_path)
    t = ws.query("table", pid=src.id)[0]
    EntityRegistry(ws).from_table(t, src.title)
    r = Retriever(ws)
    hits = r.search("Performer accuracy ImageNet", k=5)
    assert hits and any(h.id == t.id and h.rows for h in hits)
    assert "Performer" in next(h for h in hits if h.id == t.id).snippet
    # alias expansion: an alias registered for a dataset brings back the table
    reg = EntityRegistry(ws)
    ds = reg.find("ImageNet")
    reg.ws.put(ds.model_copy(update={"aliases": ds.aliases + ["ILSVRC"]}))
    assert "ImageNet" in r.expand_query("results on ILSVRC")
    # graph expansion from a passage reaches the paper's table
    p = ws.query("passage", pid=src.id)[0]
    reach = r.graph_expand([p.id], hops=2)
    assert t.id in reach
    assert src.id in r.papers_with_entity(ds.id)


def test_vector_fusion(ws, tmp_path):
    src = _paper(ws, tmp_path)

    class Emb(FakeLLM):
        async def embed(self, texts):
            return [[1.0, 0.0] if ("tiling" in x.lower() or "split" in x.lower()) else [0.0, 1.0] for x in texts]

    llm = Emb(lambda *a: "")
    r = Retriever(ws, llm)
    hits = r.search("how does the kernel split work", k=3)
    assert any("tiling" in h.snippet.lower() for h in hits)
    assert rrf([["a", "b"], ["b", "c"]])["b"] > rrf([["a", "b"], ["b", "c"]])["a"]
