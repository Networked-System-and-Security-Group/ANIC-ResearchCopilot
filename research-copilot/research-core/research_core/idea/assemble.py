"""`assemble_ideas` finalizer: the deliverable at the highest level the run reached (D1 seeds … D5 written)."""
from __future__ import annotations

from typing import Any

from ..runtime import register_finalizer
from ..schemas import Idea
from ..textutil import clamp
from .common import idea_rel

ZH = {"draft": "草稿", "reviewed": "已评审", "selected": "已选中", "testing": "检验中", "supported": "支持", "refuted": "反驳",
      "insufficient": "证据不足", "killed": "已淘汰"}


def _idea_lines(ws: Any) -> list[str]:
    rows = ["| 想法 | 状态 | 新颖性 | 结构检查 | 洞见 |", "|---|---|---|---|---|"]
    for i in sorted((x for x in ws.query("idea") if isinstance(x, Idea)), key=lambda x: x.id):
        nov = (i.plan.get("novelty") or {}).get("verdict", "—")
        ok = (i.plan.get("check") or {}).get("ok")
        rows.append("| %s %s | %s%s | %s | %s | %s |" % (i.id, clamp(i.title, 50).replace("|", "/"), ZH.get(i.status, i.status),
                                                     "（%s）" % clamp(i.kill_reason, 60).replace("|", "/") if i.kill_reason else "", nov,
                                                     "通过" if ok else "未通过" if ok is False else "—", clamp(i.plan.get("insight", ""), 80).replace("|", "/")))
    return rows


@register_finalizer("assemble_ideas")
def assemble_ideas(ws: Any, state: dict) -> dict:
    level = state.get("level") or ""
    head = "> 可交付级别：%s\n\n" % (level or "无")
    if level.startswith("D5"):
        iid = (state.get("inputs") or {}).get("idea") or next((i.id for i in ws.query("idea") if isinstance(i, Idea) and i.status in ("selected", "testing")), "")
        if iid and ws.path(idea_rel(iid, "idea.md")).exists():
            body = ws.read_text(idea_rel(iid, "idea.md")) + "\n\n## 全部想法\n\n" + "\n".join(_idea_lines(ws)) + "\n"
        else:
            body = "## 全部想法\n\n" + "\n".join(_idea_lines(ws)) + "\n"
    elif level.startswith("D4"):
        r = ws.read_json("ideas/ranking.json", {}) or {}
        body = "## 排序\n\n| 名次 | 想法 | 积分 | 评分口径均分 |\n|---|---|---|---|\n" + "\n".join(
            "| %d | %s %s | %s | %s |" % (k, t["id"], clamp(t["title"], 50).replace("|", "/"), t["points"], t["rubric"]["mean"]) for k, t in enumerate(r.get("table", []), 1)
        ) + "\n\n## 全部想法\n\n" + "\n".join(_idea_lines(ws)) + "\n"
    elif level.startswith("D2") or level.startswith("D3"):
        body = "## 想法蓝图\n\n" + "\n".join(_idea_lines(ws)) + "\n"
    elif level.startswith("D1"):
        seeds = ws.read_jsonl("ideas/seeds.jsonl")
        body = "## 想法种子\n\n" + "\n".join("- %s [%s] %s —— %s（出处：%s）" % (s["id"], s["lens"], s["title"], s.get("insight", ""), ", ".join(s.get("gaps", []) + s.get("evidence", [])))
                                           for s in seeds if s.get("sourced") and not s.get("dup_of")) + "\n"
    else:
        body = "尚未达到任何可交付级别。\n"
    ws.write_text("ideas/deliverable.md", head + body)
    return {"deliverable": "ideas/deliverable.md", "deliverable_level": level or None}
