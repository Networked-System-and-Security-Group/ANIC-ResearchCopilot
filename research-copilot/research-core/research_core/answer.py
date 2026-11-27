"""Answer contract (Chat, and prose answers in any mode).

Three tiers:
  quick     no retrieval, no checks; factual sentences are reported as model knowledge
  grounded  locate every cited quote/cell and check numbers, subject, strength (program only, fast)
  verified  grounded + model entailment; when too many factual sentences are unsupported the answer
            owes one revision (`needs_revision`)

`check_answer` verifies an answer written with `[[EV-…]]` / `[[MK]]` marks, renders it with
program-numbered citations while keeping the author's Markdown layout, builds evidence views for the
UI, and saves `.rc/answers/<ANS-id>.json` — the record the client's citation card and evidence
panel read. Nothing here asks the model to number references.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from .conflicts import conflicts_touching, describe
from .schemas import Evidence, Source, now_iso
from .textutil import clamp
from .verify.contract import MARK, SentenceResult, parse_marked_text, summarize, verify_sentences
from .verify.guards import fix_items, guard_report
from .verify.render import reference_line, render_metric_refs
from .views import evidence_views
from .verify.scope import scope_of
from .workspace import Workspace

TIERS = ("quick", "grounded", "verified")
REVISE_ABOVE = 0.2         # verified tier: unsupported share of factual sentences that triggers a revision
MAX_REVISIONS = 1
STATUS_LABEL = {"verified": "已核验", "partial": "部分支持", "unsupported": "未获支持", "model_knowledge": "模型知识",
                "unverifiable": "无法核验", "n/a": "过渡句"}


def _pids_of(ws: Workspace, ids: list[str], cache: dict[str, Any]) -> list[tuple[str, str]]:
    """(evidence id, paper id) pairs for cited ids; claims expand to their evidence."""
    out: list[tuple[str, str]] = []
    for i in ids:
        if i not in cache:
            cache[i] = ws.get(i)
        obj = cache[i]
        if isinstance(obj, Evidence):
            out.append((obj.id, obj.pid))
        elif obj is not None:
            for e in ws.get_many(getattr(obj, "evidence", []) or []):
                if isinstance(e, Evidence):
                    out.append((e.id, e.pid))
    return out


def render_inline(ws: Workspace, text: str) -> dict[str, Any]:
    """Replace marks in place with `[n]` citations (numbered by first appearance of each paper), keep
    the Markdown layout, expand metric references, and append the reference list."""
    numbers: dict[str, int] = {}
    cache: dict[str, Any] = {}
    unknown: list[str] = []

    def sub(m: re.Match) -> str:
        body = m.group(1)
        if body == "MK":
            return ""
        ids = [x.strip() for x in re.split(r"[,，;；]", body) if x.strip()]
        nums: list[int] = []
        for i in ids:
            if i.startswith("M-"):
                continue
            pairs = _pids_of(ws, [i], cache)
            if not pairs:
                unknown.append(i)
            for _, pid in pairs:
                if pid not in numbers:
                    numbers[pid] = len(numbers) + 1
                if numbers[pid] not in nums:
                    nums.append(numbers[pid])
        return "".join("[%d]" % n for n in sorted(nums))

    body = MARK.sub(sub, text or "")
    body, metric_refs = render_metric_refs(ws, body)
    refs = []
    for pid, n in sorted(numbers.items(), key=lambda x: x[1]):
        src = ws.get(pid)
        refs.append({"n": n, "pid": pid, "line": reference_line(n, src) if isinstance(src, Source) else "[%d] %s" % (n, pid)})
    md = body.rstrip()
    if refs:
        md += "\n\n**参考文献**\n\n" + "\n".join("%s  " % r["line"] for r in refs)
    return {"markdown": md.strip() + "\n", "references": refs, "numbers": numbers, "unknown_ids": sorted(set(unknown)),
            "metric_refs": metric_refs}


def _quick_results(sents: list) -> list[dict]:
    out = []
    for i, s in enumerate(sents):
        status = "n/a" if s.kind in ("transition", "question") and not s.evidence else "model_knowledge"
        out.append(SentenceResult(index=i, text=s.text, evidence=list(s.evidence), status=status).to_dict())
    return out


async def check_answer(ws: Workspace, text: str, *, tier: str = "grounded", question: str = "", llm: Any = None,
                       run_id: str = "", revision: int = 0, allow_model_knowledge: bool = True,
                       entail_fn: Any = None, views: bool = True) -> dict[str, Any]:
    if tier not in TIERS:
        tier = "grounded"
    sents = parse_marked_text(text)
    if tier == "quick" and not any(s.evidence for s in sents):
        rep = {"results": _quick_results(sents)}
        rep["summary"] = summarize([SentenceResult(**r) for r in rep["results"]])
    else:
        rep = await verify_sentences(ws, sents, tier="verified" if tier == "verified" else "grounded",
                                     llm=llm if tier == "verified" else None, allow_model_knowledge=allow_model_knowledge,
                                     entail_fn=entail_fn if tier == "verified" else None)
    rendered = render_inline(ws, text)
    numbers = rendered["numbers"]
    cache: dict[str, Any] = {}
    sentences = []
    cited: list[str] = []
    by_pid: dict[str, list[str]] = {}
    for r in rep["results"]:
        pairs = _pids_of(ws, r["evidence"], cache)
        for eid, pid in pairs:
            if eid not in cited:
                cited.append(eid)
                by_pid.setdefault(pid, []).append(eid)
        sentences.append({"index": r["index"], "text": r["text"], "status": r["status"], "label": STATUS_LABEL.get(r["status"], r["status"]),
                          "evidence": [e for e, _ in pairs], "refs": sorted({numbers[p] for _, p in pairs if p in numbers}),
                          "problems": r["problems"], "fix": r.get("fix", ""), "allowed_strength": r.get("allowed_strength", ""),
                          "dims": (r.get("checks") or {}).get("dims"), "entail_judgements": (r.get("checks") or {}).get("entail_judgements")})
    summary = rep["summary"]
    semantic_results = [r for r in rep["results"] if r.get("evidence") and r["status"] not in ("model_knowledge", "n/a")]
    semantic_complete = bool(semantic_results) and all(r["status"] == "unsupported" or (r.get("checks") or {}).get("entail") in ("supported", "partial", "unsupported") for r in semantic_results)
    verification = {"kind": "semantic" if tier == "verified" else "deterministic",
                    "status": "completed" if tier != "verified" or semantic_complete else "incomplete",
                    "passed": bool(semantic_results) and all(r["status"] == "verified" for r in semantic_results)
                              and (tier != "verified" or semantic_complete)}
    blocked = [s for s in sentences if s["status"] in ("unsupported", "unverifiable", "partial")]
    if blocked or rendered["unknown_ids"]:
        verification["passed"] = False
    delivery_status = "passed" if verification["passed"] else "insufficient" if verification["status"] == "incomplete" else "failed"
    delivery_markdown = rendered["markdown"]
    excluded_indices = [s["index"] for s in blocked]
    if not verification["passed"]:
        excluded_indices = [s["index"] for s in sentences if s["status"] != "verified"]
        lines = []
        for sentence in sentences:
            if sentence["status"] != "verified":
                continue
            clean = re.sub(r"〔[据弱推识]〕", "", sentence["text"]).strip(" |\n")
            clean = re.sub(r"(?m)^.*\|---.*$", "", clean)
            clean = clean.replace("|", " · ").strip()
            marks = " [[%s]]" % ", ".join(sentence["evidence"]) if sentence["evidence"] else ""
            lines.append(clean + marks)
        safe = render_inline(ws, "\n\n".join(lines))
        delivery_markdown = "核验未通过或证据不足；以下仅保留已通过的事实句。未核验背景和推断一并留在草稿，不沿用可能失效的前提。\n\n" + safe["markdown"]
        delivery_markdown += "\n\n未交付的句子索引：" + ", ".join(map(str, excluded_indices)) + "。部分支持、条件不匹配或无法核验的结论及未核验推断已移除，请补充证据后重新核验。"
    factual = summary.get("factual") or 0
    unsupported = [s for s in sentences if s["status"] == "unsupported"]
    share = (len(unsupported) / factual) if factual else 0.0
    needs_revision = tier == "verified" and share > REVISE_ABOVE and revision < MAX_REVISIONS
    conflicts = [describe(ws, c) for c in conflicts_touching(ws, cited)]
    ev_views = evidence_views(ws, cited) if views else {}
    n = ws.next_seq("ANS")
    aid = "ANS-%04d" % n
    record = {
        "id": aid, "at": now_iso(), "question": question, "tier": tier, "revision": revision, "run_id": run_id,
        "verification": verification,
        "delivery": {"status": delivery_status, "excluded_indices": excluded_indices},
        "summary": summary, "unsupported_share": round(share, 3), "needs_revision": needs_revision,
        "sentences": sentences, "references": [{**r, "evidence": by_pid.get(r["pid"], [])} for r in rendered["references"]],
        "evidence": ev_views, "conflicts": conflicts, "unknown_ids": rendered["unknown_ids"],
        "guards": guard_report(rep["results"]), "fix_items": fix_items(rep["results"]), "markdown": delivery_markdown,
        "draft_markdown": rendered["markdown"],
        "scope": scope_of(ws, cited),
        "source_text": text,
    }
    rel = ".rc/answers/%s.json" % aid
    path = ws.write_json(rel, record)
    ws.append_jsonl(".rc/answers/index.jsonl", [{"id": aid, "at": record["at"], "tier": tier, "question": clamp(question, 200),
                                                   "supported_ratio": summary.get("supported_ratio"), "run_id": run_id}])
    ws.write_json(".rc/last_verify.json", {"answer": aid, "summary": summary, "results": rep["results"], "conflicts": conflicts})
    if run_id:
        from .runtime import RunManager
        supported = (summary.get("by_status") or {}).get("verified", 0) + (summary.get("by_status") or {}).get("partial", 0)
        RunManager(ws).record_tool("rc_answer", "回答 %s 核验（%s）：事实句 %d，有原文依据 %d，未获支持 %d" % (
            aid, tier, factual, supported, len(unsupported)), outputs=[aid], run_id=run_id)
    return {
        "answer_id": aid, "file": str(path), "tier": tier, "summary": summary, "needs_revision": needs_revision,
        "verification": verification,
        "delivery": record["delivery"],
        "unsupported": [{"index": s["index"], "text": clamp(s["text"], 200), "problems": s["problems"], "fix": s["fix"]} for s in unsupported],
        "partial": [{"index": s["index"], "text": clamp(s["text"], 160), "problems": s["problems"]} for s in sentences if s["status"] == "partial"][:10],
        "conflicts": [{"id": c["id"], "cause": c["cause_label"], "key": c["key"], "values": c["values"]} for c in conflicts],
        "unknown_ids": rendered["unknown_ids"],
        "markdown": delivery_markdown,
        "scope": record["scope"]["text"],
        "next": _next_step(tier, needs_revision, unsupported, rendered["unknown_ids"], conflicts, factual),
    }


def _next_step(tier: str, needs_revision: bool, unsupported: list, unknown: list, conflicts: list, factual: int = 1) -> str:
    if not factual and not unknown:
        return "这段回复没有需要核验的事实句（只有提问或过渡句）：直接输出原文。只提问、不陈述文献事实的回复（如导师澄清）不必调用 rc_answer。"
    if unknown:
        return "删除或替换不存在的证据 ID：%s，然后重新检查。" % "、".join(unknown[:6])
    if needs_revision:
        return "未获支持的句子过多：重读原文后修订或删去这些句子（可降级为[[MK]]并说明），再以 revision=1 重新检查一次。"
    if conflicts:
        return "回答涉及有冲突的证据：并列两侧原文并说明成因，不要只取一侧。然后直接给出 markdown 作为最终回答。"
    if unsupported and tier != "quick":
        return "把未获支持的句子改为有依据的表述或标为推测，然后给出 markdown 作为最终回答。"
    return "直接把 markdown 作为最终回答输出（引用编号由程序生成，不要改动）。"


def load_answer(ws: Workspace, aid: str) -> Optional[dict]:
    return ws.read_json(".rc/answers/%s.json" % aid, None)
