"""X7 analysis and X8 report (design v0.2 §5.3.3 (7)(9)).

Analysis: per arm (configuration) mean and CI over seeds for each metric; for each statistical test in
plan.json (`tests`: hypothesis, metric, split, treatment and control config filters, direction, mde) a
paired or Welch comparison and the supported / refuted / insufficient verdict, written back to the
Hypothesis. Report: the writer may cite numbers only as metric references (`{{M-…}}` or aggregates such
as `{{mean(M:acc, exp=X-0001, split=test, method=ours, _kind=main)}}`); the program renders them, adds the
result and verdict tables itself, and checks that no other number and no over-strong wording is left."""
from __future__ import annotations

import re
from typing import Any, Optional

from pydantic import BaseModel

from ..resilience import FATAL, RCError
from ..schemas import Hypothesis, now_iso
from ..textutil import clamp
from ..verify.render import METRIC_AGG, METRIC_REF, render_metric_refs
from .layout import configs_of, exp_rel, plan_of, spec_of
from .registry import metrics_of, runs_of, snapshot
from .stats import compare, describe, verdict

STRONG = re.compile(r"显著|证明|证实|毫无疑问|大幅|significant(ly)?|prove[sd]?|clearly outperform", re.I)
NUMBER = re.compile(r"(?<![\w.-])[-+]?\d+(?:\.\d+)?%?(?![\w-])")
ID = re.compile(r"\b(?:[A-Z]{1,4})-\d+\b")


def _match(cfg: dict, filt: dict) -> bool:
    return all(str(cfg.get(k)) == str(v) for k, v in (filt or {}).items())


def _label(cfg: dict) -> str:
    return ", ".join("%s=%s" % (k, v) for k, v in sorted(cfg.items()) if not k.startswith("_")) or "default"


def analyze(ws: Any, xid: str) -> dict:
    spec, plan = spec_of(ws, xid), plan_of(ws, xid)
    every = [r for r in runs_of(ws, xid) if r.status == "done"]
    sha = snapshot(ws, xid)["code_sha"]
    runs = [r for r in every if r.code_sha == sha] or every   # the current code version; older versions only if it has no runs
    code = sha if runs and runs[0].code_sha == sha else ""
    ms = metrics_of(ws, {r.id for r in runs})
    by_run = {r.id: r for r in runs}
    arms = []
    for cfg in configs_of(plan):
        rids = {r.id for r in runs if _match(r.config, cfg)}
        for name, split in sorted({(m.name, m.split) for m in ms if m.run in rids}):
            vals = [m.value for m in ms if m.run in rids and m.name == name and m.split == split]
            arms.append({"config": cfg, "label": _label(cfg), "metric": name, "split": split, **describe(vals)})
    mdes = {m.get("name"): (float(m.get("mde", 0) or 0), m.get("direction", "max")) for m in spec.metrics}
    tests = {t.get("hypothesis"): t for t in plan.get("tests") or []}
    out_h = []
    for h in ws.get_many(spec.hypotheses):
        if not isinstance(h, Hypothesis):
            continue
        t = tests.get(h.id)
        if t is None:
            v, why, cmp = "insufficient", "plan.json 没有为该假设给出统计检验", None
        else:
            def seeds_of(filt: dict) -> dict:
                vals: dict = {}
                for m in ms:
                    r = by_run.get(m.run)
                    if r is not None and m.name == t["metric"] and m.split == t.get("split", "") and _match(r.config, filt):
                        vals[r.seed] = m.value
                return vals
            treat, ctrl = seeds_of(t.get("treatment") or {}), seeds_of(t.get("control") or {})
            cmp = compare(treat, ctrl)
            mde, direction = mdes.get(t["metric"], (0.0, "max"))
            v, why = verdict(cmp, t.get("direction") or ("greater" if direction == "max" else "less"), float(t.get("mde", mde) or 0))
            cmp.update(treatment=t.get("treatment"), control=t.get("control"), metric=t["metric"], split=t.get("split", ""),
                       n_treatment=len(treat), n_control=len(ctrl))
        h.status = v
        ws.put(h)
        out_h.append({"id": h.id, "statement": h.statement, "verdict": v, "reason": why, "comparison": cmp})
    analysis = {"at": now_iso(), "arms": arms, "hypotheses": out_h, "runs": len(runs), "metrics": len(ms), "code_sha": code,
                "older_runs_ignored": len(every) - len(runs)}
    # C10 ablations, C9 tuning budgets and evaluation lock, C8 reproduction against the paper's cells
    from .contract import eval_intact, tuning_check
    from .reproduce import ablations, compare_reproduction
    analysis["ablations"] = ablations(ws, xid, ms, by_run)
    tc = tuning_check(spec)
    analysis["tuning"] = {"ok": tc["ok"], "message": tc["message"], "table": tc["table"], "exception": tc.get("exception")}
    analysis["evaluation"] = {**(spec.evaluation or {}), "intact": eval_intact(ws, xid)}
    rep = compare_reproduction(ws, xid, analysis)
    if rep is not None:
        analysis["reproduction"] = {"level": rep["level"], **rep["summary"]}
    from ..idea.lifecycle import record_verdicts
    analysis["ideas"] = record_verdicts(ws, xid, out_h)
    # D2: the conclusions flow back to the literature claims and evidence with the same comparability key
    from ..feedback import feed_back
    analysis["feedback"] = feed_back(ws, xid, analysis)
    ws.write_json(exp_rel(xid, "analysis.json"), analysis)
    return analysis


