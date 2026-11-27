"""Search protocol (overall plan §3.3 traceability; PRISMA-style reporting): sources, queries per round,
search dates and year window, the flow identified → passed the pre-filter → screened → included with the
exclusion reasons, recall probes, snowballing, the missed-paper estimate (S4), and the search snapshot
that lets R2 be re-run on the same results (`replay`).

Written to `report/protocol.json` and `report/protocol.md` after R2 and after R3.

The search log `corpus/search_log.jsonl` holds one row per search or snowball call: what was asked, when,
and the minimal fields of every result, so a replay gets exactly the same candidates."""
from __future__ import annotations

from collections import Counter
from typing import Any, Optional

from ..schemas import now_iso
from ..textutil import clamp

SEARCH_LOG = "corpus/search_log.jsonl"
KEEP = ("doi", "arxiv_id", "openalex_id", "s2_id", "dblp_key", "title", "year", "venue", "venue_type", "abstract", "authors",
        "citation_count", "sources", "pdf_url", "url")


def log_call(ws: Any, kind: str, key: str, rnd: int, results: list, params: Optional[dict] = None) -> None:
    """Append one search or snowball call to the snapshot log."""
    slim = []
    for p in results or []:
        paper = p.get("paper", p) if isinstance(p, dict) else None
        if isinstance(paper, dict):
            slim.append({k: paper[k] for k in KEEP if k in paper})
    ws.append_jsonl(SEARCH_LOG, [{"at": now_iso(), "kind": kind, "key": key, "round": rnd, "params": params or {}, "results": slim}])


class Replay:
    """Search and snowball functions answering from the snapshot log (same signature as the live ones)."""

    def __init__(self, ws: Any) -> None:
        self.by: dict[tuple[str, str], list] = {}
        for r in ws.read_jsonl(SEARCH_LOG):
            self.by.setdefault((r.get("kind", ""), r.get("key", "")), r.get("results") or [])

    async def search(self, q: str, **_: Any) -> dict:
        return {"results": list(self.by.get(("search", q), [])), "replayed": True}

    async def references(self, rid: str, **_: Any) -> dict:
        return {"results": list(self.by.get(("references", rid), []))}

    async def citations(self, rid: str, **_: Any) -> dict:
        return {"results": list(self.by.get(("citations", rid), []))}


def _channel(fb: str) -> str:
    if fb.startswith("q:"):
        return "query"
    if fb.startswith("refs of"):
        return "references"
    if fb.startswith("cites of"):
        return "citations"
    if fb.startswith("probe"):
        return "probe"
    if fb.startswith("seed"):
        return "seed"
    return "imported"


