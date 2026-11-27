import asyncio

from research_core.conflicts import claim_candidates, describe, detect_claims, detect_numeric, polarity
from research_core.llm import FakeLLM
from research_core.schemas import Anchor, Entity, Evidence, NumberRef, Source


def _ents(ws):
    m = ws.put(Entity(kind="method", canonical="Linformer"))
    d = ws.put(Entity(kind="dataset", canonical="ImageNet"))
    a = ws.put(Entity(kind="metric", canonical="Accuracy"))
    return m.id, d.id, a.id


def test_numeric_conflicts_and_causes(ws):
    m, d, a = _ents(ws)
    p1 = ws.put(Source(title="Linformer: self attention with linear complexity"))
    p2 = ws.put(Source(title="FastAttn: efficient attention"))
    p3 = ws.put(Source(title="Linformer: Self-Attention with Linear Complexity"))   # another version
    n = lambda v, **kw: NumberRef(value=v, method=m, dataset=d, metric=a, **kw)
    orig = ws.put(Evidence(pid=p1.id, quote="Linformer 74.1", numbers=[n(74.1)], subject="this_paper", anchor=Anchor(kind="table_cell", table="T-1-1")))
    repro = ws.put(Evidence(pid=p2.id, quote="Linformer 72.0", numbers=[n(72.0)], subject="baseline", anchor=Anchor(kind="table_cell", table="T-2-1")))
    same = ws.put(Evidence(pid=p2.id, quote="Linformer 74.15", numbers=[n(74.15)], subject="baseline", anchor=Anchor(kind="table_cell", table="T-2-2")))
    ver = ws.put(Evidence(pid=p3.id, quote="Linformer 73.0", numbers=[n(73.0)], subject="this_paper", anchor=Anchor(kind="table_cell", table="T-3-1")))
    found = detect_numeric(ws)
    causes = {tuple(sorted(c.pair)): c.cause for c in found}
    assert causes[tuple(sorted((orig.id, repro.id)))] == "measurement_diff"
    assert causes[tuple(sorted((orig.id, ver.id)))] == "version_diff"
    assert tuple(sorted((orig.id, same.id))) not in causes          # within tolerance
    assert detect_numeric(ws) == []                                  # no duplicates on re-run
    desc = describe(ws, found[0])
    assert desc["key"]["dataset"] == "ImageNet" and len(desc["sides"]) == 2 and desc["cause_label"]


def test_claim_conflicts_need_two_agreeing_judgements(ws):
    _ents(ws)
    p = ws.put(Source(title="X"))
    a = ws.put(Evidence(pid=p.id, quote="Linformer improves accuracy on long documents"))
    b = ws.put(Evidence(pid=p.id, quote="Linformer hurts accuracy on long documents"))
    c = ws.put(Evidence(pid=p.id, quote="Linformer degrades accuracy when sequences are short"))
    assert polarity("improves") == 1 and polarity("hurts") == -1
    assert claim_candidates([("a", "A improves", {"e"}), ("b", "A hurts", {"e"}), ("c", "B hurts", {"f"})]) == [(0, 1)]

    def judge(role, msgs, pid):
        txt = msgs[0]["content"]
        return {"relation": "contradict" if "long documents" in txt.split("论断乙")[1] and "long documents" in txt.split("论断乙")[0] else "compatible"}

    llm = FakeLLM(judge)
    found = asyncio.run(detect_claims(ws, llm))
    assert [sorted(f.pair) for f in found] == [sorted([a.id, b.id])]
    assert len(llm.calls) == 4   # two candidate pairs, each judged twice (swapped)
