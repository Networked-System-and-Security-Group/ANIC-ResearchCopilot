"""Semantic Scholar Graph API: citations/references with context, TLDRs, recommendations."""
from __future__ import annotations

from typing import Any

from ..http import HttpClient, SourceError
from ..ids import PaperId
from ..models import Author, AuthorRecord, Paper

NAME = "semantic_scholar"
GRAPH = "https://api.semanticscholar.org/graph/v1"
RECS = "https://api.semanticscholar.org/recommendations/v1"
BASE_FIELDS = ("paperId,corpusId,externalIds,url,title,abstract,venue,publicationVenue,year,publicationDate,"
               "referenceCount,citationCount,influentialCitationCount,isOpenAccess,openAccessPdf,"
               "fieldsOfStudy,publicationTypes,journal,authors")
DETAIL_FIELDS = BASE_FIELDS + ",tldr"
AUTHOR_FIELDS = "name,affiliations,paperCount,citationCount,hIndex,url,externalIds"


def to_paper(d: dict[str, Any]) -> Paper:
    ext = d.get("externalIds") or {}
    venue_obj = d.get("publicationVenue") or {}
    vtype = (venue_obj.get("type") or "").lower()
    pdf = (d.get("openAccessPdf") or {}).get("url") or None
    tldr = (d.get("tldr") or {}).get("text")
    types = d.get("publicationTypes") or []
    venue = venue_obj.get("name") or d.get("venue") or (d.get("journal") or {}).get("name") or None
    if vtype in ("conference", "journal"):
        venue_type = vtype
    elif venue and venue.lower().startswith("arxiv"):
        venue_type = "preprint"
    else:
        venue_type = "conference" if "Conference" in types else ("journal" if "JournalArticle" in types else None)
    return Paper(
        title=d.get("title") or "",
        year=d.get("year"),
        publication_date=d.get("publicationDate"),
        venue=venue,
        venue_type=venue_type,
        authors=[Author(name=a.get("name", ""), ids={"semantic_scholar": a["authorId"]} if a.get("authorId") else {})
                 for a in d.get("authors") or [] if a.get("name")],
        abstract=d.get("abstract"),
        tldr=tldr,
        doi=ext.get("DOI"),
        arxiv_id=ext.get("ArXiv"),
        s2_id=d.get("paperId"),
        s2_corpus_id=str(d["corpusId"]) if d.get("corpusId") else (str(ext["CorpusId"]) if ext.get("CorpusId") else None),
        dblp_key=ext.get("DBLP"),
        pmid=str(ext["PubMed"]) if ext.get("PubMed") else None,
        url=d.get("url"),
        pdf_url=pdf,
        is_open_access=d.get("isOpenAccess"),
        citation_count=d.get("citationCount"),
        influential_citation_count=d.get("influentialCitationCount"),
        reference_count=d.get("referenceCount"),
        fields=list(d.get("fieldsOfStudy") or []),
        publication_types=list(types),
        sources=[NAME],
    )


def s2_ref(pid: PaperId) -> str:
    if pid.kind == "s2":
        return pid.value
    if pid.kind == "s2_corpus":
        return f"CorpusId:{pid.value}"
    if pid.kind == "doi":
        return f"DOI:{pid.value}"
    if pid.kind == "arxiv":
        return f"ARXIV:{pid.value}"
    if pid.kind == "pmid":
        return f"PMID:{pid.value}"
    raise SourceError(NAME, f"cannot look up {pid.kind} ids")


