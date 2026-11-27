"""Build the synthetic full-loop topic and the tool results of one research Turn for the view preview (F5).

    research-copilot/.venv/bin/python packages/research/ui-research/preview/make_fixture.py /tmp/rc-preview

Writes `<out>/topic/` (research-core `tests/sample_topic.py`, no model calls) and `<out>/turn.json`: the rc tool
calls and results of a Turn (a checked answer, the question card, a handoff with trust states, a pending decision
card, the feedback notification, the export), produced by calling the research-core MCP tools on that topic.
Synthetic data; it only exercises the views.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
CORE = REPO / "research-copilot" / "research-core"
sys.path[:0] = [str(CORE), str(CORE / "tests")]


def main(out: str) -> None:
    import sample_topic
    from research_core.mcp import corpus_server as cs
    from research_core.workspace import Workspace
    root = Path(out).resolve()
    if root.exists():
        shutil.rmtree(root)
    topic = root / "topic"
    ws = Workspace(str(topic))
    ws.init(sample_topic.TOPIC)
    ids = sample_topic.build(ws)
    w = str(topic)
    calls: list[dict] = []

    def call(name: str, fn, **args) -> dict:
        res = fn(workspace=w, **args)
        if asyncio.iscoroutine(res):
            res = asyncio.run(res)
        calls.append({"name": "mcp__rc__%s" % name, "args": {"workspace": w, **args}, "result": json.dumps(res, ensure_ascii=False)})
        return res
    e_s, e_b = ids["e_s"], ids["e_b"]
    call("rc_answer", cs.rc_answer, question="简单方法与基线在 toy 上差多少？",
         text="文献报告基线在 toy 上达到 70.1%% 的准确率[[%s]]，简单方法为 65.0%%[[%s]]。这证明了简单方法总是更差。" % (e_b, e_s), tier="grounded")
    call("rc_qcard_get", cs.rc_qcard_get, card_id=ids["qcard"])
    call("rc_handoff", cs.rc_handoff, to_mode="idea", brief="从缺口出发构思", refs=ids["gaps"] + [ids["qcard"]], from_mode="research")
    call("rc_checkpoint", cs.rc_checkpoint, question="是否把 %s 推进到正式实验？" % ids["ideas"][0], refs=[ids["ideas"][0]],
         suggestion="推进", reason="试跑支持，且查新范围内未见相同设置", evidence=[e_s],
         alternatives=[{"option": "先补充查新", "impact": "推迟一周"}, {"option": "改做 %s" % ids["ideas"][1], "impact": "需要重新设计最小实验"}],
         judge=["首创性只在检索范围内成立", "算力为 A 级"], nature=["direction", "cost"])
    st = ws.read_json(".rc/feedback.json") or {}
    st["unseen"] = [c["id"] for c in st.get("changes") or []]          # show every change in the preview Turn
    ws.write_json(".rc/feedback.json", st)
    call("rc_feedback", cs.rc_feedback)
    call("rc_export", cs.rc_export, force=True)
    call("rc_overview", cs.rc_overview)
    ws.close()
    (root / "turn.json").write_text(json.dumps({"workspace": w, "ids": ids, "calls": calls}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"workspace": w, "calls": [c["name"] for c in calls]}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rc-preview")
