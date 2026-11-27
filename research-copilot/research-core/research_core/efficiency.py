"""Efficiency (overall plan §3.3, §4.1; implementation plan B6): measurements and the baseline to compare with.

- Reuse events (`.rc/efficiency/events.jsonl`): every PDF parse and every paper extraction records whether
  it was done or reused (same PDF content, parser and options; same parse and cell budget).
- Prompt-structure audit: every model call records its prompt length, a hash of its system messages and how
  many leading characters it shares with the previous call of the same prompt id (llm.LLM.prefix_stats).
  Per prompt id the audit reports the gateway's cache hit rate when it reports cached tokens and the shared
  prefix ratio, and flags prompts whose system message varies between calls or whose calls end with the
  same long text after their first difference — stable content placed after variable content, which the
  gateways' prefix caches cannot reach.
- R2 retrieval time and concurrency (from `corpus/retrieval_report.json`).
- Baseline (`.rc/efficiency/baseline.json`): a snapshot of the above, set once (e.g. after the S0 baseline
  run) with `rc_efficiency(action="set_baseline")`; the overview's usage block shows the current values
  against it.
"""
from __future__ import annotations

from typing import Any, Optional

from .schemas import now_iso

EVENTS = ".rc/efficiency/events.jsonl"
BASELINE = ".rc/efficiency/baseline.json"
#: Prompts whose consecutive calls end with this many identical characters after their first difference are flagged:
#: stable content placed after variable content, where no prefix cache can reach it.
STABLE_TAIL = 200


def log_event(ws: Any, kind: str, **fields: Any) -> None:
    try:
        ws.append_jsonl(EVENTS, [{"at": now_iso(), "kind": kind, **fields}])
    except Exception:  # noqa: BLE001 - measurement must never break the work
        pass


def _ledger(ws: Any) -> list[dict]:
    try:
        from .budget import UsageLedger
        return UsageLedger(ws.rc_dir / "usage.jsonl").read()
    except Exception:  # noqa: BLE001
        return []


