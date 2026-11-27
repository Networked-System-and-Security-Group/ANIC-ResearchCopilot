"""OpenAlex (https://api.openalex.org): broad, free, citation graph, OA locations."""
from __future__ import annotations

import re
from typing import Any

from ..http import HttpClient, SourceError
from ..ids import PaperId, normalize_doi
from ..models import Author, AuthorRecord, Paper

NAME = "openalex"
BASE = "https://api.openalex.org"
WORK_FIELDS = ",".join([
    "id", "doi", "display_name", "publication_year", "publication_date", "ids", "authorships",
    "primary_location", "best_oa_location", "open_access", "cited_by_count", "referenced_works_count",
    "abstract_inverted_index", "type", "primary_topic",
])
VENUE_TYPES = {"journal": "journal", "conference": "conference", "repository": "preprint",
               "ebook platform": "book", "book series": "book"}
SORTS = {"relevance": "relevance_score:desc", "citations": "cited_by_count:desc", "date": "publication_date:desc"}


def _short(openalex_url: str | None) -> str | None:
    return openalex_url.rsplit("/", 1)[-1] if openalex_url else None


def abstract_from_inverted_index(index: dict[str, list[int]] | None) -> str | None:
    if not index:
        return None
    positions: list[tuple[int, str]] = [(pos, word) for word, poss in index.items() for pos in poss]
    positions.sort()
    return " ".join(word for _, word in positions) or None


def _arxiv_from_locations(work: dict[str, Any]) -> str | None:
    for loc in [work.get("primary_location"), work.get("best_oa_location"), *(work.get("locations") or [])]:
        if not loc:
            continue
        for key in ("landing_page_url", "pdf_url"):
            m = re.search(r"arxiv\.org/(?:abs|pdf)/([^\s?#]+?)(?:v\d+)?(?:\.pdf)?$", loc.get(key) or "", re.I)
            if m:
                return m.group(1)
    return None


def to_paper(work: dict[str, Any]) -> Paper:
    ids = work.get("ids") or {}
    doi = work.get("doi") or ids.get("doi")
    arxiv = None
    if doi and normalize_doi(doi).startswith("10.48550/arxiv."):
        arxiv = normalize_doi(doi).split("arxiv.", 1)[1]
    arxiv = arxiv or _arxiv_from_locations(work)
    primary = work.get("primary_location") or {}
    source = primary.get("source") or {}
    best = work.get("best_oa_location") or {}
    oa = work.get("open_access") or {}
    pmid = ids.get("pmid")
    topic = work.get("primary_topic") or {}
    fields = [x for x in [topic.get("display_name"), (topic.get("field") or {}).get("display_name")] if x]
    authors = []
    for a in work.get("authorships") or []:
        info = a.get("author") or {}
        name = info.get("display_name") or a.get("raw_author_name")
        if not name:
            continue
        aid = {"openalex": _short(info.get("id"))} if info.get("id") else {}
        if info.get("orcid"):
            aid["orcid"] = info["orcid"].rsplit("/", 1)[-1]
        authors.append(Author(name=name, ids=aid))
    return Paper(
        title=work.get("display_name") or work.get("title") or "",
        year=work.get("publication_year"),
        publication_date=work.get("publication_date"),
        venue=source.get("display_name"),
        venue_type=VENUE_TYPES.get(source.get("type") or "", "other" if source else None),
        authors=authors,
        abstract=abstract_from_inverted_index(work.get("abstract_inverted_index")),
        doi=doi,
        arxiv_id=arxiv,
        openalex_id=_short(work.get("id")),
        pmid=pmid.rsplit("/", 1)[-1] if pmid else None,
        url=primary.get("landing_page_url") or work.get("id"),
        pdf_url=best.get("pdf_url") or primary.get("pdf_url"),
        is_open_access=oa.get("is_oa"),
        citation_count=work.get("cited_by_count"),
        reference_count=work.get("referenced_works_count"),
        fields=fields,
        publication_types=[work["type"]] if work.get("type") else [],
        sources=[NAME],
    )