class ReportOut(BaseModel):
    markdown: str


PROMPT = """为实验写 REPORT.md 的正文（背景与问题、设置、结果解读、结论、局限、复现方法）。
规则：
- 正文中的数字只能写成给出的指标引用（逐字复制花括号表达式），不能手写数字；ID（如 H-0001、RUN-0003）可以直接写。
- 结论措辞服从每个假设的判定：supported 可写“支持/提升”；insufficient 只能写“证据不足，不能断言”；refuted 写“未达到预期/被反驳”。
  不要用“显著”“证明”“证实”。
- 结果表与假设判定表由程序插入，不要自己画表。
只输出 JSON：{"markdown":"…"}"""


def _ref(xid: str, a: dict, code: str = "") -> str:
    extra = "".join(", %s=%s" % (k, v) for k, v in sorted(a["config"].items()))
    return "{{mean(M:%s, exp=%s%s%s, _kind=main%s)}}" % (a["metric"], xid, ", split=%s" % a["split"] if a["split"] else "", extra,
                                                       ", code=%s" % code if code else "")


def tables(ws: Any, xid: str, analysis: dict) -> str:
    lines = ["## 结果（程序生成）", "", "| 配置 | 指标 | 种子数 | 均值 | 95% 置信区间 |", "|---|---|---|---|---|"]
    for a in analysis["arms"]:
        ci = a.get("ci95")
        lines.append("| %s | %s%s | %d | %s | %s |" % (a["label"], a["metric"], "/" + a["split"] if a["split"] else "", a["n"], _ref(xid, a, analysis.get("code_sha", "")),
                                                     "[%.4g, %.4g]" % tuple(ci) if ci else "—（单种子）"))
    lines += ["", "## 假设判定（程序生成）", "", "| 假设 | 判定 | 依据 |", "|---|---|---|"]
    zh = {"supported": "支持", "refuted": "反驳", "insufficient": "证据不足"}
    for h in analysis["hypotheses"]:
        lines.append("| %s %s | %s | %s |" % (h["id"], clamp(h["statement"], 60).replace("|", "/"), zh.get(h["verdict"], h["verdict"]), h["reason"].replace("|", "/")))
    no_adv = [h["id"] for h in analysis["hypotheses"] if h["verdict"] == "refuted"]
    if no_adv:
        lines += ["", "结果不支持 %s：在契约规定的指标与最小有意义差下，没有显示出预期的优势。" % "、".join(no_adv)]
    lines += _contract_lines(analysis) + _reproduction_lines(ws, xid, analysis) + _ablation_lines(xid, analysis)
    return "\n".join(lines) + "\n"


