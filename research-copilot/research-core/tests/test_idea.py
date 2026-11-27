"""Idea stage graph end to end (I0–I7) on a small seeded topic with a scripted model, plus the
lifecycle hooks into experiments, the research map, and the incremental re-run."""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from research_core import papers_bridge
from research_core.conflicts import describe as describe_conflict
from research_core.evidence import evidence_from_passage
from research_core.gates import run_gate
from research_core.idea.common import check_plan, soften
from research_core.idea.lifecycle import handoff, kill, mark_testing, record_verdicts, revive, select
from research_core.idea.tournament import run_tournament, swiss_pairs
from research_core.llm import FakeLLM
from research_core.pipelines import PIPELINES, PipelineContext, describe
from research_core.research_map import build_map
from research_core.resilience import RCError
from research_core.runtime import FINALIZERS, RunManager
from research_core.schemas import Card, Conflict, Gap, Hypothesis, Idea, Passage, Source

describe()  # load the builtin kinds

ABS = {
    "flash": "We propose an IO-aware exact attention algorithm using tiling. It reaches 78.4% accuracy on ImageNet. "
             "A limitation is that it requires custom CUDA kernels.",
    "lin": "Linformer approximates self-attention with low-rank projections. It assumes attention matrices are low rank. "
           "It reports 74.1% accuracy on ImageNet.",
    "bird": "BigBird uses sparse attention patterns with global tokens. Long documents remain challenging because memory grows with sequence length.",
}
TITLES = {"flash": "FlashAttention: IO-aware exact attention", "lin": "Linformer: low-rank attention", "bird": "BigBird: sparse attention"}
TRITON = "Triton is a language and compiler for tiled neural network computations."


def ctx_for(ws, llm, kind, run_id=""):
    return PipelineContext(ws=ws, llm=llm, pid="PL-T%s" % kind, kind=kind, run_id=run_id)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def topic(ws):
    """Three papers with passages, evidence, cards, three gaps, an open conflict, taxonomy, matrix, screening."""
    ids: dict[str, str] = {}
    for k in ("flash", "lin", "bird"):
        # full text available: evidence located in it is verified, so it may serve as an idea's source basis (D1)
        src = ws.put(Source(title=TITLES[k], year=2022, abstract=ABS[k], access="fulltext"))
        p = ws.put(Passage(pid=src.id, page=1, section="Method", span=[0, len(ABS[k])], text=ABS[k]))
        ws.write_jsonl("corpus/papers/%s/pages.jsonl" % src.id, [{"page": 1, "text": ABS[k]}])
        ids[k], ids[k + "_p"] = src.id, p.id
    ev = {
        "E1": evidence_from_passage(ws, ids["flash_p"], "We propose an IO-aware exact attention algorithm using tiling", subject="this_paper", category="method"),
        "E2": evidence_from_passage(ws, ids["flash_p"], "A limitation is that it requires custom CUDA kernels", subject="this_paper", category="limitation"),
        "E3": evidence_from_passage(ws, ids["lin_p"], "It assumes attention matrices are low rank", subject="this_paper", category="setting"),
        "E4": evidence_from_passage(ws, ids["bird_p"], "Long documents remain challenging because memory grows with sequence length", subject="this_paper",
                                    category="limitation"),
        "E5": evidence_from_passage(ws, ids["flash_p"], "It reaches 78.4% accuracy on ImageNet", subject="this_paper"),
        "E6": evidence_from_passage(ws, ids["lin_p"], "It reports 74.1% accuracy on ImageNet", subject="this_paper"),
    }
    ids.update({k: v.id for k, v in ev.items()})
    ws.put_many([Card(pid=ids["flash"], fields={"method": {"text": "IO-aware tiling", "evidence": [ids["E1"]]},
                                                "limitations": {"text": "needs custom CUDA kernels", "evidence": [ids["E2"]]}}),
                 Card(pid=ids["lin"], fields={"assumptions": {"text": "attention is low rank", "evidence": [ids["E3"]]}}),
                 Card(pid=ids["bird"], fields={"limitations": {"text": "memory grows with length", "evidence": [ids["E4"]]}})])
    gaps = ws.put_many([Gap(kind="recurring_limitation", description="高效注意力依赖手写核且长序列显存增长", evidence=[ids["E2"], ids["E4"]], confidence=0.7),
                        Gap(kind="untested_setting", description="精确注意力只在 ImageNet 上评估", evidence=[ids["E5"]], confidence=0.5),
                        Gap(kind="scale_gap", description="超长文档上的注意力未被系统评估", evidence=[ids["E4"]], confidence=0.4),
                        Gap(kind="scale_gap", description="一个没有证据的缺口", evidence=[], confidence=0.1)])
    ids.update({"G1": gaps[0].id, "G2": gaps[1].id, "G3": gaps[2].id})
    cf = ws.put(Conflict(pair=[ids["E5"], ids["E6"]], key={"dataset": "ImageNet", "metric": "accuracy"}, values=[78.4, 74.1], cause="setting_diff"))
    ids["CF"] = cf.id
    ws.write_json("analysis/conflicts_view.json", {"conflicts": [describe_conflict(ws, cf)]})
    ws.write_json("analysis/taxonomy.json", {"families": [{"name": "IO 感知", "papers": [ids["flash"]]}, {"name": "低秩", "papers": [ids["lin"]]},
                                                          {"name": "稀疏", "papers": [ids["bird"]]}]})
    ws.write_json("analysis/matrix.json", {"columns": [{"id": "c1", "dataset": "ImageNet", "metric": "accuracy", "methods": 2}], "rows": []})
    ws.write_jsonl("corpus/screening.jsonl", [{"key": k, "title": TITLES[k], "decision": "include", "pid": ids[k]} for k in ("flash", "lin", "bird")])
    return ids


