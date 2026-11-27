#!/usr/bin/env python3
"""rc-corpus MCP server: topic workspace, research objects, parsing, retrieval,
evidence, verification, conflicts, multi-hop reasoning, stage-graph runs and
background pipelines. Every tool takes `workspace` = the session's absolute
working directory."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Literal, Optional

if __package__ in (None, ""):  # started as a script: make the package importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "research_core.mcp"

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from .. import __version__  # noqa: E402
from ..answer import TIERS, check_answer, load_answer  # noqa: E402
from ..budget import Budget  # noqa: E402
from ..memory import Memory  # noqa: E402
from ..buildinfo import build_info  # noqa: E402
from ..conflicts import conflicts_touching, describe  # noqa: E402
from ..entities import EntityRegistry  # noqa: E402
from ..evidence import evidence_from_cell, evidence_from_passage  # noqa: E402
from ..parse import import_pdf, parse_paper  # noqa: E402
from ..pipelines import PipelineRunner, describe as describe_pipelines  # noqa: E402
from ..resilience import INPUT, RCError  # noqa: E402
from ..retrieval import Retriever  # noqa: E402
from ..runtime import RunManager  # noqa: E402
from ..schemas import Claim, Requirement, Table, model_for  # noqa: E402
from ..trace import Trace  # noqa: E402
from ..triage import triage  # noqa: E402
from ..verify import parse_marked_text, render_markdown, verify_sentences  # noqa: E402
from ..verify.contract import from_json  # noqa: E402
from ..verify.guards import fix_items, guard_report  # noqa: E402
from ..views import evidence_view  # noqa: E402
from .common import ON_OPEN, llm_for, safe, ws_for  # noqa: E402

INSTRUCTIONS = """ResearchCopilot research core. Pass `workspace` = your absolute working directory on every call.
Evidence contract: cite facts as [[EV-…]] evidence ids (never write reference numbers); create evidence with
rc_cite from rc_search_corpus hits (a verbatim quote from a passage, or a table cell row/col); mark general
knowledge as [[MK]]. Chat: rc_triage a new question; give answers through rc_answer (tier quick / grounded /
verified) and output its `markdown`; check drafts or sections with rc_verify. Multi-hop questions: rc_reason.
Runs: rc_run_start → follow the state card (rc_stage_card) → rc_stage_submit; transitions are decided by the
program, ask for changes with rc_stage_propose. Long work: rc_pipeline_start (you are notified when it ends).
Ideas: rc_idea_list / rc_idea_get / rc_idea_update (one plan field) / rc_idea_select / rc_idea_kill / rc_idea_handoff.
Experiment results flowing back to the literature: rc_feedback (show the researcher what was strengthened, weakened or overturned).
Results bundle for the researcher to download or share: rc_export (also refreshed automatically; the overview page has the button).
Next steps across modes: rc_map."""

server = MCPServer("rc-corpus", instructions=INSTRUCTIONS, version=__version__, log_level="WARNING")
runner = PipelineRunner()
ON_OPEN.append(runner.sweep)
RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
RW = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
NET = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)


def _dump(o: Any, fields: Optional[list[str]] = None) -> dict:
    d = o.model_dump(mode="json")
    if fields:
        d = {k: d[k] for k in ["id", "type"] + fields if k in d}
    return d


# ── workspace & objects ─────────────────────────────────────────────────────
@server.tool(annotations=RW)
@safe
def rc_research_check(workspace: str, action: Literal["prediction_register", "prediction_resolve", "attempt_record", "attempt_search", "comparison_groups", "calibration_summary", "negative_certify", "negative_experiment", "impact_analyze", "summary"], payload: Optional[dict[str, Any]] = None) -> dict:
    """Record forecasts and failed attempts, and run the three strict checks.

    `negative_certify` judges a null result only when power, a reproduced positive control, a reproduced
    baseline and an equivalence CI are all supplied; `negative_experiment` builds that judgement from a saved
    analysis without inventing missing controls. `calibration_summary` reports descriptive Brier scores for
    recorded forecasts. `impact_analyze` marks recorded dependants as needs_review instead of rewriting them.
    """
    from ..research_checks import operate
    return operate(ws_for(workspace), action, payload or {})


@server.tool(annotations=RW)
@safe
def rc_workspace_init(workspace: str, topic: str = "", language: Literal["zh", "en"] = "zh") -> dict:
    """Initialize (idempotent) the topic workspace layout under `workspace`; returns its status."""
    return ws_for(workspace).init(topic, language)


@server.tool(annotations=RO)
@safe
def rc_workspace_status(workspace: str) -> dict:
    """Object counts, runs, active run and pending handoff of the workspace."""
    ws = ws_for(workspace)
    st = ws.status()
    st["build"] = build_info()
    st["active_run"] = RunManager(ws).active_id()
    st["pending_handoff"] = ws.read_json(".rc/pending_handoff.json")
    return st


@server.tool(annotations=RO)
@safe
def rc_get(workspace: str, ids: list[str], fields: Optional[list[str]] = None) -> dict:
    """Read research objects by id (P-, PS-, T-, F-, EQ-, EN-, EV-, CL-, RQ-, CHN-, CF-, G-, I-, H-, X-, RUN-, M-, HO-)."""
    ws = ws_for(workspace)
    out, missing = [], []
    for i in ids[:50]:
        o = ws.get(i)
        (out.append(_dump(o, fields)) if o is not None else missing.append(i))
    return {"objects": out, "missing": missing}


@server.tool(annotations=RO)
@safe
def rc_query(workspace: str, type: str, where: Optional[dict[str, Any]] = None, limit: int = 50, fields: Optional[list[str]] = None) -> dict:
    """List objects of one type, optionally filtered by exact field values."""
    ws = ws_for(workspace)
    objs = ws.query(type, where=where, limit=max(1, min(limit, 500)))
    return {"count": len(objs), "objects": [_dump(o, fields) for o in objs]}


@server.tool(annotations=NET)
@safe
async def rc_import(workspace: str, pdf_paths: Optional[list[str]] = None, ids: Optional[list[str]] = None, parse: bool = True) -> dict:
    """Add papers to the topic corpus: local PDFs (absolute paths) and/or external ids (doi:/arxiv:/openalex:/s2:/dblp:)
    whose open-access PDF is fetched; each is parsed into passages, tables, figures and formulas."""
    ws = ws_for(workspace)
    out: list[dict] = []
    for p in pdf_paths or []:
        try:
            src = import_pdf(ws, p, by={"stage": "import"})
            rep = await asyncio.to_thread(parse_paper, ws, src.id, by={"stage": "import"}) if parse else None
            if rep:
                reg = EntityRegistry(ws)
                for t in ws.query("table", pid=src.id):
                    reg.from_table(t, ws.get(src.id).title)
            out.append({"pid": src.id, "title": ws.get(src.id).title, "status": "fulltext" if rep else "registered",
                        "parse": {k: rep[k] for k in ("passages", "tables", "figures", "formulas", "quality")} if rep else None})
        except RCError as exc:
            out.append({"path": p, "error": exc.to_dict()})
    if ids:
        from ..papers_bridge import import_external
        for i in ids:
            try:
                out.append(await import_external(ws, i, parse=parse, by={"stage": "import"}))
            except RCError as exc:
                out.append({"id": i, "error": exc.to_dict()})
    return {"imported": out}


@server.tool(annotations=RW)
@safe
async def rc_parse(workspace: str, pid: str) -> dict:
    """Re-parse one paper's PDF (always, even when the same PDF was parsed before); returns the parse quality report."""
    ws = ws_for(workspace)
    rep = await asyncio.to_thread(parse_paper, ws, pid, by={"stage": "parse"}, force=True)
    reg = EntityRegistry(ws)
    for t in ws.query("table", pid=pid):
        reg.from_table(t, ws.get(pid).title)
    return rep


