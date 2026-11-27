"""Triage of a Chat message: which mode suits it, which answer tier, whether it needs a reasoning chain,
and where the answer should come from. Rule-based and instant (no model call), so it can run on every
message; the agent decides, the user confirms any switch of mode (a handoff card, never automatic)."""
from __future__ import annotations

import re
from typing import Any

from .reasoning import is_multihop
from .workspace import Workspace

MODE_RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("research", re.compile(r"综述|梳理|调研|文献(回顾|综述|调研)|研究(现状|进展)|近(几|[一二三四五六七八九十\d]+)年.*(进展|工作|研究)|系统(地)?(整理|总结|梳理)|"
                            r"\bsurvey\b|literature review|related work|state of the art|\bsota\b.*(overview|landscape)", re.I),
     "需要系统检索、筛选与综合多篇文献"),
    ("experiment", re.compile(r"复现|跑(一下|个)?实验|做(个|一下)?实验|对比实验|消融|验证.*(是否|能否|效果|更好)|在.*(数据|数据集)上.*(试|跑|测)|"
                              r"\breproduc|\bablation\b|run (an? )?experiment|benchmark (it|this|on)|evaluate .* on\b", re.I),
     "需要编写并运行代码、记录指标"),
    ("idea", re.compile(r"创新点|研究(方向|思路|空白)|还能做什么|有什么(新|可做)|选题|改进(思路|方向)|下一步(可以)?研究|"
                        r"\bresearch (idea|direction|gap)s?\b|what (else )?could (we|i) (do|try)|novel idea", re.I),
     "需要基于证据提出并评审可检验的想法"),
]
VERIFIED_HINT = re.compile(r"引用|出处|原文|严格|核实|核验|准确|写进|论文中|正式|报告里|cite|citation|reference|source|verbatim|exact", re.I)
CONCEPT_HINT = re.compile(r"^(什么是|何为|解释|介绍一下|讲讲|通俗|区别是什么)|是什么(意思)?[?？]?$|\b(what is|explain|define|difference between)\b", re.I)
PAPER_HINT = re.compile(r"论文|文章|paper|这篇|该文|作者|表\s*\d|table\s*\d|图\s*\d|figure\s*\d|实验结果|数据集|baseline|基线", re.I)


def triage(ws: Workspace, message: str) -> dict[str, Any]:
    text = (message or "").strip()
    counts = ws.index.counts() if ws.exists() else {}
    sources, passages = counts.get("source", 0), counts.get("passage", 0)
    has_corpus = passages > 0
    mode, reason = "chat", ""
    for m, pat, why in MODE_RULES:
        if pat.search(text):
            mode, reason = m, why
            break
    multihop = is_multihop(text)
    concept = bool(CONCEPT_HINT.search(text)) and not PAPER_HINT.search(text)
    if VERIFIED_HINT.search(text):
        tier = "verified"
    elif concept or (not has_corpus and not PAPER_HINT.search(text)):
        tier = "quick"
    else:
        tier = "grounded"
    if multihop and has_corpus:
        route = "reason"           # rc_reason: evidence chain over the corpus
    elif has_corpus and (PAPER_HINT.search(text) or tier != "quick"):
        route = "corpus"           # rc_search_corpus → rc_read_passage → cite
    elif PAPER_HINT.search(text) or tier == "verified":
        route = "papers"           # find and import papers first (papers MCP → rc_import)
    else:
        route = "model"            # concept explanation from model knowledge, marked [[MK]]
    out: dict[str, Any] = {
        "suggested_mode": mode, "mode_reason": reason, "multihop": multihop, "tier": tier, "route": route,
        "corpus": {"sources": sources, "passages": passages, "tables": counts.get("table", 0), "evidence": counts.get("evidence", 0)},
    }
    if mode != "chat":
        out["handoff_card"] = {"to_mode": mode, "why": reason,
                               "how": "向用户给出建议，用户同意后调用 rc_handoff(to_mode=\"%s\", brief=…, refs=[对话中提到的论文与证据 ID])" % mode}
    out["steps"] = _steps(route, tier, multihop)
    return out


def _steps(route: str, tier: str, multihop: bool) -> list[str]:
    if route == "reason":
        steps = ["rc_reason(question)：按跳检索并核验，读取每跳证据与断链", "按推理链结论作答，每个事实句附 [[EV-…]]"]
    elif route == "corpus":
        steps = ["rc_search_corpus → rc_read_passage / rc_get_table", "rc_cite 为需要引用的原文或单元格创建证据 ID", "作答，事实句附 [[EV-…]]，自己的推断附 [[MK]]"]
    elif route == "papers":
        steps = ["mcp__papers__search_papers 找到相关论文", "rc_import 导入并解析（可后台）", "再按课题语料作答"]
    else:
        steps = ["按模型知识简要作答，事实句附 [[MK]]，并说明未检索原文"]
    if tier != "quick" or route != "model":
        steps.append("rc_answer(text, tier=\"%s\") 核验并渲染引用，按其 next 指示修订或直接输出 markdown" % tier)
    return steps
