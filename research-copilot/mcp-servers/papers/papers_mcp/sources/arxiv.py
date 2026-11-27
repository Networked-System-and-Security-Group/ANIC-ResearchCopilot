"""arXiv API (https://export.arxiv.org/api/query): preprints, newest work, direct PDFs."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ..http import HttpClient, SourceError
from ..ids import PaperId, strip_arxiv_version
from ..models import Author, Paper

NAME = "arxiv"
BASE = "https://export.arxiv.org/api/query"
NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom",
      "os": "http://a9.com/-/spec/opensearch/1.1/"}
SORTS = {"relevance": "relevance", "date": "submittedDate", "updated": "lastUpdatedDate", "citations": "relevance"}
_FIELD_SYNTAX = re.compile(r"\b(ti|au|abs|co|jr|cat|rn|id|all|submittedDate):|\b(AND|OR|ANDNOT)\b")


def _text(el: ET.Element | None) -> str:
    return re.sub(r"\s+", " ", (el.text or "") if el is not None else "").strip()


def build_query(query: str, categories: list[str] | None = None, year_from: int | None = None,
                year_to: int | None = None) -> str:
    q = query.strip()
    if q and not _FIELD_SYNTAX.search(q):
        terms = [t for t in re.findall(r"[\w\-]+", q) if len(t) > 1][:10]
        q = " AND ".join(f"all:{t}" for t in terms) or f'all:"{q}"'
    parts = [f"({q})"] if q else []
    if categories:
        parts.append("(" + " OR ".join(f"cat:{c}" for c in categories) + ")")
    if year_from or year_to:
        start = f"{year_from or 1991}01010000"
        end = f"{year_to or 2100}12312359"
        parts.append(f"submittedDate:[{start} TO {end}]")
    if not parts:
        raise ValueError("arXiv search needs a query or categories")
    return " AND ".join(parts)


def parse_feed(xml_text: str) -> tuple[list[Paper], int | None]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise SourceError(NAME, f"invalid XML: {exc}") from exc
    total_el = root.find("os:totalResults", NS)
    total = int(total_el.text) if total_el is not None and (total_el.text or "").isdigit() else None
    papers = []
    for entry in root.findall("a:entry", NS):
        raw_id = _text(entry.find("a:id", NS))
        if "/api/errors" in raw_id:
            raise SourceError(NAME, f"query error: {_text(entry.find('a:summary', NS))}")
        m = re.search(r"arxiv\.org/abs/(.+)$", raw_id)
        if not m:
            continue
        arxiv_id = strip_arxiv_version(m.group(1))
        published = _text(entry.find("a:published", NS))[:10] or None
        pdf_url = None
        abs_url = f"https://arxiv.org/abs/{arxiv_id}"
        for link in entry.findall("a:link", NS):
            if link.get("title") == "pdf":
                pdf_url = (link.get("href") or "").replace("http://", "https://")
        primary = entry.find("arxiv:primary_category", NS)
        cats = [c.get("term") for c in entry.findall("a:category", NS) if c.get("term")]
        if primary is not None and primary.get("term") in cats:
            cats.remove(primary.get("term"))
            cats.insert(0, primary.get("term"))
        journal_ref = _text(entry.find("arxiv:journal_ref", NS)) or None
        papers.append(Paper(
            title=_text(entry.find("a:title", NS)),
            year=int(published[:4]) if published else None,
            publication_date=published,
            venue=journal_ref or "arXiv",
            venue_type="other" if journal_ref else "preprint",
            authors=[Author(name=_text(a.find("a:name", NS))) for a in entry.findall("a:author", NS)],
            abstract=_text(entry.find("a:summary", NS)) or None,
            doi=_text(entry.find("arxiv:doi", NS)) or None,
            arxiv_id=arxiv_id,
            url=abs_url,
            pdf_url=pdf_url or f"https://arxiv.org/pdf/{arxiv_id}",
            is_open_access=True,
            arxiv_categories=cats,
            comment=_text(entry.find("arxiv:comment", NS)) or None,
            sources=[NAME],
        ))
    return papers, total


class Arxiv:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def search(self, query: str, limit: int, offset: int = 0, year_from: int | None = None,
                     year_to: int | None = None, sort: str = "relevance",
                     categories: list[str] | None = None) -> tuple[list[Paper], int | None]:
        text = await self.http.request(NAME, "GET", BASE, expect="text", params={
            "search_query": build_query(query, categories, year_from, year_to),
            "start": offset, "max_results": max(1, min(limit, 100)),
            "sortBy": SORTS.get(sort, "relevance"), "sortOrder": "descending",
        })
        return parse_feed(text)

    async def get_many(self, arxiv_ids: list[str]) -> list[Paper]:
        if not arxiv_ids:
            return []
        text = await self.http.request(NAME, "GET", BASE, expect="text",
                                       params={"id_list": ",".join(arxiv_ids), "max_results": len(arxiv_ids)})
        return parse_feed(text)[0]

    async def get(self, pid: PaperId) -> Paper:
        if pid.kind != "arxiv":
            raise SourceError(NAME, f"cannot look up {pid.kind} ids (arXiv only resolves arXiv ids)")
        papers = await self.get_many([pid.value])
        if not papers:
            raise SourceError(NAME, "not found", 404)
        return papers[0]
