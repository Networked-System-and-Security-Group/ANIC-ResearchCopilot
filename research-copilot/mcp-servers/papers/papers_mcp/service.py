"""Orchestrates the four sources behind the MCP tools: fan-out, merge, id resolution."""
from __future__ import annotations

import asyncio
import difflib
from typing import Any, Awaitable, Callable

import httpx

from .config import Settings
from .fulltext import fetch_and_save
from .http import HttpClient, SourceError
from .ids import PaperId, normalize_title, parse_paper_id
from .models import SOURCES, Paper, dedupe
from .sources.arxiv import Arxiv
from .sources.dblp import Dblp
from .sources.openalex import OpenAlex
from .sources.semantic_scholar import SemanticScholar

SOURCE_TIMEOUT_S = 45.0

# Which id kinds each source can resolve directly.
RESOLVES = {
    "openalex": {"openalex", "doi", "arxiv", "pmid"},
    "semantic_scholar": {"s2", "s2_corpus", "doi", "arxiv", "pmid"},
    "arxiv": {"arxiv"},
    "dblp": {"dblp"},
}

SOURCE_GUIDE: dict[str, dict[str, Any]] = {
    "openalex": {
        "best_for": "Broad discovery across all disciplines; year/open-access filters; sort by citations; "
                    "citation graph (references, cited-by, related works); open-access PDF locations.",
        "coverage": "~250M works incl. journals, conferences, preprints (arXiv via DataCite DOIs), books.",
        "has_abstracts": True,
        "limits": "Free; ~10 req/s. Set RC_CONTACT_EMAIL for the polite pool. Relevance ranking is keyword-based.",
        "id_kinds": ["openalex (W...)", "doi", "arxiv", "pmid"],
    },
    "arxiv": {
        "best_for": "Newest preprints (days old), CS/physics/math/stat; category filters (e.g. cs.DC, cs.LG, cs.OS); "
                    "always has a free PDF; author comments often state the venue (\"Accepted at OSDI'25\").",
        "coverage": "~2.5M preprints; not peer-reviewed; no citation data.",
        "has_abstracts": True,
        "limits": "Free; 1 request / 3 s (enforced here), so keep arXiv calls few and targeted.",
        "id_kinds": ["arxiv"],
        "query_syntax": "Plain words are ANDed across all fields. Advanced: ti:, au:, abs:, cat:, AND/OR/ANDNOT.",
    },
    "semantic_scholar": {
        "best_for": "Citation analysis with citing-sentence contexts, intents and 'influential' flags; TLDR summaries; "
                    "paper recommendations; author h-index; venue filter.",
        "coverage": "~220M papers, strongest in CS and biomedicine.",
        "has_abstracts": True,
        "limits": "Without S2_API_KEY the shared pool often returns HTTP 429; with a key ~1 req/s. "
                  "Search returns at most 1000 results per query.",
        "id_kinds": ["s2 (40-hex)", "CorpusId", "doi", "arxiv", "pmid"],
    },
    "dblp": {
        "best_for": "Authoritative computer-science venue/year/author metadata: e.g. all OSDI/SOSP/NSDI/EuroSys papers "
                    "of a year, an author's complete publication list, disambiguated authors.",
        "coverage": "~7M CS publications (conferences, journals, CoRR preprints).",
        "has_abstracts": False,
        "limits": "Free; ~1 req/s. No abstracts or citation counts — combine with get_paper on another source.",
        "id_kinds": ["dblp key (conf/osdi/...)"],
    },
}


def _interleave(lists: list[list[Paper]]) -> list[Paper]:
    out: list[Paper] = []
    for i in range(max((len(x) for x in lists), default=0)):
        for lst in lists:
            if i < len(lst):
                out.append(lst[i])
    return out


