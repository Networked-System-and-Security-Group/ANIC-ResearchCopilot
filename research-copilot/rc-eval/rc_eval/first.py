"""First results of the S8 measures on synthetic data (framework check only; implementation plan D3).

    python -m rc_eval first --out first-results/<dir>

Builds the synthetic sample corpus and the synthetic full-loop topic (research-core `tests/sample_topic.py`),
runs E8 (four trust dimensions), E9 (lineage against an invented "human survey"), E10 (question-card
completeness), E11 (trials, reproduction, traceable numbers, rerun consistency), and prepares the material of
the two human procedures (blind review, verification timing). The model is a scripted stand-in: the
entailment judge always says "supported" and the self-check baseline flags nothing. None of these numbers
says anything about the system's effect; they show that every measure has a data format, a command and output.

`<out>/digest/` holds the small files worth keeping (summaries, reports, prepared human material); the rest
(workspaces, cases) stays under `<out>/`.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT.parent / "research-core"
NOTE = "合成样例 + 脚本化模型：只检验评测框架能运行并产出结果，不代表系统效果；真实结果待服务机器上的真实运行与标注数据。"


def scripted(role: str, msgs: list, prompt_id: str) -> Any:
    if prompt_id.startswith("entail"):
        return {"verdict": "supported"}
    if prompt_id == "eval_dims@1":
        return {"attribution": False, "condition": False, "strength": False, "scope": False}
    raise AssertionError("unexpected prompt %s" % prompt_id)


def _llm(ledger: Any) -> Any:
    from research_core.llm import FakeLLM
    return FakeLLM(scripted, ledger=ledger)


def _sample_topic(dst: Path) -> Path:
    sys.path[:0] = [str(CORE / "tests")]
    import sample_topic
    from research_core.workspace import Workspace
    if dst.exists():
        shutil.rmtree(dst)
    ws = Workspace(str(dst))
    ws.init(sample_topic.TOPIC)
    sample_topic.build(ws)
    ws.close()
    return dst


def _e9_case(ws: Path) -> dict:
    t = {"dense": "Dense Attention: the transformer baseline", "tiled": "Tiled Attention: IO-aware exact attention",
         "low": "Low-rank Attention: linear complexity by projection", "tiled2": "Tiled Attention 2: better parallelism",
         "hybrid": "Hybrid Attention: tiles with low-rank blocks"}
    return {"id": "e9-synthetic", "topic": "长序列注意力（合成）", "workspace": str(ws), "survey": {"title": "（虚构的人工综述，仅用于检验框架）"},
            "branches": [{"name": "精确注意力", "papers": [t["dense"], t["tiled"], t["tiled2"]]},
                         {"name": "近似注意力", "papers": [t["low"], "Kernel Attention: random features"]},
                         {"name": "稀疏注意力", "papers": ["Sparse Transformer: strided patterns", "Longformer: local and global attention"]}],
            "core": [t["dense"], t["tiled"], t["hybrid"], "Longformer: local and global attention"],
            "relations": [{"citing": t["tiled"], "cited": t["dense"], "kind": "improves"}, {"citing": t["low"], "cited": t["dense"], "kind": "compares"},
                          {"citing": t["tiled2"], "cited": t["tiled"], "kind": "extends"}, {"citing": t["hybrid"], "cited": t["tiled"], "kind": "combines"},
                          {"citing": t["hybrid"], "cited": t["low"], "kind": "extends"},
                          {"citing": "Longformer: local and global attention", "cited": t["dense"], "kind": "improves"}]}


def first_results(out: str | Path) -> dict:
    from .cli import run
    from .human import blind_make, timing_make
    from .loop import loop_report, rerun
    out = Path(out).resolve()
    digest = out / "digest"
    digest.mkdir(parents=True, exist_ok=True)
    data = out / "data"
    data.mkdir(exist_ok=True)
    sys.path[:0] = [str(ROOT / "datasets" / "samples")]
    import make_corpus
    make_corpus.build(data / "corpus")
    for f in ("E8.jsonl", "E10.jsonl"):
        shutil.copy(ROOT / "datasets" / "samples" / f, data / f)
    topic = _sample_topic(out / "work" / "sample-topic")
    (data / "E9.jsonl").write_text(json.dumps(_e9_case(topic), ensure_ascii=False) + "\n", encoding="utf-8")
    with (data / "E10.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"id": "e10-workspace", "before": {"question": "长序列注意力怎么省显存"}, "workspace": str(topic)}, ensure_ascii=False) + "\n")
    summary: dict[str, Any] = {"note": NOTE}
    for set_id in ("E8", "E9", "E10"):
        run_dir, s = asyncio.run(run(set_id, str(data / ("%s.jsonl" % set_id)), None, str(out / "runs"), llm_factory=_llm, run_id="first-" + set_id))
        summary[set_id] = s
        shutil.copy(run_dir / "report.md", digest / ("%s-report.md" % set_id))
        shutil.copy(run_dir / "summary.json", digest / ("%s-summary.json" % set_id))
        shutil.copy(run_dir / "cases.jsonl", digest / ("%s-cases.jsonl" % set_id))
    xid = max((p.name for p in (topic / "experiments").iterdir() if (p / "reproduction.json").exists()), default="")
    rr = rerun(topic, xid, out / "work") if xid else None
    summary["E11"] = loop_report([topic], {str(topic): rr} if rr else None)
    (digest / "E11-loop.json").write_text(json.dumps(summary["E11"], ensure_ascii=False, indent=1), encoding="utf-8")
    card = json.loads((topic / "brief" / "qcards.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    items = data / "blind-items.jsonl"
    items.write_text(json.dumps({"id": "qc-1", "kind": "qcard", "arms": {
        "system": {k: card.get(k) for k in ("object", "question", "scope", "criteria", "nearest")},
        "baseline": {"question": "长序列注意力怎么省显存"}}}, ensure_ascii=False) + "\n", encoding="utf-8")
    summary["blind"] = blind_make(items, digest / "blind")
    summary["timing"] = timing_make(topic, digest / "timing", n=20)
    (digest / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (digest / "README.md").write_text(render_digest(summary), encoding="utf-8")
    return summary


def _p(v: Any) -> str:
    return "—" if v is None else ("%.0f%%" % (v * 100) if isinstance(v, float) else str(v))


def render_digest(s: dict) -> str:
    e8 = s["E8"]
    e9, e10, e11 = s["E9"]["S"], s["E10"]["S"], s["E11"]
    lines = ["# rc-eval 第一份结果（框架检验）", "", "> " + NOTE, "",
             "| 项 | 指标 | 结果 | 命令 |", "|---|---|---|---|"]
    for cfg in ("S", "S-verify"):
        d = e8[cfg]
        lines.append("| E8 四维可信（%s） | 检出率 / 漏检率 / 误报率；归属·条件·强度·范围检出率 | %s / %s / %s；%s | `python -m rc_eval run --set E8 --data <cases>` |" % (
            cfg, _p(d.get("detection_rate")), _p(d.get("miss_rate")), _p(d.get("false_alarm_rate")),
            " · ".join(_p((d.get("dims") or {}).get(k, {}).get("detection_rate")) for k in ("attribution", "condition", "strength", "scope"))))
    lines += ["| E9 脉络对照人工综述 | 分支覆盖率 / 核心论文命中率 / 关系召回 / 关系类型准确率 | %s / %s / %s / %s | `python -m rc_eval run --set E9 --data <cases>` |" % (
                  _p(e9.get("branch_coverage")), _p(e9.get("core_hit_rate")), _p(e9.get("relation_recall")), _p(e9.get("relation_type_accuracy"))),
              "| E10 问题卡完整度 | 对话前 / 对话后 / 填满比例 | %s / %s / %s | `python -m rc_eval run --set E10 --data <cases>` |" % (
                  _p(e10.get("before")), _p(e10.get("after")), _p(e10.get("complete_after"))),
              "| E11 试跑分布 | 各结果的想法数 | %s | `python -m rc_eval loop <workspace>` |" % (json.dumps(e11.get("trial_results"), ensure_ascii=False)),
              "| E11 复现单元 | 成功率；差距原因分布 | %s；%s | 同上 |" % (_p(e11.get("reproduction_success")), json.dumps(e11.get("gap_causes"), ensure_ascii=False)),
              "| E11 数字可溯源 | 实验报告 / 成果包 | %s / %s | 同上 |" % (_p(e11.get("report_traceable")), _p(e11.get("bundle_traceable"))),
              "| E11 重跑一致性 | 一致的指标比例 | %s | `python -m rc_eval loop <workspace> --rerun <X-id>` |" % _p(e11.get("rerun_consistency")),
              "| 专家盲评 | 盲评材料已生成，评分待专家填写 | %d 个案例 | `python -m rc_eval blind make/score` |" % s["blind"]["cases"],
              "| 核验计时 | 计时任务表已生成，计时待研究者填写 | %d 条任务 | `python -m rc_eval timing make/score` |" % s["timing"]["tasks"], "",
              "各项逐例记录见同目录 `*-cases.jsonl`；盲评与计时材料见 `blind/`、`timing/`。", ""]
    return "\n".join(lines)
