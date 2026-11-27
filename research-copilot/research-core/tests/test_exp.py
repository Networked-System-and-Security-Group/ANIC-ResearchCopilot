"""Experiment stage graph end to end (rc-exp): contract, local sandbox, self-test with confirmation tests
and the expectation judgement, matrix runs with skip / retry, four-condition review, statistics and the
traceable report, gates and the deliverable finalizer."""
from __future__ import annotations

import asyncio
import json
import sys

import pytest

from research_core.exp import pipelines as exp_pipelines  # noqa: F401  (registers the kinds and the finalizer)
from research_core.exp.executor import Executor, Limits
from research_core.exp.layout import configs_of, exp_rel, fill
from research_core.exp.metrics import parse_json, parse_stdout
from research_core.exp.registry import create_experiment, diff_runs, metrics_of, runs_of
from research_core.exp.report import analyze, check_text
from research_core.exp.review import Finding, check_finding
from research_core.exp.stats import compare, describe, verdict
from research_core.gates import run_gate
from research_core.llm import FakeLLM
from research_core.pipelines import PIPELINES, PipelineContext
from research_core.resilience import RCError
from research_core.runtime import FINALIZERS
from research_core.verify.render import render_metric_refs

PY = sys.executable

MAIN = '''import argparse, random
from rcmetric import rc_metric
p = argparse.ArgumentParser()
p.add_argument("--method", default="baseline")
p.add_argument("--seed", type=int, default=0)
a = p.parse_args()
rng = random.Random(a.seed * 1000 + {"baseline": 1, "simple": 2, "ours": 3}[a.method])
base = {"baseline": 0.70, "simple": 0.72, "ours": 0.80}[a.method]
rc_metric("acc", round(base + rng.uniform(-0.002, 0.002), 6), split="test")
rc_metric("loss", round(1 - base, 6), split="test")
'''
ADD = '''import sys
x, y = int(sys.argv[1]), int(sys.argv[2])
print(x * y if "--mul" in sys.argv else x + y)
'''

SPEC = {
    "question": "ours 是否在 test 上优于 baseline？",
    "datasets": [{"name": "toy", "version": "1", "license": "CC0", "split": "test", "test_isolation": "held out"}],
    "baselines": [{"name": "baseline"}, {"name": "simple", "simple": True}],
    "metrics": [{"name": "acc", "direction": "max", "mde": 0.02, "mde_basis": "paper", "primary": True},
                {"name": "loss", "direction": "min", "mde": 0.0, "primary": False}],
    "fairness": "相同数据与预算", "eval_unit": "seed", "seeds": [0, 1, 2], "compute_tier": "A",
    "stop_rules": {"review_rounds": 2},
    "tuning": [{"method": m, "trials": 1, "space": "默认超参", "config_source": "论文默认"} for m in ("ours", "baseline", "simple")],
}
HYPS = [
    {"statement": "ours 的 acc 高于 baseline", "prediction": "差 ≥ 0.02", "falsify": "95% 置信区间上界低于 0.02"},
    {"statement": "simple 的 acc 比 baseline 高 0.05 以上", "prediction": "差 ≥ 0.05", "falsify": "上界低于 0.05"},
    {"statement": "ours 更稳", "prediction": "方差更小", "falsify": "方差不更小"},
]


@pytest.fixture()
def local(monkeypatch):
    monkeypatch.setenv("RC_EXP_EXECUTOR", "local")


def ctx_for(ws, llm, kind, run_id=""):
    return PipelineContext(ws=ws, llm=llm, pid="PL-T%s" % kind, kind=kind, run_id=run_id)


def run(coro):
    return asyncio.run(coro)


