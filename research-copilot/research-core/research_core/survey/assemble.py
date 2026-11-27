"""Finalizer of the deep-research graph (design v0.2 §5.2.5 anytime levels): deliver the highest level
reached — reviewed survey, survey, card digest with the matrix, evidence digest, or the screened list —
as `report/deliverable.md`, saying what is missing."""
from __future__ import annotations

from typing import Any

from ..runtime import register_finalizer
from ..schemas import Card, Evidence, Source
from ..textutil import clamp
from .common import included

FIELD_ZH = {"problem": "问题", "method": "方法", "datasets": "数据集", "metrics": "指标", "results": "结果", "baselines": "基线",
            "limitations": "局限", "assumptions": "假设"}


def _src_line(s: Any) -> str:
    if not isinstance(s, Source):
        return ""
    who = ", ".join(s.authors[:3]) + (" et al." if len(s.authors) > 3 else "")
    return "%s. %s. %s %s" % (who, s.title, s.venue, s.year or "")


def screened_list(ws: Any) -> str:
    rows = ws.read_jsonl("corpus/screening.jsonl")
    lines = ["## 纳入论文与逐需求判定", ""]
    for r in rows:
        if r.get("decision") != "include":
            continue
        lines.append("- **%s**（%s，符合度 %.2f）：%s" % (r.get("title", ""), r.get("year", "") or "", r.get("score", 0), r.get("reason", "")))
        for j in r.get("judgements", []):
            if j.get("verdict") == "yes" and j.get("quote_ok"):
                lines.append("  - %s：“%s”" % (j["rq"], clamp(j.get("quote", ""), 160)))
    return "\n".join(lines) + "\n"


def evidence_digest(ws: Any) -> str:
    lines = ["## 原文摘录稿", ""]
    for r in included(ws):
        s = ws.get(r["pid"])
        evs = [e for e in ws.query("evidence", pid=r["pid"]) if isinstance(e, Evidence) and e.verify.status in ("verified", "unverifiable")]
        if not evs:
            continue
        lines += ["### %s" % (getattr(s, "title", r["pid"])), ""]
        for e in evs[:12]:
            lines.append("- “%s”（%s，第 %s 页，%s）" % (clamp(e.quote, 200), e.id, e.anchor.page, e.subject))
        lines.append("")
    return "\n".join(lines) + "\n"


def card_digest(ws: Any) -> str:
    tax = ws.read_json("analysis/taxonomy.json", {}) or {}
    cards = {c.pid: c for c in ws.query("card") if isinstance(c, Card)}
    lines = ["## 卡片整理稿", ""]
    for f in tax.get("families") or [{"name": "论文", "papers": [r["pid"] for r in included(ws)]}]:
        lines += ["### %s" % f["name"], f.get("description", ""), ""]
        for p in f.get("papers", []):
            c = cards.get(p)
            lines.append("- **%s**" % _src_line(ws.get(p)))
            if c is None:
                continue
            for k, v in c.fields.items():
                if v.get("text"):
                    lines.append("  - %s：%s（%s）" % (FIELD_ZH.get(k, k), clamp(v["text"], 240), "、".join(v.get("evidence", [])[:3]) or "仅摘要"))
        lines.append("")
    m = ws.read_json("analysis/matrix.json", {}) or {}
    cols = m.get("columns", [])[:6]
    if cols and m.get("rows"):
        lines += ["### 对比矩阵", "", "| 方法 | " + " | ".join("%s / %s" % (c["dataset"], c["metric"]) for c in cols) + " |",
                  "|---|" + "---|" * len(cols)]
        for r in m["rows"][:40]:
            vals = {x["col"]: x for x in r["cells"]}
            lines.append("| %s | %s |" % (r["method"], " | ".join(("%s" % vals[c["id"]]["raw"]) if c["id"] in vals else "—" for c in cols)))
        lines.append("")
    return "\n".join(lines) + "\n"


@register_finalizer("assemble_survey")
def assemble_survey(ws: Any, state: dict) -> dict:
    level = state.get("level") or ""
    missing = [s for s, v in state.get("stages", {}).items() if v.get("status") not in ("passed", "passed_with_issues", "skipped")]
    head = "> 可交付级别：%s%s\n\n" % (level or "无", "；未完成阶段：%s" % "、".join(missing) if missing else "")
    if level.startswith(("L5", "L4")) and ws.path("report/survey.md").exists():
        body = ws.read_text("report/survey.md")
    elif level.startswith("L3"):
        body = card_digest(ws)
    elif level.startswith("L2"):
        body = evidence_digest(ws)
    elif level.startswith("L1"):
        body = screened_list(ws)
    else:
        body = "尚未达到任何可交付级别。\n"
    ws.write_text("report/deliverable.md", head + body)
    return {"deliverable": "report/deliverable.md", "deliverable_level": level or None}
