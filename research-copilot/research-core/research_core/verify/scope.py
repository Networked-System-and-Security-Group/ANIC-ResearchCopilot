"""Scope statement of an answer or a survey (overall plan §3.3, the fourth trust dimension): what the
conclusions rest on and what was not seen — papers cited, how many only as abstracts, the included
papers whose full text was not read, recall probes, and broken reasoning hops."""
from __future__ import annotations

from typing import Any, Iterable, Optional


def scope_of(ws: Any, evidence_ids: Iterable[str], *, chains: Optional[list] = None, survey: bool = False) -> dict:
    pids: set[str] = set()
    for eid in evidence_ids:
        ev = ws.get(eid) if isinstance(eid, str) else None
        pid = getattr(ev, "pid", "") if ev is not None else ""
        if pid:
            pids.add(pid)
    abstract_only = []
    for pid in sorted(pids):
        src = ws.get(pid)
        if src is not None and getattr(src, "access", "") != "fulltext":
            abstract_only.append(pid)
    out: dict[str, Any] = {"papers": len(pids), "abstract_only": len(abstract_only)}
    if survey:
        inc = [r.get("pid") for r in ws.read_jsonl("corpus/screening.jsonl") if r.get("decision") == "include" and r.get("pid")]
        out["included"] = len(inc)
        out["not_fulltext"] = sum(1 for p in inc if (s := ws.get(p)) is not None and getattr(s, "access", "") != "fulltext")
        rep = ws.read_json("corpus/retrieval_report.json", {}) or {}
        probes = rep.get("probes") or []
        if probes:
            out["probes"] = {"found": sum(1 for p in probes if p.get("found")), "total": len(probes)}
        est = rep.get("missing_estimate")
        if isinstance(est, dict):
            out["missing_estimate"] = est
    broken = 0
    for c in chains or []:
        broken += len((c.get("conclusion") or {}).get("broken_hops") or []) if isinstance(c, dict) else 0
    if broken:
        out["broken_hops"] = broken
    out["text"] = scope_text(out)
    return out


def scope_text(s: dict) -> str:
    parts = ["依据 %d 篇论文" % s.get("papers", 0)]
    if s.get("abstract_only"):
        parts.append("其中 %d 篇仅有摘要" % s["abstract_only"])
    if "included" in s:
        parts.append("纳入 %d 篇（%d 篇未读全文）" % (s["included"], s.get("not_fulltext", 0)))
    if s.get("probes"):
        parts.append("召回探针命中 %d/%d" % (s["probes"]["found"], s["probes"]["total"]))
    est = s.get("missing_estimate")
    if isinstance(est, dict) and est.get("missing") is not None:
        parts.append("估计漏检约 %s 篇" % est["missing"])
    if s.get("broken_hops"):
        parts.append("%d 处推理断链" % s["broken_hops"])
    return "；".join(parts)
