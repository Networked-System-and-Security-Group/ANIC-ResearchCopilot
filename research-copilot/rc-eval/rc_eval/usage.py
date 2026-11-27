"""E7 usage and traceability over research workspaces (design v0.2 §7.2): per-call context size
distribution, tokens per workspace (topic), cache hit rate, calls by role, and the share of report and
answer sentences whose evidence ids resolve to stored evidence."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .metrics import percentile, ratio


def _jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _evidence_ids(ws: Path) -> set[str]:
    return {r["id"] for r in _jsonl(ws / "evidence" / "evidence.jsonl") + _jsonl(ws / "evidence" / "claims.jsonl")
            if isinstance(r.get("id"), str) and not r.get("_deleted")}


def traceability(ws: Path) -> dict[str, Any]:
    known = _evidence_ids(ws)
    factual = resolved = 0
    survey = ws / "report" / "survey.json"
    files = [survey] if survey.exists() else []
    files += sorted((ws / ".rc" / "answers").glob("ANS-*.json")) if (ws / ".rc" / "answers").is_dir() else []
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        sents = [s for sec in data.get("sections", []) for s in sec.get("sentences", [])] if "sections" in data else data.get("sentences", [])
        for s in sents:
            if s.get("kind") == "transition" or s.get("status") in ("n/a", "model_knowledge"):
                continue
            factual += 1
            ev = s.get("evidence") or []
            resolved += 1 if ev and all(e in known for e in ev) else 0
    return {"factual_sentences": factual, "traceable": resolved, "traceability": ratio(resolved, factual), "documents": len(files)}


def usage_report(workspaces: Iterable[str | Path]) -> dict[str, Any]:
    per_ws, calls = [], []
    for w in workspaces:
        ws = Path(w)
        rows = _jsonl(ws / ".rc" / "usage.jsonl")
        calls += rows
        inp = sum(int(r.get("input_tokens") or 0) for r in rows)
        out = sum(int(r.get("output_tokens") or 0) for r in rows)
        cached = sum(int(r.get("cached_tokens") or 0) for r in rows)
        per_ws.append({"workspace": str(ws), "calls": len(rows), "input_tokens": inp, "output_tokens": out, "cached_tokens": cached,
                       "cache_hit_rate": ratio(cached, inp), **traceability(ws)})
    sizes = [int(r.get("input_tokens") or 0) for r in calls]
    by_role: dict[str, dict[str, int]] = {}
    for r in calls:
        b = by_role.setdefault(r.get("role", "?"), {"calls": 0, "input_tokens": 0, "output_tokens": 0})
        b["calls"] += 1
        b["input_tokens"] += int(r.get("input_tokens") or 0)
        b["output_tokens"] += int(r.get("output_tokens") or 0)
    total_in = sum(sizes)
    return {
        "workspaces": per_ws,
        "calls": len(calls),
        "context_tokens": {"p50": percentile(sizes, 0.5), "p90": percentile(sizes, 0.9), "max": max(sizes) if sizes else None},
        "tokens_per_workspace": {"mean": round(sum(w["input_tokens"] + w["output_tokens"] for w in per_ws) / len(per_ws), 1) if per_ws else None},
        "cache_hit_rate": ratio(sum(int(r.get("cached_tokens") or 0) for r in calls), total_in),
        "failed_calls": sum(1 for r in calls if r.get("ok") is False),
        "by_role": by_role,
        "traceability": ratio(sum(w["traceable"] for w in per_ws), sum(w["factual_sentences"] for w in per_ws)),
    }
