"""R6 outline draft (design v0.2 §5.2.4 (1)): a claim-first outline — sections → key claims → assigned
evidence — with the requirement → section mapping. The agent reviews and edits `report/outline.json`
before the user confirms it at the checkpoint; the program keeps every evidence id real and every
requirement mapped, and adds the conflict and gap sections the write pipeline fills by program."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..resilience import FATAL, RCError
from ..schemas import Card, Evidence, Gap, now_iso
from ..textutil import clamp
from .common import included, requirements, terms


class OutlineClaim(BaseModel):
    text: str
    evidence: list[str] = Field(default_factory=list)


class OutlineSection(BaseModel):
    id: str = ""
    heading: str
    requirements: list[str] = Field(default_factory=list)
    claims: list[OutlineClaim] = Field(default_factory=list)


class Outline(BaseModel):
    title: str = ""
    sections: list[OutlineSection] = Field(default_factory=list)


PROMPT = """为文献综述设计“论断优先”的大纲。
- 4–8 节（不含“冲突与分歧”“研究缺口与展望”两节，它们由程序生成）。
- 每节列出 2–5 条关键论断（claims），每条论断只用下面证据清单中的证据 ID 支撑（evidence）。
- 每节注明它回应的需求 ID（requirements）；所有非排除类需求都要被至少一节回应。
只输出 JSON：{"title":"…","sections":[{"id":"s1","heading":"…","requirements":["RQ-…"],"claims":[{"text":"…","evidence":["EV-…"]}]}]}"""


def evidence_pool(ws: Any, per_family: int = 8) -> tuple[list[str], dict[str, Evidence]]:
    tax = ws.read_json("analysis/taxonomy.json", {}) or {}
    pids = {r["pid"] for r in included(ws)}
    evs = [e for e in ws.query("evidence") if isinstance(e, Evidence) and e.pid in pids and e.verify.status in ("verified", "unverifiable", "pending")]
    by_pid: dict[str, list[Evidence]] = {}
    for e in evs:
        by_pid.setdefault(e.pid, []).append(e)
    rank = {"result": 0, "method": 1, "conclusion": 2, "limitation": 3, "setting": 4, "definition": 5}
    lines: list[str] = []
    chosen: dict[str, Evidence] = {}
    fams = tax.get("families") or [{"name": "", "papers": sorted(pids)}]
    for f in fams:
        pool = [e for p in f.get("papers", []) for e in by_pid.get(p, [])]
        pool.sort(key=lambda e: (e.pid != f.get("representative"), rank.get(e.category, 9), e.anchor.kind != "table_cell"))
        if f.get("name"):
            lines.append("## %s" % f["name"])
        for e in pool[:per_family]:
            src = ws.get(e.pid)
            chosen[e.id] = e
            lines.append("%s | %s %s | %s | %s" % (e.id, e.pid, getattr(src, "year", "") or "", e.subject, clamp(e.quote, 160)))
    return lines, chosen


async def run_outline(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for the outline (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    reqs = [r for r in requirements(ws) if r.kind != "exclude"]
    tax = ws.read_json("analysis/taxonomy.json", {}) or {}
    lines, _ = evidence_pool(ws)
    brief = ws.read_text("brief/brief.md")
    body = "[简报]\n%s\n\n[需求]\n%s\n\n[方法家族]\n%s\n\n[证据清单]\n%s" % (
        clamp(brief, 2500), "\n".join("%s %s" % (r.id, r.text) for r in reqs),
        "\n".join("- %s：%s" % (f["name"], clamp(f.get("description", ""), 160)) for f in tax.get("families", [])), "\n".join(lines))
    try:
        o = await llm.chat_json("planner", [{"role": "system", "content": PROMPT}, {"role": "user", "content": body}], Outline,
                                max_tokens=3500, prompt_id="outline@1")
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        o = Outline(sections=[OutlineSection(id="s%d" % (i + 1), heading=f["name"]) for i, f in enumerate(tax.get("families", []))])
    known_req = {r.id for r in reqs}
    sections = []
    for i, s in enumerate(o.sections):
        claims = []
        for c in s.claims:
            ev = [e for e in c.evidence if isinstance(ws.get(e), Evidence)]
            claims.append({"text": c.text, "evidence": ev})
        sections.append({"id": s.id or "s%d" % (i + 1), "heading": s.heading, "requirements": [r for r in s.requirements if r in known_req],
                         "claims": claims, "kind": "body"})
    covered = {r for s in sections for r in s["requirements"]}
    for r in reqs:
        if r.id in covered or not sections:
            continue
        rt = terms(r.text)
        best = max(sections, key=lambda s: len(rt & terms(s["heading"] + " " + " ".join(c["text"] for c in s["claims"]))))
        best["requirements"].append(r.id)
    if not sections:
        sections.append({"id": "s1", "heading": "综述", "requirements": [r.id for r in reqs], "claims": [], "kind": "body"})
    lin = ws.read_json("analysis/lineage.json", {}) or {}
    if any(e.get("kind") != "related" for e in lin.get("edges", [])):
        # technical lineage: program-written from typed relations; sentences cite only relation evidence
        sections.append({"id": "lineage", "heading": "技术脉络", "requirements": [], "claims": [], "kind": "lineage"})
    if ws.read_json("analysis/conflicts_view.json", {}).get("conflicts"):
        sections.append({"id": "conflicts", "heading": "冲突与分歧", "requirements": [], "claims": [], "kind": "conflicts"})
    if ws.query("gap", limit=1):
        sections.append({"id": "gaps", "heading": "研究缺口与展望", "requirements": [], "claims": [], "kind": "gaps"})
    out = {"at": now_iso(), "title": o.title or (ws.read_text("RC.md").splitlines() or [""])[0].lstrip("# "), "sections": sections, "draft": True}
    ws.write_json("report/outline.json", out)
    return {"summary": "大纲草稿：%d 节，覆盖需求 %d/%d" % (len(sections), len({r for s in sections for r in s["requirements"]}), len(reqs)),
            "outputs": [], "file": "report/outline.json"}


def outline_summary(ws: Any) -> dict:
    o = ws.read_json("report/outline.json", {}) or {}
    reqs = {r.id: r for r in requirements(ws)}
    cover: dict[str, list[str]] = {}
    for s in o.get("sections", []):
        for r in s.get("requirements", []):
            cover.setdefault(r, []).append(s.get("id", ""))
    return {"sections": len(o.get("sections", [])), "requirements": {rid: cover.get(rid, []) for rid, r in reqs.items() if r.kind != "exclude"},
            "cards": len([c for c in ws.query("card") if isinstance(c, Card)]), "gaps": len([g for g in ws.query("gap") if isinstance(g, Gap)])}