class PapersService:
    def __init__(self, settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings or Settings()
        if transport is None and self.settings.fixture_dir:
            from .fixtures import FixtureTransport
            transport = FixtureTransport(self.settings.fixture_dir)
        self.http = HttpClient(self.settings, transport)
        self.openalex = OpenAlex(self.http)
        self.arxiv = Arxiv(self.http)
        self.s2 = SemanticScholar(self.http)
        self.dblp = Dblp(self.http)

    async def aclose(self) -> None:
        await self.http.aclose()

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _sources(sources: list[str] | None, default: tuple[str, ...] = SOURCES) -> list[str]:
        chosen = list(dict.fromkeys(sources or default))
        bad = [s for s in chosen if s not in SOURCES]
        if bad:
            raise ValueError(f"unknown source(s) {bad}; choose from {list(SOURCES)}")
        return chosen

    @staticmethod
    async def _guard(name: str, coro: Awaitable[Any], errors: dict[str, str]) -> Any:
        try:
            return await asyncio.wait_for(coro, SOURCE_TIMEOUT_S)
        except asyncio.TimeoutError:
            errors[name] = f"timed out after {SOURCE_TIMEOUT_S:.0f}s"
        except SourceError as exc:
            errors[name] = str(exc)
        except ValueError as exc:
            errors[name] = f"{name}: {exc}"
        return None

    def describe_sources(self) -> dict[str, Any]:
        s = self.settings
        return {
            "sources": SOURCE_GUIDE,
            "config": {
                "semantic_scholar_api_key": "set" if s.s2_api_key else "not set (expect HTTP 429 under load)",
                "openalex_api_key": "set" if s.openalex_api_key else "not set (optional)",
                "contact_email": "set" if s.contact_email else "not set (OpenAlex polite pool disabled)",
                "fulltext_write_root": str(s.write_root),
                "cache_dir": str(s.cache_dir),
            },
            "selection_tips": [
                "Recent preprints / ML / systems ideas: arxiv (+ openalex for older work).",
                "Peer-reviewed CS papers of specific venues/years or an author's full list: dblp, then get_papers for abstracts.",
                "Cross-discipline, citation-sorted overviews, open-access filtering: openalex.",
                "Who cites a paper and how (contexts/intents), TLDRs, recommendations: semantic_scholar.",
                "Snowballing: get_references (backward) and get_citations (forward); openalex is the most reliable without an S2 key.",
            ],
        }

    # ------------------------------------------------------------------ search
    async def search(self, query: str, sources: list[str] | None = None, limit: int = 10, offset: int = 0,
                     year_from: int | None = None, year_to: int | None = None, sort: str = "relevance",
                     open_access_only: bool = False, venues: list[str] | None = None,
                     arxiv_categories: list[str] | None = None, fields_of_study: list[str] | None = None,
                     exclude_preprints: bool = False, merge: bool = True, abstract_chars: int = 500) -> dict[str, Any]:
        if not query.strip() and not arxiv_categories:
            raise ValueError("query must not be empty")
        chosen = self._sources(sources)
        limit = max(1, min(limit, 100))
        errors: dict[str, str] = {}
        calls: dict[str, Callable[[], Awaitable[Any]]] = {
            "openalex": lambda: self.openalex.search(query, limit, offset, year_from, year_to, open_access_only, sort),
            "arxiv": lambda: self.arxiv.search(query, limit, offset, year_from, year_to, sort, arxiv_categories),
            "semantic_scholar": lambda: self.s2.search(query, limit, offset, year_from, year_to, open_access_only,
                                                       venues, fields_of_study),
            "dblp": lambda: self.dblp.search(query, limit, offset, year_from, year_to, venues, exclude_preprints),
        }
        results = await asyncio.gather(*(self._guard(name, calls[name](), errors) for name in chosen))
        per_source: dict[str, Any] = {}
        lists: list[list[Paper]] = []
        for name, res in zip(chosen, results):
            if res is None:
                per_source[name] = {"error": errors.get(name, "failed")}
                continue
            papers, total = res
            if exclude_preprints:
                papers = [p for p in papers if p.venue_type != "preprint"]
            per_source[name] = {"returned": len(papers), "total_matches": total}
            lists.append(papers)
        merged = _interleave(lists)
        if merge:
            merged = dedupe(merged)
        return {
            "query": query, "sources": chosen, "per_source": per_source,
            "count": len(merged), "next_offset": offset + limit,
            "results": [p.to_dict(abstract_chars=abstract_chars) for p in merged],
        }

    # ------------------------------------------------------------------ lookup
    async def _lookup(self, source: str, pid: PaperId) -> Paper:
        if source == "openalex":
            return await self.openalex.get(pid)
        if source == "semantic_scholar":
            return await self.s2.get(pid)
        if source == "arxiv":
            return await self.arxiv.get(pid)
        return await self.dblp.get(pid)

    async def _resolve_title(self, title: str, chosen: list[str], errors: dict[str, str]) -> tuple[Paper | None, float]:
        pool = [s for s in ("openalex", "semantic_scholar", "dblp", "arxiv") if s in chosen] or ["openalex"]
        res = await self.search(title, sources=pool[:2], limit=5, abstract_chars=0)
        for name, info in res["per_source"].items():
            if "error" in info:
                errors[name] = info["error"]
        target = normalize_title(title)
        best, score = None, 0.0
        for d in res["results"]:
            ratio = difflib.SequenceMatcher(None, target, normalize_title(d.get("title"))).ratio()
            if ratio > score:
                best, score = d, ratio
        if best is None or score < 0.85:
            return None, score
        return parse_paper_id(best["id"]), score  # type: ignore[return-value]

    async def get_paper_obj(self, raw_id: str, sources: list[str] | None = None) -> tuple[Paper | None, dict[str, Any]]:
        chosen = self._sources(sources)
        errors: dict[str, str] = {}
        info: dict[str, Any] = {"errors": errors}
        pid = parse_paper_id(raw_id)
        if pid.kind == "title":
            resolved, score = await self._resolve_title(pid.value, chosen, errors)
            info["title_match_score"] = round(score, 3)
            if resolved is None:
                return None, info
            pid = resolved  # type: ignore[assignment]
        paper: Paper | None = None
        done: set[str] = set()
        known: list[PaperId] = [pid]
        for _round in range(2):
            todo = []
            for src in chosen:
                if src in done:
                    continue
                usable = next((k for k in known if k.kind in RESOLVES[src]), None)
                if usable is not None:
                    todo.append((src, usable))
            if not todo:
                break
            got = await asyncio.gather(*(self._guard(src, self._lookup(src, k), errors) for src, k in todo))
            for (src, _), res in zip(todo, got):
                done.add(src)
                if res is None:
                    continue
                errors.pop(src, None)
                paper = res if paper is None else paper.merge(res)
            if paper is None:
                break
            known = [PaperId(kind, v) for kind, v in (
                ("doi", paper.doi), ("arxiv", paper.arxiv_id), ("openalex", paper.openalex_id),
                ("s2", paper.s2_id), ("dblp", paper.dblp_key), ("pmid", paper.pmid)) if v]
        for src in chosen:
            if src not in done and src not in errors:
                errors[src] = "skipped: no identifier this source can resolve"
        return paper, info

    async def get_paper(self, raw_id: str, sources: list[str] | None = None, abstract_chars: int | None = None) -> dict[str, Any]:
        paper, info = await self.get_paper_obj(raw_id, sources)
        if paper is None:
            return {"query": raw_id, "found": False, **info}
        return {"found": True, **paper.to_dict(abstract_chars=abstract_chars, max_authors=50), **info}

    async def get_papers(self, ids: list[str], sources: list[str] | None = None, abstract_chars: int = 800) -> dict[str, Any]:
        if not ids:
            raise ValueError("ids must not be empty")
        if len(ids) > 50:
            raise ValueError("at most 50 ids per call")
        sem = asyncio.Semaphore(4)

        async def one(i: str) -> dict[str, Any]:
            async with sem:
                try:
                    return await self.get_paper(i, sources, abstract_chars)
                except ValueError as exc:
                    return {"query": i, "found": False, "errors": {"input": str(exc)}}

        rows = await asyncio.gather(*(one(i) for i in ids))
        return {"count": len(rows), "found": sum(1 for r in rows if r.get("found")), "results": rows}

    async def _id_for(self, raw_id: str, source: str) -> PaperId:
        pid = parse_paper_id(raw_id)
        if pid.kind in RESOLVES[source]:
            return pid
        paper, info = await self.get_paper_obj(raw_id)
        if paper is None:
            raise ValueError(f"could not resolve {raw_id!r}: {info.get('errors')}")
        for kind, value in (("openalex", paper.openalex_id), ("s2", paper.s2_id), ("doi", paper.doi),
                            ("arxiv", paper.arxiv_id), ("pmid", paper.pmid)):
            if value and kind in RESOLVES[source]:
                return PaperId(kind, value)
        raise ValueError(f"{source} has no record for {raw_id!r}")

    # ------------------------------------------------------------------ graph
    async def references(self, raw_id: str, source: str = "openalex", limit: int = 50, offset: int = 0,
                         abstract_chars: int = 300) -> dict[str, Any]:
        limit = max(1, min(limit, 200))
        if source == "openalex":
            papers, total = await self.openalex.references(await self._id_for(raw_id, source), limit, offset)
            rows = [p.to_dict(abstract_chars=abstract_chars, max_authors=5) for p in papers]
            nxt = offset + limit if offset + limit < total else None
        elif source == "semantic_scholar":
            edges, nxt = await self.s2.references(await self._id_for(raw_id, source), limit, offset)
            rows = [self._edge_row(e, abstract_chars) for e in edges]
            total = None
        else:
            raise ValueError("references are available from openalex or semantic_scholar")
        return {"paper": raw_id, "source": source, "total": total, "count": len(rows), "next_offset": nxt, "results": rows}

    async def citations(self, raw_id: str, source: str = "openalex", limit: int = 50, offset: int = 0,
                        sort: str = "citations", year_from: int | None = None, year_to: int | None = None,
                        abstract_chars: int = 300) -> dict[str, Any]:
        limit = max(1, min(limit, 200))
        if source == "openalex":
            papers, total = await self.openalex.citations(await self._id_for(raw_id, source), limit, offset, sort,
                                                          year_from, year_to)
            rows = [p.to_dict(abstract_chars=abstract_chars, max_authors=5) for p in papers]
            nxt = offset + limit if total and offset + limit < total else None
        elif source == "semantic_scholar":
            edges, nxt = await self.s2.citations(await self._id_for(raw_id, source), limit, offset)
            if year_from or year_to:
                edges = [e for e in edges if e["paper"].year is not None
                         and (not year_from or e["paper"].year >= year_from)
                         and (not year_to or e["paper"].year <= year_to)]
            rows = [self._edge_row(e, abstract_chars) for e in edges]
            total = None
        else:
            raise ValueError("citations are available from openalex or semantic_scholar")
        return {"paper": raw_id, "source": source, "total": total, "count": len(rows), "next_offset": nxt, "results": rows}

    @staticmethod
    def _edge_row(edge: dict[str, Any], abstract_chars: int) -> dict[str, Any]:
        row = edge["paper"].to_dict(abstract_chars=abstract_chars, max_authors=5)
        if edge.get("contexts"):
            row["citation_contexts"] = edge["contexts"]
        if edge.get("intents"):
            row["citation_intents"] = edge["intents"]
        if edge.get("is_influential") is not None:
            row["is_influential"] = edge["is_influential"]
        return row

    async def related(self, raw_id: str, source: str = "semantic_scholar", limit: int = 20, pool: str = "recent",
                      abstract_chars: int = 300) -> dict[str, Any]:
        limit = max(1, min(limit, 100))
        if source == "semantic_scholar":
            papers = await self.s2.related(await self._id_for(raw_id, source), limit, pool)
        elif source == "openalex":
            papers = await self.openalex.related(await self._id_for(raw_id, source), limit)
        else:
            raise ValueError("related papers are available from semantic_scholar or openalex")
        return {"paper": raw_id, "source": source, "count": len(papers),
                "results": [p.to_dict(abstract_chars=abstract_chars, max_authors=5) for p in papers]}

    # ------------------------------------------------------------------ authors
    async def search_authors(self, query: str, sources: list[str] | None = None, limit: int = 5) -> dict[str, Any]:
        chosen = [s for s in self._sources(sources, ("openalex", "semantic_scholar", "dblp")) if s != "arxiv"]
        limit = max(1, min(limit, 25))
        errors: dict[str, str] = {}
        calls = {"openalex": self.openalex.search_authors, "semantic_scholar": self.s2.search_authors,
                 "dblp": self.dblp.search_authors}
        got = await asyncio.gather(*(self._guard(s, calls[s](query, limit), errors) for s in chosen))
        results = {s: [a.to_dict() for a in (res or [])] for s, res in zip(chosen, got) if res is not None}
        return {"query": query, "results": results, "errors": errors or None}

    async def author_papers(self, author_id: str, source: str, limit: int = 50, offset: int = 0,
                            sort: str = "date", abstract_chars: int = 200) -> dict[str, Any]:
        limit = max(1, min(limit, 200))
        if source == "openalex":
            papers, total = await self.openalex.author_papers(author_id, limit, offset, sort)
        elif source == "semantic_scholar":
            papers, total = await self.s2.author_papers(author_id, limit, offset)
        elif source == "dblp":
            papers, total = await self.dblp.author_papers(author_id, limit, offset)
        else:
            raise ValueError("author papers are available from openalex, semantic_scholar or dblp")
        return {"author_id": author_id, "source": source, "total": total, "count": len(papers),
                "results": [p.to_dict(abstract_chars=abstract_chars, max_authors=8) for p in papers]}

    # ------------------------------------------------------------------ full text
    async def fetch_fulltext(self, raw_id: str, out_dir: str = "papers", save_pdf: bool = True,
                             max_pages: int = 60) -> dict[str, Any]:
        paper, info = await self.get_paper_obj(raw_id, ["openalex", "arxiv", "semantic_scholar"])
        if paper is None:
            return {"query": raw_id, "status": "not_found", **info}
        result = await fetch_and_save(self.http, paper, self.settings.write_root, out_dir,
                                      save_pdf=save_pdf, max_pages=max(1, min(max_pages, 300)),
                                      max_bytes=self.settings.max_pdf_bytes)
        if info["errors"]:
            result["lookup_errors"] = info["errors"]
        return result
