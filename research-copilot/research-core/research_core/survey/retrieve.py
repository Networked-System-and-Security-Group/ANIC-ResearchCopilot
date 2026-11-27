"""R2 retrieval: coverage-driven search (design v0.2 §5.2.4 (2)).

Round 1 runs every facet query of `brief/query_plan.json` (plus seed papers); later rounds expand with
terms mined from relevant candidates and bounded snowballing (references and citations of the most
relevant candidates). After each round the share of *new candidates that pass the metadata prefilter*
is measured against what was already relevant; two low rounds in a row stop the search (saturation).
Recall probes are checked at the end: a missed probe triggers a targeted title search, and a probe that
stays missing gets an analysis of why (terms no query used, year window, sources). Every candidate
records which query or snowball step found it.

Efficiency (B6): the queries of a round run a few at a time (`args.concurrency`, `RC_R2_CONCURRENCY`, default 3)
through the one papers HTTP client, whose per-host minimum intervals (arXiv 3.1 s, Semantic Scholar 1.1 s
without a key, OpenAlex 0.12 s …) keep each source's rate limit; results are absorbed in query order so the
outcome equals a serial run. The report records the concurrency and the elapsed time.

The plan's year window applies to the search APIs and, through the prefilter, to everything else
(snowballed references and citations are not year-bounded at the source). Candidates are saved after
each round's queries, before snowballing, so a snowball failure cannot lose the round."""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Awaitable, Callable, Optional

from .. import papers_bridge
from ..resilience import INPUT, RCError, classify
from .protocol import Replay, build_protocol, log_call
from ..schemas import now_iso
from .common import CandidateStore, Prefilter, mine_terms, requirements, require_json, scale, terms, title_similarity, year_window

SearchFn = Callable[..., Awaitable[dict]]
SATURATION = 0.10          # new relevant / relevant so far
DEFAULT_CONCURRENCY = 3    # queries in flight per round (RC_R2_CONCURRENCY / args.concurrency)
LOW_ROUNDS_TO_STOP = 2


def _probe_label(p: Any) -> tuple[str, str]:
    if isinstance(p, dict):
        return str(p.get("title") or ""), str(p.get("id") or "")
    s = str(p)
    return ("", s) if ":" in s and " " not in s.strip() else (s, "")


def _matches_probe(row: dict, title: str, pid: str) -> bool:
    if pid:
        pid_l = pid.lower()
        for k in ("doi", "arxiv_id", "openalex_id", "s2_id"):
            v = str(row.get(k) or "").lower()
            if v and (pid_l.endswith(v) or v.endswith(pid_l.split(":", 1)[-1])):
                return True
        if str(row.get("id") or "").lower() == pid_l:
            return True
    return bool(title) and title_similarity(title, row.get("title", "")) >= 0.85