def plan_for(ids, title, *, falsify="throughput 差距大于 20%", failure_ev=None, claim="编译器自动生成 IO 感知分块核"):
    return {
        "title": title, "insight": "用编译器生成分块核，去掉手写核依赖", "source_gaps": [ids["G1"]], "evidence": [ids["E1"]],
        "assumptions": ["GPU 有共享内存"],
        "mechanism": {"failure": {"text": "手写核难以移植", "evidence": failure_ev if failure_ev is not None else [ids["E2"]]},
                      "change": "由编译器生成分块核", "observable": "预期在新硬件上无需手写核即可运行"},
        "hypotheses": [{"statement": "自动生成的分块核与手写核速度相当", "prediction": "throughput 差距小于 10%", "falsify": falsify,
                        "eval_unit": "kernel run", "rivals": [{"explanation": "差异来自内存带宽", "control": "带宽受限基准"}], "fairness": "同一 GPU"}],
        "related_roles": [{"pid": ids["flash"], "role": "core", "note": ""}], "interfaces": [],
        "minimal_experiment": {"hypothesis": "H1", "data": "合成长序列", "baselines": ["手写核", "带宽受限基准"], "metrics": ["throughput"],
                               "scale": "单卡", "cost": "2 GPU 时"},
        "kill_criteria": ["差距大于 20%"],
        "resources_risks": {"resources": "1 GPU", "risks": ["编译器不支持"], "settings": [{"name": "序列长度", "value": "4096", "basis": "paper"}]},
        "novelty_claims": [claim],
    }


TA, TB, TC, TD, TE = "分块精确注意力的无核实现", "解释 ImageNet 准确率分歧的设置变量", "借鉴外存连接算法的注意力分块", "放弃低秩假设的注意力近似", "分块与稀疏模式的组合"


