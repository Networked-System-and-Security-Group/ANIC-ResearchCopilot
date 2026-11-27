"""R8 review (design v0.2 §5.2.4 (1)(7)): final citation verification (with model entailment when a
model is configured), removal of what is still unsupported, per-requirement conformity with locations
in the report, references, the evidence map, and evidence views for the sentence-level provenance view."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..resilience import FATAL, RCError
from ..schemas import Evidence, Source, now_iso
from ..textutil import clamp
from ..verify.contract import SentenceClaim, verify_sentences
from ..views import evidence_views
from .common import require_json, requirements
from .write import _summary, render_survey


class ConformItem(BaseModel):
    rq: str
    status: Literal["satisfied", "partial", "unsatisfied"] = "unsatisfied"
    locations: list[str] = Field(default_factory=list)
    note: str = ""


class Conformity(BaseModel):
    items: list[ConformItem] = Field(default_factory=list)


PROMPT = """逐条检查综述是否满足用户需求。对每条需求给出 status（satisfied / partial / unsatisfied）、
locations（综述中回应它的句子编号，如 "S2.3"，只用给出的编号）和一句说明 note。排除类需求：综述没有违背即为 satisfied。
只输出 JSON：{"items":[{"rq":"RQ-…","status":"satisfied","locations":["S1.2"],"note":"…"}]}"""
STATUS_ZH = {"satisfied": "满足", "partial": "部分满足", "unsatisfied": "未满足"}


def bibtex(ws: Any, pids: list[str]) -> str:
    out = []
    for p in pids:
        s = ws.get(p)
        if not isinstance(s, Source):
            continue
        first = (s.authors[0].split()[-1] if s.authors else "anon").lower()
        key = re.sub(r"[^a-z0-9]", "", "%s%s%s" % (first, s.year or "", (s.title.split() or ["x"])[0].lower())) or p
        fields = {"title": s.title, "author": " and ".join(s.authors), "year": str(s.year or ""), "booktitle" if s.venue else "note": s.venue or p,
                  "doi": s.external_ids.get("doi", ""), "eprint": s.external_ids.get("arxiv", "")}
        body = ",\n".join("  %s = {%s}" % (k, v.replace("{", "").replace("}", "")) for k, v in fields.items() if v)
        out.append("@inproceedings{%s,\n%s\n}" % (key, body))
    return "\n\n".join(out) + ("\n" if out else "")


async def run_review(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    survey = require_json(ws, "report/survey.json", "run the write pipeline first")
    sections = survey.get("sections", [])
    tier = "verified" if llm is not None and not args.get("grounded_only") else "grounded"
    removed: list[dict] = []
    for i, sec in enumerate(sections):
        ctx.check_cancel()
        ctx.progress("最终核验 %d/%d" % (i + 1, len(sections)))
        sents = [SentenceClaim(**x) for x in sec.get("sentences", [])]
        if not sents:
            sec["results"] = []
            continue
        rep = await verify_sentences(ws, sents, tier=tier, llm=llm if tier == "verified" else None)
        keep, results = [], []
        for s, r in zip(sents, rep["results"]):
            if r["status"] == "unsupported":
                removed.append({"section": sec.get("id"), "text": s.text, "problems": r["problems"]})
                continue
            keep.append(s)
            results.append({**r, "index": len(results)})
        sec["sentences"] = [s.__dict__ for s in keep]
        sec["results"] = results
    all_results = [r for s in sections for r in s.get("results", [])]
    summary = _summary(all_results)
    summary["removed"] = len(removed)
    # conformity
    reqs = requirements(ws)
    numbered: dict[str, str] = {}
    for si, sec in enumerate(sections, 1):
        for k, x in enumerate(sec.get("sentences", []), 1):
            numbered["S%d.%d" % (si, k)] = x["text"]
    items: list[dict] = []
    if reqs:
        if llm is not None:
            body = "[需求]\n%s\n\n[综述句子]\n%s" % (
                "\n".join("%s（%s）%s｜用户原话：%s" % (r.id, r.kind, r.text, clamp(r.user_quote, 120)) for r in reqs),
                "\n".join("%s %s" % (k, clamp(v, 200)) for k, v in list(numbered.items())[:400]))
            try:
                conf = await llm.chat_json("critic", [{"role": "system", "content": PROMPT}, {"role": "user", "content": body}], Conformity,
                                           max_tokens=2500, prompt_id="conformity@1")
            except RCError as exc:
                if exc.error_class == FATAL:
                    raise
                conf = Conformity()
        else:
            conf = Conformity()
        got = {c.rq: c for c in conf.items}
        outline = ws.read_json("report/outline.json", {}) or {}
        planned = {r: [s["id"] for s in outline.get("sections", []) if r in s.get("requirements", [])] for r in (x.id for x in reqs)}
        for r in reqs:
            c = got.get(r.id)
            locs = [l for l in (c.locations if c else []) if l in numbered]
            status = c.status if c else "unsatisfied"
            if status == "satisfied" and not locs and r.kind != "exclude":
                status = "partial"
            items.append({"rq": r.id, "kind": r.kind, "text": r.text, "user_quote": r.user_quote, "status": status, "locations": locs,
                          "quotes": [numbered[l] for l in locs[:3]], "planned_sections": planned.get(r.id, []),
                          "note": c.note if c else "审查未给出判定"})
    conformity = {"at": now_iso(), "items": items,
                  "counts": {s: sum(1 for i in items if i["status"] == s) for s in ("satisfied", "partial", "unsatisfied")}}
    ws.write_json("report/conformity.json", conformity)
    # render, references, evidence map, views
    rendered = render_survey(ws, survey.get("title", ""), sections)
    md = rendered["markdown"]
    if items:
        md += "\n## 需求对照表\n\n| 需求 | 类型 | 结论 | 回应位置 | 说明 |\n|---|---|---|---|---|\n" + "\n".join(
            "| %s %s | %s | %s | %s | %s |" % (i["rq"], clamp(i["text"], 60).replace("|", "/"), i["kind"], STATUS_ZH[i["status"]],
                                            "、".join(i["locations"]) or "—", clamp(i["note"], 80).replace("|", "/")) for i in items) + "\n"
    cited_pids = [r["pid"] for r in rendered["references"]]
    cited_ev = [a["evidence"] for m in rendered["evidence_map"] for a in m["anchors"]]
    ctx.progress("证据视图")
    views = evidence_views(ws, list(dict.fromkeys(cited_ev)), limit=int(args.get("views") or 80))
    from ..verify.scope import scope_of
    summary["downgraded"] = sum(1 for r in all_results if "strength_over" in (r.get("problems") or []))
    survey["scope"] = scope_of(ws, list(dict.fromkeys(cited_ev)), survey=True)
    survey.update(sections=sections, verification=summary, removed=removed, stage="review", tier=tier, at=now_iso(),
                  conformity=conformity["counts"], references=rendered["references"],
                  evidence={k: {kk: v.get(kk) for kk in ("id", "pid", "kind", "page", "quote", "status", "title", "year", "image", "table_window", "subject")}
                            for k, v in views.items()})
    survey["verification"]["unsupported"] = []
    ws.write_json("report/survey.json", survey)
    ws.write_text("report/survey.md", md)
    ws.write_json("report/evidence_map.json", rendered["evidence_map"])
    ws.write_text("report/references.bib", bibtex(ws, cited_pids))
    return {"summary": "审查（%s）：保留 %d 句，删除未获支持 %d 句；需求满足 %d / 部分 %d / 未满足 %d" % (
        tier, summary["sentences"], len(removed), conformity["counts"]["satisfied"], conformity["counts"]["partial"], conformity["counts"]["unsatisfied"]),
        "outputs": cited_pids, "file": "report/survey.md"}


def cited_evidence(ws: Any) -> list[Evidence]:
    m = ws.read_json("report/evidence_map.json", []) or []
    return [e for e in ws.get_many(list(dict.fromkeys(a["evidence"] for x in m for a in x.get("anchors", [])))) if isinstance(e, Evidence)]