def prompt_audit(ws: Any, rows: Optional[list[dict]] = None) -> list[dict]:
    """Per prompt id: calls, gateway cache hit rate, shared-prefix ratio between consecutive calls, and findings."""
    by: dict[str, dict] = {}
    for r in rows if rows is not None else _ledger(ws):
        pid = r.get("prompt_id") or "-"
        a = by.setdefault(pid, {"prompt_id": pid, "calls": 0, "input_tokens": 0, "cached_tokens": 0, "systems": set(), "shared": [], "chars": 0, "tails": []})
        a["calls"] += 1
        a["input_tokens"] += int(r.get("input_tokens") or 0)
        a["cached_tokens"] += int(r.get("cached_tokens") or 0)
        a["chars"] += int(r.get("prompt_chars") or 0)
        if r.get("system_sha"):
            a["systems"].add(r["system_sha"])
        if r.get("prefix_shared") is not None and r.get("prompt_chars"):
            a["shared"].append(min(1.0, int(r["prefix_shared"]) / max(1, int(r["prompt_chars"]))))
            a["tails"].append(int(r.get("suffix_shared") or 0))
    out = []
    for a in sorted(by.values(), key=lambda x: -x["calls"]):
        shared = round(sum(a["shared"]) / len(a["shared"]), 3) if a["shared"] else None
        findings = []
        if a["calls"] > 1 and len(a["systems"]) > 1:
            findings.append("系统提示在调用之间变化（%d 种）：可变内容应放到用户消息中" % len(a["systems"]))
        tail = sorted(a["tails"])[len(a["tails"]) // 2] if a["tails"] else 0
        if tail >= STABLE_TAIL:
            findings.append("可变内容之后还有约 %d 字的固定内容：稳定内容应放在前面" % tail)
        out.append({"prompt_id": a["prompt_id"], "calls": a["calls"], "input_tokens": a["input_tokens"], "cached_tokens": a["cached_tokens"],
                    "cache_hit_rate": round(a["cached_tokens"] / a["input_tokens"], 3) if a["input_tokens"] else None,
                    "system_variants": len(a["systems"]), "shared_prefix_ratio": shared, "stable_tail_chars": tail,
                    "avg_prompt_chars": a["chars"] // max(1, a["calls"]),
                    "findings": findings})
    return out


def _reuse(ws: Any) -> dict:
    ev = ws.read_jsonl(EVENTS)
    out: dict[str, Any] = {}
    for kind in ("parse", "extract"):
        rows = [e for e in ev if e.get("kind") == kind]
        out[kind] = {"done": sum(1 for e in rows if not e.get("reused")), "reused": sum(1 for e in rows if e.get("reused"))}
    out["parse"]["saved_ms"] = sum(int(e.get("saved_ms") or 0) for e in ev if e.get("kind") == "parse" and e.get("reused"))
    # PDFs parsed more than once (the same paper, not reused): should stay 0
    seen: dict[str, int] = {}
    for e in ev:
        if e.get("kind") == "parse" and not e.get("reused") and not e.get("forced"):
            seen[e.get("pid", "")] = seen.get(e.get("pid", ""), 0) + 1
    out["parse"]["reparsed"] = sum(1 for n in seen.values() if n > 1)
    return out


def snapshot(ws: Any) -> dict:
    from .budget import UsageLedger
    rows = _ledger(ws)
    s = UsageLedger(None)
    s.memory = rows
    u = s.summary()
    audit = prompt_audit(ws, rows)
    shared = [a["shared_prefix_ratio"] for a in audit if a["shared_prefix_ratio"] is not None]
    r2 = ws.read_json("corpus/retrieval_report.json", {}) or {}
    return {"at": now_iso(), "calls": u["calls"], "input_tokens": u["input_tokens"], "cached_tokens": u["cached_tokens"],
            "output_tokens": u["output_tokens"], "ms": u["ms"], "cache_hit_rate": u["cache_hit_rate"],
            "shared_prefix_ratio": round(sum(shared) / len(shared), 3) if shared else None,
            "flagged_prompts": [a["prompt_id"] for a in audit if a["findings"]],
            "r2": {"elapsed_s": r2.get("elapsed_s"), "queries": (r2.get("totals") or {}).get("queries"),
                   "concurrency": (r2.get("params") or {}).get("concurrency", 1)} if r2 else None,
            "reuse": _reuse(ws)}


def set_baseline(ws: Any, note: str = "") -> dict:
    snap = {**snapshot(ws), "note": note}
    ws.write_json(BASELINE, snap)
    return snap


def compare(ws: Any) -> Optional[dict]:
    """Current values against the baseline (None without a baseline)."""
    base = ws.read_json(BASELINE, None)
    if not base:
        return None
    cur = snapshot(ws)

    def pair(get: Any) -> dict:
        try:
            b, c = get(base), get(cur)
        except (KeyError, TypeError):
            b, c = None, None
        return {"baseline": b, "current": c}
    return {"baseline_at": base.get("at"), "note": base.get("note", ""),
            "cache_hit_rate": pair(lambda d: d["cache_hit_rate"]), "shared_prefix_ratio": pair(lambda d: d["shared_prefix_ratio"]),
            "r2_elapsed_s": pair(lambda d: (d.get("r2") or {}).get("elapsed_s")), "r2_concurrency": pair(lambda d: (d.get("r2") or {}).get("concurrency")),
            "parse_reused": pair(lambda d: d["reuse"]["parse"]["reused"]), "extract_reused": pair(lambda d: d["reuse"]["extract"]["reused"]),
            "calls": pair(lambda d: d["calls"]), "input_tokens": pair(lambda d: d["input_tokens"])}


def report(ws: Any) -> dict:
    return {"snapshot": snapshot(ws), "prompts": prompt_audit(ws), "baseline": compare(ws)}
