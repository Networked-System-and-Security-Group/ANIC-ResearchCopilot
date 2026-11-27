"""S8 F4: the topic results bundle — contents, generation time and version, traceability of every number and
object id (checked from the bundle alone), regeneration only when the workspace changed, the overview block."""
from __future__ import annotations

import json
import shutil
import time

import pytest

import sample_topic
from research_core import export as ex
from research_core.workspace import Workspace


@pytest.fixture(scope="module")
def topic(tmp_path_factory):
    root = tmp_path_factory.mktemp("s8") / "topic"
    ws = Workspace(root)
    ws.init(sample_topic.TOPIC)
    ids = sample_topic.build(ws)
    ws.close()
    return root, ids


@pytest.fixture()
def ws(topic, tmp_path):
    dst = tmp_path / "topic"
    shutil.copytree(topic[0], dst)
    w = Workspace(dst)
    yield w
    w.close()


def test_bundle_contents_version_and_trace(ws, topic):
    ids = topic[1]
    latest = ex.export(ws, force=True)
    assert latest["regenerated"] and latest["file"] == ex.ZIP and ws.path(ex.ZIP).exists()
    files = ex.read_zip(ws.path(ex.ZIP))
    labels = [s["label"] for s in latest["sections"]]
    assert labels == ["研究问题卡", "综述", "技术脉络", "核心论文", "想法与查新对照", "实验报告与复现对比", "检索协议", "运行报告", "可信统计"]
    man = json.loads(files["manifest.json"])
    assert man["generated_at"] and man["build"]["commit"] and man["build"]["version"]
    assert "生成时间：%s" % man["generated_at"] in files["README.md"] and man["build"]["commit"] in files["README.md"]
    # the workspace's own reports travel as copies, with their source path and hash
    assert {"deliverables/report/survey.md", "deliverables/report/protocol.md", "deliverables/experiments/%s/REPORT.md" % ids["experiment"]} <= set(files)
    src = {s["bundle"]: s for s in man["sources"]}
    assert src["data/report/survey.json"]["source"] == "report/survey.json" and len(src["data/report/survey.json"]["sha256"]) == 64
    # every number written by the exporter names its source, and every object id resolves — from the bundle alone
    res = ex.check(files)
    assert res["ok"], res
    assert res["numbers"] > 80 and res["ids"] > 20 and latest["trace"]["ok"]
    assert ids["qcard"] in files["sections/01-question.md"] and ids["experiment"] in files["sections/06-experiments.md"]
    assert "复现" in files["sections/06-experiments.md"] and "推翻" in files["sections/06-experiments.md"]
    assert "研究者判断：首创（在其所知范围内）" in files["sections/05-ideas.md"] and "在检索到的工作中未见" in files["sections/05-ideas.md"]
    for s in ("首创。", "无人做过", "证明"):
        assert s not in files["sections/05-ideas.md"]


def test_check_catches_untraced_numbers_and_unknown_ids(ws):
    ex.export(ws, force=True)
    files = ex.read_zip(ws.path(ex.ZIP))
    bad = dict(files)
    sec = "sections/06-experiments.md"
    line = next(l for l in bad[sec].splitlines() if "/arms/0〕" in l)
    bad[sec] = bad[sec].replace(line, line.replace("| 3 |", "| 4 |", 1))
    res = ex.check(bad)
    assert not res["ok"] and res["untraced"][0]["number"] == "4" and res["untraced"][0]["file"] == sec
    bad = dict(files)
    bad["sections/01-question.md"] += "\n参见 EV-9999。\n"
    bad["sections/09-trust.md"] += "\n另有 7 条 〔来源 data/trust.json#/nope〕\n"
    res = ex.check(bad)
    assert [u["id"] for u in res["unresolved"]] == ["EV-9999"] and res["bad_sources"][0]["source"] == "data/trust.json#/nope"
    # the command line re-checks a downloaded bundle
    assert ex.main(["check", str(ws.path(ex.ZIP))]) == 0


def test_regenerates_only_when_inputs_change_and_overview_block(ws):
    from research_core.overview import build
    from research_core.schemas import Gap
    first = ex.export(ws, force=True)
    again = ex.export(ws)
    assert again["regenerated"] is False and again["at"] == first["at"]
    blk = build(ws)["export"]
    assert blk["stale"] is False and blk["file"] == ex.ZIP and blk["trace"]["ok"] and "可信统计" in blk["sections"]
    time.sleep(0.01)
    ws.put(Gap(kind="scale_gap", description="新缺口"))
    assert build(ws)["export"]["stale"] is True
    third = ex.export(ws)
    assert third["regenerated"] and third["fingerprint"] != first["fingerprint"]
    # the overview refresh exports at most once per interval unless forced (a pipeline end)
    ex._LAST.clear()
    assert ex.maybe_export(ws) is not None and ex.maybe_export(ws) is None
    assert ex.maybe_export(ws, force=True)["regenerated"] is False


def test_rc_export_tool_and_empty_workspace(ws, tmp_path):
    from research_core.mcp.corpus_server import rc_export
    out = rc_export(workspace=str(ws.root), force=True)
    assert out["trace"]["ok"] and "实验报告与复现对比" in out["sections"]
    empty = Workspace(tmp_path / "empty")
    empty.init("空课题")
    ex._LAST.clear()
    assert ex.maybe_export(empty) is None and not empty.path(ex.ZIP).exists()
    empty.close()
