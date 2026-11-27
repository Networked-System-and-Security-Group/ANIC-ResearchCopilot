from pdfgen import make_paper

from research_core.parse import import_pdf, parse_paper
from research_core.parse.numbers import parse_number


def test_parse_number():
    assert parse_number("78.4") == (78.4, "")
    assert parse_number("75.3±0.2") == (75.3, "")
    assert parse_number("12.5%") == (12.5, "%")
    assert parse_number("3.2x") == (3.2, "x")
    assert parse_number("1,234") == (1234.0, "")
    assert parse_number("1.2e-3")[0] == 0.0012
    assert parse_number("Linformer") == (None, "")


def test_import_and_parse(ws, tmp_path):
    pdf = make_paper(tmp_path / "fastattn.pdf")
    src = import_pdf(ws, pdf)
    assert import_pdf(ws, pdf).id == src.id  # dedup by sha256
    rep = parse_paper(ws, src.id)
    assert rep["passages"] >= 3 and rep["pages"] >= 1
    src = ws.get(src.id)
    assert src.access == "fulltext" and "FastAttn" in src.title and "IO-aware" in src.abstract
    # table with header, numbers and bold best value
    tables = ws.query("table", pid=src.id)
    assert tables, rep
    t = tables[0]
    assert "Table 1" in t.caption and t.n_cols == 3 and t.reliable
    ours = next(c for c in t.cells if c.col == 1 and c.value == 78.4)
    assert t.row_header(ours.row).startswith("FastAttn") and ours.bold
    assert next(c for c in t.cells if c.text.startswith("75.3")).value == 75.3
    # figure with caption, mention and rendered asset
    figs = ws.query("figure", pid=src.id)
    assert figs and figs[0].label == "Figure 1"
    assert any("As shown in Figure 1" in m for m in figs[0].mentions)
    assert figs[0].image_path and (ws.root / figs[0].image_path).exists()
    # formula with number and mention
    eqs = ws.query("formula", pid=src.id)
    assert eqs and eqs[0].number == "1" and any("Eq. (1)" in m for m in eqs[0].mentions)
    # references are not passages; passages keep page + span into pages.jsonl
    passages = ws.query("passage", pid=src.id)
    assert not any("Self-attention with linear complexity" in p.text for p in passages)
    pages = ws.read_jsonl("corpus/papers/%s/pages.jsonl" % src.id)
    p0 = passages[0]
    assert pages[p0.page - 1]["text"][p0.span[0]:p0.span[1]] == p0.text
    assert (ws.root / ("corpus/papers/%s/parse_report.json" % src.id)).exists()
    # searchable: table rows and captions are indexed
    hits = [h for h, _ in ws.index.search("Performer accuracy")]
    assert t.id in hits