@server.tool(annotations=RO)
@safe
def rc_get_table(workspace: str, table_id: str) -> dict:
    """A table as a grid with row/column indices, caption, header rows and reliability."""
    t = ws_for(workspace).get(table_id)
    if not isinstance(t, Table):
        raise RCError(INPUT, "not a table id: %s" % table_id, field_name="table_id")
    return {"id": t.id, "pid": t.pid, "page": t.page, "caption": t.caption, "header_rows": t.header_rows, "reliable": t.reliable,
            "grid": t.grid()}


@server.tool(annotations=RO)
@safe
def rc_entities(workspace: str, query: str = "", kind: Optional[Literal["method", "dataset", "metric", "task", "other"]] = None, limit: int = 50) -> dict:
    """List normalized entities (methods, datasets, metrics, tasks) with aliases; filter by name or kind."""
    ws = ws_for(workspace)
    from ..entities import norm_key
    q = norm_key(query)
    out = []
    for e in ws.query("entity"):
        if kind and e.kind != kind:
            continue
        if q and not any(q in norm_key(n) for n in [e.canonical] + e.aliases):
            continue
        out.append({"id": e.id, "kind": e.kind, "canonical": e.canonical, "aliases": e.aliases, "occurrences": len(e.occurrences)})
        if len(out) >= limit:
            break
    return {"entities": out}


@server.tool(annotations=RW)
@safe
def rc_entity_merge(workspace: str, ids: list[str], canonical: str = "", reason: str = "") -> dict:
    """Merge entities that name the same thing (conflict-checked, logged, reversible with rc_entity_split)."""
    e = EntityRegistry(ws_for(workspace)).merge(ids, canonical or None, reason)
    return _dump(e)


@server.tool(annotations=RW)
@safe
def rc_entity_split(workspace: str, id: str, aliases: list[str], reason: str = "") -> dict:
    """Move some aliases of an entity into a new entity (undo a wrong merge)."""
    return _dump(EntityRegistry(ws_for(workspace)).split(id, aliases, reason))


@server.tool(annotations=RW)
@safe
def rc_add_requirements(workspace: str, items: list[dict[str, Any]]) -> dict:
    """Record atomic user requirements: items = [{kind: hard|soft|focus|exclude, text, user_quote, priority, applies_to}].
    user_quote must be the user's own words. applies_to: "paper" when a single paper can be judged against it
    (screening uses only these); "report" when it is about the review itself (language, structure, format,
    number of papers, confirmations, tools or pipelines, what to emphasize), kept for the outline, writing and
    conformity checks. Leave it out to let screening decide it (recorded on the requirement).
    To change recorded requirements pass their id: {id: "RQ-…", applies_to: "report"} updates only the given
    fields; {id: "RQ-…", remove: true} deletes one."""
    ws = ws_for(workspace)
    out: list[Requirement] = []
    removed: list[str] = []
    for n, i in enumerate(items):
        rid = str(i.get("id") or "")
        if rid:
            old = ws.get(rid)
            if not isinstance(old, Requirement):
                raise RCError(INPUT, "unknown requirement %s" % rid, field_name="items.id")
            if i.get("remove") is True:
                ws.delete(rid)
                removed.append(rid)
                continue
            changes = {k: i[k] for k in ("kind", "text", "user_quote", "priority", "applies_to") if k in i}
            if "applies_to" in changes:
                changes["applies_to_by"] = "agent"
            out.append(Requirement.model_validate(old.model_dump() | changes))
        else:
            if not str(i.get("text") or "").strip():
                raise RCError(INPUT, "items[%d] has no text (to change a recorded requirement pass its id)" % n, field_name="items.text")
            out.append(Requirement(kind=i.get("kind", "soft"), text=i.get("text", ""), user_quote=i.get("user_quote", ""),
                                   priority=int(i.get("priority", 2)), applies_to=i.get("applies_to", "")))
    res: dict[str, Any] = {"requirements": [_dump(r) for r in ws.put_many(out, by={"stage": "brief"})]}
    if removed:
        res["removed"] = removed
    return res