def setup_exp(ws, *, confirm=None, deterministic=True, budget_s=3600):
    x = create_experiment(ws, SPEC, HYPS, by={"stage": "X0-spec"})
    xid, hids = x["experiment"], x["hypotheses"]
    src = ws.path(exp_rel(xid, "src"))
    (src / "main.py").write_text(MAIN, encoding="utf-8")
    (src / "add.py").write_text(ADD, encoding="utf-8")
    ws.write_text(exp_rel(xid, "protocol.md"), "# 方案\n\n三种方法，三个种子，测试集只在最后评估一次。\n")
    plan = {"command": "%s src/main.py --method {method} --seed {seed}" % PY, "matrix": {"method": ["baseline", "simple", "ours"]},
            "seeds": [0, 1, 2], "timeout_s": 60, "budget_s": budget_s, "retries": 1, "deterministic": deterministic,
            "confirm": confirm if confirm is not None else [
                {"name": "add-2-3", "cmd": "%s src/add.py 2 3" % PY, "expect": "5", "why": "2+3"},
                {"name": "mul-2-3", "cmd": "%s src/add.py 2 3 --mul" % PY, "expect": "5", "why": "2×3（期望手算错了）"}],
            "tests": [{"hypothesis": hids[0], "metric": "acc", "split": "test", "treatment": {"method": "ours"}, "control": {"method": "baseline"},
                       "direction": "greater", "mde": 0.02},
                      {"hypothesis": hids[1], "metric": "acc", "split": "test", "treatment": {"method": "simple"}, "control": {"method": "baseline"},
                       "direction": "greater", "mde": 0.05}]}
    ws.write_json(exp_rel(xid, "plan.json"), plan)
    return xid, hids


def judge_handler(role, msgs, prompt_id):
    if prompt_id == "exp_expect@1":
        user = msgs[-1]["content"]
        return {"wrong": "expectation" if "期望手算错了" in user else "code", "reason": "2×3=6"}
    raise AssertionError(prompt_id)


# ── units ────────────────────────────────────────────────────────────────
def test_stats_and_verdicts():
    d = describe([1.0, 2.0, 3.0])
    assert d["n"] == 3 and d["mean"] == 2.0 and d["ci95"][0] < 2.0 < d["ci95"][1]
    assert describe([1.0])["ci95"] is None
    paired = compare({0: 0.8, 1: 0.81, 2: 0.79}, {0: 0.7, 1: 0.705, 2: 0.69})
    assert paired["paired"] and paired["n"] == 3 and paired["diff"] == pytest.approx(0.305 / 3)
    assert verdict(paired, "greater", 0.02)[0] == "supported"
    assert verdict(paired, "greater", 0.5)[0] == "refuted"
    welch = compare({0: 1.0, 1: 1.2}, {5: 0.0, 6: 0.3})
    assert not welch["paired"] and welch["ci95"] is not None
    assert verdict(compare({0: 1.0}, {0: 0.0}))[0] == "insufficient"           # one seed: no uncertainty estimate
    assert verdict({"diff": None})[0] == "insufficient"
    noisy = compare({0: 1.0, 1: 0.0, 2: 1.0}, {0: 0.0, 1: 1.0, 2: 0.5})
    assert verdict(noisy, "greater", 0.1)[0] == "insufficient"
    assert verdict(compare({0: 0.2, 1: 0.21}, {0: 0.5, 1: 0.52}), "less", 0.1)[0] == "supported"


def test_metric_parsing_and_layout(tmp_path):
    so = tmp_path / "stdout.log"
    so.write_text('hello\nRC_METRIC {"name": "acc", "value": 0.5, "split": "test"}\nRC_METRIC {"name": "bad", "value": "x"}\nRC_METRIC {oops\n'
                  'RC_METRIC {"name": "nan", "value": NaN}\n', encoding="utf-8")
    got = parse_stdout(so, "runs/R/stdout.log")
    assert [(g["name"], g["source"]["line"]) for g in got] == [("acc", 2)]
    mj = tmp_path / "metrics.json"
    mj.write_text(json.dumps({"f1": 0.7, "acc": {"dev": 0.6, "test": 0.65}, "note": "x"}), encoding="utf-8")
    pj = parse_json(mj, "m.json")
    assert {(p["name"], p.get("split", ""), p["source"]["pointer"]) for p in pj} == {("f1", "", "/f1"), ("acc", "dev", "/acc/dev"), ("acc", "test", "/acc/test")}
    mj.write_text(json.dumps([{"name": "x", "value": 1}, {"name": "y"}]), encoding="utf-8")
    assert [p["source"]["pointer"] for p in parse_json(mj, "m.json")] == ["/0"]
    mj.write_text("{broken", encoding="utf-8")
    assert parse_json(mj, "m.json") == [] and parse_json(tmp_path / "none.json", "x") == []
    assert configs_of({}) == [{}]
    assert configs_of({"matrix": {"b": [1, 2], "a": ["x"]}}) == [{"a": "x", "b": 1}, {"a": "x", "b": 2}]
    assert fill("run --m {method} --s {seed}", {"method": "ours", "seed": 3}) == "run --m ours --s 3"