def make_handler(ids, *, pair_bias=False):
    def handler(role, msgs, prompt_id):
        user = msgs[-1]["content"]
        if prompt_id == "idea_adjacent@1":
            return {"queries": ["external memory join algorithms"]}
        if prompt_id.startswith("idea_lens_"):
            lens = prompt_id[len("idea_lens_"):-2]
            seeds = {
                "gap_filling": [{"title": TA, "insight": "用编译器自动生成分块核", "gaps": [ids["G1"]], "evidence": [ids["E1"], ids["E2"], "EV-9999"]}],
                "conflict_explaining": [{"title": TB, "insight": "批大小与增强设置解释分歧", "gaps": [ids["CF"]], "evidence": [ids["E5"], ids["E6"]]}],
                "cross_domain": [{"title": TC, "insight": "把外存连接的分块调度用于注意力", "gaps": [ids["G3"]], "external": ["10.1/db", "made-up"]},
                                 {"title": "没有出处的想法", "insight": "凭空", "gaps": ["G-9999"]}],
                "assumption_inversion": [{"title": TD, "insight": "不假设低秩", "gaps": [ids["G2"]], "evidence": [ids["E3"]]}],
                "failure_analysis": [{"title": TA, "insight": "用编译器自动生成分块核", "gaps": [ids["G1"]], "evidence": [ids["E2"]]}],
                "complement_combining": [{"title": TE, "insight": "分块降低 IO，稀疏降低长序列显存", "gaps": [ids["G1"], ids["G3"]], "evidence": [ids["E1"], ids["E4"]]}],
            }[lens]
            if lens == "cross_domain":
                assert "10.1/db" in user          # adjacent-field papers reach the lens
            return {"seeds": seeds}
        if prompt_id == "idea_seed_score@1":
            score = {TA: 4.5, TB: 3, TC: 4, TD: 2, TE: 4}
            items = []
            for line in user.splitlines():
                sid, title = line.split(" | ")[:2]
                v = score.get(title, 1)
                items.append({"id": sid, "scores": {k: v for k in ("novelty", "soundness", "feasibility", "impact", "falsifiability", "cost")}})
            return {"items": items}
        if prompt_id == "idea_plan@1":
            title = re.search(r"\[种子\](.+)", user).group(1).strip()
            if title == TC:
                return plan_for(ids, title, falsify="")                       # structure problem → targeted rewrite
            if title == TB:
                return plan_for(ids, title, failure_ev=["EV-9999"], claim="设置变量解释准确率分歧")
            if title == TE:
                return plan_for(ids, title, claim="分块与稀疏模式组合")
            return plan_for(ids, title)
        if prompt_id in ("idea_fix_field@1", "idea_review_fix@1"):
            field = re.search(r"\[字段\](\w+)", user).group(1)
            cur = json.loads(user.split("[当前值]\n", 1)[1].split("\n[整份蓝图]", 1)[0])
            if field == "hypotheses":
                return {"value": [{**h, "falsify": h.get("falsify") or "throughput 差距大于 20%"} for h in cur]}
            if field == "mechanism":
                return {"value": {**cur, "failure": {"text": cur["failure"]["text"], "evidence": [ids["E2"]]}}}
            if field == "minimal_experiment":
                return {"value": {**cur, "baselines": cur["baselines"] + ["消融：去掉稀疏模式"]}}
            return {"value": cur}
        if prompt_id == "novelty_queries@1":
            return {"queries": ["io aware attention compiler"]}
        if prompt_id == "novelty_contrast@1":
            refs = dict((t.strip(), r) for r, t in re.findall(r"^(N\d+) \| (.+?)（", user, re.M))
            triton = next(r for t, r in refs.items() if t.startswith("Triton"))
            flash = next(r for t, r in refs.items() if t.startswith("FlashAttention"))
            if TA in user:
                return {"neighbours": [{"ref": triton, "rows": [{"dim": "mechanism", "ours": "编译器生成分块核", "theirs": "tiled compiler", "quote": TRITON}]}],
                        "claims": [{"claim": "编译器自动生成 IO 感知分块核", "neighbours": [triton], "status": "done", "why": "Triton 已做"}], "verdict": "done",
                        "reason": "Triton 已覆盖"}
            if TC in user:
                return {"neighbours": [{"ref": triton, "rows": [{"dim": "mechanism", "ours": "外存连接", "theirs": "x", "quote": "a sentence that is nowhere"}]}],
                        "claims": [{"claim": "编译器自动生成 IO 感知分块核", "neighbours": [triton], "status": "done"}], "verdict": "done"}
            if TE in user:
                return {"neighbours": [{"ref": flash, "rows": [{"dim": "mechanism", "ours": "分块+稀疏", "theirs": "只有分块",
                                                                "quote": "We propose an IO-aware exact attention algorithm using tiling"}]}],
                        "claims": [{"claim": "分块与稀疏模式组合", "neighbours": [flash], "status": "novel", "why": "最近邻只有分块"}], "verdict": "novel"}
            return {"neighbours": [], "claims": [{"claim": "设置变量解释准确率分歧", "neighbours": [], "status": "incremental"}], "verdict": "incremental"}
        if prompt_id == "idea_review@1":
            if TE in user and "消融" not in user:
                return {"issues": [{"field": "minimal_experiment", "issue": "没有消融，无法归因到稀疏模式", "severity": "high"},
                                   {"field": "overall", "issue": "整体偏弱", "severity": "medium"}]}
            return {"issues": []}
        if prompt_id == "idea_rubric@1":
            v = 8 if TE in user else 7 if TC in user else 6
            return {"scores": {k: {"score": v, "reason": "r"} for k in ("novelty", "soundness", "feasibility", "impact", "falsifiability", "cost")}}
        if prompt_id == "idea_pair@1":
            a_part = user.split("[B]")[0]
            if pair_bias:
                return {"winner": "A", "reason": "位置偏差"}
            if TE in user:
                return {"winner": "A" if TE in a_part else "B", "reason": "组合更可行"}
            return {"winner": "A", "reason": "位置偏差"}
        if prompt_id == "idea_write@1":
            return {"title": "分块与稀疏模式的组合注意力", "sections": [
                {"key": "phenomenon", "sentences": [
                    {"text": "FlashAttention 提出了 IO 感知的精确注意力分块算法。", "evidence": [ids["E1"]], "kind": "claim"},
                    {"text": "该方法在 ImageNet 上达到 99.9% 的准确率。", "evidence": [ids["E5"]], "kind": "claim"}]},
                {"key": "gap", "sentences": [{"text": "长文档上显存随序列长度增长。", "evidence": [ids["E4"]], "kind": "claim"}]},
                {"key": "idea", "sentences": [{"text": "拟把分块与稀疏模式组合。", "kind": "design"},
                                              {"text": "结果表明组合方法显著提升吞吐。", "kind": "design"}]},
                {"key": "test", "sentences": [{"text": "H1 预期吞吐提升超过 10%。", "kind": "design"}]},
                {"key": "boundary", "sentences": [{"text": "若吞吐差距小于 2% 则放弃。", "kind": "design"}]},
                {"key": "novelty", "sentences": [{"text": "与最近邻的差异在于引入稀疏模式。", "kind": "design"}]}]}
        raise AssertionError("unexpected prompt %s" % prompt_id)
    return handler


