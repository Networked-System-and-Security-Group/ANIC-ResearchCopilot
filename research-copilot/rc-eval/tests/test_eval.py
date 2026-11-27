"""rc-eval on the synthetic sample corpus with scripted models (no network, no gateway)."""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT.parent / "research-core"
sys.path[:0] = [str(ROOT), str(CORE), str(CORE / "tests"), str(ROOT / "datasets" / "samples")]

from research_core.llm import LLM, FakeLLM, RoleConfig  # noqa: E402

from rc_eval import metrics  # noqa: E402
from rc_eval.cli import main, run  # noqa: E402
from rc_eval.configs import pick  # noqa: E402
from rc_eval.datasets import DatasetError, load  # noqa: E402
from rc_eval.faults import mock_gateway  # noqa: E402
from rc_eval.usage import usage_report  # noqa: E402


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    import make_corpus
    d = tmp_path_factory.mktemp("samples")
    for f in (ROOT / "datasets" / "samples").glob("*.jsonl"):
        shutil.copy(f, d / f.name)
    make_corpus.build(d / "corpus")
    return d


def handler(role, msgs, pid):
    txt = msgs[-1]["content"]
    if pid == "decompose@1":
        if "COCO" in txt:
            return {"multi_hop": True, "hops": [{"id": "h1", "subq": "FastAttn 在 COCO 上的 mAP", "expects": "number"}]}
        return {"multi_hop": True, "hops": [
            {"id": "h1", "subq": "FastAttn 的主实验数据集和指标是什么？FastAttn ours ImageNet accuracy", "expects": "entity"},
            {"id": "h2", "subq": "哪些方法在 {h1.dataset} 上报告了 {h1.metric}？", "depends_on": ["h1"], "expects": "evidence_set"},
            {"id": "h3", "subq": "比较 h2 的结果与 FastAttn", "depends_on": ["h1", "h2"], "op": "compare"}]}
    if pid == "hop_answer@1":
        sub = txt.split("子问题：")[1].split("\n")[0]
        if "COCO" in sub:
            return {"answer": "", "evidence": []}
        target = "FastAttn (ours)" if "主实验" in sub else "TurboAttn (ours)"
        for m in re.finditer(r"\[(S\d+)\] \(table [^\n]*\n(?:(?!\[S\d+\])[^\n]*\n)*?r(\d+): c0=%s" % re.escape(target), txt):
            ev = [{"source": m.group(1), "row": int(m.group(2)), "col": 1}]
            if "主实验" in sub:
                return {"answer": "ImageNet / Accuracy", "evidence": ev, "bridge": {"dataset": "ImageNet", "metric": "Accuracy"}}
            return {"answer": "TurboAttn 80.2", "evidence": ev, "bridge": {"methods": "TurboAttn"}}
        return {"answer": "", "evidence": []}
    if pid == "chain_conclude@1":
        ids = re.findall(r"EV-\d+", txt)
        if not ids:
            return {"text": "证据不足，无法确定。"}
        return {"text": "TurboAttn 在 ImageNet 上报告 80.2%% 的准确率，高于 FastAttn 的 78.4%%[[%s]]。" % ", ".join(dict.fromkeys(ids))}
    if pid == "eval_b0@1":
        return "我认为是 FlashAttention。"
    if pid == "eval_rag@1":
        return "根据资料，TurboAttn 超过了 FastAttn [2]。" if "TurboAttn" in txt and "ImageNet" in txt else "证据不足。"
    if pid == "eval_judge@1":
        return {"correct": "TurboAttn" in txt.split("系统回答：")[1], "reason": "scripted"}
    if pid.startswith("entail"):
        return {"verdict": "supported"}
    if pid == "eval_selfcheck@1":
        return {"verdict": "supported"}    # a lenient self-check: the S−verify ablation misses number errors
    raise AssertionError("unexpected prompt %s" % pid)


def fake(ledger):
    return FakeLLM(handler, ledger=ledger)


def test_metrics():
    assert metrics.match_number("about 80.2%", 80.2) and not metrics.match_number("80", 80.2, 0.1)
    assert metrics.match_text("答案是 TurboAttn。", "TurboAttn")
    assert metrics.set_f1(["A", "B", "x"], ["a", "b"])["recall"] == 1.0
    assert metrics.prf(2, 1, 1)["precision"] == pytest.approx(0.6667, abs=1e-3)
    assert metrics.percentile([1, 2, 3, 4], 0.5) == 2.5 and metrics.percentile([], 0.5) is None
    assert metrics.bootstrap_ci([1.0, 0.0, 1.0, 1.0]) is not None and metrics.bootstrap_ci([1.0]) is None
    r = metrics.recall_at(["FlashAttention: Fast and Memory-Efficient Exact Attention"], ["FlashAttention: Fast and Memory-Efficient Exact Attention", "Other"])
    assert r["hit"] == 1 and r["missed"] == ["Other"]


def test_datasets_validate(samples, tmp_path):
    for s in ("E1", "E2", "E3", "E4", "E5", "E6"):
        assert load(s, samples / ("%s.jsonl" % s))
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"id": "x"}\n')
    with pytest.raises(DatasetError, match="bad.jsonl:1"):
        load("E1", bad)
    with pytest.raises(ValueError):
        pick("E1", ["S-heal"])
    assert main(["validate", "--set", "E3", "--data", str(samples / "E3.jsonl")]) == 0