def _contract_lines(analysis: dict) -> list[str]:
    out = []
    ev = analysis.get("evaluation") or {}
    if ev.get("sha"):
        out += ["", "评测代码：`%s/` 已锁定（哈希 %s，%s）%s。" % (ev.get("path", "eval"), ev["sha"], ev.get("locked_stage") or "",
                                                     "" if ev.get("intact", True) else "；当前内容与锁定时不一致"), ""]
    tu = analysis.get("tuning") or {}
    if tu.get("table"):
        out += ["", "## 调参预算（契约）", "", "| 方法 | 试验次数 | 搜索空间 | 配置来源 |", "|---|---|---|---|"]
        out += ["| %s | %s | %s | %s |" % (t["method"], t["trials"], str(t["space"]).replace("|", "/"), str(t["config_source"]).replace("|", "/"))
                for t in tu["table"]]
        if tu.get("exception"):
            out.append("\n预算不对等，研究者决定 %s：%s" % (tu["exception"].get("decision"), tu["exception"].get("reason", "")))
    return out


def _reproduction_lines(ws: Any, xid: str, analysis: dict) -> list[str]:
    rep = ws.read_json(exp_rel(xid, "reproduction.json"), None) if analysis.get("reproduction") else None
    if not rep:
        return []
    zh = {"reproduced": "已复现", "gap": "有差距", "not_run": "未运行"}
    cause = {"randomness": "随机性", "setting": "设置", "version": "版本", "unknown": "未知", "": ""}
    out = ["", "## 复现对比（程序生成，级别：%s）" % {"cell": "单元格", "table": "整表", "paper": "整篇"}.get(rep["level"], rep["level"]), "",
           "| 目标 | 原文数值（证据） | 本次 | 状态 | 原因 |", "|---|---|---|---|---|"]
    by_label = {(a["label"], a["metric"], a["split"]): a for a in analysis.get("arms", [])}
    for r in rep["targets"]:
        p = r["paper"]
        a = by_label.get(((r.get("ours") or {}).get("label"), r["metric"], r.get("split", "")))
        ours = _ref(xid, a, analysis.get("code_sha", "")) if a else "—"
        out.append("| %s 表 %s 行 %s 列 %s | %s（%s） | %s | %s | %s |" % (clamp(p.get("title", ""), 30).replace("|", "/"), p.get("caption", "")[:20].replace("|", "/"),
                                                             p["row"], p["col"], p.get("raw") or p["value"], r["evidence"], ours, zh.get(r["status"], r["status"]),
                                                             ("%s：%s" % (cause.get(r.get("cause", ""), r.get("cause", "")), r.get("detail", ""))).replace("|", "/")))
    if rep.get("assumptions"):
        out += ["", "论文未写清的细节（假设）："] + ["- %s %s：取 %s（依据：%s）" % (x["id"], x["detail"], x["value"], x["basis"]) for x in rep["assumptions"]]
    return out


def _ablation_lines(xid: str, analysis: dict) -> list[str]:
    abl = analysis.get("ablations") or []
    if not abl:
        return []
    out = ["", "## 消融（程序生成）", "", "| 消融 | 组件 | 完整 vs 移除 | 判定 | 依据 |", "|---|---|---|---|---|"]
    for a in abl:
        out.append("| %s | %s | %s vs %s | %s | %s |" % (a["id"], str(a["component"]).replace("|", "/"), _label(a["full"]), _label(a["ablated"]),
                                                    a.get("reading") or "未运行", str(a.get("reason", "")).replace("|", "/")))
    return out


def check_text(text: str, analysis: Optional[dict] = None) -> dict:
    """Numbers outside metric references and over-strong wording in the writer's text."""
    stripped = METRIC_AGG.sub(" ", METRIC_REF.sub(" ", text))
    stripped = ID.sub(" ", stripped)
    stripped = re.sub(r"(?m)^\s*(?:#+\s*)?\d+[.)、]\s", " ", stripped)        # list / heading numbering
    stripped = re.sub(r"`[^`]*`", " ", stripped)                             # inline code (commands, paths)
    stripped = re.sub(r"```.*?```", " ", stripped, flags=re.S)
    untraced = [m.group(0) for m in NUMBER.finditer(stripped)]
    strong = sorted({m.group(0) for m in STRONG.finditer(text)})
    return {"untraced": untraced[:30], "strength_violations": strong}