@pytest.fixture()
def search(monkeypatch):
    async def fake(query, **kw):
        return {"results": [{"title": "Triton: an intermediate language and compiler for tiled computations", "doi": "10.1/db", "year": 2019,
                             "abstract": TRITON}]}
    monkeypatch.setattr(papers_bridge, "search", fake)


def test_plan_checks_and_wording(ws, topic):
    good = plan_for(topic, "t")
    assert check_plan(ws, good) == []
    bad = plan_for(topic, "t", falsify="", failure_ev=[])
    bad["mechanism"]["observable"] = "结果表明吞吐显著提升"
    bad["minimal_experiment"]["metrics"] = []
    bad["resources_risks"]["settings"][0]["basis"] = ""
    bad["source_gaps"] = ["G-9999"]
    bad["kill_criteria"] = []
    fields = {(p["field"], p["severity"]) for p in check_plan(ws, bad)}
    assert {("hypotheses", "high"), ("mechanism", "high"), ("mechanism", "medium"), ("minimal_experiment", "high"), ("resources_risks", "medium"),
            ("source_gaps", "high"), ("kill_criteria", "high")} <= fields
    assert soften("结果表明组合方法显著提升吞吐，已验证。") == "预期组合方法提升吞吐，有待验证。"


def test_idea_stage_graph_end_to_end(ws, topic, search):
    ids = topic
    llm = FakeLLM(make_handler(ids))
    rm = RunManager(ws)
    run_id = rm.start("idea", policy="autonomous", inputs={"topic": "高效注意力"})["run_id"]
    c = lambda kind: ctx_for(ws, llm, kind, run_id)  # noqa: E731

    # I0
    r = run(PIPELINES["idea_context"][0](c("idea_context"), {}))
    pack = ws.read_json("ideas/context.json")
    assert len(pack["gaps"]) == 3 and pack["conflicts"][0]["id"] == ids["CF"] and pack["bootstrap"] == {} and "缺口 3" in r["summary"]
    assert {x["pid"] for x in pack["cards"]} == {ids["flash"], ids["lin"], ids["bird"]}
    assert rm.submit("I0-context")["status"] == "passed"

    # I1
    r = run(PIPELINES["idea_lenses"][0](c("idea_lenses"), {"count": 2}))
    seeds = ws.read_jsonl("ideas/seeds.jsonl")
    by_title = {}
    for s in seeds:
        by_title.setdefault(s["title"], []).append(s)
    assert not by_title["没有出处的想法"][0]["sourced"]
    assert by_title[TA][1]["dup_of"] == by_title[TA][0]["id"] and set(by_title[TA][0]["lenses"]) == {"gap_filling", "failure_analysis"}
    assert "EV-9999" not in by_title[TA][0]["evidence"] and by_title[TC][0]["external"] == ["10.1/db"]
    short = ws.read_json("ideas/shortlist.json")
    assert [next(s["title"] for s in seeds if s["id"] == i) for i in short["shortlist"]] == [TA, TC, TE, TB]
    assert short["external"][0]["id"] == "10.1/db" and run_gate("seeds_have_sources", ws, {}, {})["ok"] is False   # one unsourced seed is on file
    seeds = [s for s in seeds if s["sourced"]]
    ws.write_jsonl("ideas/seeds.jsonl", seeds)
    assert rm.submit("I1-diverge")["status"] == "passed"

    # I2
    r = run(PIPELINES["idea_blueprint"][0](c("idea_blueprint"), {}))
    ideas = {i.title: i for i in ws.query("idea")}
    assert set(ideas) == {TA, TB, TC, TE} and "结构检查通过 4" in r["summary"]
    assert ideas[TC].plan["rewrites"] == ["hypotheses"] and ideas[TB].plan["rewrites"] == ["mechanism"]
    assert ideas[TB].plan["mechanism"]["failure"]["evidence"] == [ids["E2"]] and ideas[TC].plan["hypotheses"][0]["falsify"]
    assert ws.path("ideas/%s/plan.json" % ideas[TA].id).exists() and run_gate("plans_structured", ws, {}, {})["ok"]
    again = run(PIPELINES["idea_blueprint"][0](c("idea_blueprint"), {}))
    assert again["outputs"] == []                                             # finished seeds are not redone
    assert rm.submit("I2-blueprint")["status"] == "passed"

    # I3: A was done before (verified quote) → killed; C claims "done" on an unverifiable quote → kept for checking
    r = run(PIPELINES["novelty"][0](c("novelty"), {}))
    ideas = {i.title: i for i in ws.query("idea")}
    assert ideas[TA].status == "killed" and "Triton" in ideas[TA].kill_reason
    ca = ws.read_json("ideas/%s/contrast.json" % ideas[TA].id)
    assert ca["verdict"] == "done" and ca["quotes"] == {"total": 1, "verified": 1} and ca["neighbours"][0]["origin"] in ("corpus", "external")
    cc = ws.read_json("ideas/%s/contrast.json" % ideas[TC].id)
    assert ideas[TC].status != "killed" and cc["verdict"] == "needs_check" and cc["claims"][0]["status"] == "needs_check"
    ce = ws.read_json("ideas/%s/contrast.json" % ideas[TE].id)
    assert ce["verdict"] == "novel" and ce["quotes"]["verified"] == 1 and "淘汰（已有人做）1" in r["summary"]
    assert run_gate("novelty_checked", ws, {}, {})["ok"]
    assert rm.submit("I3-novelty")["status"] == "passed"

    # I4: E's high issue is fixed in its field; the unmapped critic issue is kept but not acted on
    r = run(PIPELINES["idea_review"][0](c("idea_review"), {}))
    re_ = ws.read_json("ideas/%s/review.json" % ideas[TE].id)
    issues = {i["issue"]: i for i in re_["issues"]}
    assert issues["没有消融，无法归因到稀疏模式"]["resolved"] and not issues["整体偏弱"]["mapped"]
    assert any("消融" in b for b in ws.get(ideas[TE].id).plan["minimal_experiment"]["baselines"])
    rc_ = ws.read_json("ideas/%s/review.json" % ideas[TC].id)
    assert any(i["field"] == "novelty_claims" and i["source"] == "program" for i in rc_["issues"])
    assert ws.get(ideas[TE].id).status == "reviewed" and run_gate("no_high_severity", ws, {}, {})["ok"]
    assert rm.submit("I4-review")["status"] == "passed"

    # I5: rubric + Swiss rounds with swapped positions
    r = run(PIPELINES["idea_tournament"][0](c("idea_tournament"), {}))
    rank = ws.read_json("ideas/ranking.json")
    assert rank["order"][0] == ideas[TE].id and set(rank["order"]) == {ideas[TB].id, ideas[TC].id, ideas[TE].id}
    assert all(m["consistent"] for m in rank["matches"]) and rank["table"][0]["wins"] == 2
    cp = rm.submit("I5-rank")
    assert cp["status"] == "checkpoint"
    rm.resolve(cp["checkpoint"]["id"], "approve", note="选组合")
    select(ws, ideas[TE].id, "用户选择")
    with pytest.raises(RCError):
        select(ws, ideas[TA].id)

    # I6
    r = run(PIPELINES["idea_write"][0](c("idea_write"), {}))
    chk = ws.read_json("ideas/%s/idea_check.json" % ideas[TE].id)
    md = ws.read_text("ideas/%s/idea.md" % ideas[TE].id)
    assert chk["ok"] and chk["deleted"] == 1 and chk["softened"] == 1 and "99.9" not in md and "显著" not in md and "[1]" in md
    assert "## 现象" in md and "## 新意" in md and "参考文献" in md
    assert rm.submit("I6-write", outputs={"idea": ideas[TE].id})["status"] == "passed"

    # I7
    ho = handoff(ws, ideas[TE].id)
    assert ho["spec"]["metrics"][0]["name"] == "throughput" and any("简单替代" in t for t in ho["todo"])
    assert ws.read_json(".rc/pending_handoff.json")["to_mode"] == "experiment"
    with pytest.raises(RCError):
        handoff(ws, ideas[TA].id)
    assert rm.submit("I7-handoff")["status"] == "passed"
    fin = rm.finalize()
    assert fin["level"] == "D5-written" and fin["missing"] == [] and fin["deliverable"] == "ideas/deliverable.md" and "finalizer_error" not in fin
    assert "分块与稀疏模式的组合注意力" in ws.read_text("ideas/deliverable.md")

    # lifecycle: the experiment carries the idea; verdicts come back
    from research_core.exp.registry import create_experiment
    spec = {**ho["spec"], "baselines": ho["spec"]["baselines"] + [{"name": "simple", "simple": True}]}
    x = create_experiment(ws, spec, ho["hypotheses"], idea=ideas[TE].id)
    assert ws.get(ideas[TE].id).status == "testing" and ws.get(ideas[TE].id).plan["experiments"] == [x["experiment"]]
    h = ws.get(x["hypotheses"][0])
    assert isinstance(h, Hypothesis) and h.idea == ideas[TE].id
    assert record_verdicts(ws, x["experiment"], [{"id": h.id, "verdict": "refuted", "reason": "r"}, {"id": "H-9999", "verdict": "supported"}]) == [ideas[TE].id]
    assert ws.get(ideas[TE].id).status == "refuted"
    record_verdicts(ws, x["experiment"], [{"id": h.id, "verdict": "supported", "reason": "r2"}])
    e = ws.get(ideas[TE].id)
    assert e.status == "supported" and len(e.plan["tests"]) == 1

    # the research map
    m = build_map(ws)
    sig = {s["signal"]: s for s in m["suggestions"]}
    assert ids["G2"] in sig["gap_without_idea"]["refs"] and "selected_idea_without_experiment" not in sig
    assert {"from": ideas[TE].id, "to": x["experiment"], "kind": "tested_by"} in m["edges"]
    assert m["counts"]["ideas_by_status"]["killed"] == 1 and ws.read_json(".rc/map.json")["counts"]["ideas"] == 4


