"""Topic memory (overall plan §3.4): the research *process* of a topic, kept across runs and sessions.

Research objects (papers, evidence, ideas, runs …) live in the knowledge base; memory keeps what the
researcher decided and why, and refers to objects only by id:

  .rc/memory/decisions.jsonl   one row per decision revision (id DEC-0001 …): question, the assistant's
                               suggestion and alternatives, what the researcher chose and why, the
                               assistant's recorded disagreement, run / stage / checkpoint, the object ids
                               the decision rests on, status active / needs_review / revoked
  .rc/memory/summary.json      derived view: recent decisions, decisions needing review, killed ideas with
                               their reasons, failed runs, researcher preferences (rules)

A decision whose basis is weakened or overturned by new evidence is flagged `needs_review` with the
reason, so the researcher can reconsider it; a revoked decision is no longer injected into state cards.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from .resilience import INPUT, RCError
from .schemas import now_iso
from .textutil import clamp

DECISIONS = ".rc/memory/decisions.jsonl"
SUMMARY = ".rc/memory/summary.json"
STATUSES = ("active", "needs_review", "revoked")
CHOSEN_KINDS = ("suggestion", "alternative", "edit", "reject", "other")
_ID = re.compile(r"DEC-(\d+)$")


def norm_alternatives(items: Any) -> list[dict]:
    """Alternatives as [{option, impact}]; plain strings become options without an impact."""
    out: list[dict] = []
    for a in items or []:
        if isinstance(a, str) and a.strip():
            out.append({"option": clamp(a.strip(), 300), "impact": ""})
        elif isinstance(a, dict) and str(a.get("option") or "").strip():
            out.append({"option": clamp(str(a["option"]).strip(), 300), "impact": clamp(str(a.get("impact") or "").strip(), 300)})
    return out


class Memory:
    def __init__(self, ws: Any) -> None:
        self.ws = ws

    # ── decisions ─────────────────────────────────────────────────────────
    def _rows(self) -> list[dict]:
        return self.ws.read_jsonl(DECISIONS)

    def decisions(self, status: Optional[str] = None) -> list[dict]:
        """Latest revision of every decision, oldest first; optionally only one status."""
        latest: dict[str, dict] = {}
        for r in self._rows():
            if isinstance(r, dict) and isinstance(r.get("id"), str):
                latest[r["id"]] = r
        out = sorted(latest.values(), key=lambda r: int(_ID.match(r["id"]).group(1)) if _ID.match(r["id"]) else 0)
        return [r for r in out if status is None or r.get("status") == status]

    def get(self, did: str) -> dict:
        for r in self.decisions():
            if r["id"] == did:
                return r
        raise RCError(INPUT, "unknown decision %s" % did, field_name="decision_id", example="DEC-0001")

    def _next_id(self) -> str:
        nums = [int(m.group(1)) for r in self._rows() if isinstance(r.get("id"), str) and (m := _ID.match(r["id"]))]
        return "DEC-%04d" % (max(nums, default=0) + 1)

    def record(self, *, question: str, chosen: str, chosen_kind: str = "other", reason: str = "", suggestion: str = "",
               alternatives: Any = None, disagreement: str = "", refs: Iterable[str] = (), run: str = "", stage: str = "",
               checkpoint: str = "", mode: str = "", nature: Iterable[str] = (), by: str = "researcher") -> dict:
        if chosen_kind not in CHOSEN_KINDS:
            raise RCError(INPUT, "chosen_kind must be one of %s" % ", ".join(CHOSEN_KINDS), field_name="chosen_kind")
        if not str(question or "").strip():
            raise RCError(INPUT, "a decision needs the question it answers", field_name="question")
        with self.ws.lock():
            row = {"id": self._next_id(), "rev": 1, "question": clamp(question, 500), "suggestion": clamp(suggestion or "", 800),
                   "alternatives": norm_alternatives(alternatives), "chosen": clamp(chosen or "", 800), "chosen_kind": chosen_kind,
                   "reason": clamp(reason or "", 800), "disagreement": clamp(disagreement or "", 800),
                   "refs": sorted({str(x) for x in refs if str(x).strip()}), "run": run, "stage": stage, "checkpoint": checkpoint,
                   "mode": mode, "nature": [str(n) for n in nature], "by": by, "status": "active", "at": now_iso()}
            self.ws.append_jsonl(DECISIONS, [row])
        self.write_summary()
        return row

    def _revise(self, did: str, **changes: Any) -> dict:
        with self.ws.lock():
            cur = self.get(did)
            row = {**cur, **changes, "rev": int(cur.get("rev") or 1) + 1, "updated_at": now_iso()}
            self.ws.append_jsonl(DECISIONS, [row])
        self.write_summary()
        return row

    def revoke(self, did: str, reason: str = "") -> dict:
        """The researcher withdraws a decision; it is kept for the record but no longer applied."""
        return self._revise(did, status="revoked", revoke_reason=clamp(reason, 500))

    def reaffirm(self, did: str, note: str = "") -> dict:
        """The researcher reviewed a flagged decision and keeps it."""
        return self._revise(did, status="active", review_reason="", reaffirm_note=clamp(note, 500))

    def flag_for_review(self, ref_ids: Iterable[str], reason: str) -> list[str]:
        """Flag active decisions resting on any of `ref_ids` (e.g. a claim an experiment overturned)."""
        refs = {str(r) for r in ref_ids}
        out = []
        for d in self.decisions("active"):
            if refs & set(d.get("refs") or []):
                self._revise(d["id"], status="needs_review", review_reason=clamp(reason, 500))
                out.append(d["id"])
        return out

    # ── views ─────────────────────────────────────────────────────────────
    def summary(self, recent: int = 8) -> dict:
        ds = self.decisions()
        live = [d for d in ds if d.get("status") != "revoked"]
        killed = []
        failed = []
        try:
            for i in self.ws.query("idea"):
                if getattr(i, "status", "") == "killed":
                    killed.append({"id": i.id, "title": getattr(i, "title", ""), "reason": getattr(i, "kill_reason", "") or getattr(i, "note", "")})
            for r in self.ws.query("run"):
                if getattr(r, "status", "") == "failed":
                    failed.append({"id": r.id, "experiment": getattr(r, "experiment", ""), "cmd": clamp(getattr(r, "cmd", ""), 160),
                                   "exit_code": getattr(r, "exit_code", None)})
        except Exception:  # noqa: BLE001 - the summary must not fail on an older index
            pass
        rules = (self.ws.prefs() or {}).get("rules", [])
        direction = []
        try:
            for c in self.ws.query("qcard"):
                direction += [{"card": c.id, "at": h.get("at"), "changed": h.get("changed"), "note": h.get("note", "")} for h in getattr(c, "history", [])]
        except Exception:  # noqa: BLE001
            pass
        return {"at": now_iso(), "counts": {"decisions": len(live), "needs_review": sum(1 for d in live if d.get("status") == "needs_review"),
                                            "revoked": len(ds) - len(live), "killed_ideas": len(killed), "failed_runs": len(failed),
                                            "preferences": len(rules)},
                "recent": [_brief(d) for d in live[-recent:]][::-1],
                "needs_review": [_brief(d) for d in live if d.get("status") == "needs_review"],
                "killed_ideas": killed[-20:], "failed_runs": failed[-20:], "preferences": rules[-20:], "direction": direction[-20:]}

    def write_summary(self) -> dict:
        s = self.summary()
        self.ws.write_json(SUMMARY, s)
        return s

    def card_lines(self, mode: str = "", limit: int = 5) -> list[str]:
        """Short lines for a state card: decisions to respect (same mode first) and pending reviews."""
        live = [d for d in self.decisions() if d.get("status") != "revoked"]
        live.sort(key=lambda d: (d.get("mode") != mode, d["id"]), reverse=False)
        mine = [d for d in live if d.get("mode") == mode][-limit:] if mode else []
        rest = [d for d in live if d not in mine][-(limit - len(mine)):] if len(mine) < limit else []
        lines = []
        for d in (rest + mine):
            mark = "（需复议：%s）" % d.get("review_reason", "") if d.get("status") == "needs_review" else ""
            lines.append("%s %s → %s%s" % (d["id"], clamp(d["question"], 80), clamp(d.get("chosen") or d.get("chosen_kind", ""), 120), mark))
        return lines


def _brief(d: dict) -> dict:
    return {k: d.get(k) for k in ("id", "question", "chosen", "chosen_kind", "reason", "disagreement", "status", "review_reason",
                                  "run", "stage", "checkpoint", "mode", "at", "refs")}
