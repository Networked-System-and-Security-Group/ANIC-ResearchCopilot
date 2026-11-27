#!/usr/bin/env python3
"""Live smoke test against the real APIs (run on a machine with internet access).

    .venv/bin/python mcp-servers/papers/smoke_live.py [--out /tmp/papers-smoke]

Exit code 0 when every required check passes. Semantic Scholar failures caused by HTTP 429
(no API key) are reported as WARN, not FAIL.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from papers_mcp.config import Settings  # noqa: E402
from papers_mcp.service import PapersService  # noqa: E402

FLASH = "arXiv:2205.14135"  # FlashAttention (NeurIPS 2022)
results: list[tuple[str, str, str]] = []


async def check(name: str, fn: Callable[[], Awaitable[Any]], ok: Callable[[Any], bool], detail: Callable[[Any], str],
                soft: bool = False) -> Any:
    t0 = time.monotonic()
    try:
        value = await fn()
    except Exception as exc:  # report and continue
        status = "WARN" if soft and "429" in str(exc) else "FAIL"
        results.append((status, name, f"{type(exc).__name__}: {exc}"[:300]))
        return None
    passed = False
    try:
        passed = bool(ok(value))
        info = detail(value)
    except Exception as exc:
        info = f"check error {type(exc).__name__}: {exc}"
    status = "PASS" if passed else ("WARN" if soft and "429" in info else "FAIL")
    results.append((status, name, f"{info} ({time.monotonic() - t0:.1f}s)"))
    return value


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="workspace for fetch_fulltext output (default: temp dir)")
    args = ap.parse_args()
    out = Path(args.out or tempfile.mkdtemp(prefix="papers-smoke-")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    base = Settings()
    settings = Settings(contact_email=base.contact_email, s2_api_key=base.s2_api_key,
                        openalex_api_key=base.openalex_api_key, cache_dir=base.cache_dir, cache_ttl_s=0,
                        write_root=out, max_pdf_bytes=base.max_pdf_bytes, http_timeout_s=base.http_timeout_s,
                        fixture_dir=base.fixture_dir)
    svc = PapersService(settings)
    print(f"S2_API_KEY: {'set' if settings.s2_api_key else 'not set'} | RC_CONTACT_EMAIL: "
          f"{'set' if settings.contact_email else 'not set'} | output: {out}\n")
    try:
        for src in ("openalex", "arxiv", "semantic_scholar", "dblp"):
            await check(f"search[{src}]", lambda s=src: svc.search("flash attention IO-aware exact attention", sources=[s], limit=5),
                        lambda r, s=src: r["per_source"][s].get("returned", 0) > 0,
                        lambda r, s=src: f"{r['per_source'][s]} first={r['results'][0]['title'][:60] if r['results'] else None}",
                        soft=src == "semantic_scholar")
        await check("search[dblp venue=SOSP 2023]",
                    lambda: svc.search("PagedAttention", sources=["dblp"], venues=["SOSP"], year_from=2023, year_to=2023),
                    lambda r: any("PagedAttention" in x["title"] for x in r["results"]),
                    lambda r: f"{len(r['results'])} results")
        await check("search[arxiv cs.DC, date]",
                    lambda: svc.search("LLM serving", sources=["arxiv"], arxiv_categories=["cs.DC"], sort="date", limit=3),
                    lambda r: r["count"] > 0, lambda r: f"newest={r['results'][0].get('publication_date') if r['results'] else None}")
        await check("get_paper merged", lambda: svc.get_paper(FLASH),
                    lambda r: r.get("found") and "openalex" in r["sources"] and "arxiv" in r["sources"],
                    lambda r: f"sources={r.get('sources')} venue={r.get('venue')} errors={r.get('errors')}")
        await check("get_paper by DOI (SOSP'23 vLLM)", lambda: svc.get_paper("10.1145/3600006.3613165", ["openalex", "dblp", "semantic_scholar"]),
                    lambda r: r.get("found"), lambda r: f"title={r.get('title', '')[:60]} sources={r.get('sources')}")
        await check("get_references[openalex]", lambda: svc.references(FLASH, "openalex", limit=10),
                    lambda r: r["count"] > 0, lambda r: f"total={r['total']} returned={r['count']}")
        await check("get_citations[openalex]", lambda: svc.citations(FLASH, "openalex", limit=5),
                    lambda r: r["count"] > 0, lambda r: f"total={r['total']}")
        await check("get_citations[semantic_scholar]", lambda: svc.citations(FLASH, "semantic_scholar", limit=5),
                    lambda r: r["count"] > 0, lambda r: f"returned={r['count']}", soft=True)
        await check("get_related[semantic_scholar]", lambda: svc.related(FLASH, "semantic_scholar", limit=5),
                    lambda r: r["count"] > 0, lambda r: f"returned={r['count']}", soft=True)
        await check("get_related[openalex]", lambda: svc.related(FLASH, "openalex", limit=5),
                    lambda r: r["count"] > 0, lambda r: f"returned={r['count']}")
        authors = await check("search_authors", lambda: svc.search_authors("Tri Dao"),
                              lambda r: any(r["results"].get(s) for s in ("openalex", "dblp")),
                              lambda r: f"{ {k: len(v) for k, v in r['results'].items()} } errors={r['errors']}")
        if authors and authors["results"].get("dblp"):
            pid = authors["results"]["dblp"][0]["id"]
            await check("get_author_papers[dblp]", lambda: svc.author_papers(pid, "dblp", limit=5),
                        lambda r: r["count"] > 0, lambda r: f"total={r['total']}")
        await check("fetch_fulltext (arXiv PDF)", lambda: svc.fetch_fulltext(FLASH, out_dir="corpus/papers"),
                    lambda r: r["status"] == "ok" and r["chars"] > 5000,
                    lambda r: f"status={r['status']} pages={r.get('pages')} chars={r.get('chars')} dir={r.get('dir')}")
    finally:
        await svc.aclose()

    width = max(len(n) for _, n, _ in results)
    for status, name, info in results:
        print(f"[{status}] {name.ljust(width)}  {info}")
    failed = [r for r in results if r[0] == "FAIL"]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed or warned; {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