def test_lifecycle_helpers_and_map_signals(ws, topic):
    i = ws.put(Idea(title="t", plan=plan_for(topic, "t"), source_gaps=[topic["G1"]]))
    with pytest.raises(RCError):
        kill(ws, i.id, " ")
    kill(ws, i.id, "不可行")
    assert ws.get(i.id).status == "killed"
    revive(ws, i.id)
    assert ws.get(i.id).status == "draft" and ws.get(i.id).plan["revived"][0]["kill_reason"] == "不可行"
    select(ws, i.id)
    m = build_map(ws)
    sig = {s["signal"]: s for s in m["suggestions"]}
    assert sig["selected_idea_without_experiment"]["refs"] == [i.id]
    mark_testing(ws, i.id, "X-0001")
    mark_testing(ws, "I-9999", "X-0001")
    assert ws.get(i.id).status == "testing"
    ws.write_json("report/survey.json", {"verification": {"by_status": {"unsupported": 2}}})
    ws.write_jsonl("corpus/screening.jsonl", ws.read_jsonl("corpus/screening.jsonl") + [{"key": "new", "decision": "include", "pid": "P-0099"}])
    sig = {s["signal"]: s for s in build_map(ws)["suggestions"]}
    assert "综述 2 句未获支持" in sig["unsupported_or_broken"]["text"] and sig["new_papers_not_synthesized"]["refs"] == ["P-0099"]
    with pytest.raises(RCError):
        select(ws, "I-9999")