def deterministic_body(analysis: dict) -> str:
    """Prose-free body used when the writer's text cannot be traced to metrics.

    Every number stays in the program-rendered tables; this body only states verdicts,
    so the provenance gate passes without inventing sources or deleting real results.
    """
    lines = ["## 结论（按假设）", ""]
    for h in analysis.get("hypotheses") or []:
        lines.append("- `%s`：%s" % (h.get("id", "?"), h.get("verdict", "insufficient")))
    lines += ["", "说明：本段不含数字；全部数值见下表，由程序从登记指标渲染。"
              "单种子结果只作描述，不作统计推断，也不声称效应存在。", ""]
    return "\n".join(lines)


async def write_report(ctx: Any, xid: str, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    spec = spec_of(ws, xid)
    analysis = ws.read_json(exp_rel(xid, "analysis.json"), None) or analyze(ws, xid)
    refs = "\n".join("- %s %s%s：%s" % (a["label"], a["metric"], "/" + a["split"] if a["split"] else "", _ref(xid, a, analysis.get("code_sha", ""))) for a in analysis["arms"])
    hyps = "\n".join("- %s（%s）：%s" % (h["id"], h["verdict"], h["statement"]) for h in analysis["hypotheses"])
    extra = "\n[调参预算]%s\n[消融]%s\n[复现]%s" % (
        (analysis.get("tuning") or {}).get("message", ""), "；".join("%s %s：%s" % (a["id"], a["component"], a.get("reading") or "未运行") for a in analysis.get("ablations") or []) or "无",
        analysis.get("reproduction") or "无")
    body = "[问题]%s\n[公平性]%s%s\n[方案]\n%s\n[假设判定]\n%s\n[可用指标引用]\n%s\n[审查]%s" % (
        spec.question, spec.fairness, extra, clamp(ws.read_text(exp_rel(xid, "protocol.md")), 3000), hyps, refs or "（无）",
        clamp(str((ws.read_json(exp_rel(xid, "review.json"), {}) or {}).get("summary", "")), 600))
    text = ""
    if llm is not None:
        try:
            text = (await llm.chat_json("writer", [{"role": "system", "content": PROMPT}, {"role": "user", "content": body}], ReportOut,
                                        max_tokens=3000, prompt_id="exp_report@1")).markdown
        except RCError as exc:
            if exc.error_class == FATAL:
                raise
    check = check_text(text, analysis)
    if check["untraced"] or check["strength_violations"]:
        # one repair: ask for the same text without the offending numbers or words
        if llm is not None:
            try:
                text2 = (await llm.chat_json("writer", [{"role": "system", "content": PROMPT}, {"role": "user", "content": body},
                                                        {"role": "assistant", "content": text[:4000]},
                                                        {"role": "user", "content": "这些数字不是指标引用：%s；这些措辞过强：%s。请改写后重新输出。" % (
                                                            check["untraced"], check["strength_violations"])}],
                                             ReportOut, max_tokens=3000, prompt_id="exp_report_fix@1")).markdown
                check2 = check_text(text2, analysis)
                if len(check2["untraced"]) + len(check2["strength_violations"]) < len(check["untraced"]) + len(check["strength_violations"]):
                    text, check = text2, check2
            except RCError as exc:
                if exc.error_class == FATAL:
                    raise
    if check["untraced"] or check["strength_violations"]:
        text = deterministic_body(analysis)
        check = check_text(text, analysis)
    full = "# 实验报告 %s\n\n> 问题：%s\n\n%s\n\n%s\n## 复现\n\n- 代码快照、配置、环境与种子见 `runs/<RUN-id>/config.json` 与运行谱系（rc_exp_diff）。\n" % (
        xid, spec.question, text.strip(), tables(ws, xid, analysis))
    rendered, used = render_metric_refs(ws, full)
    errors = [u for u in used if u.startswith("ERROR:")]
    traceable = not check["untraced"] and not check["strength_violations"] and not errors
    ws.write_text(exp_rel(xid, "REPORT.md"), rendered)
    rep = {"at": now_iso(), "traceable": traceable, "untraced": check["untraced"], "strength_violations": check["strength_violations"],
           "metric_refs": len([u for u in used if not u.startswith("ERROR:")]), "errors": errors}
    ws.write_json(exp_rel(xid, "report_check.json"), rep)
    return rep