class SemanticScholar:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def _headers(self) -> dict[str, str] | None:
        key = self.http.settings.s2_api_key
        return {"x-api-key": key} if key else None

    async def _get(self, url: str, params: dict[str, Any]) -> Any:
        return await self.http.request(NAME, "GET", url, params=params, headers=self._headers())

    @staticmethod
    def _year(year_from: int | None, year_to: int | None) -> str | None:
        if not year_from and not year_to:
            return None
        return f"{year_from or ''}-{year_to or ''}"

    async def search(self, query: str, limit: int, offset: int = 0, year_from: int | None = None,
                     year_to: int | None = None, open_access_only: bool = False,
                     venues: list[str] | None = None, fields_of_study: list[str] | None = None) -> tuple[list[Paper], int | None]:
        params: dict[str, Any] = {
            "query": query, "limit": max(1, min(limit, 100)), "offset": offset, "fields": BASE_FIELDS,
            "year": self._year(year_from, year_to),
            "venue": ",".join(venues) if venues else None,
            "fieldsOfStudy": ",".join(fields_of_study) if fields_of_study else None,
        }
        data = await self._get(f"{GRAPH}/paper/search", params)
        papers = [to_paper(p) for p in data.get("data") or []]
        if open_access_only:  # filtered client-side; the API flag takes no value and is easy to misuse
            papers = [p for p in papers if p.pdf_url or p.is_open_access]
        return papers, data.get("total")

    async def get(self, pid: PaperId) -> Paper:
        return to_paper(await self._get(f"{GRAPH}/paper/{s2_ref(pid)}", {"fields": DETAIL_FIELDS}))

    async def get_many(self, pids: list[PaperId]) -> list[Paper | None]:
        refs = [s2_ref(p) for p in pids]
        data = await self.http.request(NAME, "POST", f"{GRAPH}/paper/batch", params={"fields": DETAIL_FIELDS},
                                       json_body={"ids": refs}, headers=self._headers())
        return [to_paper(d) if d else None for d in data]

    async def _edges(self, pid: PaperId, kind: str, limit: int, offset: int) -> tuple[list[dict[str, Any]], int | None]:
        key = "citedPaper" if kind == "references" else "citingPaper"
        data = await self._get(f"{GRAPH}/paper/{s2_ref(pid)}/{kind}", {
            "fields": BASE_FIELDS + ",contexts,intents,isInfluential", "limit": max(1, min(limit, 1000)), "offset": offset,
        })
        rows = []
        for edge in data.get("data") or []:
            paper = edge.get(key) or {}
            if not paper.get("paperId") and not paper.get("title"):
                continue
            rows.append({"paper": to_paper(paper), "contexts": (edge.get("contexts") or [])[:3],
                         "intents": edge.get("intents") or [], "is_influential": edge.get("isInfluential")})
        return rows, data.get("next")

    async def references(self, pid: PaperId, limit: int, offset: int) -> tuple[list[dict[str, Any]], int | None]:
        return await self._edges(pid, "references", limit, offset)

    async def citations(self, pid: PaperId, limit: int, offset: int) -> tuple[list[dict[str, Any]], int | None]:
        return await self._edges(pid, "citations", limit, offset)

    async def related(self, pid: PaperId, limit: int, pool: str = "recent") -> list[Paper]:
        data = await self._get(f"{RECS}/papers/forpaper/{s2_ref(pid)}", {
            "limit": max(1, min(limit, 500)), "fields": BASE_FIELDS, "from": pool,
        })
        return [to_paper(p) for p in data.get("recommendedPapers") or []]

    async def search_authors(self, query: str, limit: int) -> list[AuthorRecord]:
        data = await self._get(f"{GRAPH}/author/search", {"query": query, "limit": max(1, min(limit, 100)),
                                                          "fields": AUTHOR_FIELDS})
        out = []
        for a in data.get("data") or []:
            ext = a.get("externalIds") or {}
            out.append(AuthorRecord(
                name=a.get("name", ""), source=NAME, id=str(a.get("authorId") or ""),
                affiliations=list(a.get("affiliations") or []), works_count=a.get("paperCount"),
                cited_by_count=a.get("citationCount"), h_index=a.get("hIndex"), url=a.get("url"),
                orcid=ext.get("ORCID"), aliases=[],
            ))
        return out

    async def author_papers(self, author_id: str, limit: int, offset: int) -> tuple[list[Paper], int | None]:
        data = await self._get(f"{GRAPH}/author/{author_id}/papers", {
            "fields": BASE_FIELDS, "limit": max(1, min(limit, 1000)), "offset": offset,
        })
        return [to_paper(p) for p in data.get("data") or []], data.get("next")