def test_tournament_cancels_position_bias(ws, topic):
    for t in ("甲", "乙", "丙", "丁"):
        ws.put(Idea(title=t, plan=plan_for(topic, t), status="reviewed"))
    llm = FakeLLM(make_handler(topic, pair_bias=True))
    run(run_tournament(ctx_for(ws, llm, "idea_tournament"), {"rounds": 2}))
    rank = ws.read_json("ideas/ranking.json")
    assert rank["matches"] and rank["position_disagreements"] == len(rank["matches"]) and all(m["result"] == "tie" for m in rank["matches"])
    pairs, bye = swiss_pairs(["a", "b", "c"], {"a": 1, "b": 0, "c": 1}, {frozenset(("a", "c"))})
    assert bye == "b" and pairs == [("a", "c")]
    pairs, bye = swiss_pairs(["a", "b", "c", "d"], {"a": 1, "b": 1, "c": 0, "d": 0}, {frozenset(("a", "b"))})
    assert bye is None and pairs == [("a", "c"), ("b", "d")]
    with pytest.raises(RCError):
        run(run_tournament(ctx_for(ws, None, "idea_tournament"), {}))


def test_context_bootstrap_from_corpus(ws, topic, monkeypatch):
    from research_core.idea import context as ictx
    calls = []

    async def fake_extract(ctx, args):
        calls.append(("extract", tuple(args["pids"])))
        return {"summary": "抽取 %d" % len(args["pids"])}

    async def fake_synth(ctx, args):
        calls.append(("synthesize",))
        ws.put(Gap(kind="scale_gap", description="新缺口", evidence=[topic["E1"]]))
        return {"summary": "综合"}

    import research_core.survey.extract as sx
    import research_core.survey.synthesize as ss
    monkeypatch.setattr(sx, "run_extract", fake_extract)
    monkeypatch.setattr(ss, "run_synthesize", fake_synth)
    ws.delete(topic["G3"])                                   # two evidenced gaps left → bootstrap
    newp = ws.put(Source(title="New paper", abstract="x"))
    ws.write_jsonl("corpus/screening.jsonl", ws.read_jsonl("corpus/screening.jsonl") + [{"key": "n", "decision": "include", "pid": newp.id}])
    res = run(ictx.run_context(ctx_for(ws, FakeLLM(lambda *a: {}), "idea_context"), {}))
    pack = ws.read_json("ideas/context.json")
    assert calls == [("extract", (newp.id,)), ("synthesize",)] and pack["bootstrap"]["steps"] == ["抽取 1", "综合"] and "补建" in res["summary"]
    assert len(pack["gaps"]) == 3
    with pytest.raises(RCError):                             # building gaps needs a model
        ws.delete(pack["gaps"][0]["id"])
        run(ictx.run_context(ctx_for(ws, None, "idea_context"), {}))
    skipped = run(ictx.run_context(ctx_for(ws, None, "idea_context"), {"no_bootstrap": True}))
    assert "缺口 2" in skipped["summary"]


