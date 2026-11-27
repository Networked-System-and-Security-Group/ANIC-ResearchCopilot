"""Writing guards and repair (design v0.2 §4.4.2): turn verification results into
executable fix items and apply the program-side ones in order:
relocate → downgrade wording → targeted re-read → delete (logged)."""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Optional

from .contract import SentenceClaim

FIX_ORDER = ("drop_nonexistent", "downgrade", "reread", "delete")


def fix_items(results: list[dict]) -> list[dict]:
    items = []
    for r in results:
        probs = r.get("problems", [])
        if not probs or r.get("status") in ("model_knowledge",):
            continue
        acts = []
        if any(p.startswith("nonexistent") for p in probs):
            acts.append("drop_nonexistent")
        if "strength_over" in probs and r.get("fix"):
            acts.append("downgrade")
        if r.get("status") == "unsupported":
            acts += ["reread", "delete"]
        if "duplicate_sentence" in probs:
            acts.append("delete")
        if acts:
            items.append({"index": r["index"], "text": r["text"], "problems": probs, "actions": list(dict.fromkeys(acts)), "fix": r.get("fix", "")})
    return items


async def apply_fixes(sentences: list[SentenceClaim], results: list[dict],
                      reread: Optional[Callable[[SentenceClaim], Awaitable[Optional[list[str]]]]] = None,
                      delete_unsupported: bool = True) -> tuple[list[SentenceClaim], list[dict]]:
    """Apply program-side fixes. `reread(sentence)` may return new evidence ids from a
    targeted re-read of the same paper; sentences it cannot rescue are deleted (logged)."""
    by_index = {r["index"]: r for r in results}
    out: list[SentenceClaim] = []
    log: list[dict] = []
    for i, s in enumerate(sentences):
        r = by_index.get(i)
        if r is None:
            out.append(s)
            continue
        probs = r.get("problems", [])
        if "duplicate_sentence" in probs:
            log.append({"index": i, "action": "delete", "reason": "duplicate"})
            continue
        ns = SentenceClaim(**s.__dict__)
        bad = {p.split(":", 1)[1] for p in probs if p.startswith(("nonexistent:", "not_located:"))}
        if bad:
            ns.evidence = [e for e in ns.evidence if e not in bad]
            log.append({"index": i, "action": "drop_nonexistent", "ids": sorted(bad)})
        if "strength_over" in probs and r.get("fix"):
            ns.text = r["fix"]
            log.append({"index": i, "action": "downgrade", "to": r.get("allowed_strength")})
        if r.get("status") == "unsupported":
            rescued = None
            if reread is not None:
                try:
                    rescued = await reread(ns)
                except Exception as exc:  # noqa: BLE001
                    log.append({"index": i, "action": "reread_failed", "error": str(exc)[:200]})
            if rescued:
                ns.evidence = list(dict.fromkeys(ns.evidence + rescued))
                log.append({"index": i, "action": "reread", "added": rescued})
            elif delete_unsupported:
                log.append({"index": i, "action": "delete", "reason": ",".join(probs) or "unsupported", "text": s.text})
                continue
        out.append(ns)
    return out, log


def guard_report(results: list[dict]) -> dict[str, Any]:
    keys = ("no_evidence", "nonexistent", "not_located", "unverified_numbers", "subject_mismatch", "strength_over", "incomparable", "entail_unsupported", "duplicate_sentence")
    counts = {k: 0 for k in keys}
    for r in results:
        for p in r.get("problems", []):
            k = p.split(":", 1)[0]
            if k in counts:
                counts[k] += 1
    return {"passed": all(v == 0 for v in counts.values()), "counts": counts}
