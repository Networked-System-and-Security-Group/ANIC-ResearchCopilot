import asyncio

from pdfgen import make_paper

from research_core.entities import EntityRegistry
from research_core.evidence import evidence_from_cell, evidence_from_passage
from research_core.parse import import_pdf, parse_paper
from research_core.schemas import Anchor, Evidence, Metric
from research_core.verify import parse_marked_text, render_markdown, verify_sentences
from research_core.verify.comparable import check_comparison
from research_core.verify.entail import Verdict
from research_core.verify.guards import apply_fixes, fix_items, guard_report
from research_core.verify.locate import locate_quote
from research_core.verify.numbers import NumberSet, fact_numbers
from research_core.verify.strength import allowed_strength, downgrade, wording_strength


def setup(ws, tmp_path):
    src = import_pdf(ws, make_paper(tmp_path / "p.pdf"), meta={"authors": ["A. Author", "B. Author"], "year": 2024, "venue": "ICML"})
    parse_paper(ws, src.id)
    t = ws.query("table", pid=src.id)[0]
    EntityRegistry(ws).from_table(t, ws.get(src.id).title)
    row = {c.value: c.row for c in t.cells if c.col == 1 and c.value is not None}
    ours = evidence_from_cell(ws, t.id, row[78.4], 1)
    lin = evidence_from_cell(ws, t.id, row[74.1], 1)
    p = next(p for p in ws.query("passage", pid=src.id) if "Linformer reports" in p.text)
    txt = evidence_from_passage(ws, p.id, "Prior work such as Linformer reports 74.1% accuracy on ImageNet", subject="cited_work")
    return src, ours, lin, txt


def test_locate_and_numbers():
    pages = ["We present FastAttn, an IO-aware attention kernel that reaches 78.4% top-1 accuracy.", "Second page text here."]
    assert locate_quote("FastAttn, an IO‐aware attention   kernel", pages).mode == "exact"
    assert locate_quote("an IO-aware attention kernel that reaches 78.4% top-1 accuracy!", pages).ok
    assert not locate_quote("a completely different sentence that is not there at all", pages).ok
    ns = NumberSet({"78.4", "0.473"})
    assert "78" in ns and "47.3" in ns and "79" not in ns
    assert fact_numbers("Table 2 shows 78.4 on Top-1 [[EV-0001]]") == ["78.4"]


def test_strength():
    assert wording_strength("该结果证实了方法有效") == "establish"
    assert wording_strength("This may help") == "suggest"
    assert allowed_strength(1) == "show" and allowed_strength(2) == "establish" and allowed_strength(1, any_abstract_only=True) == "suggest"
    assert "证实" not in downgrade("实验证实了 A 优于 B", "show")
    assert downgrade("A proves B", "suggest").startswith("A suggests")


def test_verify_pipeline(ws, tmp_path):
    src, ours, lin, txt = setup(ws, tmp_path)
    text = (
        "FastAttn 在 ImageNet 上达到 78.4%% 的准确率[[%s]]。"
        "FastAttn 达到 80.1%% 的准确率[[%s]]。"
        "本文方法达到 74.1%% 的准确率[[%s]]。"
        "实验证实 FastAttn 有效[[%s]]。"
        "FastAttn 优于 Linformer（78.4 对 74.1）[[%s, %s]]。"
        "FastAttn 优于 Linformer 的 74.1%%[[%s, %s]]。"
        "该方法很快[[EV-9999]]。"
        "它在所有基准上都是最好的 99.9 分。"
        "注意力机制通常是平方复杂度[[MK]]。"
    ) % (ours.id, ours.id, lin.id, ours.id, ours.id, lin.id, ours.id, txt.id)
    sents = parse_marked_text(text)
    assert len(sents) == 9 and sents[4].evidence == [ours.id, lin.id] and sents[8].model_knowledge

    async def fake_entail(claim, quotes):
        return Verdict(verdict="supported")

    rep = asyncio.run(verify_sentences(ws, sents, tier="verified", entail_fn=fake_entail))
    st = [r["status"] for r in rep["results"]]
    assert st[0] == "verified" and rep["results"][0]["checks"]["entail"] == "supported"
    assert st[1] == "unsupported" and any(p.startswith("unverified_numbers") for p in rep["results"][1]["problems"])
    assert "subject_mismatch" in rep["results"][2]["problems"]
    assert "strength_over" in rep["results"][3]["problems"] and "证实" not in rep["results"][3]["fix"]
    assert st[4] == "verified", rep["results"][4]
    assert "incomparable" in rep["results"][5]["problems"]
    assert any(p.startswith("nonexistent") for p in rep["results"][6]["problems"]) and st[6] == "unsupported"
    assert rep["results"][7]["problems"] == ["no_evidence"]
    assert st[8] == "model_knowledge"
    assert rep["summary"]["unsupported"] == [1, 2, 5, 6, 7]
    assert ws.get(ours.id).verify.locate == "cell"
    items = fix_items(rep["results"])
    assert {i["index"] for i in items} >= {1, 2, 3, 5, 6, 7}
    fixed, log = asyncio.run(apply_fixes(sents, rep["results"]))
    assert len(fixed) == 4 and any(l["action"] == "downgrade" for l in log)
    assert not guard_report(rep["results"])["passed"]


def test_render(ws, tmp_path):
    src, ours, lin, txt = setup(ws, tmp_path)
    m = ws.put(Metric(run="RUN-0001", experiment="X-0001", name="acc", value=0.912, split="test"))
    ws.put(Metric(run="RUN-0002", experiment="X-0001", name="acc", value=0.918, split="test"))
    sents = parse_marked_text("FastAttn 达到 78.4%%[[%s]]。Linformer 为 74.1%%[[%s]]。复现准确率为 {{%s}}，均值 {{mean(M:acc, exp=X-0001, split=test)}}。" % (ours.id, txt.id, m.id))
    out = render_markdown(ws, [{"heading": "结果", "sentences": sents}])
    md = out["markdown"]
    assert "78.4%[1]。" in md and "0.912" in md and "0.915" in md
    assert out["references"][0]["line"].startswith("[1] A. Author, B. Author. FastAttn") and "ICML. 2024" in out["references"][0]["line"]
    assert out["evidence_map"][0]["anchors"][0]["kind"] == "table_cell"
    out2 = render_markdown(ws, [{"sentences": parse_marked_text("X[[EV-4242]]。")}])
    assert out2["unknown_ids"] == ["EV-4242"]


def test_comparison_needs_keys(ws):
    a = Evidence(pid="P-1", quote="a", numbers=[{"value": 1, "dataset": "EN-1", "metric": "EN-2"}])
    b = Evidence(pid="P-2", quote="b", numbers=[{"value": 2, "dataset": "EN-3", "metric": "EN-2"}])
    ok, diffs = check_comparison("A outperforms B", [a, b])
    assert not ok and "dataset" in diffs
    assert check_comparison("A is described", [a, b])[0]
