"""Idea lifecycle (design v0.2 §5.4.7): draft → reviewed → selected → testing → supported / refuted /
insufficient, or killed (with a reason) at any point. Selection records the user's choice; the handoff
drafts the minimal falsification experiment and records a Handoff to the experiment mode; experiment
verdicts are written back to the idea."""
from __future__ import annotations

from typing import Any, Optional

from ..resilience import INPUT, RCError
from ..schemas import Hypothesis, Idea, now_iso
from ..textutil import clamp
from .common import idea_rel

STATUSES = ("draft", "reviewed", "selected", "testing", "supported", "refuted", "insufficient", "killed")


def idea_of(ws: Any, iid: str) -> Idea:
    idea = ws.get(iid) if iid else None
    if not isinstance(idea, Idea):
        raise RCError(INPUT, "unknown idea %s" % (iid or "(none)"), field_name="idea", example="I-0001")
    return idea


def select(ws: Any, iid: str, note: str = "", by: Optional[dict] = None) -> Idea:
    idea = idea_of(ws, iid)
    if idea.status == "killed":
        raise RCError(INPUT, "%s was killed (%s); revive it first or choose another idea" % (iid, idea.kill_reason), field_name="idea")
    if idea.status in ("draft", "reviewed"):
        idea.status = "selected"
    idea.plan["selection"] = {"at": now_iso(), "note": clamp(note, 300)}
    return ws.put(idea, by=by)  # type: ignore[return-value]


def kill(ws: Any, iid: str, reason: str, by: Optional[dict] = None) -> Idea:
    if not reason.strip():
        raise RCError(INPUT, "a killed idea needs a reason", field_name="reason")
    idea = idea_of(ws, iid)
    idea.status, idea.kill_reason = "killed", clamp(reason, 300)
    return ws.put(idea, by=by)  # type: ignore[return-value]


def revive(ws: Any, iid: str, by: Optional[dict] = None) -> Idea:
    idea = idea_of(ws, iid)
    if idea.status == "killed":
        idea.status = "reviewed" if ws.path(idea_rel(iid, "review.json")).exists() else "draft"
        idea.plan.setdefault("revived", []).append({"at": now_iso(), "kill_reason": idea.kill_reason})
        idea.kill_reason = ""
    return ws.put(idea, by=by)  # type: ignore[return-value]


def handoff(ws: Any, iid: str, session: str = "") -> dict:
    """Draft the minimal falsification experiment and hand it to the experiment mode."""
    from ..runtime import RunManager
    from .write import experiment_draft
    idea = idea_of(ws, iid)
    if idea.status == "killed":
        raise RCError(INPUT, "%s was killed (%s)" % (iid, idea.kill_reason), field_name="idea")
    draft = experiment_draft(ws, idea)
    brief = "验证想法 %s「%s」的最小证伪实验：%s。实验契约草稿见 %s（待补：%s）。" % (
        idea.id, clamp(idea.title, 80), clamp(draft["spec"]["question"], 160), idea_rel(idea.id, "experiment_draft.json"), "；".join(draft["todo"]))
    ho = RunManager(ws).handoff("idea", "experiment", [idea.id] + [g for g in idea.source_gaps if ws.get(g) is not None][:6], brief, session=session)
    return {"handoff": ho.id, "draft": idea_rel(idea.id, "experiment_draft.json"), "spec": draft["spec"], "hypotheses": draft["hypotheses"], "todo": draft["todo"],
            "trust": ho.trust, "trust_summary": ho.trust_summary}


def mark_testing(ws: Any, iid: str, xid: str, by: Optional[dict] = None) -> None:
    idea = ws.get(iid) if iid else None
    if not isinstance(idea, Idea) or idea.status == "killed":
        return
    if idea.status in ("draft", "reviewed", "selected"):
        idea.status = "testing"
    exps = idea.plan.setdefault("experiments", [])
    if xid not in exps:
        exps.append(xid)
    ws.put(idea, by=by)


def record_verdicts(ws: Any, xid: str, verdicts: list[dict]) -> list[str]:
    """Write hypothesis verdicts of an experiment back to their ideas. The idea's status follows the first
    hypothesis of the latest judged experiment (the one its minimal experiment targets); every verdict is kept in plan.tests."""
    touched: dict[str, Idea] = {}
    for v in verdicts:
        h = ws.get(v.get("id", ""))
        if not isinstance(h, Hypothesis) or not h.idea:
            continue
        idea = touched.get(h.idea) or ws.get(h.idea)
        if not isinstance(idea, Idea):
            continue
        tests = [t for t in idea.plan.get("tests", []) if not (t.get("experiment") == xid and t.get("hypothesis") == h.id)]
        tests.append({"experiment": xid, "hypothesis": h.id, "verdict": v.get("verdict"), "reason": v.get("reason", ""), "at": now_iso()})
        idea.plan["tests"] = tests
        touched[idea.id] = idea
    for idea in touched.values():
        if idea.status == "killed":
            ws.put(idea)
            continue
        first = sorted((t for t in idea.plan["tests"] if t["experiment"] == xid), key=lambda t: t["hypothesis"])[0]["verdict"]
        if first in ("supported", "refuted", "insufficient"):
            idea.status = first
        ws.put(idea)
    return sorted(touched)