async def run_retrieve(ctx: Any, args: dict, *, search: Optional[SearchFn] = None, references: Optional[SearchFn] = None,
                       citations: Optional[SearchFn] = None) -> dict:
    ws = ctx.ws
    plan = require_json(ws, "brief/query_plan.json", '{"facets":[{"name":"task","queries":["..."]}],"probes":["title or doi:…"]}')
    facets = plan.get("facets") or []
    if not facets or any(not f.get("queries") for f in facets):
        raise RCError(INPUT, "query_plan.json needs facets with queries", field_name="facets")
    replaying = bool(args.get("replay"))
    if replaying:
        # re-run on the search snapshot: the same results as the logged run, no network
        rp = Replay(ws)
        search, references, citations = rp.search, rp.references, rp.citations
    search = search or papers_bridge.search
    references = references or papers_bridge.references
    citations = citations or papers_bridge.citations
    sources = plan.get("sources") or None
    y0, y1 = year_window(plan)
    per_query = scale(ctx, args, "per_query")
    max_rounds = int(args.get("rounds") or plan.get("max_rounds") or scale(ctx, args, "rounds"))
    snow_k = scale(ctx, args, "snowball")
    max_candidates = int(args.get("max_candidates") or 20 * scale(ctx, args, "include"))
    threshold = float(args.get("saturation") or SATURATION)

    concurrency = max(1, int(args.get("concurrency") or os.environ.get("RC_R2_CONCURRENCY") or DEFAULT_CONCURRENCY))
    started = time.monotonic()
    store = CandidateStore(ws)
    pf = Prefilter(facets, requirements(ws), y0, y1)
    for r in store.rows:
        r["prefilter"] = pf(r)
    errors: list[dict] = []
    used_queries: set[str] = set()
    known_terms: set[str] = set()
    for f in facets:
        for q in f.get("queries", []):
            known_terms |= terms(q)
    snowballed: set[str] = {r["key"] for r in store.rows if r.get("snowballed")}

    async def fetch(q: str, limit: int = per_query) -> tuple[Optional[dict], Optional[Exception]]:
        """The network part of a query; results are absorbed in query order by `absorb`."""
        try:
            return await search(q, sources=sources, limit=limit, year_from=y0, year_to=y1, abstract_chars=1500), None
        except Exception as exc:  # noqa: BLE001 - one failed query must not stop the round
            return None, exc

    async def run_query(q: str, rnd: int, found_by: str, limit: int = per_query) -> tuple[int, int]:
        res, exc = await fetch(q, limit)
        return absorb(q, rnd, found_by, limit, res, exc)

    def absorb(q: str, rnd: int, found_by: str, limit: int, res: Optional[dict], exc: Optional[Exception]) -> tuple[int, int]:
        used_queries.add(q)
        if res is None:
            errors.append({"query": q, "error_class": classify(exc), "message": str(exc)[:200]})
            return 0, 0
        if not replaying:
            log_call(ws, "search", q, rnd, res.get("results") or [], {"sources": sources, "limit": limit, "year_from": y0, "year_to": y1})
        for name, info in (res.get("per_source") or {}).items():
            if isinstance(info, dict) and info.get("error"):
                errors.append({"query": q, "source": name, "message": str(info["error"])[:200]})
        new = rel = 0
        for p in res.get("results") or []:
            row, is_new = store.add(p, found_by, rnd)
            row["prefilter"] = pf(row)
            if is_new:
                new += 1
                rel += 1 if row["prefilter"]["pass"] else 0
        return new, rel

    async def snowball(rnd: int) -> tuple[int, int]:
        pool = [r for r in store.relevant() if r["key"] not in snowballed and (r.get("doi") or r.get("arxiv_id") or r.get("openalex_id"))]
        pool.sort(key=lambda r: (-(r["prefilter"].get("score", 0)), -(r.get("citation_count") or 0)))
        new = rel = 0
        for r in pool[:snow_k]:
            if len(store.rows) >= max_candidates:
                break  # candidate budget reached inside the round
            snowballed.add(r["key"])
            r["snowballed"] = True
            rid = r.get("openalex_id") and "openalex:%s" % r["openalex_id"] or r.get("doi") and "doi:%s" % r["doi"] or "arxiv:%s" % r["arxiv_id"]
            for label, fn in (("refs of", references), ("cites of", citations)):
                try:
                    res = await fn(rid, source="openalex", limit=25)
                    if not replaying:
                        log_call(ws, "references" if label == "refs of" else "citations", rid, rnd,
                                 res.get("results") or res.get("references") or res.get("citations") or [])
                    for p in res.get("results") or res.get("references") or res.get("citations") or []:
                        paper = p.get("paper", p) if isinstance(p, dict) else p
                        if not isinstance(paper, dict):
                            continue
                        row, is_new = store.add(paper, "%s %s" % (label, r["key"]), rnd)
                        row["prefilter"] = pf(row)
                        if is_new:
                            new += 1
                            rel += 1 if row["prefilter"]["pass"] else 0
                except Exception as exc:  # noqa: BLE001 - one failed snowball step must not stop the round
                    errors.append({"snowball": "%s %s" % (label, r["key"]), "error_class": classify(exc), "message": str(exc)[:200]})
        return new, rel

    # seeds
    for s in plan.get("seeds") or []:
        try:
            paper, _ = await papers_bridge.service().get_paper_obj(str(s), sources)
        except Exception as exc:  # noqa: BLE001
            errors.append({"seed": s, "error_class": classify(exc), "message": str(exc)[:200]})
            continue
        if paper is not None:
            row, _ = store.add(paper.to_dict(abstract_chars=1500), "seed %s" % s, 0)
            row["seed"] = True
            row["prefilter"] = pf(row) | {"pass": True, "seed": True}

    rounds: list[dict] = []
    stop: Optional[str] = None
    low = 0
    queries = [q for f in facets for q in f.get("queries", [])]
    for rnd in range(1, max_rounds + 1):
        ctx.check_cancel()
        before = len(store.relevant())
        new = rel = 0
        over = False
        # B6: queries of a round run `concurrency` at a time (each source keeps its own rate limit in the
        # shared papers HTTP client); results are absorbed in query order, so candidates, their `found_by`
        # and the budget check after every query are the same as a serial run
        i = 0
        while i < len(queries) and not over:
            # never fetch more queries than could be needed to reach the candidate budget
            room = max(1, -(-(max_candidates - len(store.rows)) // max(1, per_query)))
            window = queries[i:i + min(concurrency, room)]
            ctx.progress("第 %d 轮检索 %d–%d/%d：%s" % (rnd, i + 1, i + len(window), len(queries), window[0][:60]))
            fetched = await asyncio.gather(*(fetch(q) for q in window))
            for q, (res, exc) in zip(window, fetched):
                n, r = absorb(q, rnd, "q:%s" % q, per_query, res, exc)
                new, rel = new + n, rel + r
                i += 1
                if len(store.rows) >= max_candidates:
                    over = True  # checked after every query, not only at the end of the round; later fetched results are dropped
                    break
        store.save()  # keep the round's search results even if snowballing fails
        if not over:
            ctx.progress("第 %d 轮滚雪球" % rnd)
            n, r = await snowball(rnd)
            new, rel = new + n, rel + r
        ratio = rel / max(1, before)
        rounds.append({"round": rnd, "queries": list(queries), "new": new, "new_relevant": rel, "relevant_before": before,
                       "ratio": round(ratio, 3)})
        store.save()
        low = low + 1 if ratio < threshold else 0
        if low >= LOW_ROUNDS_TO_STOP or (rnd > 1 and rel == 0):
            stop = "saturated"
            break
        if len(store.rows) >= max_candidates:
            stop = "budget"
            break
        mined = mine_terms(store.relevant(), known_terms)
        known_terms |= set(mined)
        head = [f.get("queries", [""])[0] for f in facets]
        queries = [q for q in ("%s %s" % (h, t) for h in head[:2] for t in mined) if q not in used_queries]
        if not queries and rnd > 1:
            stop = "saturated"
            break
    stop = stop or "max_rounds"

    # recall probes
    probes_out = []
    all_query_terms: set[str] = set()
    for q in used_queries:
        all_query_terms |= terms(q)
    for p in plan.get("probes") or []:
        title, pid = _probe_label(p)
        hit = next((r for r in store.rows if _matches_probe(r, title, pid)), None)
        rec: dict[str, Any] = {"probe": p, "found": hit is not None}
        if hit is None:
            q = title or pid
            await run_query(q, len(rounds) + 1, "probe %s" % q, limit=5)
            hit = next((r for r in store.rows if _matches_probe(r, title, pid)), None)
            missing_terms = sorted((terms(title) - all_query_terms))[:8] if title else []
            if hit is not None:
                rec.update(found=True, recovered=True,
                           analysis="初始查询未覆盖，已按题名补检命中%s" % ("；查询缺少的词：%s" % "、".join(missing_terms) if missing_terms else ""))
            else:
                rec["analysis"] = "按题名补检仍未命中：可能题名或 ID 不准确，或不在所选来源/年份范围内%s" % (
                    "；查询缺少的词：%s" % "、".join(missing_terms) if missing_terms else "")
        if hit is not None:
            rec["key"] = hit["key"]
            hit.setdefault("probe", True)
            if not hit["prefilter"]["pass"]:
                hit["prefilter"] = hit["prefilter"] | {"pass": True, "probe": True}
        probes_out.append(rec)
    store.save()
    report = {
        "at": now_iso(), "rounds": rounds, "stop_reason": stop, "probes": probes_out, "errors": errors[:100],
        "totals": {"candidates": len(store.rows), "relevant": len(store.relevant()), "queries": len(used_queries)},
        "params": {"per_query": per_query, "max_rounds": max_rounds, "snowball": snow_k, "saturation": threshold, "sources": sources,
                   "concurrency": concurrency},
        "elapsed_s": round(time.monotonic() - started, 3),
    }
    report["replayed"] = replaying
    from .coverage import estimate
    report["missing_estimate"] = estimate(store.rows, lambda r: bool((r.get("prefilter") or {}).get("pass")), "初筛通过的候选（R2）")
    ws.write_json("corpus/retrieval_report.json", report)
    build_protocol(ws)
    found = sum(1 for p in probes_out if p["found"])
    return {"summary": "检索 %d 轮（%s）：候选 %d，初筛通过 %d；探针命中 %d/%d" % (len(rounds), stop, len(store.rows), len(store.relevant()), found, len(probes_out)),
            "outputs": [], "report": "corpus/retrieval_report.json"}
