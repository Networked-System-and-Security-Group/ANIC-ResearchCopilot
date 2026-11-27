"""A synthetic topic that has gone round the whole research loop, built by the program's own functions with
no model calls: question card → lineage, core papers, protocol and survey → gaps and ideas with novelty
contrast, a trial and the researcher's first judgement → an experiment run on the local executor with a
reproduction target → results flowing back to the literature.

Used by the export tests (F4), the rc-eval first results (D3) and the browser check of the views (F5). The
papers, numbers and texts are invented; nothing here is an evaluation result.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

from research_core.schemas import Anchor, Claim, Entity, Evidence, Gap, Idea, NumberRef, Relation, Source, Table, VerifyResult

TOPIC = "长序列注意力的显存与精度（合成样例）"


def _ev(ws: Any, pid: str, quote: str, status: str = "verified", **kw: Any) -> str:
    """Evidence on a passage holding the quote (so the program can locate it), with the given verification state."""
    from research_core.evidence import evidence_from_passage
    from research_core.schemas import Passage
    rel = "corpus/papers/%s/pages.jsonl" % pid
    pages = ws.read_jsonl(rel) or [{"page": 1, "text": ""}]
    start = len(pages[0]["text"]) + (1 if pages[0]["text"] else 0)
    pages[0]["text"] = (pages[0]["text"] + " " + quote).strip()
    ws.write_jsonl(rel, pages)
    ps = ws.put(Passage(pid=pid, page=1, section="Results", span=[start, start + len(quote)], text=quote))
    numbers = kw.pop("numbers", None)
    ev = evidence_from_passage(ws, ps.id, quote, **kw)
    if numbers is not None:
        ev.numbers = numbers
    ev.verify = VerifyResult(exists=True, locate=ev.verify.locate or "exact", status=status, numbers=ev.verify.numbers, subject=ev.verify.subject)
    return ws.put(ev).id


def build(ws: Any) -> dict:
    """Fill `ws` (already initialised) and return the main ids."""
    from research_core import qcard
    from research_core.exp.layout import exp_rel
    from research_core.exp.registry import create_experiment
    from research_core.exp.report import analyze, write_report
    from research_core.idea.common import idea_rel
    from research_core.idea.trial import collect_trials, judge_first, plan_trials
    from research_core.memory import Memory
    from research_core.overview import refresh
    from research_core.pipelines import PIPELINES, PipelineContext
    from research_core.research_map import build_map
    from research_core.runtime import RunManager
    from research_core.survey import core
    from research_core.survey.protocol import build_protocol
    from research_core.survey.relations import build_lineage
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_exp import HYPS, MAIN, PY, SPEC

    os.environ.setdefault("RC_EXP_EXECUTOR", "local")
    ws.write_text("RC.md", "# %s\n" % TOPIC)
    mem = Memory(ws)
    rm = RunManager(ws)

    # ── Chat: the question card, confirmed by the researcher ──────────────────
    papers = [ws.put(Source(title=t, year=y, access="fulltext")) for t, y in (
        ("Dense Attention: the transformer baseline", 2019), ("Tiled Attention: IO-aware exact attention", 2020),
        ("Low-rank Attention: linear complexity by projection", 2021), ("Tiled Attention 2: better parallelism", 2022),
        ("Hybrid Attention: tiles with low-rank blocks", 2023))]
    p1, p2, p3, p4, p5 = [p.id for p in papers]
    card = qcard.update(ws, object="长序列 Transformer 的注意力层", question="在 16k 以上序列长度下，能否在显存不超过分块注意力的前提下保持精度？",
                        scope="单卡训练；文本分类与语言建模；2019 年以后的方法", criteria="峰值显存与准确率；与分块注意力对等调参",
                        nearest=[{"ref": p2, "pid": p2, "title": "Tiled Attention", "difference": "只优化 IO，不减少计算量"},
                                 {"ref": p3, "pid": p3, "title": "Low-rank Attention", "difference": "近似注意力，长序列精度下降"}],
                        open_points=["是否包含推理阶段"])
    qcard.confirm(ws, card.id)
    mem.record(question="研究问题卡是否确认？", chosen="确认", chosen_kind="suggestion", refs=[card.id], mode="chat")
    rm.handoff("chat", "research", [card.id], "按问题卡开展调研")

    # ── Deep Research: relations with citing sentences, lineage, core papers, protocol ─
    rels = [(p2, p1, "improves", "IO 受限的 GPU 上"), (p3, p1, "compares", ""), (p4, p2, "extends", "同一硬件"),
            (p5, p2, "combines", "序列长度 ≥ 8k"), (p5, p3, "combines", "")]
    for a, b, kind, cond in rels:
        q = "%s builds on %s." % (ws.get(a).title.split(":")[0], ws.get(b).title.split(":")[0])
        ws.put(Relation(src=a, dst=b, kind=kind, condition=cond, quote=q, evidence=[_ev(ws, a, q, subject="cited")], status="verified", by="model"))
    ws.write_jsonl("corpus/screening.jsonl", [{"pid": p, "key": p, "decision": "include", "score": 0.9,
                                               "judgements": [{"rq": "RQ-0001", "verdict": "yes", "quote_ok": True}]} for p in (p1, p2, p3, p4, p5)])
    ws.write_json("analysis/taxonomy.json", {"families": [{"name": "精确注意力", "papers": [p1, p2, p4]}, {"name": "近似注意力", "papers": [p3]},
                                                          {"name": "混合", "papers": [p5]}]})
    build_lineage(ws, [p1, p2, p3, p4, p5], ws.read_json("analysis/taxonomy.json")["families"])
    core.build(ws)
    core.confirm(ws, mem.record(question="核心论文清单是否确认？", chosen="确认", chosen_kind="suggestion", refs=[p1, p2], mode="research")["id"])
    build_protocol(ws)

    # literature numbers the experiment will re-measure (toy benchmark; fractions)
    lit = ws.put(Source(title="Toy benchmark study of attention variants", year=2022, access="fulltext"))
    en = {k: ws.put(Entity(kind=kind, canonical=name, aliases=al)).id for k, kind, name, al in
          (("b", "method", "baseline", []), ("s", "method", "simple", ["Simple-Net"]), ("toy", "dataset", "toy", []), ("acc", "metric", "accuracy", ["acc"]))}

    def num(m: str, v: float) -> NumberRef:
        return NumberRef(value=v, raw="%s%%" % v, unit="%", method=en[m], dataset=en["toy"], metric=en["acc"], split="test")
    e_b = _ev(ws, lit.id, "baseline reaches 70.1% on toy", numbers=[num("b", 70.1)], subject="this_paper")
    e_s = _ev(ws, lit.id, "simple reaches 65.0% on toy", numbers=[num("s", 65.0)], subject="baseline")
    e_lim = _ev(ws, p2, "Memory still grows linearly with sequence length.", subject="this_paper", category="limitation")
    e_abs = _ev(ws, p3, "Low-rank attention assumes attention matrices are low rank.", status="unverifiable", subject="this_paper")
    cl = ws.put(Claim(text="简单方法在 toy 上明显不如基线", evidence=[e_b, e_s], strength="show", origin="answer"))
    tbl = ws.put(Table(pid=lit.id, caption="Table 1: toy accuracy", n_rows=3, n_cols=2))
    cell_b = ws.put(Evidence(pid=lit.id, anchor=Anchor(kind="table_cell", table=tbl.id, row=1, col=1), quote="0.701", row_header="baseline",
                             col_header=["acc"], numbers=[NumberRef(value=0.701, raw="0.701")], verify=VerifyResult(status="verified"))).id
    cell_o = ws.put(Evidence(pid=lit.id, anchor=Anchor(kind="table_cell", table=tbl.id, row=2, col=1), quote="0.85", row_header="ours",
                             col_header=["acc"], numbers=[NumberRef(value=0.85, raw="0.85")], verify=VerifyResult(status="verified"))).id
    ws.write_json("report/survey.json", {
        "title": TOPIC,
        "sections": [{"id": "S1", "heading": "技术脉络", "sentences": [{"text": "分块注意力改进了标准注意力的显存访问。", "evidence": [ws.query("relation")[0].evidence[0]], "status": "verified"}],
                      "results": [{"index": 0, "status": "verified", "problems": [], "checks": {"dims": {"attribution": "ok", "condition": "n/a", "strength": "ok", "overclaims": []}}}]},
                     {"id": "S2", "heading": "对比", "sentences": [{"text": "简单方法比基线低约 5 个点。", "evidence": [e_s], "status": "verified"},
                                                                  {"text": "低秩方法假设注意力矩阵低秩。", "evidence": [e_abs], "status": "unverifiable"}],
                      "results": [{"index": 0, "status": "verified", "problems": [], "checks": {"dims": {"attribution": "ok", "condition": "ok", "strength": "ok", "overclaims": []}}},
                                  {"index": 1, "status": "unverifiable", "problems": ["abstract_only"], "checks": {"dims": {"attribution": "ok", "condition": "n/a", "strength": "ok", "overclaims": []}}}]}],
        "stage": "review", "verification": {"sentences": 3, "factual": 3, "by_status": {"verified": 2, "unverifiable": 1}, "supported_ratio": 1.0,
                                            "downgraded": 1, "removed": 0},
        "scope": {"text": "纳入 6 篇论文（1 篇仅摘要可定位）；检索截至样例构建时。"}})
    ws.write_text("report/survey.md", "# %s\n\n## 技术脉络\n\n分块注意力改进了标准注意力的显存访问 [1]。\n\n## 对比\n\n简单方法比基线低约 5 个点 [2]。\n" % TOPIC)

    # ── Idea: gaps, ideas, novelty contrast, trial, the researcher's judgement ─
    g1, g2 = ws.put_many([Gap(kind="untested_setting", description="简单方法的弱点未被解释", evidence=[e_s], confidence=0.6),
                          Gap(kind="scale_gap", description="分块注意力的显存仍随长度线性增长", evidence=[e_lim], confidence=0.7)])
    rm.handoff("research", "idea", [g1.id, g2.id], "从缺口出发")
    i1 = ws.put(Idea(title="解释简单方法为何弱", source_gaps=[g1.id], status="selected",
                     plan={"insight": "检验简单方法在 toy 上的真实差距", "minimal_experiment": {"metrics": ["acc"], "baselines": ["baseline"], "hypothesis": "H1"},
                           "hypotheses": [{"statement": "ours beats baseline", "prediction": "≥0.02", "falsify": "<0.02"}],
                           "novelty": {"scope": "检索 3 条查询、2 条途径（关键词、引用邻居）"}}))
    i2 = ws.put(Idea(title="分块内低秩近似", source_gaps=[g2.id], status="reviewed",
                     plan={"insight": "块内用低秩近似降低显存", "minimal_experiment": {"metrics": ["acc"], "baselines": ["baseline"], "hypothesis": "H1"},
                           "hypotheses": [{"statement": "same acc with less memory", "prediction": "≥0", "falsify": "<-0.01"}]}))
    i3 = ws.put(Idea(title="全局稀疏注意力", source_gaps=[g2.id], status="killed", kill_reason="与 Hybrid Attention 的方法与设置相同"))
    ws.write_json(idea_rel(i1.id, "contrast.json"), {
        "at": "2026-11-16T00:00:00", "idea": i1.id, "queries": ["simple baseline toy accuracy gap", "why simple nets underperform", "toy benchmark attention"],
        "scope": {"text": "在检索到的 2 篇最相近工作中未见相同的问题与设置", "routes": {"keyword": 2, "citation": 1}},
        "neighbours": [{"ref": "N1", "pid": lit.id, "title": lit.title, "year": 2022, "rows": [{"dim": "problem", "ours": "解释简单方法差距的来源", "theirs": "只报告了差距", "quote": "simple reaches 65.0% on toy", "quote_ok": True},
                                                                                                           {"dim": "evaluation", "ours": "三种子、置信区间", "theirs": "单次结果", "quote": "", "quote_ok": False}]},
                       {"ref": "N2", "pid": p3, "title": ws.get(p3).title, "year": 2021, "rows": []}],
        "claims": [{"claim": "解释差距来源", "neighbours": ["N1"], "backed_by": ["N1"], "status": "novel", "why": "N1 只报告差距"}], "verdict": "novel", "reason": "问题相近但设置与目标不同",
        "quotes": {"total": 1, "verified": 1}})
    ws.write_json("ideas/ranking.json", {"order": [i1.id, i2.id], "table": [
        {"id": i1.id, "title": i1.title, "points": 2, "wins": 2, "ties": 0, "losses": 0, "rubric": {"mean": 3.8}},
        {"id": i2.id, "title": i2.title, "points": 1, "wins": 1, "ties": 0, "losses": 1, "rubric": {"mean": 3.1}}]})
    trial = plan_trials(ws, k=1)[0]["experiment"]
    ws.write_json(exp_rel(trial, "analysis.json"), {"hypotheses": [{"id": ws.get(trial).hypotheses[0], "verdict": "supported", "reason": "下界高于最小有意义差"}]})
    collect_trials(ws, k=1)
    dec = mem.record(question="%s 是否首创？" % i1.id, chosen="first_in_scope", chosen_kind="other", reason="在其所知范围内未见", refs=[i1.id], mode="idea")
    judge_first(ws, i1.id, dec["id"], "first_in_scope")
    mem.record(question="推进哪个想法？", chosen=i1.id, chosen_kind="suggestion", refs=[i1.id], mode="idea")
    mem.record(question="是否否决 %s？" % i3.id, chosen="否决", chosen_kind="suggestion", refs=[i3.id], mode="idea")
    rm.handoff("idea", "experiment", [i1.id], "按最小实验检验")

    # ── Experiment: contract, run on the local executor, analysis, report, feedback ─
    spec = {**SPEC, "reproduction": {"level": "cell", "targets": [
        {"evidence": cell_b, "metric": "acc", "split": "test", "config": {"method": "baseline"}, "tolerance": 0.005},
        {"evidence": cell_o, "metric": "acc", "split": "test", "config": {"method": "ours"}, "tolerance": 0.005}]}}
    try:
        xid = create_experiment(ws, spec, HYPS)["experiment"]
    except Exception:  # noqa: BLE001 - a cell-level target with two cells may be refused; fall back to one table
        spec["reproduction"]["level"] = "table"
        xid = create_experiment(ws, spec, HYPS)["experiment"]
    ws.path(exp_rel(xid, "src", "main.py")).write_text(MAIN, encoding="utf-8")
    hids = ws.get(xid).hypotheses
    ws.write_json(exp_rel(xid, "plan.json"), {"command": "%s src/main.py --method {method} --seed {seed}" % PY,
                                               "matrix": {"method": ["baseline", "simple", "ours"]}, "seeds": [0, 1, 2], "timeout_s": 60,
                                               "tests": [{"hypothesis": hids[0], "metric": "acc", "split": "test", "treatment": {"method": "ours"},
                                                          "control": {"method": "baseline"}, "direction": "greater"}]})
    ctx = PipelineContext(ws=ws, llm=None, pid="PL-SAMPLE", kind="exp_run")
    asyncio.run(PIPELINES["exp_run"][0](ctx, {"experiment": xid}))
    analyze(ws, xid)
    asyncio.run(write_report(PipelineContext(ws=ws, llm=None, pid="PL-SAMPLE-R", kind="exp_report"), xid, {}))
    rm.start("experiment", policy="standard", inputs={"experiment": xid})
    build_map(ws)
    refresh(ws, force=True)
    return {"qcard": card.id, "papers": [p1, p2, p3, p4, p5], "lit": lit.id, "e_b": e_b, "e_s": e_s, "claim": cl.id, "gaps": [g1.id, g2.id],
            "ideas": [i1.id, i2.id, i3.id], "trial": trial, "experiment": xid, "cells": [cell_b, cell_o]}