# ── retrieval & evidence ────────────────────────────────────────────────────
@server.tool(annotations=RO)
@safe
def rc_search_corpus(workspace: str, query: str, k: int = 8, types: Optional[list[Literal["passage", "table", "figure", "formula"]]] = None,
                     pids: Optional[list[str]] = None, graph_hops: int = 0) -> dict:
    """Search the topic corpus (BM25 + optional vectors + entity aliases; graph_hops>0 follows dataset/metric/entity links).
    Hits carry page numbers; table hits list matching row indices. Cite with rc_cite."""
    ws = ws_for(workspace)
    hits = Retriever(ws, llm_for(ws)).search(query, k=max(1, min(k, 30)), types=list(types) if types else None, pids=pids, graph_hops=max(0, min(graph_hops, 2)))
    return {"hits": [h.to_dict() for h in hits]}


@server.tool(annotations=RO)
@safe
def rc_read_passage(workspace: str, pid: str, page: Optional[int] = None, section: str = "", passage_id: str = "", max_chars: int = 6000) -> dict:
    """Read original text: one passage, a whole page, or the passages of a section of paper `pid`."""
    ws = ws_for(workspace)
    if passage_id:
        p = ws.get(passage_id)
        return _dump(p) if p else {"missing": passage_id}
    if page:
        pages = ws.read_jsonl("corpus/papers/%s/pages.jsonl" % pid)
        if not 1 <= page <= len(pages):
            raise RCError(INPUT, "page out of range 1..%d" % len(pages), field_name="page")
        return {"pid": pid, "page": page, "text": pages[page - 1]["text"][:max_chars]}
    ps = [p for p in ws.query("passage", pid=pid) if not section or section.lower() in p.section.lower()]
    text, used = "", []
    for p in ps:
        if len(text) + len(p.text) > max_chars:
            break
        text += "\n\n[%s p.%d %s]\n%s" % (p.id, p.page, p.section, p.text)
        used.append(p.id)
    return {"pid": pid, "passages": used, "text": text.strip()}


@server.tool(annotations=RW)
@safe
def rc_cite(workspace: str, source_id: str, quote: str = "", row: Optional[int] = None, col: Optional[int] = None,
            subject: Literal["this_paper", "baseline", "cited_work", "background", "unknown"] = "unknown") -> dict:
    """Create an evidence id to cite: a verbatim quote from a passage (source_id = PS-…), or a table cell
    (source_id = T-…, row, col). Fails if the quote is not in the passage."""
    ws = ws_for(workspace)
    if source_id.startswith("T-"):
        if row is None or col is None:
            raise RCError(INPUT, "table evidence needs row and col", field_name="row/col")
        ev = evidence_from_cell(ws, source_id, row, col, by={"stage": "cite"})
    else:
        ev = evidence_from_passage(ws, source_id, quote, subject=subject, by={"stage": "cite"})
    return {"id": ev.id, "pid": ev.pid, "quote": ev.quote, "page": ev.anchor.page, "subject": ev.subject,
            "numbers": [n.model_dump(exclude_defaults=True) for n in ev.numbers]}


@server.tool(annotations=RW)
@safe
async def rc_verify(workspace: str, text: str = "", sentences: Optional[list[dict[str, Any]]] = None,
                    tier: Literal["grounded", "verified"] = "grounded", allow_model_knowledge: bool = True) -> dict:
    """Verify an answer written with [[EV-…]] marks (or sentence JSON). grounded: program checks only (fast);
    verified: also model entailment. Returns per-sentence status, problems, fixes and conflicts among the cited evidence."""
    ws = ws_for(workspace)
    sents = from_json(sentences) if sentences else parse_marked_text(text)
    rep = await verify_sentences(ws, sents, tier=tier, llm=llm_for(ws) if tier == "verified" else None, allow_model_knowledge=allow_model_knowledge)
    cited = {e for s in sents for e in s.evidence}
    rep["fix_items"] = fix_items(rep["results"])
    rep["guards"] = guard_report(rep["results"])
    rep["conflicts"] = [describe(ws, c) for c in conflicts_touching(ws, cited)]
    ws.write_json(".rc/last_verify.json", {"summary": rep["summary"], "results": rep["results"], "conflicts": rep["conflicts"]})
    return rep


@server.tool(annotations=RW)
@safe
def rc_render(workspace: str, sections: list[dict[str, Any]], out_path: str = "") -> dict:
    """Render sections [{heading, sentences: [{text, evidence:[EV-…]}] }] (or {heading, text} with [[EV]] marks) into Markdown
    with program-numbered citations and a reference list; optionally write it to `out_path` (workspace-relative)."""
    ws = ws_for(workspace)
    secs = []
    for s in sections:
        sents = from_json(s["sentences"]) if s.get("sentences") else parse_marked_text(s.get("text", ""))
        secs.append({"heading": s.get("heading", ""), "level": s.get("level", 2), "sentences": sents})
    out = render_markdown(ws, secs)
    if out_path:
        ws.write_text(out_path, out["markdown"])
        ws.write_json(str(Path(out_path).with_suffix(".evidence_map.json")), out["evidence_map"])
        out["written"] = out_path
    return out


@server.tool(annotations=RO)
@safe
def rc_conflicts(workspace: str, ids: Optional[list[str]] = None, status: str = "") -> dict:
    """Conflicts (both sides with quotes and cause), all or only those touching the given evidence/claim ids."""
    ws = ws_for(workspace)
    cs = conflicts_touching(ws, ids) if ids else ws.query("conflict")
    if status:
        cs = [c for c in cs if c.status == status]
    return {"conflicts": [describe(ws, c) for c in cs]}


@server.tool(annotations=RO)
@safe
def rc_triage(workspace: str, message: str) -> dict:
    """Classify a Chat message: suggested mode (handoff card when not chat), answer tier (quick / grounded /
    verified), whether it needs a reasoning chain, the route (reason / corpus / papers / model) and the steps."""
    return triage(ws_for(workspace), message)


