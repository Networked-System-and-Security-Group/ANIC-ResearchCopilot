"""S5: evaluation lock and fair tuning (C9), progressive reproduction (C8), ablations (C10)."""
from __future__ import annotations

import asyncio
import os

import pytest
from test_exp import HYPS, MAIN, PY, SPEC, ctx_for

from research_core.exp.contract import check_eval, lock_eval, set_tuning_exception, tuning_check
from research_core.exp.layout import exp_rel
from research_core.exp.registry import create_experiment, runs_of
from research_core.exp.report import analyze, write_report
from research_core.exp.reproduce import add_assumption, compare_reproduction, normalize_targets
from research_core.gates import run_gate
from research_core.memory import Memory
from research_core.pipelines import PIPELINES
from research_core.resilience import RCError
from research_core.runtime import RunManager
from research_core.schemas import Anchor, Evidence, NumberRef, Source, Table


@pytest.fixture()
def local(monkeypatch):
    monkeypatch.setenv("RC_EXP_EXECUTOR", "local")


def cell(ws, value, row=1, col=1, table=None, pid=None):
    pid = pid or ws.put(Source(title="FastAttn: An efficient attention kernel", year=2023)).id
    table = table or ws.put(Table(pid=pid, caption="Table 1: ImageNet top-1", n_rows=3, n_cols=2)).id
    ev = ws.put(Evidence(pid=pid, anchor=Anchor(kind="table_cell", table=table, row=row, col=col), quote=str(value), row_header="FastAttn",
                         col_header=["Acc"], numbers=[NumberRef(value=value, raw=str(value))]))
    return ev.id, table, pid


# ── C9 ────────────────────────────────────────────────────────────────────
def test_zero_tuning_accepts_explicit_empty_space(ws):
    spec = {**SPEC, "tuning": [{"method": name, "trials": 0, "space": {}, "config_source": "frozen before execution"}
                              for name in ("ours", "baseline", "simple")]}
    xid = create_experiment(ws, spec, [])['experiment']
    assert tuning_check(ws.get(xid))["ok"]


def test_tuning_budgets_and_exception(ws):
    spec = {**SPEC, "tuning": [{"method": "ours", "trials": 50, "space": "lr∈[1e-4,1e-2]", "config_source": "本文"},
                               {"method": "baseline", "trials": 10, "space": "lr∈[1e-4,1e-2]", "config_source": "原文默认"}]}
    xid = create_experiment(ws, spec, HYPS)["experiment"]
    r = run_gate("tuning_fair", ws, {}, {"experiment": xid})
    assert not r["ok"] and any("simple" in f for f in r["fixes"]) and any("不对等" in f for f in r["fixes"])
    x = ws.get(xid)
    x.tuning = x.tuning + [{"method": "simple", "trials": 10, "space": "无", "config_source": "无需调参"}]
    ws.put(x)
    with pytest.raises(RCError):
        set_tuning_exception(ws, xid, "DEC-9999")
    dec = Memory(ws).record(question="是否接受调参预算不对等？", chosen="接受", reason="基线已按原文调好，只给 10 次", nature=["cost"])
    out = set_tuning_exception(ws, xid, dec["id"])
    assert out["check"]["ok"] and run_gate("tuning_fair", ws, {}, {"experiment": xid})["ok"]
    assert "研究者" in tuning_check(ws.get(xid))["message"]
    with pytest.raises(RCError):
        create_experiment(ws, {**SPEC, "evaluation": {"path": "src/eval"}}, HYPS)


def test_evaluation_lock_blocks_changes(ws, local):
    xid = create_experiment(ws, {**SPEC, "evaluation": {"path": "eval"}}, HYPS)["experiment"]
    assert lock_eval(ws, xid)["locked"] is False                                   # nothing to lock yet
    ev = ws.path(exp_rel(xid, "eval"))
    (ev / "score.py").write_text("def score(p, y):\n    return sum(a == b for a, b in zip(p, y)) / len(y)\n", encoding="utf-8")
    # the researcher confirms the contract at X0: the evaluation is locked with that decision
    rm = RunManager(ws)
    rm.start("experiment", policy="standard", inputs={"experiment": xid})
    res = rm.submit("X0-spec", {"experiment": xid}, proposal={"suggestion": "按此契约", "reason": "预算对等", "alternatives": ["减少种子"]})
    rm.resolve(res["checkpoint"]["id"], "approve", reason="可以")
    sha = ws.get(xid).evaluation["sha"]
    assert sha and ws.get(xid).evaluation["locked_stage"] == "X0-spec" and not os.access(ev / "score.py", os.W_OK) or os.geteuid() == 0
    assert check_eval(ws, xid)["sha"] == sha
    os.chmod(ev / "score.py", 0o644)
    (ev / "score.py").write_text("def score(p, y):\n    return 1.0\n", encoding="utf-8")
    with pytest.raises(RCError) as e:
        check_eval(ws, xid)
    assert "changed" in str(e.value) and any(r["event"] == "eval_tampered" for r in ws.read_jsonl(exp_rel(xid, "ledger.jsonl")))
    ws.write_json(exp_rel(xid, "plan.json"), {"command": "%s src/main.py --method {method} --seed {seed}" % PY, "matrix": {"method": ["ours"]}, "seeds": [0]})
    with pytest.raises(RCError):
        asyncio.run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": xid}))
    assert not runs_of(ws, xid)


