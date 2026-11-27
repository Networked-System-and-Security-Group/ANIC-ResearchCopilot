import asyncio
import json
from pathlib import Path

from test_verify import setup

from research_core.answer import check_answer, load_answer, render_inline
from research_core.gates import run_gate
from research_core.triage import triage
from research_core.verify.entail import Verdict
from research_core.views import evidence_view


def test_render_inline_keeps_layout(ws, tmp_path):
    src, ours, lin, txt = setup(ws, tmp_path)
    text = "## 结果\n\n- FastAttn 达到 78.4%%[[%s]]。\n- Linformer 为 74.1%%[[%s, %s]]。\n\n注意力通常是平方复杂度[[MK]]。" % (ours.id, lin.id, txt.id)
    out = render_inline(ws, text)
    md = out["markdown"]
    assert md.startswith("## 结果\n\n- FastAttn 达到 78.4%[1]。\n- Linformer 为 74.1%[1]。")
    assert "[[" not in md and "平方复杂度。" in md
    assert "**参考文献**" in md and out["references"][0]["pid"] == src.id
    assert render_inline(ws, "x[[EV-9999]]。")["unknown_ids"] == ["EV-9999"]


def test_check_answer_grounded_and_record(ws, tmp_path):
    src, ours, lin, txt = setup(ws, tmp_path)
    text = ("FastAttn 在 ImageNet 上达到 78.4%% 的准确率[[%s]]。"
            "FastAttn 达到 80.1%% 的准确率[[%s]]。"
            "注意力机制通常是平方复杂度[[MK]]。") % (ours.id, ours.id)
    res = asyncio.run(check_answer(ws, text, tier="grounded", question="FastAttn 的准确率？"))
    assert res["answer_id"] == "ANS-0001" and Path(res["file"]).exists()
    assert [u["index"] for u in res["unsupported"]] == [1]
    assert res["needs_revision"] is False            # grounded never forces a revision
    assert "[1]" in res["markdown"] and "[[" not in res["markdown"]
    rec = load_answer(ws, "ANS-0001")
    assert [s["status"] for s in rec["sentences"]] == ["verified", "unsupported", "model_knowledge"]
    assert rec["sentences"][0]["refs"] == [1] and rec["sentences"][0]["evidence"] == [ours.id]
    assert rec["references"][0]["evidence"] == [ours.id]
    view = rec["evidence"][ours.id]
    assert view["kind"] == "table_cell" and view["title"] and view["table_window"]["col"] == 1
    assert Path(view["image"]).exists() and view["image_highlighted"] is True
    assert json.loads(Path(view["file"]).read_text())["id"] == ours.id
    assert ws.read_json(".rc/last_verify.json")["answer"] == "ANS-0001"
    # chat gate reads the answer record
    g = run_gate("answer_verified", ws, {}, {"answer_id": "ANS-0001"})
    assert not g["ok"] and "未获支持" in g["message"]


def test_check_answer_verified_asks_one_revision(ws, tmp_path):
    src, ours, lin, txt = setup(ws, tmp_path)
    text = ("FastAttn 达到 78.4%% 的准确率[[%s]]。"
            "Linformer 报告 74.1%% 的准确率[[%s]]。") % (ours.id, txt.id)

    async def entail(claim, quotes, **kw):
        return Verdict(verdict="unsupported" if "Linformer" in claim else "supported")

    res = asyncio.run(check_answer(ws, text, tier="verified", entail_fn=entail))
    assert res["needs_revision"] is True and "revision=1" in res["next"]
    res2 = asyncio.run(check_answer(ws, text, tier="verified", entail_fn=entail, revision=1))
    assert res2["needs_revision"] is False and res2["answer_id"] == "ANS-0002"
    good = asyncio.run(check_answer(ws, "FastAttn 达到 78.4%% 的准确率[[%s]]。" % ours.id, tier="verified", entail_fn=entail))
    assert good["needs_revision"] is False and good["summary"]["supported_ratio"] == 1.0
    assert run_gate("answer_verified", ws, {}, {"answer_id": good["answer_id"]})["ok"]


def test_quick_tier_marks_model_knowledge(ws):
    res = asyncio.run(check_answer(ws, "Transformer 使用自注意力。它由编码器和解码器组成。", tier="quick", views=False))
    rec = load_answer(ws, res["answer_id"])
    assert {s["status"] for s in rec["sentences"]} <= {"model_knowledge", "n/a"}
    assert res["unsupported"] == [] and "[1]" not in res["markdown"]


def test_semantic_failure_and_missing_judge_never_pass(ws, tmp_path):
    _, ours, _, _ = setup(ws, tmp_path)
    text = "FastAttn 达到 78.4%% 的准确率[[%s]]。" % ours.id

    async def fail(claim, quotes):
        raise RuntimeError("judge unavailable")

    for judge in (None, fail):
        result = asyncio.run(check_answer(ws, text, tier="verified", entail_fn=judge, views=False))
        assert result["verification"] == {"kind": "semantic", "status": "incomplete", "passed": False}
        assert result["summary"]["by_status"] == {"unverifiable": 1}
        assert not run_gate("answer_verified", ws, {}, {"answer_id": result["answer_id"]})["ok"]
        assert "78.4" not in result["markdown"]
        assert result["delivery"]["excluded_indices"] == [0]


def test_summary_cannot_replace_saved_answer(ws):
    result = run_gate("answer_verified", ws, {}, {"verification": {"unsupported": [], "passed": True}})
    assert not result["ok"] and result["blocking"]


def test_evidence_view_passage_and_missing_pdf(ws, tmp_path):
    src, ours, lin, txt = setup(ws, tmp_path)
    v = evidence_view(ws, txt.id)
    assert v["kind"] == "text_span" and v["page"] >= 1 and v["image_highlighted"] is True
    again = evidence_view(ws, txt.id)
    assert again["image"] == v["image"]                       # cached by revision
    s = ws.get(src.id)
    s.pdf_path = "missing.pdf"
    ws.put(s)
    v2 = evidence_view(ws, txt.id, refresh=True)
    assert v2.get("no_image") is True and "image" not in v2
    assert evidence_view(ws, "EV-9999") == {"id": "EV-9999", "missing": True}


def test_triage_routes(ws, tmp_path):
    t = triage(ws, "什么是注意力机制？")
    assert t["tier"] == "quick" and t["route"] == "model" and t["suggested_mode"] == "chat"
    t = triage(ws, "帮我系统梳理一下近三年高效注意力的研究进展")
    assert t["suggested_mode"] == "research" and "rc_handoff" in t["handoff_card"]["how"]
    assert triage(ws, "我想验证 FastAttn 在 CIFAR 上是否更好")["suggested_mode"] == "experiment"
    assert triage(ws, "这个方向还能做什么？")["suggested_mode"] == "idea"
    assert triage(ws, "这篇论文的表 2 结果是多少？")["route"] == "papers"
    setup(ws, tmp_path)
    t = triage(ws, "FastAttn 在 ImageNet 上的准确率是多少？请给出原文出处")
    assert t["tier"] == "verified" and t["route"] == "corpus" and t["corpus"]["passages"] > 0
    t = triage(ws, "FastAttn 使用的数据集上，后来哪些方法超过了它？差距是多少？")
    assert t["multihop"] and t["route"] == "reason"
    assert any("rc_answer" in s for s in t["steps"])
