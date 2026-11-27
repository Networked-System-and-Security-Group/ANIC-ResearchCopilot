"""Chat mentor flow (diagnosis 2026-11-17): clarifying questions are not checked as facts, dialog stages wait
for the researcher instead of looking busy, gates check the card, placeholders stay open points, and the
trace shows a turn's work."""
from __future__ import annotations

import asyncio

from research_core.answer import check_answer, load_answer
from research_core.gates import run_gate
from research_core.qcard import check, update
from research_core.runtime import RunManager
from research_core.schemas import Source
from research_core.trace import Trace
from research_core.verify.contract import parse_marked_text

CLARIFY = """我先按你说的 agent 是 **LLM 驱动、能够调用分析工具的 agent** 来理解；如果不是，你可以纠正我。我们先明确两个问题，再讨论具体方案：

1. **你想定位什么系统的故障，有什么数据？** 比如微服务、Kubernetes 集群、数据库；你已经有线上 Metrics 或公开数据集，还是准备从选数据开始？
2. **你希望最终输出到哪一层？** 是“哪个服务或节点出了问题”，还是“哪些指标最能指向故障”，或者进一步解释“CPU 争用、内存泄漏、下游阻塞等具体原因”？如果已有目标故障案例，直接描述一个也可以。

你可以简单回答：“我做的是 ___ 系统，目前有/没有 ___ 数据，希望定位到 ___。”
"""


def test_clarifying_questions_are_not_factual(ws):
    sents = parse_marked_text(CLARIFY)
    assert not [s for s in sents if s.kind == "claim"]
    assert sum(1 for s in sents if s.kind == "question") >= 4
    texts = [s.text for s in sents]
    assert "你想定位什么系统的故障，有什么数据？" in texts  # list ordinal and emphasis are layout, not text
    assert not any(t.startswith(("1.", "2.", "**")) or t in ("”", "**") for t in texts)
    res = asyncio.run(check_answer(ws, CLARIFY, tier="grounded", question="基于智能体的指标故障定位"))
    assert res["summary"]["factual"] == 0 and res["unsupported"] == [] and "不必调用 rc_answer" in res["next"]


def test_list_items_keep_real_claims(ws):
    text = "1. 首先看背景\n2. FastAttn 在 ImageNet 上达到 78.4%\n- 你的数据集是哪一个？"
    sents = parse_marked_text(text)
    assert [s.kind for s in sents] == ["transition", "claim", "question"]
    res = asyncio.run(check_answer(ws, text, tier="grounded"))
    by = {r["text"]: r["status"] for r in load_answer(ws, res["answer_id"])["sentences"]}
    assert by["首先看背景"] == "n/a" and by["你的数据集是哪一个？"] == "n/a" and by["FastAttn 在 ImageNet 上达到 78.4%"] == "unsupported"
    # a question carrying evidence marks is a claim and is checked
    assert parse_marked_text("X 已经做过 Y，区别在哪里？[[EV-0001]]")[0].kind == "claim"


def test_placeholders_stay_open_points(ws):
    c = update(ws, object="基于 agent 的 Metrics 故障定位", question="希望开展基于 agent 的 Metrics 故障定位研究，具体问题待澄清")
    assert c.object and c.question == ""
    assert any(p.startswith("问题：") and "待澄清" in p for p in c.open_points)
    assert "question" in check(c)["missing"]
    # a card stored before this check: the placeholder still counts as missing
    c.question = "范围待定"
    assert "question" in check(c)["missing"]


def test_mentor_gates_check_the_card(ws):
    assert run_gate("qcard_core", ws, {}, {})["blocking"]
    c = update(ws, object="微服务 Metrics")
    r = run_gate("qcard_core", ws, {}, {"qcard": c.id})
    assert not r["ok"] and r["blocking"] and "问题" in r["message"]
    update(ws, c.id, question="能否用 LLM agent 从 Metrics 定位到故障服务")
    assert run_gate("qcard_core", ws, {}, {"qcard": c.id})["ok"]
    r = run_gate("qcard_nearest", ws, {}, {"qcard": c.id})
    assert not r["ok"] and r["blocking"]
    p = ws.put(Source(title="RCAgent", year=2023))
    update(ws, c.id, nearest=[{"ref": p.id, "title": "RCAgent", "difference": "它用日志，我们只用 Metrics"}])
    assert run_gate("qcard_nearest", ws, {}, {"qcard": c.id})["ok"]


