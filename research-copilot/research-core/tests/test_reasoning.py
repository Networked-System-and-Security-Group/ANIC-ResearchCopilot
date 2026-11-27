import asyncio
import re

from pdfgen import HTML_B, ROWS_B, make_paper

from research_core.entities import EntityRegistry
from research_core.llm import FakeLLM
from research_core.parse import import_pdf, parse_paper
from research_core.reasoning import ChainEngine, Decomposition, HopPlan, is_multihop, validate_plan


def corpus(ws, tmp_path):
    a = import_pdf(ws, make_paper(tmp_path / "a.pdf"))
    b = import_pdf(ws, make_paper(tmp_path / "b.pdf", html=HTML_B, rows=ROWS_B))
    for s in (a, b):
        parse_paper(ws, s.id)
        for t in ws.query("table", pid=s.id):
            EntityRegistry(ws).from_table(t, ws.get(s.id).title)
    return a, b


def handler(role, msgs, pid):
    txt = msgs[-1]["content"]
    if pid == "decompose@1":
        return {"multi_hop": True, "hops": [
            {"id": "h1", "subq": "FastAttn 的主实验数据集和指标是什么？FastAttn ours ImageNet accuracy", "expects": "entity"},
            {"id": "h2", "subq": "哪些方法在 {h1.dataset} 上报告了 {h1.metric}？", "depends_on": ["h1"], "expects": "evidence_set"},
            {"id": "h3", "subq": "比较 h2 的结果与 FastAttn", "depends_on": ["h1", "h2"], "op": "compare"}]}
    if pid == "hop_answer@1":
        sub = txt.split("子问题：")[1].split("\n")[0]
        target = "FastAttn (ours)" if "主实验" in sub else "TurboAttn (ours)"
        for m in re.finditer(r"\[(S\d+)\] \(table [^\n]*\n(?:(?!\[S\d+\])[^\n]*\n)*?r(\d+): c0=%s" % re.escape(target), txt):
            ev = [{"source": m.group(1), "row": int(m.group(2)), "col": 1}]
            if "主实验" in sub:
                return {"answer": "ImageNet / Accuracy", "evidence": ev, "bridge": {"dataset": "ImageNet", "metric": "Accuracy"}}
            return {"answer": "TurboAttn 80.2", "evidence": ev, "bridge": {"methods": "TurboAttn"}}
        return {"answer": "", "evidence": []}
    if pid == "chain_conclude@1":
        ids = re.findall(r"EV-\d+", txt)
        return {"text": "TurboAttn 在 ImageNet 上报告 80.2%% 的准确率，高于 FastAttn 的 78.4%%[[%s]]。" % ", ".join(dict.fromkeys(ids))}
    raise AssertionError(pid)


def test_validate_plan():
    bad = Decomposition(hops=[HopPlan(id="h1", subq="x {h2.dataset}"), HopPlan(id="h2", subq="y", depends_on=["h3"])])
    errs = validate_plan(bad, 4)
    assert any("slot" in e for e in errs) and any("not an earlier hop" in e for e in errs)
    assert is_multihop("FastAttn 主实验数据集上，后来哪些工作超过了它？差距多大？")
    assert not is_multihop("什么是注意力机制？")


def test_chain_end_to_end(ws, tmp_path):
    a, b = corpus(ws, tmp_path)
    llm = FakeLLM(handler)
    chain = asyncio.run(ChainEngine(ws, llm).run("FastAttn 在其主实验数据集上的结果，后来被哪些工作超过？差距多大？"))
    st = {h.id: h.status for h in chain.hops}
    assert st == {"h1": "verified", "h2": "verified", "h3": "verified"}, [(h.id, h.status, h.answer, h.repair) for h in chain.hops]
    h1, h2, h3 = chain.hops
    assert h1.bridge_out["dataset"] == "ImageNet" and h1.bridge_out.get("dataset_id")
    assert "ImageNet" in h2.subq and ws.get(h2.evidence[0]).pid == b.id
    assert h3.comparable and "+1.8" in h3.answer
    assert chain.conclusion["claims"] and chain.conclusion["broken_hops"] == []
    assert chain.conclusion["verification"]["by_status"].get("verified") == 1
    assert ws.get(chain.id).type == "chain"


def test_broken_link_is_marked_not_filled(ws, tmp_path):
    corpus(ws, tmp_path)

    def h(role, msgs, pid):
        if pid == "hop_answer@1":
            return {"answer": "", "evidence": []}
        return handler(role, msgs, pid)

    chain = asyncio.run(ChainEngine(ws, FakeLLM(h)).run("x 后来哪些工作超过了它？", force_multihop=True))
    assert chain.hops[0].status == "broken" and "graph_expand" in chain.hops[0].repair
    assert chain.conclusion["strength"] == "conjecture" and "h1" in chain.conclusion["broken_hops"]