# ── C8 + C10 ──────────────────────────────────────────────────────────────
def test_reproduction_levels_and_gap_causes(ws):
    e1, t1, p = cell(ws, 78.4)
    e2, _, _ = cell(ws, 74.1, row=2, table=t1, pid=p)
    e3, t2, _ = cell(ws, 3.2, row=1, col=2, pid=p, table=ws.put(Table(pid=p, caption="Table 2: speed", n_rows=2, n_cols=2)).id)
    tgt = lambda e, **kw: {"evidence": e, "metric": "acc", "split": "test", "config": {"method": "ours"}, **kw}  # noqa: E731
    with pytest.raises(RCError):
        normalize_targets(ws, {"level": "cell", "targets": [tgt(e1), tgt(e2)]})
    with pytest.raises(RCError):
        normalize_targets(ws, {"level": "paper", "targets": [tgt(e1), tgt(e2)]})            # one table is not the paper
    assert normalize_targets(ws, {"level": "table", "targets": [tgt(e1), tgt(e2)]})["level"] == "table"
    assert normalize_targets(ws, {"level": "paper", "targets": [tgt(e1), tgt(e3)]})["targets"][1]["paper"]["table"] == t2
    plain = ws.put(Evidence(pid=p, quote="We are fast.", anchor=Anchor(kind="text_span")))
    with pytest.raises(RCError):
        normalize_targets(ws, {"targets": [tgt(plain.id)]})
    xid = create_experiment(ws, {**SPEC, "reproduction": {"level": "table", "targets": [tgt(e1), tgt(e2, tolerance=0.1, versions={"torch": "1.13"})]}},
                            HYPS)["experiment"]
    arm = {"config": {"method": "ours"}, "label": "method=ours", "metric": "acc", "split": "test", "n": 3, "mean": 78.3, "ci95": [78.1, 78.5],
           "min": 78.2, "max": 78.4}
    rep = compare_reproduction(ws, xid, {"arms": [arm]})
    a, b = rep["targets"]
    assert a["status"] == "reproduced" and b["status"] == "gap" and b["cause"] == "unknown" and rep["level"] == "table"
    ws.write_json(exp_rel(xid, "env.json"), {"packages": ["torch==2.1.0"]})
    assert compare_reproduction(ws, xid, {"arms": [arm]})["targets"][1]["cause"] == "version"
    ws.write_json(exp_rel(xid, "env.json"), {})
    row = add_assumption(ws, xid, "学习率预热步数论文未写", "1000", "作者开源代码默认值")
    b = compare_reproduction(ws, xid, {"arms": [arm]})["targets"][1]
    assert b["cause"] == "setting" and b["assumptions"] == [row["id"]]
    near = {**arm, "mean": 74.3, "min": 73.9, "max": 74.6, "ci95": [74.0, 74.6]}
    assert compare_reproduction(ws, xid, {"arms": [near]})["targets"][1]["cause"] == "randomness"
    assert ws.read_json(exp_rel(xid, "reproduction.json"))["summary"]["targets"] == 2


def test_ablation_and_reproduction_in_analysis_and_report(ws, local):
    e1, _, _ = cell(ws, 0.80)
    spec = {**SPEC, "reproduction": {"level": "cell", "targets": [{"evidence": e1, "metric": "acc", "split": "test", "config": {"method": "ours"}}]},
            "ablations": [{"component": "ours 的改动", "claim": "改动带来提升", "full": {"method": "ours"}, "ablated": {"method": "baseline"},
                           "metric": "acc", "split": "test"},
                          {"component": "未运行的组件", "full": {"method": "ours"}, "ablated": {"method": "ours_no_x"}, "metric": "acc", "split": "test"}]}
    xid = create_experiment(ws, spec, HYPS)["experiment"]
    ws.path(exp_rel(xid, "src", "main.py")).write_text(MAIN, encoding="utf-8")
    hids = ws.get(xid).hypotheses
    ws.write_json(exp_rel(xid, "plan.json"), {"command": "%s src/main.py --method {method} --seed {seed}" % PY,
                                               "matrix": {"method": ["baseline", "simple", "ours"]}, "seeds": [0, 1, 2], "timeout_s": 60,
                                               "tests": [{"hypothesis": hids[0], "metric": "acc", "split": "test", "treatment": {"method": "ours"},
                                                          "control": {"method": "simple"}, "direction": "greater", "mde": 0.5}]})
    asyncio.run(PIPELINES["exp_run"][0](ctx_for(ws, None, "exp_run"), {"experiment": xid}))
    a = analyze(ws, xid)
    ab = {x["id"]: x for x in a["ablations"]}
    assert ab["AB1"]["verdict"] == "supported" and "起作用" in ab["AB1"]["reading"] and ab["AB2"]["verdict"] == "not_run"
    assert a["reproduction"]["reproduced"] == 1 and a["tuning"]["ok"]
    assert a["hypotheses"][0]["verdict"] == "refuted"                      # ours is not 0.5 better than simple
    rep = asyncio.run(write_report(ctx_for(ws, None, "exp_report"), xid, {}))
    md = ws.read_text(exp_rel(xid, "REPORT.md"))
    assert rep["traceable"] and "## 消融（程序生成）" in md and "## 复现对比（程序生成，级别：单元格）" in md and e1 in md
    assert "没有显示出预期的优势" in md and "## 调参预算（契约）" in md