async def test_e1_multihop(samples, tmp_path):
    out, summary = await run("E1", str(samples / "E1.jsonl"), None, str(tmp_path), llm_factory=fake, run_id="t-e1")
    assert summary["S"]["accuracy"] == 1.0 and summary["S"]["abstain_accuracy"] == 1.0 and summary["S"]["unmarked_broken"] == 0
    assert summary["B0"]["accuracy"] == 0.0
    assert summary["S"]["broken_hop_rate"] is not None and summary["S"]["cost"]["calls_mean"] > 0
    rows = [json.loads(x) for x in (out / "cases.jsonl").read_text().splitlines()]
    assert {r["config"] for r in rows} == {"B0", "B1", "S", "S-rog", "S-chain"}
    assert "| S |" in (out / "report.md").read_text()


async def test_e2_parse_and_mm_ablation(samples, tmp_path):
    _, s = await run("E2", str(samples / "E2.jsonl"), None, str(tmp_path), llm_factory=fake, run_id="t-e2")
    assert s["S"]["cell_accuracy"] == 1.0 and s["S"]["cell_locate_rate"] == 1.0 and s["S"]["caption_recall"] == 1.0
    assert s["S-mm"]["cell_accuracy"] == 0.0 and s["S-mm"]["cell_text_present"] == 1.0


async def test_e3_verification(samples, tmp_path):
    _, s = await run("E3", str(samples / "E3.jsonl"), None, str(tmp_path), llm_factory=fake, run_id="t-e3")
    assert s["S"]["accuracy"] == 1.0 and s["S"]["unsupported_detection"]["recall"] == 1.0 and s["S"]["false_alarm_rate"] == 0.0
    assert s["S-verify"]["unsupported_detection"]["recall"] == 0.0     # the lenient self-check misses the wrong number
    assert s["B1"]["accuracy"] == pytest.approx(0.6667, abs=1e-3)


async def test_e4_conflicts(samples, tmp_path):
    out, s = await run("E4", str(samples / "E4.jsonl"), None, str(tmp_path), llm_factory=fake, run_id="t-e4")
    assert s["S"]["conflict"]["recall"] == 1.0 and s["S"]["conflict"]["precision"] == 1.0 and s["S"]["incomparable_recall"] == 1.0
    assert s["S-conflict"]["conflict"]["recall"] == 0.0
    rows = [json.loads(x) for x in (out / "cases.jsonl").read_text().splitlines()]
    assert next(r for r in rows if r["case"] == "e4-1" and r["config"] == "S")["cause"]


async def test_e5_retrieval(samples, tmp_path, monkeypatch):
    from research_core import papers_bridge
    papers = CORE.parent / "mcp-servers" / "papers"
    monkeypatch.setenv("RC_PAPERS_FIXTURE_DIR", str(papers / "tests" / "fixtures"))
    monkeypatch.setenv("RC_PAPERS_CACHE_TTL_S", "0")
    monkeypatch.setenv("RC_PAPERS_CACHE_DIR", str(tmp_path / "cache"))
    papers_bridge.reset_service()
    try:
        _, s = await run("E5", str(samples / "E5.jsonl"), None, str(tmp_path), llm_factory=fake, run_id="t-e5")
    finally:
        papers_bridge.reset_service()
    assert s["S"]["recall"] >= s["S-probe"]["recall"] and s["S"]["recall"] >= 0.66
    assert s["S"]["probe_hit_rate"] == 1.0 and s["S-probe"]["probe_hit_rate"] is None


async def test_e6_faults(samples, tmp_path):
    reply = lambda msgs: {"answer": "注意力为输入分配权重。"}  # noqa: E731
    roles = {r: RoleConfig(model="m", base_url="http://mock.local/v1", api_key="k") for r in ("planner", "worker", "writer", "critic")}

    def factory(ledger):
        return LLM(roles, ledger=ledger, transport=mock_gateway(reply))

    _, s = await run("E6", str(samples / "E6.jsonl"), None, str(tmp_path), llm_factory=factory, run_id="t-e6", inner=mock_gateway(reply))
    assert s["S"]["recovery_rate"] == 1.0 and s["S-heal"]["recovery_rate"] == 0.0
    assert s["S"]["injected"] >= 3


def test_usage_report(samples, tmp_path):
    import asyncio
    from research_core.answer import check_answer
    from research_core.workspace import Workspace
    from test_verify import setup
    ws = Workspace(str(tmp_path / "w"))
    ws.init()
    src, ours, lin, txt = setup(ws, tmp_path)
    asyncio.run(check_answer(ws, "FastAttn 达到 78.4%% 的准确率[[%s]]。注意力很常见[[MK]]。" % ours.id, views=False))
    ws.write_text(".rc/usage.jsonl", json.dumps({"role": "worker", "input_tokens": 1000, "cached_tokens": 400, "output_tokens": 50}) + "\n"
                  + json.dumps({"role": "critic", "input_tokens": 3000, "output_tokens": 20, "ok": False}) + "\n")
    rep = usage_report([ws.root])
    assert rep["calls"] == 2 and rep["context_tokens"]["max"] == 3000 and rep["cache_hit_rate"] == 0.1 and rep["failed_calls"] == 1
    assert rep["traceability"] == 1.0 and rep["by_role"]["worker"]["calls"] == 1