def build_protocol(ws: Any) -> dict:
    rep = ws.read_json("corpus/retrieval_report.json", {}) or {}
    plan = ws.read_json("brief/query_plan.json", {}) or {}
    cands = ws.read_jsonl("corpus/candidates.jsonl")
    screening = ws.read_jsonl("corpus/screening.jsonl")
    srep = ws.read_json("corpus/screening_report.json", {}) or {}
    channels: Counter = Counter()
    for c in cands:
        for ch in {_channel(str(f)) for f in c.get("found_by") or []}:
            channels[ch] += 1
    passed = sum(1 for c in cands if (c.get("prefilter") or {}).get("pass"))
    decisions = Counter(r.get("decision") for r in screening)
    reasons: Counter = Counter()
    for r in screening:
        if r.get("decision") != "include":
            reasons[clamp(str(r.get("reason") or r.get("decision") or ""), 60)] += 1
    log_rows = ws.read_jsonl(SEARCH_LOG)
    from .coverage import estimate
    kept = {r.get("key") for r in screening if r.get("decision") in ("include", "reserve")}
    est = estimate(cands, lambda c: c.get("key") in kept, "筛选纳入的论文（R3）") if kept else rep.get("missing_estimate")
    out = {
        "at": now_iso(),
        "sources": (rep.get("params") or {}).get("sources") or [],
        "year_window": srep.get("year_window") or [plan.get("year_from"), plan.get("year_to")],
        "searched_at": rep.get("at"),
        "rounds": [{"round": r.get("round"), "queries": r.get("queries") or [], "new": r.get("new"), "new_relevant": r.get("new_relevant")}
                   for r in rep.get("rounds") or []],
        "stop_reason": rep.get("stop_reason"),
        "flow": {"identified": len(cands), "prefilter_passed": passed, "screened": len(screening),
                 "included": decisions.get("include", 0), "reserve": decisions.get("reserve", 0), "excluded": decisions.get("exclude", 0),
                 "year_filtered": srep.get("year_filtered", 0)},
        "channels": dict(channels),
        "exclusion_reasons": [{"reason": k, "n": n} for k, n in reasons.most_common(12)],
        "probes": rep.get("probes") or [],
        "snowball": (rep.get("params") or {}).get("snowball"),
        "missing_estimate": est,
        "missing_estimate_prefilter": rep.get("missing_estimate") if kept else None,
        "prefilter_audit": srep.get("prefilter_audit"),
        "snapshot": {"file": SEARCH_LOG, "calls": len(log_rows), "replayable": bool(log_rows)},
        "errors": len(rep.get("errors") or []),
    }
    ws.write_json("report/protocol.json", out)
    ws.write_text("report/protocol.md", protocol_md(out))
    return out


def protocol_md(p: dict) -> str:
    f = p["flow"]
    lines = ["# 检索协议", "", "- 来源：%s" % ("、".join(p["sources"]) or "—"),
             "- 检索时间：%s；年份窗口：%s–%s" % (p.get("searched_at") or "—", (p.get("year_window") or [None, None])[0] or "…",
                                       (p.get("year_window") or [None, None])[1] or "…"),
             "- 停止原因：%s" % (p.get("stop_reason") or "—"), "",
             "## 流程", "", "| 阶段 | 数量 |", "|---|---|",
             "| 识别 | %d |" % f["identified"], "| 通过初筛 | %d |" % f["prefilter_passed"], "| 进入筛选 | %d |" % f["screened"],
             "| 纳入 | %d |" % f["included"], "| 备选 | %d |" % f["reserve"], "| 排除 | %d |" % f["excluded"], ""]
    if p["exclusion_reasons"]:
        lines += ["## 排除原因", "", "| 原因 | 数量 |", "|---|---|"] + ["| %s | %d |" % (r["reason"].replace("|", "/"), r["n"]) for r in p["exclusion_reasons"]] + [""]
    lines += ["## 每轮查询", ""] + ["- 第 %s 轮（新增 %s，新增相关 %s）：%s" % (r["round"], r["new"], r["new_relevant"], "；".join(r["queries"])) for r in p["rounds"]] + [""]
    if p["probes"]:
        lines += ["## 召回探针", ""] + ["- %s：%s" % (x.get("probe"), "命中" if x.get("found") else "未命中") for x in p["probes"]] + [""]
    est = p.get("missing_estimate")
    if isinstance(est, dict):
        lines += ["## 漏检估计", "", "- %s" % est.get("text", "")]
        pre = p.get("missing_estimate_prefilter")
        if isinstance(pre, dict) and pre.get("text"):
            lines.append("- %s" % pre["text"])
        lines += ["- 前提与偏差："] + ["  - %s" % a for a in est.get("assumptions") or []] + [""]
    audit = p.get("prefilter_audit")
    if isinstance(audit, dict) and audit.get("text"):
        lines += ["## 初筛召回抽检", "", "- %s" % audit["text"]] + ["  - 待人工判断：%s" % i["title"] for i in audit.get("items") or []] + [""]
    lines += ["## 快照", "", "- %s（%d 次调用）；可基于快照重跑检索：rc_pipeline_start(kind=\"retrieve\", args={\"replay\": true})" % (p["snapshot"]["file"], p["snapshot"]["calls"])]
    return "\n".join(lines) + "\n"