@server.tool(annotations=RW)
@safe
async def rc_answer(workspace: str, text: str, tier: Literal["quick", "grounded", "verified"] = "grounded", question: str = "",
                    revision: int = 0, run_id: str = "") -> dict:
    """Answer contract: verify an answer written with [[EV-…]] / [[MK]] marks at the tier, render program-numbered
    citations keeping your Markdown, and save the answer record the UI shows. Output its `markdown` as the final
    answer; follow `next` (one revision when `needs_revision`, then call again with revision=1)."""
    ws = ws_for(workspace)
    if tier not in TIERS:
        raise RCError(INPUT, "tier must be one of %s" % ", ".join(TIERS), field_name="tier")
    if not (text or "").strip():
        raise RCError(INPUT, "empty answer text", field_name="text")
    return await check_answer(ws, text, tier=tier, question=question, llm=llm_for(ws) if tier == "verified" else None,
                              run_id=run_id or RunManager(ws).active_id(), revision=revision)


@server.tool(annotations=RO)
@safe
def rc_answer_get(workspace: str, answer_id: str) -> dict:
    """A saved answer record (sentences with statuses, references, evidence views, conflicts)."""
    rec = load_answer(ws_for(workspace), answer_id)
    if rec is None:
        raise RCError(INPUT, "unknown answer %s" % answer_id, field_name="answer_id")
    return rec


@server.tool(annotations=RW)
@safe
def rc_evidence_view(workspace: str, evidence_id: str, refresh: bool = False) -> dict:
    """Display record of one evidence (paper, page, quote or table window) with a highlighted page crop (PNG path)."""
    rec = evidence_view(ws_for(workspace), evidence_id, refresh=refresh)
    if rec.get("missing"):
        raise RCError(INPUT, "unknown evidence %s" % evidence_id, field_name="evidence_id")
    return rec


@server.tool(annotations=RO)
@safe
def rc_qcard_get(workspace: str, card_id: str = "") -> dict:
    """The research question card (latest when no id): fields, closest works with differences, open points,
    status, version history, and what is still missing."""
    from ..qcard import check, get
    c = get(ws_for(workspace), card_id)
    return {"card": c.model_dump(), **check(c)}


@server.tool(annotations=RW)
@safe
def rc_qcard_update(workspace: str, card_id: str = "", object: str = "", question: str = "", scope: str = "", criteria: str = "",
                    nearest: Optional[list[dict[str, str]]] = None, open_points: Optional[list[str]] = None, note: str = "") -> dict:
    """Create or revise the research question card from the conversation (empty fields keep their value).
    nearest = [{ref: P-/EV- id or doi:/arxiv:/title:…, title, difference}]: the closest works and how this question
    differs. open_points = what still needs the researcher. Write only what the researcher said or agreed to."""
    from ..qcard import FIELDS, NAMES, check, latest, placeholder, update
    ws = ws_for(workspace)
    prev = ws.get(card_id) if card_id else latest(ws)
    prev_at = getattr(prev, "updated_at", "") if prev is not None else ""
    given = {"object": object, "question": question, "scope": scope, "criteria": criteria}
    moved = [NAMES[k] for k in FIELDS if given[k].strip() and placeholder(given[k])]
    c = update(ws, card_id, note=note, object=object, question=question, scope=scope, criteria=criteria,
               nearest=nearest, open_points=open_points)
    out: dict[str, Any] = {"card": c.model_dump(), **check(c)}
    if moved:
        out["moved_to_open_points"] = moved
        out["note"] = "%s 含“待澄清 / 待定”等占位语，未写入字段，已转入 open_points；研究者说清后再写入该字段" % "、".join(moved)
    if c.updated_at != prev_at:
        changed = (c.history[-1].get("changed") if c.history else []) or []
        names = [NAMES.get(k, {"open_points": "待澄清点", "status": "状态"}.get(k, k)) for k in changed]
        RunManager(ws).record_tool("rc_qcard_update", "问题卡 %s 更新：%s" % (c.id, "、".join(names) or "—"), outputs=[c.id], update=True)
    rm = RunManager(ws)
    if rm.active_id():
        try:
            a = next((x for x in rm.card()["active"] if x.get("type") == "dialog" and "ready" in x), None)
        except RCError:
            a = None
        if a is not None:
            out["stage"] = {"id": a["id"], "ready": a["ready"], "missing": a.get("missing", []), "next_action": a["next_action"]}
    return out


@server.tool(annotations=RW)
@safe
def rc_qcard_to_requirements(workspace: str, card_id: str = "") -> dict:
    """Deep Research R0: turn a (confirmed) question card into requirements that quote the card."""
    from ..qcard import to_requirements
    rows = to_requirements(ws_for(workspace), card_id)
    return {"requirements": [{"id": r.id, "kind": r.kind, "text": r.text, "applies_to": r.applies_to} for r in rows]}


@server.tool(annotations=RW)
@safe
def rc_save_note(workspace: str, text: str, evidence_ids: Optional[list[str]] = None) -> dict:
    """Save an answer as a note (chat/notes.md); its cited sentences become claims other modes can reference."""
    ws = ws_for(workspace)
    sents = parse_marked_text(text)
    claims = [Claim(text=s.text, evidence=s.evidence or (evidence_ids or []), origin="answer") for s in sents if s.evidence or evidence_ids]
    stored = ws.put_many(claims, by={"mode": "chat", "stage": "note"})
    with open(ws.path("chat/notes.md"), "a", encoding="utf-8") as f:
        f.write("\n\n---\n\n" + text.strip() + "\n")
    return {"claims": [c.id for c in stored]}


# ── reasoning & pipelines ───────────────────────────────────────────────────
def _with_run(rm: RunManager, res: dict, run_id: str = "") -> dict:
    """Name the run in every run-tool result (the UI and the host adapter key run state by it)."""
    if isinstance(res, dict) and not res.get("run_id"):
        rid = run_id or rm.active_id() or (rm.ws.read_json(".rc/active_run.json", {}) or {}).get("last_run", "")
        if rid:
            res = {**res, "run_id": rid}
    return res


