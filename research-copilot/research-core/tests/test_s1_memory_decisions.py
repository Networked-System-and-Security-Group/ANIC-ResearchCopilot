"""S1: decision cards (structured checkpoints), topic memory, and the topic overview."""
from __future__ import annotations

import pytest

from research_core.memory import Memory
from research_core.overview import build, refresh
from research_core.resilience import RCError
from research_core.runtime import RunManager


def test_memory_record_revoke_review(ws):
    m = Memory(ws)
    d = m.record(question="是否纳入预印本", chosen="纳入", chosen_kind="suggestion", reason="领域进展快", refs=["P-0001"],
                 alternatives=["只纳入正式发表", {"option": "仅近两年预印本", "impact": "覆盖较少"}], mode="research")
    assert d["id"] == "DEC-0001" and d["alternatives"][0] == {"option": "只纳入正式发表", "impact": ""}
    assert m.flag_for_review(["P-0001"], "该论文被撤稿") == ["DEC-0001"]
    assert m.get("DEC-0001")["status"] == "needs_review"
    assert "需复议" in m.card_lines("research")[0]
    m.revoke("DEC-0001", "研究者撤回")
    assert m.decisions("active") == [] and m.summary()["counts"]["revoked"] == 1
    assert ws.read_json(".rc/memory/summary.json")["counts"]["decisions"] == 0
    with pytest.raises(RCError):
        m.record(question="", chosen="x")


def test_checkpoint_is_a_decision_card_and_goes_to_memory(ws):
    rm = RunManager(ws)
    rm.start("research", graph="deep-research", policy="standard", depth="quick")
    cp = rm.checkpoint("核心论文是否包含 Linformer？", proposal={"suggestion": "包含", "reason": "被 6 篇作为基线", "evidence": ["EV-0001"]},
                       nature=["direction", "bogus"])
    assert cp["nature"] == ["direction"] and not cp["complete"] and "rc_checkpoint_detail" in cp["next_actions"][0]
    cp = rm.checkpoint_detail(cp["id"], {"alternatives": [{"option": "不包含", "impact": "脉络少一个分支"}], "judge": ["是否属于本方向"]})
    assert cp["complete"] and cp["alternatives"][0]["impact"] == "脉络少一个分支"
    with pytest.raises(RCError):
        rm.resolve(cp["id"], "choose", choice="alternative:3")
    out = rm.resolve(cp["id"], "choose", choice="alternative:1", reason="与本课题无关",
                     disagreement="它是普遍基线，排除后对比会缺一列（EV-0001）")
    dec = out["decision"]
    assert dec["chosen_kind"] == "alternative" and dec["chosen"] == "不包含" and dec["disagreement"].startswith("它是普遍基线")
    assert dec["refs"] == ["EV-0001"] and out["checkpoint"]["status"] == "approve" and out["checkpoint"]["decision_id"] == dec["id"]
    card = rm.card()
    assert card["decisions"] and "不包含" in card["decisions"][0]
    assert "研究者此前的决定" in rm.card_text(rm.load())


def test_stage_checkpoint_takes_the_proposal(ws, monkeypatch):
    rm = RunManager(ws)
    rm.start("research", graph="deep-research", policy="standard", depth="quick")
    stage = rm.graph_of(rm.load()).stages[0].id
    monkeypatch.setattr("research_core.runtime.run_gate", lambda *a, **k: {"ok": True, "message": "ok", "fixes": [], "blocking": False})
    res = rm.submit(stage, {"brief": "brief/brief.md"}, proposal={"suggestion": "按此简报开始", "reason": "需求均有原话",
                                                                   "alternatives": ["先补充排除条件"]})
    assert res["status"] == "checkpoint" and res["checkpoint"]["complete"] and res["checkpoint"]["nature"] == ["direction"]
    ov = build(ws)
    assert ov["pending_decisions"][0]["suggestion"] == "按此简报开始"
    rm.resolve(res["checkpoint"]["id"], "approve", reason="同意")
    assert Memory(ws).decisions()[0]["chosen_kind"] == "suggestion"


def test_overview_written(ws):
    ov = refresh(ws, force=True)
    assert ov is not None and [n["id"] for n in ov["loop"]] == ["question", "research", "idea", "experiment", "feedback"]
    assert ov["build"]["version"] and ws.read_json(".rc/overview.json")["topic"] == ov["topic"]
    assert refresh(ws) is None  # throttled