def test_auto_detect_skips_unanswering_daemon(monkeypatch):
    import research_core.exp.executor as executor
    monkeypatch.delenv("RC_EXP_EXECUTOR", raising=False)
    monkeypatch.setattr(executor.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(executor.Executor, "_daemon_answers", staticmethod(lambda runtime: False))
    assert executor.Executor.detect().runtime == "local"
    monkeypatch.setattr(executor.Executor, "_daemon_answers", staticmethod(lambda runtime: runtime == "docker"))
    assert executor.Executor.detect().runtime == "docker"


def test_executor_local_and_limits(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    monkeypatch.setenv("RC_EXP_EXECUTOR", "local")
    ex = Executor.detect()
    assert ex.runtime == "local" and ex.describe()["isolation"].startswith("local") and ex.describe()["image"] == ""
    wd = tmp_path / "x"
    wd.mkdir()
    out = wd / "runs" / "R1"
    res = run(ex.run("%s -c \"import os; print(os.environ.get('OPENAI_API_KEY', 'none')); print(os.environ['RC_RUN_DIR'].endswith('R1'))\"" % PY,
                     wd, out, limits=Limits(timeout_s=30)))
    assert res.ok and res.stdout.read_text().split() == ["none", "True"]
    slow = run(ex.run("%s -c \"import time; time.sleep(5)\"" % PY, wd, wd / "runs" / "R2", limits=Limits(timeout_s=0.5)))
    assert slow.timed_out and not slow.ok
    with pytest.raises(RCError):
        run(ex.run("echo hi", wd, wd / "runs" / "R3", compute_tier="C"))
    with pytest.raises(RCError):
        run(ex.run("  ", wd, wd / "runs" / "R4"))

    async def cancelled():
        ev = asyncio.Event()
        task = asyncio.ensure_future(ex.run("%s -c \"import time; time.sleep(5)\"" % PY, wd, wd / "runs" / "R5", limits=Limits(timeout_s=30), cancel=ev))
        await asyncio.sleep(0.3)
        ev.set()
        return await task
    r5 = run(cancelled())
    assert r5.killed and not r5.timed_out
    docker = Executor("docker", "img:1")
    argv = docker.command("python a.py", wd, tmp_path, Limits(), out)
    assert argv[:3] == ["docker", "run", "--rm"] and "--network" in argv and "none" in argv and "img:1" in argv
    assert any(a.startswith("RC_RUN_DIR=/work/runs/R1") for a in argv) and not any("sk-secret" in a for a in argv)
    monkeypatch.setenv("RC_EXP_EXECUTOR", "podman")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(RCError):
        Executor.detect()


def test_contract_validation_and_gates(ws):
    with pytest.raises(RCError):
        create_experiment(ws, {"question": ""}, [])
    with pytest.raises(RCError):
        create_experiment(ws, {"question": "q", "compute_tier": "Z"}, [])
    x = create_experiment(ws, {"question": "q", "baselines": [{"name": "b"}]}, [{"statement": "s"}])
    out = {"experiment": x["experiment"]}
    assert not run_gate("spec_has_falsifiers", ws, {}, out)["ok"]
    assert not run_gate("spec_has_simple_baseline", ws, {}, out)["ok"]
    assert not run_gate("protocol_exists", ws, {}, out)["ok"]
    assert not run_gate("spec_has_falsifiers", ws, {}, {})["ok"]
    spec = json.loads(ws.read_text(exp_rel(x["experiment"], "spec.json")))
    assert spec["hypothesis_objects"][0]["statement"] == "s"
    assert ws.path(exp_rel(x["experiment"], "src", "rcmetric.py")).exists()


# ── the stage graph ──────────────────────────────────────────────────────
def test_experiment_pipelines_end_to_end(ws, local):
    xid, hids = setup_exp(ws)
    out = {"experiment": xid}
    for g in ("spec_has_falsifiers", "spec_has_simple_baseline", "protocol_exists", "code_snapshot"):
        assert run_gate(g, ws, {}, out)["ok"], g
    assert {"exp_env", "exp_selftest", "exp_run", "exp_review", "exp_analyze", "exp_report"} <= set(PIPELINES)
    assert "assemble_experiment" in FINALIZERS

    # X2 env
    env = run(PIPELINES["exp_env"][0](ctx_for(ws, None, "exp_env"), {"experiment": xid}))
    assert "就绪" in env["summary"] and run_gate("env_ready", ws, {}, out)["ok"]
    assert ws.read_json(exp_rel(xid, "env.json"))["runtime"] == "local"

    # X4 self-test: the wrong expectation is judged and remembered; the code is fine
    llm = FakeLLM(judge_handler)
    st = run(PIPELINES["exp_selftest"][0](ctx_for(ws, llm, "exp_selftest"), {"experiment": xid}))
    sj = ws.read_json(exp_rel(xid, "selftest.json"))
    assert sj["passed"], sj["problems"]
    assert "通过" in st["summary"] and sj["checks"]["determinism"]["differs"] == [] and sj["pilot"]["within_budget"]
    conf = {c["name"]: c for c in sj["confirm"]}
    assert conf["add-2-3"]["ok"] and conf["mul-2-3"]["judgement"]["wrong"] == "expectation"
    assert "mul-2-3" in {e["input"] for e in ws.read_json(exp_rel(xid, "expectations.json"))["wrong"]}
    assert run_gate("selftest_passed", ws, {}, out)["ok"] and run_gate("pilot_within_budget", ws, {}, out)["ok"]
    n_calls = len(llm.calls)
    run(PIPELINES["exp_selftest"][0](ctx_for(ws, llm, "exp_selftest"), {"experiment": xid}))
    assert len(llm.calls) == n_calls                                         # the wrong expectation is never re-argued
    assert {c["name"]: c for c in ws.read_json(exp_rel(xid, "selftest.json"))["confirm"]}["mul-2-3"].get("skipped")

    # X5 runs: 3 methods × 3 seeds, then a re-run skips everything
    r = run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": xid}))
    assert "新跑 9（失败 0）" in r["summary"] and run_gate("runs_complete", ws, {}, out)["ok"]
    r2 = run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": xid}))
    assert "跳过已完成 9" in r2["summary"]
    mains = runs_of(ws, xid)
    assert len(mains) == 9 and all(m.code_sha for m in mains)
    ms = metrics_of(ws, {m.id for m in mains})
    assert len(ms) == 18 and all(m.source.get("line") for m in ms)
    a, b = mains[0], mains[1]
    d = diff_runs(ws, a.id, b.id)
    assert d["code"]["same"] and d["metrics"] and ("method" in d["config"] or d["seed"][0] != d["seed"][1])
    with pytest.raises(RCError):
        diff_runs(ws, a.id, xid)

    # X6 review: one finding meets the four conditions, one does not
    def review_handler(role, msgs, prompt_id):
        assert prompt_id == "exp_review@1"
        return {"findings": [
            {"issue": "测试集被多次评估", "quote": "测试集只在最后评估一次", "location": "src/main.py:9", "expected": "只评估一次",
             "actual": "每个种子都评估", "fix": "加 dev 划分", "severity": "low"},
            {"issue": "感觉有泄漏", "quote": "不存在的原文", "location": "src/nowhere.py", "expected": "x", "actual": "x", "fix": ""}],
            "summary": "一条可采纳"}
    rv = run(PIPELINES["exp_review"][0](ctx_for(ws, FakeLLM(review_handler), "exp_review"), {"experiment": xid}))
    rj = ws.read_json(exp_rel(xid, "review.json"))
    assert rj["verdict"] == "revise" and len(rj["adopted"]) == 1 and len(rj["not_adopted"]) == 1
    assert set(rj["not_adopted"][0]["fails"]) == {"1:原文不可核对", "2:位置不存在或未实际运行", "3:应得值与实际值缺失或相同", "4:缺修改要点"}
    assert "采纳 1 条" in rv["summary"] and not run_gate("review_clear", ws, {}, out)["ok"]
    assert any(json.loads(l)["event"] == "review_not_adopted" for l in ws.read_text(exp_rel(xid, "ledger.jsonl")).splitlines())
    run(PIPELINES["exp_review"][0](ctx_for(ws, FakeLLM(review_handler), "exp_review"), {"experiment": xid}))
    rj = ws.read_json(exp_rel(xid, "review.json"))
    assert rj["rounds"] == 2 and rj["verdict"] == "pass_with_limits" and rj["rounds_exhausted"] and run_gate("review_clear", ws, {}, out)["ok"]

    # X7 analysis: supported / refuted / insufficient
    an = run(PIPELINES["exp_analyze"][0](ctx_for(ws, None, "exp_analyze"), {"experiment": xid}))
    aj = ws.read_json(exp_rel(xid, "analysis.json"))
    verdicts = {h["id"]: h["verdict"] for h in aj["hypotheses"]}
    assert verdicts == {hids[0]: "supported", hids[1]: "refuted", hids[2]: "insufficient"}, aj["hypotheses"]
    assert ws.get(hids[0]).status == "supported" and run_gate("hypotheses_judged", ws, {}, out)["ok"]
    assert aj["code_sha"] and len(aj["arms"]) == 6 and all(x["n"] == 3 for x in aj["arms"]) and hids[0] in an["outputs"]

    # X8 report: the first draft has a hand-written number and a strong word; the repair removes them
    def report_handler(role, msgs, prompt_id):
        refs = [l.split("：", 1)[1] for l in msgs[1]["content"].splitlines() if l.startswith("- method=ours acc/test：")]
        if prompt_id == "exp_report@1":
            return {"markdown": "## 结论\n\nours 显著更好，准确率约 0.8（%s）。H-0001 被支持。" % refs[0]}
        assert prompt_id == "exp_report_fix@1"
        return {"markdown": "## 结论\n\nours 的准确率为 %s，%s 获得支持；%s 证据不足，不能断言。\n\n1. 复现见 `python src/main.py --seed 0`" % (
            refs[0], hids[0], hids[2])}
    rep = run(PIPELINES["exp_report"][0](ctx_for(ws, FakeLLM(report_handler), "exp_report"), {"experiment": xid}))
    rc = ws.read_json(exp_rel(xid, "report_check.json"))
    assert rc["traceable"], rc
    assert rep["file"] == exp_rel(xid, "REPORT.md") and run_gate("report_traceable", ws, {}, out)["ok"]
    md = ws.read_text(exp_rel(xid, "REPORT.md"))
    assert "{{" not in md and "无匹配" not in md and "假设判定（程序生成）" in md and "0.8" in md

    # the finalizer at each anytime level
    for level, needle in (("E5-report", "实验报告"), ("E4-analysis", "假设判定"), ("E2-selftested-code", "自检结果"), ("E1-spec", "实验契约"), ("", "尚未")):
        res = FINALIZERS["assemble_experiment"](ws, {"inputs": {"experiment": xid}, "level": level})
        assert needle in ws.read_text(res["deliverable"]), level
    assert FINALIZERS["assemble_experiment"](ws, {"inputs": {}})["deliverable"] is None

    # changing the code: analysis and refs follow the new snapshot; old runs are kept but ignored
    (ws.path(exp_rel(xid, "src")) / "main.py").write_text(MAIN.replace('"ours": 0.80', '"ours": 0.70'), encoding="utf-8")
    run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": xid}))
    a2 = analyze(ws, xid)
    assert a2["older_runs_ignored"] == 9 and {h["id"]: h["verdict"] for h in a2["hypotheses"]}[hids[0]] == "refuted"


def test_selftest_failures_and_budget(ws, local):
    xid, _ = setup_exp(ws, confirm=[{"name": "boom", "cmd": "%s -c \"raise SystemExit(3)\"" % PY, "expect": "1"},
                                    {"name": "add-wrong", "cmd": "%s src/add.py 1 1" % PY, "expect": "3", "why": "代码错"}],
                       budget_s=0.0001)
    (ws.path(exp_rel(xid, "src")) / "todo.py").write_text("def f():\n    raise NotImplementedError\n", encoding="utf-8")
    st = run(PIPELINES["exp_selftest"][0](ctx_for(ws, FakeLLM(judge_handler), "exp_selftest"), {"experiment": xid}))
    sj = ws.read_json(exp_rel(xid, "selftest.json"))
    probs = "\n".join(sj["problems"])
    assert not sj["passed"] and "未通过" in st["summary"]
    assert "占位符" in probs and "boom" in probs and "判定代码有误" in probs and "超过预算" in probs
    assert not run_gate("pilot_within_budget", ws, {}, {"experiment": xid})["ok"]


def test_selftest_missing_metrics_and_nondeterminism(ws, local):
    xid, _ = setup_exp(ws, confirm=[])
    (ws.path(exp_rel(xid, "src")) / "main.py").write_text("import random, time\nfrom rcmetric import rc_metric\nrc_metric('loss', random.random())\n",
                                                           encoding="utf-8")
    run(PIPELINES["exp_selftest"][0](ctx_for(ws, None, "exp_selftest"), {"experiment": xid}))
    probs = "\n".join(ws.read_json(exp_rel(xid, "selftest.json"))["problems"])
    assert "缺少主指标：acc" in probs and "复跑结果不同" in probs
    (ws.path(exp_rel(xid, "src")) / "main.py").write_text("print('no metrics')\n", encoding="utf-8")
    run(PIPELINES["exp_selftest"][0](ctx_for(ws, None, "exp_selftest"), {"experiment": xid}))
    assert "没有报告任何指标" in "\n".join(ws.read_json(exp_rel(xid, "selftest.json"))["problems"])
    (ws.path(exp_rel(xid, "src")) / "main.py").write_text("raise SystemExit(2)\n", encoding="utf-8")
    run(PIPELINES["exp_selftest"][0](ctx_for(ws, None, "exp_selftest"), {"experiment": xid}))
    assert "试跑失败" in "\n".join(ws.read_json(exp_rel(xid, "selftest.json"))["problems"])


def test_run_retries_and_failures(ws, local):
    xid, _ = setup_exp(ws, confirm=[])
    (ws.path(exp_rel(xid, "src")) / "main.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
    r = run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": xid}))
    assert "失败 9" in r["summary"]
    assert len(runs_of(ws, xid)) == 18                                         # one retry per cell
    g = run_gate("runs_complete", ws, {}, {"experiment": xid})
    assert not g["ok"] and "0/9" in g["message"]


def test_env_refuses_heavy_tier_without_containers(ws, local):
    x = create_experiment(ws, {**SPEC, "compute_tier": "C"}, HYPS)
    run(PIPELINES["exp_env"][0](ctx_for(ws, None, "exp_env"), {"experiment": x["experiment"]}))
    env = ws.read_json(exp_rel(x["experiment"], "env.json"))
    assert not env["ok"] and "算力等级 C" in env["error"]
    with pytest.raises(RCError):
        run(PIPELINES["exp_env"][0](ctx_for(ws, None, "exp_env"), {}))
    with pytest.raises(RCError):
        run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": x["experiment"]}))   # no plan.json


def test_four_conditions(ws):
    xid, _ = setup_exp(ws)
    material = "测试集只在最后评估一次"
    ok = Finding(issue="i", quote="测试集只在最后评估一次", location="add-2-3", expected="a", actual="b", fix="f")
    assert check_finding(ok, material, ws, xid, set()) == []
    assert check_finding(ok.model_copy(update={"location": "RUN-9999"}), material, ws, xid, {"RUN-9999"}) == []
    assert check_finding(ok.model_copy(update={"location": "src/main.py:999"}), material, ws, xid, set()) == ["2:位置不存在或未实际运行"]
    assert check_finding(ok.model_copy(update={"location": "src/main.py:x"}), material, ws, xid, set()) == []
    assert check_finding(ok.model_copy(update={"location": ""}), material, ws, xid, set()) == ["2:位置不存在或未实际运行"]


def test_report_checks_and_metric_code_filter(ws, local):
    c = check_text("准确率 {{mean(M:acc, exp=X-0001, method=ours)}}，H-0002 证据不足。\n1. 步骤 `python a.py --n 3`\n显著提升 12.5%")
    assert c["untraced"] == ["12.5%"] and c["strength_violations"] == ["显著"]
    xid, _ = setup_exp(ws, confirm=[])
    run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": xid}))
    sha = runs_of(ws, xid)[0].code_sha
    text, used = render_metric_refs(ws, "{{count(M:acc, exp=%s, code=%s)}} / {{count(M:acc, exp=%s, code=deadbeef)}}" % (xid, sha, xid))
    assert text.startswith("9 / [无匹配") and any(u.startswith("ERROR:") for u in used)


def test_report_without_model_is_tables_only(ws, local):
    xid, _ = setup_exp(ws, confirm=[])
    run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": xid}))
    rep = run(PIPELINES["exp_report"][0](ctx_for(ws, None, "exp_report"), {"experiment": xid}))
    assert "可溯源" in rep["summary"] and ws.read_json(exp_rel(xid, "report_check.json"))["metric_refs"] >= 6


def test_review_requires_model(ws):
    xid, _ = setup_exp(ws)
    with pytest.raises(RCError):
        run(PIPELINES["exp_review"][0](ctx_for(ws, None, "exp_review"), {"experiment": xid}))


def test_exp_server_tools(ws, local):
    from research_core.mcp import exp_server as s
    root = str(ws.root)
    x = s.rc_exp_create(root, SPEC, HYPS)
    xid = x["experiment"]
    src = ws.path(exp_rel(xid, "src"))
    (src / "main.py").write_text(MAIN, encoding="utf-8")
    ws.write_json(exp_rel(xid, "plan.json"), {"command": "%s src/main.py --method {method} --seed {seed}" % PY, "matrix": {"method": ["baseline", "ours"]},
                                              "seeds": [0, 1]})
    got = s.rc_exp_get(root, xid)
    assert got["spec"]["id"] == xid and len(got["hypotheses"]) == 3 and got["plan"]["seeds"] == [0, 1] and got["status"]["runs"] == {}
    assert s.rc_exp_list(root)["experiments"][0]["id"] == xid
    e = run(s.rc_exp_exec(root, xid, "%s src/main.py --method ours --seed 1" % PY, timeout_s=60))
    assert e["exit_code"] == 0 and {m["name"] for m in e["metrics"]} == {"acc", "loss"}
    bad = run(s.rc_exp_exec(root, xid, "%s -c \"import sys; sys.stderr.write('boom'); sys.exit(4)\"" % PY))
    assert bad["exit_code"] == 4 and "boom" in bad["stderr_tail"]
    assert len(s.rc_exp_runs(root, xid, kind="debug")["runs"]) == 2 and s.rc_exp_runs(root, xid)["runs"] == []
    allr = s.rc_exp_runs(root, xid, kind="all")["runs"]
    assert allr[0]["metrics"]["acc/test"] and allr[0]["kind"] == "debug"
    logs = s.rc_exp_logs(root, bad["run"], stream="stderr")
    assert "boom" in logs["tail"]
    assert "RC_METRIC" in s.rc_exp_logs(root, e["run"], stream="stdout")["tail"]
    ml = s.rc_metric_list(root, xid, name="acc")["metrics"]
    assert len(ml) == 1 and ml[0]["source"]["line"] and ml[0]["kind"] == "debug"
    assert s.rc_exp_diff(root, e["run"], bad["run"])["code"]["same"]
    assert s.rc_exp_expectation(root, xid, "t1", "手算错误")["wrong"] == ["t1"]
    assert s.rc_exp_refresh(root, xid)["spec"].endswith("spec.json")
    st = s.rc_exp_get(root, xid)["status"]
    assert st["runs"] == {"debug": {"done": 1, "failed": 1}} and st["selftest"] is None
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError):
        s.rc_exp_logs(root, xid)
    with pytest.raises(ToolError):
        s.rc_exp_get(root, "X-9999")


def test_stage_graph_carries_the_experiment(ws, local):
    from research_core.runtime import RunManager
    xid, _ = setup_exp(ws, confirm=[])
    rm = RunManager(ws)
    run_id = rm.start("experiment", policy="autonomous", inputs={"question": SPEC["question"]})["run_id"]
    r0 = rm.submit("X0-spec", outputs={"experiment": xid})
    assert r0["status"] == "passed" and rm.load(run_id)["inputs"]["experiment"] == xid
    assert r0["card"]["experiment"] == xid
    assert rm.submit("X1-plan")["status"] == "passed"                       # gates find the experiment in the run inputs
    res = run(PIPELINES["exp_env"][0](ctx_for(ws, None, "exp_env", run_id), {}))
    assert "就绪" in res["summary"] and rm.submit("X2-env")["status"] == "passed"
    assert rm.submit("X3-implement")["status"] == "passed"
    other = create_experiment(ws, SPEC, HYPS)["experiment"]
    assert rm.submit("X4-selftest", outputs={"experiment": other})["status"] == "fix"   # gates read the named experiment …
    assert rm.load(run_id)["inputs"]["experiment"] == xid                    # … but a later output does not re-target the run