def _pipeline_start(ws, kind: str, args: dict, run_id: str = "", stage: str = "") -> dict:
    rm = RunManager(ws)
    run_id = run_id or rm.active_id()
    llm = llm_for(ws)
    if run_id:
        try:
            state = rm.load(run_id)
            llm.budget = Budget.from_dict(state["budget"])
        except RCError:
            run_id = ""
    st = runner.start(ws, kind, args, llm, run_id=run_id, stage=stage)

    async def persist_budget() -> None:
        await runner.wait(st["id"])
        if run_id and llm.budget is not None:
            s = rm.load(run_id)
            s["budget"] = llm.budget.to_dict()
            rm.save(s)

    asyncio.get_running_loop().create_task(persist_budget())
    return st


@server.tool(annotations=NET)
@safe
async def rc_reason(workspace: str, question: str, force_multihop: Optional[bool] = None, allow_external: bool = False, wait_s: int = 150) -> dict:
    """Evidence-chain multi-hop reasoning: decompose, retrieve and verify hop by hop, compute comparisons, mark broken links.
    Waits up to wait_s seconds; otherwise returns a pipeline id (you will be notified)."""
    ws = ws_for(workspace)
    st = _pipeline_start(ws, "reason", {"question": question, "force_multihop": force_multihop, "allow_external": allow_external})
    try:
        await asyncio.wait_for(asyncio.shield(runner.wait(st["id"])), timeout=max(1, min(wait_s, 170)))
    except asyncio.TimeoutError:
        return {"status": "running", "pipeline_id": st["id"], "status_file": st["status_file"]}
    res = runner.result(ws, st["id"])
    chain = (res.get("result") or {}).get("chain")
    return {"status": res["status"], "chain": chain, "error": res.get("error")}


@server.tool(annotations=NET)
@safe
async def rc_pipeline_start(workspace: str, kind: str, args: Optional[dict[str, Any]] = None, stage: str = "") -> dict:
    """Start a background pipeline (kinds: see rc_pipeline_kinds). Returns its id and status file; a completion
    notice arrives as a job; then read rc_pipeline_result."""
    return _pipeline_start(ws_for(workspace), kind, args or {}, stage=stage)


@server.tool(annotations=RO)
@safe
def rc_pipeline_kinds() -> dict:
    """Available pipeline kinds and what they do."""
    return describe_pipelines()


@server.tool(annotations=RO)
@safe
def rc_pipeline_status(workspace: str, pipeline_id: str) -> dict:
    """Status and progress line of a pipeline."""
    return runner.status(ws_for(workspace), pipeline_id)


@server.tool(annotations=RO)
@safe
def rc_pipeline_result(workspace: str, pipeline_id: str) -> dict:
    """Result of a finished pipeline."""
    return runner.result(ws_for(workspace), pipeline_id)


@server.tool(annotations=RW)
@safe
async def rc_pipeline_cancel(workspace: str, pipeline_id: str) -> dict:
    """Cancel a running pipeline."""
    return runner.cancel(ws_for(workspace), pipeline_id)


# ── stage-graph runs ────────────────────────────────────────────────────────
@server.tool(annotations=RW)
@safe
def rc_run_start(workspace: str, mode: Literal["chat", "research", "experiment", "idea", "generic"], inputs: Optional[dict[str, Any]] = None,
                 policy: Literal["guided", "standard", "autonomous"] = "standard", depth: Optional[Literal["quick", "standard", "deep"]] = None,
                 graph: str = "", replace_active: bool = False) -> dict:
    """Start a stage-graph run for this workspace; returns the run id and the first state card."""
    return RunManager(ws_for(workspace)).start(mode, graph or None, inputs or {}, policy, depth, replace_active=replace_active)


@server.tool(annotations=RO)
@safe
def rc_stage_card(workspace: str, run_id: str = "") -> dict:
    """Current state card: active stage, goal, outputs, gates, last failures, next action, budget, ledger tail."""
    return RunManager(ws_for(workspace)).card(run_id=run_id or None)


@server.tool(annotations=RW)
@safe
def rc_stage_submit(workspace: str, stage: str, outputs: Optional[dict[str, Any]] = None, note: str = "", run_id: str = "",
                    proposal: Optional[dict[str, Any]] = None) -> dict:
    """Submit a stage's outputs; the program runs its gates and decides: passed / fix (with fixes) / checkpoint.
    For a stage that ends at a checkpoint, pass `proposal` = the decision card {suggestion, reason, evidence: [ids],
    alternatives: [{option, impact}], judge: [points the researcher must judge]}."""
    rm = RunManager(ws_for(workspace))
    return _with_run(rm, rm.submit(stage, outputs or {}, note, run_id or None, proposal=proposal), run_id)


@server.tool(annotations=RW)
@safe
def rc_stage_propose(workspace: str, action: Literal["another_round", "back_to", "skip", "finalize_now"], reason: str, target: str = "", run_id: str = "") -> dict:
    """Propose a transition; approved or rejected by rule (round limits, budget, backtrack limit, optional stages)."""
    rm = RunManager(ws_for(workspace))
    return _with_run(rm, rm.propose(action, reason, target, run_id or None), run_id)


@server.tool(annotations=RW)
@safe
def rc_checkpoint(workspace: str, question: str, options: Optional[list[str]] = None, refs: Optional[list[str]] = None, run_id: str = "",
                  suggestion: str = "", reason: str = "", evidence: Optional[list[str]] = None,
                  alternatives: Optional[list[dict[str, str]]] = None, judge: Optional[list[str]] = None,
                  nature: Optional[list[Literal["direction", "irreversible", "cost", "evidence"]]] = None) -> dict:
    """Open a decision card for the researcher: your suggestion, its reason (with evidence ids), at least one
    alternative [{option, impact}], and the points the researcher must judge. Then stop and wait; record the
    researcher's choice with rc_checkpoint_resolve. Use it for direction, irreversible, costly, or under-evidenced decisions."""
    rm = RunManager(ws_for(workspace))
    proposal = {"suggestion": suggestion, "reason": reason, "evidence": evidence, "alternatives": alternatives, "judge": judge}
    return _with_run(rm, rm.checkpoint(question, options, refs, run_id=run_id or None, proposal=proposal, nature=list(nature or [])), run_id)


