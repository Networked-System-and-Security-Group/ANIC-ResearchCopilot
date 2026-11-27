"""S3: research question card, the mentor stage graph, confirmation through a decision card, and the handoff to Deep Research."""
from __future__ import annotations

import pytest

from research_core.gates import run_gate
from research_core.memory import Memory
from research_core.overview import build
from research_core.qcard import check, latest, to_requirements, update
from research_core.resilience import RCError
from research_core.runtime import RunManager
from research_core.schemas import Source


def test_card_update_check_and_history(ws):
    c = update(ws, object="长序列注意力", question="能否在不损失精度的前提下降低显存", note="第一轮")
    assert c.id.startswith("Q-") and c.status == "draft" and not check(c)["complete"] and "nearest" in check(c)["missing"]
    with pytest.raises(RCError):
        update(ws, c.id, nearest=[{"ref": "P-9999", "difference": "x"}])
    p = ws.put(Source(title="FlashAttention", year=2022))
    c = update(ws, c.id, scope="2020 年后、GPU 训练", criteria="同等精度下显存降低 30%",
               nearest=[{"ref": p.id, "title": "FlashAttention", "difference": "它优化 IO，我们关注显存上界"}], note="补齐")
    assert check(c)["complete"] and len(c.history) == 2 and latest(ws).id == c.id
    assert Memory(ws).summary()["direction"][-1]["note"] == "补齐"
    ov = build(ws)
    assert ov["qcard"]["complete"] and ov["qcard"]["id"] == c.id and ov["loop"][0]["metrics"]["qcards"] == 1


def test_mentor_graph_confirms_card_and_feeds_research(ws, monkeypatch):
    p = ws.put(Source(title="FlashAttention", year=2022))
    c = update(ws, object="长序列注意力", question="能否降低显存", scope="2020 年后", criteria="显存降低 30%",
               nearest=[{"ref": p.id, "title": "FlashAttention", "difference": "关注显存上界"}])
    assert run_gate("qcard_complete", ws, {}, {"qcard": c.id})["ok"]
    rm = RunManager(ws)
    rm.start("chat", graph="chat-mentor", policy="standard", depth="quick")
    for sid in ("M1-clarify", "M2-literature"):
        assert rm.submit(sid, {"qcard": c.id})["status"] in ("passed", "passed_with_issues")
    res = rm.submit("M3-card", {"qcard": c.id}, proposal={"suggestion": "按此问题卡进入深度调研", "reason": "四项与最相近工作齐全",
                                                         "alternatives": ["继续收窄范围"]})
    assert res["status"] == "checkpoint" and c.id in res["checkpoint"]["refs"]
    rm.resolve(res["checkpoint"]["id"], "approve", reason="可以")
    assert ws.get(c.id).status == "confirmed"
    rows = to_requirements(ws, c.id)
    assert {r.kind for r in rows} == {"focus", "hard", "soft"} and all(r.user_quote for r in rows)
    assert any(r.applies_to == "paper" and r.text.startswith("范围") for r in rows)
    # revising a confirmed card puts it back to draft
    assert update(ws, c.id, scope="2021 年后").status == "draft"