def test_dialog_stage_waits_for_reply_and_records_turn_work(ws):
    rm = RunManager(ws)
    run = rm.start("chat", graph="chat-mentor", policy="standard", depth="quick")
    rid = run["run_id"]
    card = rm.card()
    a = card["active"][0]
    assert card["waiting"] == "reply" and a["type"] == "dialog" and a["ready"] is False and a["updates"] == 0
    assert "rc_qcard_update" in a["next_action"] and "rc_answer" in a["next_action"]
    assert "对话" in rm.card_text(rm.load()) and "第 1/6 轮" not in rm.card_text(rm.load())

    from research_core.mcp.corpus_server import rc_qcard_update
    out = rc_qcard_update(workspace=str(ws.root), object="微服务 Metrics", question="具体问题待澄清")
    assert out["moved_to_open_points"] == ["问题"] and out["stage"]["ready"] is False
    card = rm.card()
    assert card["active"][0]["updates"] == 1 and card["waiting"] == "reply"
    steps = Trace.for_run(ws.root, rid).read()
    tool = [s for s in steps if s["kind"] == "tool" and s["name"] == "rc_qcard_update"]
    assert tool and tool[-1]["stage"] == "M1-clarify" and "研究对象" in tool[-1]["summary"]

    # an answer check during the run is a trace step too
    asyncio.run(check_answer(ws, CLARIFY, tier="grounded", run_id=rid))
    assert any(s["name"] == "rc_answer" and s["stage"] == "M1-clarify" for s in Trace.for_run(ws.root, rid).read())

    # submitting before the question is settled does not pass the stage
    res = rm.submit("M1-clarify", {"qcard": out["card"]["id"]})
    assert res["status"] in ("fix", "blocked") and rm.load()["stages"]["M1-clarify"]["status"] == "active"

    out = rc_qcard_update(workspace=str(ws.root), question="能否用 LLM agent 从 Metrics 定位到故障服务")
    assert out["stage"]["ready"] is True and "rc_stage_submit" in out["stage"]["next_action"]
    res = rm.submit("M1-clarify", {"qcard": out["card"]["id"]})
    assert res["status"] == "passed" and res["next"] == ["M2-literature"]
    card = rm.card()
    assert card["waiting"] == "reply" and card["active"][0]["id"] == "M2-literature" and card["active"][0]["ready"] is False
    # stage events in the trace name their stage
    ev = [s for s in Trace.for_run(ws.root, rid).read() if s["kind"] == "stage" and s["name"] == "passed"]
    assert ev and ev[-1]["stage"] == "M1-clarify"


def test_waiting_is_decision_at_checkpoint_and_empty_for_work_stages(ws):
    p = ws.put(Source(title="RCAgent", year=2023))
    c = update(ws, object="微服务 Metrics", question="能否定位故障服务", scope="公开数据集", criteria="Top-1 准确率",
               nearest=[{"ref": p.id, "title": "RCAgent", "difference": "只用 Metrics"}])
    rm = RunManager(ws)
    chat = rm.start("chat", graph="chat-mentor", policy="standard", depth="quick")["run_id"]
    for sid in ("M1-clarify", "M2-literature"):
        assert rm.submit(sid, {"qcard": c.id})["status"] == "passed"
    res = rm.submit("M3-card", {"qcard": c.id}, proposal={"suggestion": "进入深度调研", "reason": "齐全", "alternatives": ["继续收窄"]})
    assert res["status"] == "checkpoint" and rm.card()["waiting"] == "decision"
    # the researcher answers that checkpoint by switching mode: a run waiting at a checkpoint is superseded
    # without replace_active (the guard is for runs with work in progress)
    out = rm.start("research")
    assert out["replaced"] == chat and rm.load(chat)["status"] == "paused"
    assert rm.card()["waiting"] == ""


def test_start_takes_over_the_chat_run_after_the_card_is_approved(ws):
    """The product path: the researcher approves the M3 card, so the chat run has no stage left (chat runs are
    not finalized); handing off and starting deep research must not hit the replace_active guard."""
    p = ws.put(Source(title="RCAgent", year=2023))
    c = update(ws, object="微服务 Metrics", question="能否定位故障服务", scope="公开数据集", criteria="Top-1 准确率",
               nearest=[{"ref": p.id, "title": "RCAgent", "difference": "只用 Metrics"}])
    rm = RunManager(ws)
    chat = rm.start("chat", graph="chat-mentor", policy="standard", depth="quick")["run_id"]
    for sid in ("M1-clarify", "M2-literature"):
        assert rm.submit(sid, {"qcard": c.id})["status"] == "passed"
    cp = rm.submit("M3-card", {"qcard": c.id}, proposal={"suggestion": "进入深度调研", "reason": "齐全", "alternatives": ["继续收窄"]})["checkpoint"]["id"]
    rm.resolve(cp, "approve", reason="就按这个走")
    assert rm.card()["active"] == [] and rm.load(chat)["status"] == "running"
    out = rm.start("research", inputs={"topic": "基于 agent 的指标故障定位"}, depth="quick")
    assert out["replaced"] == chat and rm.load(chat)["status"] == "paused"
    assert rm.card()["active"][0]["id"] == "R0-brief" and rm.card()["waiting"] == ""