@server.tool(annotations=RW)
@safe
def rc_checkpoint_detail(workspace: str, cp_id: str, suggestion: str = "", reason: str = "", evidence: Optional[list[str]] = None,
                         alternatives: Optional[list[dict[str, str]]] = None, judge: Optional[list[str]] = None, run_id: str = "") -> dict:
    """Fill or revise the decision card of a pending checkpoint (empty fields keep their value)."""
    rm = RunManager(ws_for(workspace))
    proposal = {"suggestion": suggestion, "reason": reason, "evidence": evidence, "alternatives": alternatives, "judge": judge}
    return _with_run(rm, rm.checkpoint_detail(cp_id, proposal, run_id or None), run_id)


@server.tool(annotations=RW)
@safe
def rc_checkpoint_resolve(workspace: str, cp_id: str, decision: Literal["approve", "choose", "edit", "reject"], edits: str = "", remember: bool = False,
                          note: str = "", run_id: str = "", choice: str = "", reason: str = "", disagreement: str = "") -> dict:
    """Record the researcher's decision (it goes to topic memory). decision: approve (the suggestion), choose
    (an alternative: choice="alternative:<n>"), edit (edits = the researcher's change), reject. reason = the
    researcher's reason in their words; disagreement = your dissent when the researcher overrode your suggestion
    (state it once with evidence, then follow the researcher). remember=true also saves the edit as a topic rule."""
    rm = RunManager(ws_for(workspace))
    return _with_run(rm, rm.resolve(cp_id, decision, edits, remember, note, run_id or None, choice=choice, reason=reason,
                                    disagreement=disagreement), run_id)


@server.tool(annotations=RO)
@safe
def rc_overview(workspace: str) -> dict:
    """Topic overview: research-loop status, pending decisions, memory, trust, outputs, usage and the running
    version; also written to .rc/overview.json for the overview page."""
    from ..overview import refresh
    return refresh(ws_for(workspace), force=True) or {}


@server.tool(annotations=RO)
@safe
def rc_memory(workspace: str, status: Literal["all", "active", "needs_review", "revoked"] = "all") -> dict:
    """Topic memory: the researcher's decisions (with reasons, alternatives and recorded disagreements),
    decisions needing review, killed ideas, failed runs and preferences."""
    mem = Memory(ws_for(workspace))
    return {"decisions": mem.decisions(None if status == "all" else status), "summary": mem.write_summary()}


@server.tool(annotations=RW)
@safe
def rc_memory_update(workspace: str, decision_id: str, action: Literal["revoke", "reaffirm"], reason: str = "") -> dict:
    """Only at the researcher's request: revoke a decision (no longer applied) or reaffirm one flagged for review."""
    mem = Memory(ws_for(workspace))
    return {"decision": mem.revoke(decision_id, reason) if action == "revoke" else mem.reaffirm(decision_id, reason)}


@server.tool(annotations=RW)
@safe
def rc_run_finalize(workspace: str, run_id: str = "") -> dict:
    """Assemble the highest deliverable level reached and close the run."""
    rm = RunManager(ws_for(workspace))
    rid = run_id or rm.active_id()
    return _with_run(rm, rm.finalize(rid or None), rid)


@server.tool(annotations=RO)
@safe
def rc_run_list(workspace: str) -> dict:
    """Runs of this workspace."""
    return {"runs": RunManager(ws_for(workspace)).list_runs()}


@server.tool(annotations=RW)
@safe
def rc_efficiency(workspace: str, action: Literal["report", "set_baseline"] = "report", note: str = "") -> dict:
    """Efficiency (B6): model usage and cache hit rate, the prompt-structure audit (per prompt id: shared prefix between
    calls, system prompt variants, findings), R2 retrieval time and concurrency, reuse of parsed PDFs and extracted cards,
    and the comparison with the baseline. set_baseline records the current values as the baseline (e.g. after a baseline run)."""
    from ..efficiency import report, set_baseline
    ws = ws_for(workspace)
    if action == "set_baseline":
        return {"baseline": set_baseline(ws, note)}
    return report(ws)


@server.tool(annotations=RW)
@safe
def rc_feedback(workspace: str, experiment: str = "", mark_seen: bool = True) -> dict:
    """Experiment results flowing back to the literature (D2): changes not yet shown to the researcher (or all of one
    experiment's) — which literature evidence and claims an experiment strengthened, weakened or overturned (by the same
    dataset / metric / split / method), the experiment's claim and metric ids, the survey sentences and gaps resting on them,
    and the decisions flagged for review. Showing them marks them seen; the chat renders them as a notification."""
    from ..feedback import notification
    return notification(ws_for(workspace), experiment=experiment, mark_seen=mark_seen)


@server.tool(annotations=RW)
@safe
def rc_export(workspace: str, force: bool = False) -> dict:
    """Topic results bundle (F4): question card, survey, lineage, core papers, ideas with novelty contrast, experiment
    reports with the reproduction comparison, retrieval protocol, run report and trust statistics, with generation time
    and version, in report/export/rc-results.zip (the overview page downloads it). Regenerated only when the workspace
    changed unless `force`. Every number in the bundle names its source; `trace` reports the program's check
    (numbers and object ids that could not be traced)."""
    from ..export import export
    res = export(ws_for(workspace), force=force)
    return {k: v for k, v in res.items() if k != "sections"} | {"sections": [s["label"] for s in res.get("sections", [])]}