class OpenAlex:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def _params(self, extra: dict[str, Any]) -> dict[str, Any]:
        s = self.http.settings
        return {**extra, "mailto": s.contact_email or None, "api_key": s.openalex_api_key or None}

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self.http.request(NAME, "GET", f"{BASE}{path}", params=self._params(params or {}))

    @staticmethod
    def _date_filters(year_from: int | None, year_to: int | None) -> list[str]:
        out = []
        if year_from:
            out.append(f"from_publication_date:{year_from}-01-01")
        if year_to:
            out.append(f"to_publication_date:{year_to}-12-31")
        return out

    async def search(self, query: str, limit: int, offset: int = 0, year_from: int | None = None,
                     year_to: int | None = None, open_access_only: bool = False, sort: str = "relevance",
                     extra_filter: str | None = None) -> tuple[list[Paper], int | None]:
        filters = self._date_filters(year_from, year_to)
        if open_access_only:
            filters.append("is_oa:true")
        if extra_filter:
            filters.append(extra_filter)
        per_page = max(1, min(limit, 200))
        page = offset // per_page + 1
        data = await self._get("/works", {
            "search": query, "filter": ",".join(filters) or None, "per_page": per_page, "page": page,
            "sort": SORTS.get(sort, SORTS["relevance"]), "select": WORK_FIELDS,
        })
        papers = [to_paper(w) for w in data.get("results") or []]
        return papers[:limit], (data.get("meta") or {}).get("count")

    def _work_path(self, pid: PaperId) -> str | None:
        if pid.kind == "openalex":
            return f"/works/{pid.value}"
        if pid.kind == "doi":
            return f"/works/doi:{pid.value}"
        if pid.kind == "arxiv":
            return f"/works/doi:10.48550/arxiv.{pid.value}"
        if pid.kind == "pmid":
            return f"/works/pmid:{pid.value}"
        return None

    async def get_work_raw(self, pid: PaperId, select: str = WORK_FIELDS) -> dict[str, Any]:
        path = self._work_path(pid)
        if path is None:
            raise SourceError(NAME, f"cannot look up {pid.kind} ids")
        return await self._get(path, {"select": select})

    async def get(self, pid: PaperId) -> Paper:
        return to_paper(await self.get_work_raw(pid))

    async def _batch(self, work_ids: list[str]) -> list[Paper]:
        out: list[Paper] = []
        for i in range(0, len(work_ids), 50):
            chunk = [_short(w) for w in work_ids[i:i + 50]]
            data = await self._get("/works", {"filter": "openalex:" + "|".join(c for c in chunk if c),
                                              "per_page": len(chunk), "select": WORK_FIELDS})
            by_id = {p.openalex_id: p for p in (to_paper(w) for w in data.get("results") or [])}
            out.extend(by_id[c] for c in chunk if c in by_id)  # keep the original order
        return out

    async def references(self, pid: PaperId, limit: int, offset: int) -> tuple[list[Paper], int]:
        work = await self.get_work_raw(pid, select="id,referenced_works")
        refs = work.get("referenced_works") or []
        return await self._batch(refs[offset:offset + limit]), len(refs)

    async def related(self, pid: PaperId, limit: int) -> list[Paper]:
        work = await self.get_work_raw(pid, select="id,related_works")
        return await self._batch((work.get("related_works") or [])[:limit])

    async def citations(self, pid: PaperId, limit: int, offset: int, sort: str = "citations",
                        year_from: int | None = None, year_to: int | None = None) -> tuple[list[Paper], int | None]:
        wid = pid.value if pid.kind == "openalex" else _short((await self.get_work_raw(pid, select="id"))["id"])
        filters = [f"cites:{wid}", *self._date_filters(year_from, year_to)]
        per_page = max(1, min(limit, 200))
        data = await self._get("/works", {
            "filter": ",".join(filters), "per_page": per_page, "page": offset // per_page + 1,
            "sort": SORTS.get(sort if sort != "relevance" else "citations"), "select": WORK_FIELDS,
        })
        return [to_paper(w) for w in data.get("results") or []][:limit], (data.get("meta") or {}).get("count")

    async def search_authors(self, query: str, limit: int) -> list[AuthorRecord]:
        data = await self._get("/authors", {"search": query, "per_page": max(1, min(limit, 50))})
        out = []
        for a in data.get("results") or []:
            insts = a.get("last_known_institutions") or ([a["last_known_institution"]] if a.get("last_known_institution") else [])
            out.append(AuthorRecord(
                name=a.get("display_name", ""), source=NAME, id=_short(a.get("id")) or "",
                affiliations=[i.get("display_name") for i in insts if i and i.get("display_name")],
                works_count=a.get("works_count"), cited_by_count=a.get("cited_by_count"),
                h_index=(a.get("summary_stats") or {}).get("h_index"),
                orcid=a["orcid"].rsplit("/", 1)[-1] if a.get("orcid") else None, url=a.get("id"),
            ))
        return out[:limit]

    async def author_papers(self, author_id: str, limit: int, offset: int, sort: str) -> tuple[list[Paper], int | None]:
        per_page = max(1, min(limit, 200))
        data = await self._get("/works", {
            "filter": f"author.id:{_short(author_id)}", "per_page": per_page, "page": offset // per_page + 1,
            "sort": SORTS.get(sort if sort != "relevance" else "date"), "select": WORK_FIELDS,
        })
        return [to_paper(w) for w in data.get("results") or []][:limit], (data.get("meta") or {}).get("count")