def test_context_quick_subset_needs_topic(ws, monkeypatch):
    from research_core.idea import context as ictx
    with pytest.raises(RCError) as e:
        run(ictx.run_context(ctx_for(ws, FakeLLM(lambda *a: {}), "idea_context"), {}))
    assert "topic" in str(e.value)
    steps = []

    async def fake(name):
        async def fn(ctx, args):
            steps.append((name, args.get("depth")))
            if name == "screen":
                src = ws.put(Source(title="S", abstract="a"))
                ws.write_jsonl("corpus/screening.jsonl", [{"key": "k", "decision": "include", "pid": src.id}])
            return {"summary": name}
        return fn

    import research_core.survey.extract as sx
    import research_core.survey.retrieve as sr
    import research_core.survey.screen as sc
    import research_core.survey.synthesize as ss
    monkeypatch.setattr(sr, "run_retrieve", run(fake("retrieve")))
    monkeypatch.setattr(sc, "run_screen", run(fake("screen")))
    monkeypatch.setattr(sx, "run_extract", run(fake("extract")))
    monkeypatch.setattr(ss, "run_synthesize", run(fake("synthesize")))

    def handler(role, msgs, prompt_id):
        assert prompt_id == "idea_quick_plan@1"
        return {"facets": [{"name": "m", "queries": ["efficient attention"]}]}
    res = run(ictx.run_context(ctx_for(ws, FakeLLM(handler), "idea_context"), {"topic": "高效注意力"}))
    assert [s[0] for s in steps] == ["retrieve", "screen", "extract", "synthesize"] and steps[0][1] == "quick"
    assert ws.read_json("brief/query_plan.json")["facets"][0]["queries"] == ["efficient attention"]
    assert ws.query("requirement")[0].text == "高效注意力" and "补建" in res["summary"]


def test_incremental_rerun(ws, topic, monkeypatch):
    from research_core.survey import incremental as inc
    newp = ws.put(Source(title="Performer: kernel attention", abstract="Performer approximates softmax kernels.", year=2021))
    seen = []

    async def fake_extract(ctx, args):
        seen.append(tuple(args["pids"]))
        return {"summary": "抽取"}

    async def fake_synth(ctx, args):
        tax = ws.read_json("analysis/taxonomy.json")
        tax["families"][1]["papers"].append(newp.id)
        ws.write_json("analysis/taxonomy.json", tax)
        ws.write_json("analysis/matrix.json", {"columns": [{"id": "c1"}, {"id": "c2"}], "rows": []})
        ws.put(Gap(kind="untested_setting", description="核近似未在长文档评估", evidence=[topic["E4"]]))
        return {"summary": "综合"}

    monkeypatch.setattr(inc, "run_extract", fake_extract)
    monkeypatch.setattr(inc, "run_synthesize", fake_synth)
    ws.write_json("report/outline.json", {"sections": [{"id": "s1", "heading": "低秩近似方法", "claims": []}, {"id": "s2", "heading": "稀疏", "claims": []},
                                                       {"id": "s9", "heading": "缺口", "kind": "gaps", "claims": []}]})
    ws.write_json("report/survey.json", {"sections": []})
    llm = FakeLLM(lambda *a: {})
    assert run(inc.run_incremental(ctx_for(ws, llm, "incremental"), {}))["outputs"] == []        # nothing new yet
    with pytest.raises(RCError):
        run(inc.run_incremental(ctx_for(ws, llm, "incremental"), {"pids": ["P-9999"]}))
    res = run(inc.run_incremental(ctx_for(ws, llm, "incremental"), {"pids": [newp.id]}))
    rep = ws.read_json("analysis/incremental.json")
    assert seen == [(newp.id,)] and rep["new_papers"] == [newp.id] and rep["manual"] == [newp.id]
    assert rep["new_columns"] == ["c2"] and len(rep["new_gaps"]) == 1 and rep["grown_families"] == ["低秩"]
    assert rep["sections_to_rewrite"] == ["s1", "s9"] and ws.read_json("report/survey.json")["stale"]["sections"] == ["s1", "s9"]
    assert "新论文 1" in res["summary"] and "incremental" in PIPELINES
    with pytest.raises(RCError):
        run(inc.run_incremental(ctx_for(ws, None, "incremental"), {}))