@server.tool(annotations=RW)
@safe
def rc_handoff(workspace: str, to_mode: Literal["chat", "research", "experiment", "idea"], brief: str, refs: Optional[list[str]] = None,
               from_mode: str = "chat") -> dict:
    """Hand work to another mode: records a Handoff (brief + object ids) with the trust state of each object (verification
    status, strength, whether it may serve as a basis downstream — only full-text-verified evidence may be an idea's source);
    the target mode page pre-fills from it and shows the trust state."""
    ho = RunManager(ws_for(workspace)).handoff(from_mode, to_mode, refs or [], brief)
    return _dump(ho)


@server.tool(annotations=RW)
@safe
def rc_trace_export(workspace: str, run_id: str = "", format: Literal["md", "json"] = "md") -> dict:
    """Export a run's trajectory (stages, steps, failures and recoveries, tokens) as a report file."""
    ws = ws_for(workspace)
    rm = RunManager(ws)
    run_id = run_id or rm.active_id() or (ws.read_json(".rc/active_run.json", {}) or {}).get("last_run", "")
    state = rm.load(run_id)
    tr = Trace.for_run(ws.root, run_id)
    steps = tr.read()
    summ = tr.summary()
    if format == "json":
        rel = ".rc/runs/%s/report.json" % run_id
        ws.write_json(rel, {"state": state, "summary": summ, "steps": steps, "ledger": ws.read_jsonl(".rc/runs/%s/ledger.jsonl" % run_id)})
    else:
        rel = ".rc/runs/%s/report.md" % run_id
        lines = ["# 运行报告 %s（%s）" % (run_id, state["graph"]), "", "状态：%s；可交付级别：%s" % (state["status"], state.get("level")), "",
                 "| 阶段 | 状态 | 轮次 |", "|---|---|---|"]
        lines += ["| %s | %s | %s |" % (k, v["status"], v["rounds"]) for k, v in state["stages"].items()]
        lines += ["", "步骤 %d；失败 %d；自愈率 %s；token %d" % (summ["steps"], summ["failures"], summ["self_heal_rate"], summ["tokens"]), "",
                  "| 步骤 | 阶段 | 类型 | 名称 | 状态 | 恢复 | ms |", "|---|---|---|---|---|---|---|"]
        lines += ["| %s | %s | %s | %s | %s | %s | %s |" % (s.get("step"), s.get("stage"), s.get("kind"), s.get("name"), s.get("status", ""),
                                                         ",".join(s.get("recovery", []) or []), s.get("ms", "")) for s in steps]
        cps = state.get("checkpoints") or []
        if cps:
            lines += ["", "## 决策", "", "| 检查点 | 问题 | 结果 | 选择 | 研究者理由 | 助手分歧 |", "|---|---|---|---|---|---|"]
            lines += ["| %s | %s | %s | %s | %s | %s |" % (c["id"], str(c.get("question", "")).replace("|", "/"), c.get("status", ""),
                                                          str(c.get("chosen", "")).replace("|", "/"), str(c.get("reason_by_researcher", "")).replace("|", "/"),
                                                          str(c.get("disagreement", "")).replace("|", "/")) for c in cps]
        try:
            from ..budget import UsageLedger
            u = UsageLedger(ws.rc_dir / "usage.jsonl").summary()
            lines += ["", "## 用量（课题累计）", "", "调用 %s；输入 token %s（缓存 %s，命中率 %s）；输出 token %s；耗时 %.0f s" % (
                u.get("calls"), u.get("input_tokens"), u.get("cached_tokens"), u.get("cache_hit_rate"), u.get("output_tokens"), (u.get("ms") or 0) / 1000)]
        except Exception:  # noqa: BLE001
            pass
        ws.write_text(rel, "\n".join(lines) + "\n")
        ws.write_text("report/run_report.md", "\n".join(lines) + "\n")
    return {"path": str(ws.path(rel)), "summary": summ}


# ── ideas and the research map ─────────────────────────────────────────────
@server.tool(annotations=RO)
@safe
def rc_idea_list(workspace: str, status: str = "") -> dict:
    """Ideas with status, novelty verdict, structure check, rank, and kill reason (status filters: draft, reviewed, selected, testing,
    supported, refuted, insufficient, killed)."""
    from ..schemas import Idea
    ws = ws_for(workspace)
    out = []
    for i in ws.query("idea"):
        if not isinstance(i, Idea) or (status and i.status != status):
            continue
        out.append({"id": i.id, "title": i.title, "status": i.status, "kill_reason": i.kill_reason, "source_gaps": i.source_gaps,
                    "novelty": (i.plan.get("novelty") or {}).get("verdict"), "check_ok": (i.plan.get("check") or {}).get("ok"),
                    "rank": i.plan.get("rank"), "experiments": i.plan.get("experiments", []), "tests": i.plan.get("tests", [])})
    return {"ideas": out, "ranking": (ws.read_json("ideas/ranking.json", {}) or {}).get("order", [])}


@server.tool(annotations=RO)
@safe
def rc_idea_get(workspace: str, idea: str) -> dict:
    """One idea: the IdeaPlan, its structure check, the novelty contrast table, the review, and the files."""
    from ..idea.common import idea_rel
    from ..idea.lifecycle import idea_of
    ws = ws_for(workspace)
    i = idea_of(ws, idea)
    return {**_dump(i), "contrast": ws.read_json(idea_rel(i.id, "contrast.json"), None), "review": ws.read_json(idea_rel(i.id, "review.json"), None),
            "files": {k: str(ws.path(idea_rel(i.id, f))) for k, f in (("plan", "plan.json"), ("doc", "idea.md"), ("draft", "experiment_draft.json"))
                      if ws.path(idea_rel(i.id, f)).exists()}}


