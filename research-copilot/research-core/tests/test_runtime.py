import json
import pytest

from research_core.gates import GATES
from research_core.resilience import RCError
from research_core.runtime import GRAPH_DIR, RunManager, load_graph
from research_core.schemas import Requirement


def test_all_graphs_load_and_gates_exist():
    for p in GRAPH_DIR.glob("*.yaml"):
        g = load_graph(p.stem)
        for s in g.stages:
            for name in s.gates:
                assert name in GATES, (g.graph, s.id, name)
        for lvl, sid in g.anytime_levels.items():
            assert sid in [s.id for s in g.stages]
        assert abs(sum(g.shares.values()) - 1.0) < 0.05 or not g.shares


def test_start_does_not_silently_pause_another_mode(ws):
    import pytest
    rm = RunManager(ws)
    first = rm.start("research")["run_id"]
    with pytest.raises(Exception, match="already has running"):
        rm.start("idea")
    assert rm.load(first)["status"] == "running"
    rm.start("idea", replace_active=True)
    assert rm.load(first)["status"] == "paused"


def test_deep_research_run_flow(ws):
    rm = RunManager(ws)
    out = rm.start("research", inputs={"topic": "高效注意力"}, policy="standard")
    run = out["run_id"]
    assert out["card"]["active"][0]["id"] == "R0-brief"
    assert (ws.root / ".rc/runs" / run / "card.md").read_text(encoding="utf-8").startswith("## ResearchCopilot 运行状态")
    card = json.loads((ws.root / ".rc/runs" / run / "card.json").read_text(encoding="utf-8"))
    assert card["run_id"] == run and card["status"] == "running" and card["active"][0]["status"] == "active"
    assert ws.read_json(".rc/active_run.json")["run_id"] == run
    r = rm.submit("R0-brief", {"brief": "brief/brief.md"})
    assert r["status"] == "passed_with_issues" or r["status"] == "fix" or r["status"] == "checkpoint"
    # max_rounds=1: a failing gate still moves on (anytime), but the standard policy asks the user first
    assert r["status"] == "checkpoint" and r["checkpoint"]["stage"] == "R0-brief"
    with pytest.raises(RCError):
        rm.submit("R1-plan", {})
    cp = r["checkpoint"]["id"]
    res = rm.resolve(cp, "reject", note="需求不完整")
    assert rm.load(run)["stages"]["R0-brief"]["status"] == "active"
    ws.write_text("brief/brief.md", "# 简报\n研究问题：……\n范围：2020–2025 年，长序列注意力。\n纳入：提出新注意力算子的论文。\n排除：纯硬件论文。\n" + "说明。" * 20)
    ws.put(Requirement(kind="hard", text="覆盖 2020 年以后的工作", user_quote="只看 2020 年以后"))
    r = rm.submit("R0-brief", {"brief": "brief/brief.md"})
    assert r["status"] == "checkpoint" and all(g["ok"] for g in r["gates"])
    res = rm.resolve(r["checkpoint"]["id"], "edit", edits="排除综述类论文", remember=True)
    assert res["next"] == ["R1-plan"] and ws.prefs()["rules"][0]["text"] == "排除综述类论文"
    st = rm.load(run)
    assert st["stages"]["R0-brief"]["status"] == "passed"
    # gate failure with remaining rounds returns fixes
    r = rm.submit("R1-plan", {})
    assert r["status"] in ("fix", "passed_with_issues")
    p = rm.propose("skip", "想跳过")
    assert p["decision"] == "rejected"
    p = rm.propose("back_to", "需求要改", target="R0-brief")
    assert p["decision"] == "approved" and rm.load(run)["stages"]["R0-brief"]["status"] == "active"
    fin = rm.propose("finalize_now", "时间到")
    assert fin["decision"] == "approved" and "R8-review" in fin["finalize"]["missing"]
    assert rm.load(run)["status"] == "finalized" and rm.active_id() == ""
    assert rm.list_runs()[0]["run_id"] == run
    ledger = ws.read_jsonl(".rc/runs/%s/ledger.jsonl" % run)
    assert ledger[0]["event"] == "start" and any(l["event"] == "finalize" for l in ledger)


def test_chat_gate_and_handoff(ws):
    rm = RunManager(ws)
    run = rm.start("chat", policy="autonomous")["run_id"]
    r = rm.submit("C1-answer", {"answer": "..."})
    assert r["status"] == "fix" and "rc_answer" in r["fixes"][0]
    r = rm.submit("C1-answer", {"answer": "...", "verification": {"unsupported": []}})
    assert r["status"] == "blocked"
    with pytest.raises(RCError):
        rm.handoff("chat", "research", ["EV-9999"], "梳理近三年进展")
    ho = rm.handoff("chat", "research", [], "梳理近三年进展")
    assert ho.id == "HO-0001" and ws.read_json(".rc/pending_handoff.json")["to_mode"] == "research"
