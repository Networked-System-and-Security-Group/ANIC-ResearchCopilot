"""Research question card (overall plan §3.5.1): the mentor conversation in Chat converges a vague
direction into a card — research object, question, scope, evaluation criteria, and the closest known
works with how this question differs (each with a paper / evidence id or an external id). The program
checks completeness; the researcher confirms the card through a decision card; Deep Research takes it
as its brief (fields become requirements quoting the card)."""
from __future__ import annotations

import re
from typing import Any, Optional

from .resilience import INPUT, RCError
from .schemas import QuestionCard, Requirement, now_iso
from .textutil import clamp

FIELDS = ("object", "question", "scope", "criteria")
NAMES = {"object": "研究对象", "question": "问题", "scope": "范围", "criteria": "评价标准", "nearest": "最相近工作及区别"}
_EXTERNAL = ("doi:", "arxiv:", "openalex:", "s2:", "dblp:", "title:")
#: Words that mark a field as not yet settled: such text is an open point, not a field value.
PLACEHOLDER = re.compile(r"待(?:澄清|明确|确定|定|确认|补充|讨论|细化)|\bTBD\b|\bTODO\b|to be (?:clarified|determined|decided)", re.I)


def placeholder(value: str) -> bool:
    """The value says the field is still open (e.g. "……，具体问题待澄清")."""
    return bool(PLACEHOLDER.search(value or ""))


def filled(card: QuestionCard, field: str) -> bool:
    v = getattr(card, field, "")
    return bool(v) and not placeholder(v)


def latest(ws: Any) -> Optional[QuestionCard]:
    cards = [c for c in ws.query("qcard") if isinstance(c, QuestionCard)]
    return sorted(cards, key=lambda c: c.updated_at)[-1] if cards else None


def get(ws: Any, card_id: str = "") -> QuestionCard:
    c = ws.get(card_id) if card_id else latest(ws)
    if not isinstance(c, QuestionCard):
        raise RCError(INPUT, "no research question card %s" % (card_id or "yet"), field_name="card_id", example="Q-0001")
    return c


def _nearest(ws: Any, items: Any) -> list[dict]:
    out = []
    for n in items or []:
        if not isinstance(n, dict):
            continue
        ref = str(n.get("ref") or "").strip()
        if ref and not ref.startswith(_EXTERNAL) and ws.get(ref) is None:
            raise RCError(INPUT, "unknown id in nearest: %s (use a P-/EV- id from the workspace or doi:/arxiv:/title:…)" % ref, field_name="nearest")
        out.append({"ref": ref, "title": clamp(str(n.get("title") or ""), 200), "difference": clamp(str(n.get("difference") or ""), 400)})
    return out


def update(ws: Any, card_id: str = "", note: str = "", by: Optional[dict] = None, **fields: Any) -> QuestionCard:
    """Create the card or revise it; empty fields keep their value. A revision of a confirmed card goes back to draft."""
    card = get(ws, card_id) if card_id else (latest(ws) or QuestionCard())
    changed = []
    moved: list[str] = []
    for k in FIELDS:
        v = fields.get(k)
        if isinstance(v, str) and v.strip() and placeholder(v):
            moved.append("%s：%s" % (NAMES[k], clamp(v.strip(), 280)))  # not settled: keep it as an open point
            continue
        if isinstance(v, str) and v.strip() and v.strip() != getattr(card, k):
            setattr(card, k, clamp(v.strip(), 800))
            changed.append(k)
    if fields.get("nearest") is not None:
        card.nearest = _nearest(ws, fields["nearest"])
        changed.append("nearest")
    if fields.get("open_points") is not None or moved:
        base = [str(x) for x in fields["open_points"]] if fields.get("open_points") is not None else list(card.open_points)
        pts = [clamp(str(x), 300) for x in base + moved if str(x).strip()]
        card.open_points = list(dict.fromkeys(pts))[:10]
        changed.append("open_points")
    if not changed and card.id:
        return card
    if card.status == "confirmed" and changed:
        card.status = "draft"
    card.history = (card.history + [{"at": now_iso(), "changed": changed, "note": clamp(note, 300)}])[-30:]
    card.updated_at = now_iso()
    return ws.put(card, by=by or {"mode": "chat", "stage": "mentor"})


def check(card: QuestionCard) -> dict:
    missing = [k for k in FIELDS if not filled(card, k)]
    good = [n for n in card.nearest if n.get("ref") and n.get("difference")]
    if not good:
        missing.append("nearest")
    return {"complete": not missing, "missing": missing, "nearest_ok": len(good)}


def confirm(ws: Any, card_id: str) -> Optional[QuestionCard]:
    card = ws.get(card_id)
    if not isinstance(card, QuestionCard):
        return None
    card.status = "confirmed"
    card.history = (card.history + [{"at": now_iso(), "changed": ["status"], "note": "研究者确认"}])[-30:]
    card.updated_at = now_iso()
    return ws.put(card)


def to_requirements(ws: Any, card_id: str = "") -> list[Requirement]:
    """Turn the card into Deep Research requirements quoting the card (source: the card id)."""
    card = get(ws, card_id)
    rows = []
    if card.question:
        rows.append(Requirement(kind="focus", text=card.question, user_quote=card.question, applies_to="report"))
    if card.object:
        rows.append(Requirement(kind="focus", text="研究对象：%s" % card.object, user_quote=card.object, applies_to="paper"))
    if card.scope:
        rows.append(Requirement(kind="hard", text="范围：%s" % card.scope, user_quote=card.scope, applies_to="paper"))
    if card.criteria:
        rows.append(Requirement(kind="soft", text="评价标准：%s" % card.criteria, user_quote=card.criteria, applies_to="report"))
    stored = ws.put_many(rows, by={"mode": "research", "stage": "R0-brief", "from": card.id})
    return stored


def overview_block(ws: Any) -> Optional[dict]:
    c = latest(ws)
    if c is None:
        return None
    return {"id": c.id, "object": c.object, "question": c.question, "scope": c.scope, "criteria": c.criteria, "status": c.status,
            "nearest": c.nearest[:5], "open_points": c.open_points[:5], **check(c), "versions": len(c.history)}