@server.tool(annotations=RW)
@safe
def rc_idea_update(workspace: str, idea: str, field: str, value: Any) -> dict:
    """Replace one IdeaPlan field (insight, source_gaps, evidence, assumptions, mechanism, hypotheses, related_roles, interfaces,
    minimal_experiment, kill_criteria, resources_risks, novelty_claims) and re-run the structure check."""
    from ..idea.common import PLAN_FIELDS, IdeaPlan, check_plan, idea_rel
    from ..idea.lifecycle import idea_of
    from ..schemas import now_iso
    ws = ws_for(workspace)
    i = idea_of(ws, idea)
    if field not in PLAN_FIELDS:
        raise RCError(INPUT, "unknown plan field %s" % field, field_name="field", expected=", ".join(PLAN_FIELDS))
    merged = IdeaPlan.model_validate({**{k: i.plan.get(k) for k in IdeaPlan.model_fields if k in i.plan}, field: value}).model_dump()
    i.plan[field] = merged[field]
    if field == "source_gaps":
        i.source_gaps = [g for g in merged[field] if ws.get(g) is not None]
    probs = check_plan(ws, i.plan)
    i.plan["check"] = {"ok": not [x for x in probs if x["severity"] == "high"], "problems": probs, "at": now_iso()}
    ws.put(i, by={"stage": "agent-edit"})
    ws.write_json(idea_rel(i.id, "plan.json"), i.plan)
    return {"idea": i.id, "field": field, "check": i.plan["check"]}


@server.tool(annotations=RW)
@safe
def rc_idea_select(workspace: str, idea: str, note: str = "") -> dict:
    """Record the user's choice of an idea to pursue (status → selected)."""
    from ..idea.lifecycle import select
    i = select(ws_for(workspace), idea, note, by={"stage": "checkpoint"})
    return {"idea": i.id, "status": i.status}


@server.tool(annotations=RW)
@safe
def rc_idea_kill(workspace: str, idea: str, reason: str) -> dict:
    """Kill an idea with its reason (kept on record); rc_idea_revive undoes it."""
    from ..idea.lifecycle import kill
    i = kill(ws_for(workspace), idea, reason, by={"stage": "agent"})
    return {"idea": i.id, "status": i.status, "kill_reason": i.kill_reason}


@server.tool(annotations=RW)
@safe
def rc_idea_revive(workspace: str, idea: str) -> dict:
    """Bring a killed idea back (its previous kill reason stays in the plan's history)."""
    from ..idea.lifecycle import revive
    i = revive(ws_for(workspace), idea, by={"stage": "agent"})
    return {"idea": i.id, "status": i.status}


@server.tool(annotations=RW)
@safe
def rc_idea_handoff(workspace: str, idea: str) -> dict:
    """I7: draft the idea's minimal falsification experiment (ExperimentSpec + hypotheses for rc_exp_create, with what is still to fill in)
    and hand it to the experiment mode. In experiment mode pass idea=<I-id> to rc_exp_create so verdicts flow back to the idea."""
    from ..idea.lifecycle import handoff
    return handoff(ws_for(workspace), idea)


@server.tool(annotations=RW)
@safe
def rc_idea_first(workspace: str, idea: str, decision_id: str, judgement: Literal["first_in_scope", "not_first", "undecided"]) -> dict:
    """Record the researcher's judgement whether an idea is first of its kind. The program only says "not found among
    the retrieved works"; this judgement is the researcher's: open a decision card about the idea (refs=[I-…]) with the
    novelty scope and the nearest works, and after the researcher decides pass that decision's id (DEC-…)."""
    from ..idea.trial import judge_first
    return judge_first(ws_for(workspace), idea, decision_id, judgement)


@server.tool(annotations=RW)
@safe
def rc_map(workspace: str) -> dict:
    """Research map: counts and relations of sources, gaps, conflicts, ideas and experiments, and next-step suggestions
    (also written to .rc/map.json for the map panel)."""
    from ..research_map import build_map
    m = build_map(ws_for(workspace))
    return {"counts": m["counts"], "suggestions": m["suggestions"], "edges": len(m["edges"]), "file": ".rc/map.json"}


@server.tool(annotations=RO)
@safe
def rc_lineage(workspace: str, pid: str = "", kind: str = "", limit: int = 60) -> dict:
    """Technical lineage of the included papers (written by R5): method families (branches), typed relations
    between papers (improves / compares / extends / refutes / combines / related) with the condition and the
    located citing sentence (evidence id), and plain citations. Filter by a paper (pid, either end) or a relation
    kind. Cite a relation in writing only through its evidence id."""
    ws = ws_for(workspace)
    lin = ws.read_json("analysis/lineage.json", None)
    if not isinstance(lin, dict):
        raise RCError(INPUT, "no lineage yet: run R5 (rc_pipeline_start kind=\"synthesize\")", field_name="workspace")
    edges = [e for e in lin.get("edges", []) if (not pid or pid in (e["src"], e["dst"])) and (not kind or e["kind"] == kind)]
    return {"stats": lin.get("stats"), "families": [{"name": f["name"], "papers": len(f["papers"]), "first": f["first"], "latest": f["latest"]}
                                                    for f in lin.get("families", [])],
            "edges": edges[:max(1, limit)], "more": max(0, len(edges) - limit), "file": "analysis/lineage.json"}


@server.tool(annotations=RW)
@safe
def rc_core_papers(workspace: str, action: Literal["get", "add", "remove"] = "get", pid: str = "", reason: str = "") -> dict:
    """Core papers of the topic, computed in R5 by role (founder of a branch, common baseline, bridge between branches,
    latest representative), each with its basis (relations and evidence) and relevance to the direction. A proposal
    until the researcher confirms it at the R5 decision card. add / remove only at the researcher's request, with the
    researcher's reason: the change is recorded in topic memory."""
    from ..survey import core
    ws = ws_for(workspace)
    if action == "get":
        doc = ws.read_json(core.CORE, None)
        if not isinstance(doc, dict):
            raise RCError(INPUT, "no core papers yet: run R5 (rc_pipeline_start kind=\"synthesize\")", field_name="workspace")
        return {**doc, "file": core.CORE}
    rm = RunManager(ws)
    return core.edit(ws, action, pid, reason, run=rm.active_id())


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