def test_finalizer_levels_and_gates(ws, topic):
    assert "assemble_ideas" in FINALIZERS
    i = ws.put(Idea(title="想法甲", plan={**plan_for(topic, "想法甲"), "check": {"ok": True}, "novelty": {"verdict": "novel"}}, status="selected"))
    ws.write_jsonl("ideas/seeds.jsonl", [{"id": "S-001", "lens": "gap_filling", "title": "种子", "insight": "x", "gaps": [topic["G1"]], "evidence": [],
                                          "sourced": True}])
    ws.write_json("ideas/ranking.json", {"order": [i.id], "table": [{"id": i.id, "title": "想法甲", "points": 1, "rubric": {"mean": 7}}]})
    for level, needle in (("D1-seeds", "种子"), ("D2-plans", "想法甲"), ("D4-ranked", "| 1 |"), ("D5-written", "全部想法"), ("", "尚未")):
        out = FINALIZERS["assemble_ideas"](ws, {"level": level, "inputs": {}})
        assert needle in ws.read_text(out["deliverable"]), level
    g = run_gate("idea_doc_checked", ws, {}, {"idea": i.id})
    assert not g["ok"] and "idea.md" in g["message"]
    ws.write_text("ideas/%s/idea.md" % i.id, "# x")
    ws.write_json("ideas/%s/idea_check.json" % i.id, {"ok": False, "unsupported": 2, "result_wording_left": ["x"], "missing_sections": ["边界"]})
    g = run_gate("idea_doc_checked", ws, {}, {})
    assert not g["ok"] and "2 句论断未获支持" in g["message"] and "边界" in g["message"]
    assert run_gate("ranking_exists", ws, {}, {})["ok"]
    assert not run_gate("handoff_exists", ws, {}, {})["ok"]


def test_idea_tools(ws, topic):
    from mcp.server.mcpserver.exceptions import ToolError
    from research_core.mcp import corpus_server as s
    root = str(ws.root)
    a = ws.put(Idea(title="甲", plan={**plan_for(topic, "甲"), "check": {"ok": True}}, source_gaps=[topic["G1"]], status="reviewed"))
    b = ws.put(Idea(title="乙", plan=plan_for(topic, "乙"), source_gaps=[topic["G2"]]))
    lst = s.rc_idea_list(root)
    assert [i["id"] for i in lst["ideas"]] == [a.id, b.id] and lst["ranking"] == []
    assert [i["id"] for i in s.rc_idea_list(root, status="reviewed")["ideas"]] == [a.id]
    got = s.rc_idea_get(root, a.id)
    assert got["title"] == "甲" and got["contrast"] is None and got["files"] == {}
    up = s.rc_idea_update(root, b.id, "hypotheses", [{"statement": "s", "prediction": "throughput", "falsify": "", "rivals": []}])
    assert not up["check"]["ok"] and any(p["field"] == "hypotheses" for p in up["check"]["problems"])
    up = s.rc_idea_update(root, b.id, "source_gaps", [topic["G3"], "G-9999"])
    assert ws.get(b.id).source_gaps == [topic["G3"]]
    with pytest.raises(ToolError):
        s.rc_idea_update(root, b.id, "title", "x")
    assert s.rc_idea_select(root, a.id, "用户选择")["status"] == "selected"
    assert s.rc_idea_kill(root, b.id, "不可行")["status"] == "killed"
    assert s.rc_idea_revive(root, b.id)["status"] == "draft"
    ho = s.rc_idea_handoff(root, a.id)
    assert ho["handoff"].startswith("HO-") and ho["draft"].endswith("experiment_draft.json")
    assert set(s.rc_idea_get(root, a.id)["files"]) == {"draft"}
    m = s.rc_map(root)
    assert m["file"] == ".rc/map.json" and m["counts"]["ideas"] == 2
    with pytest.raises(ToolError):
        s.rc_idea_get(root, "I-9999")


def test_map_refreshes_after_pipelines_and_finalize(ws, topic):
    from research_core.pipelines import PipelineRunner, pipeline

    @pipeline("t_touch", "test")
    async def touch(ctx, args):
        ctx.ws.put(Idea(title="新想法", plan={}, source_gaps=[topic["G1"]]))
        return {"summary": "ok"}

    async def go():
        r = PipelineRunner()
        st = r.start(ws, "t_touch", {}, None)
        await r.tasks[st["id"]][0]
    run(go())
    m = ws.read_json(".rc/map.json")
    assert m["counts"]["ideas"] == 1 and {"from": topic["G1"], "to": ws.query("idea")[0].id, "kind": "inspires"} in m["edges"]
    ws.path(".rc/map.json").unlink()
    rm = RunManager(ws)
    rm.start("idea", policy="autonomous")
    rm.finalize()
    assert ws.read_json(".rc/map.json")["counts"]["gaps"] == 4
    PIPELINES.pop("t_touch", None)
