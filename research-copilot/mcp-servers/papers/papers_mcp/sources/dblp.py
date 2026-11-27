"""DBLP (https://dblp.org): authoritative CS venue/year/author metadata; no abstracts."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from ..http import HttpClient, SourceError
from ..ids import PaperId, normalize_doi
from ..models import Author, AuthorRecord, Paper

NAME = "dblp"
MIRRORS = ("https://dblp.org", "https://dblp.uni-trier.de")
TYPE_MAP = {
    "Conference and Workshop Papers": "conference",
    "Journal Articles": "journal",
    "Informal and Other Publications": "preprint",
    "Books and Theses": "book",
    "Parts in Books or Collections": "book",
}
XML_TYPE_MAP = {"inproceedings": "conference", "article": "journal", "book": "book", "incollection": "book",
                "phdthesis": "other", "mastersthesis": "other", "proceedings": "other"}


def _as_list(x: Any) -> list[Any]:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _arxiv_from(key: str, ees: list[str]) -> str | None:
    for ee in ees:
        m = re.search(r"arxiv\.org/abs/([^\s?#]+?)(?:v\d+)?$", ee or "", re.I)
        if m:
            return m.group(1)
    m = re.match(r"^journals/corr/abs-(\d{4})-(\d{4,5})$", key or "")
    return f"{m.group(1)}.{m.group(2)}" if m else None


def _doi_from(ees: list[str]) -> str | None:
    for ee in ees:
        if re.match(r"^https?://(dx\.)?doi\.org/", ee or "", re.I):
            return normalize_doi(ee)
    return None


def _clean_title(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip().rstrip(".")


def hit_to_paper(info: dict[str, Any]) -> Paper:
    key = info.get("key", "")
    ees = [e if isinstance(e, str) else e.get("text", "") for e in _as_list(info.get("ee"))]
    authors = []
    for a in _as_list((info.get("authors") or {}).get("author")):
        if isinstance(a, dict):
            authors.append(Author(name=re.sub(r"\s\d{4}$", "", a.get("text", "")), ids={"dblp": a["@pid"]} if a.get("@pid") else {}))
        elif isinstance(a, str):
            authors.append(Author(name=a))
    venue = info.get("venue")
    venue = " / ".join(venue) if isinstance(venue, list) else venue
    year = info.get("year")
    doi = normalize_doi(info["doi"]) if info.get("doi") else _doi_from(ees)
    arxiv = _arxiv_from(key, ees)
    return Paper(
        title=_clean_title(info.get("title", "")),
        year=int(year) if str(year or "").isdigit() else None,
        venue=venue,
        venue_type=TYPE_MAP.get(info.get("type", ""), "other"),
        authors=authors,
        doi=doi,
        arxiv_id=arxiv,
        dblp_key=key or None,
        url=info.get("url") or (f"https://dblp.org/rec/{key}" if key else None),
        is_open_access=True if info.get("access") == "open" else None,
        pdf_url=f"https://arxiv.org/pdf/{arxiv}" if arxiv else None,
        publication_types=[info["type"]] if info.get("type") else [],
        sources=[NAME],
    )


def xml_record_to_paper(rec: ET.Element) -> Paper:
    key = rec.get("key", "")
    ees = [e.text or "" for e in rec.findall("ee")]
    venue = (rec.findtext("booktitle") or rec.findtext("journal") or rec.findtext("publisher") or "").strip() or None
    year = (rec.findtext("year") or "").strip()
    arxiv = _arxiv_from(key, ees)
    authors = [Author(name=re.sub(r"\s\d{4}$", "", "".join(a.itertext()).strip()), ids={"dblp": a.get("pid")} if a.get("pid") else {})
               for a in rec.findall("author")]
    return Paper(
        title=_clean_title("".join(rec.find("title").itertext()) if rec.find("title") is not None else ""),
        year=int(year) if year.isdigit() else None,
        venue=venue,
        venue_type="preprint" if key.startswith("journals/corr/") else XML_TYPE_MAP.get(rec.tag, "other"),
        authors=authors,
        doi=_doi_from(ees),
        arxiv_id=arxiv,
        dblp_key=key or None,
        url=f"https://dblp.org/rec/{key}" if key else None,
        pdf_url=f"https://arxiv.org/pdf/{arxiv}" if arxiv else None,
        publication_types=[rec.tag],
        sources=[NAME],
    )


def _venue_ok(p: Paper, venues: list[str] | None) -> bool:
    if not venues:
        return True
    v = (p.venue or "").lower() + " " + (p.dblp_key or "").lower()
    return any(x.lower() in v for x in venues)


def _year_ok(p: Paper, year_from: int | None, year_to: int | None) -> bool:
    if p.year is None:
        return not (year_from or year_to)
    return (not year_from or p.year >= year_from) and (not year_to or p.year <= year_to)


class Dblp:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def _get(self, path: str, params: dict[str, Any] | None = None, expect: str = "json") -> Any:
        last: SourceError | None = None
        for base in MIRRORS:
            try:
                return await self.http.request(NAME, "GET", f"{base}{path}", params=params, expect=expect)
            except SourceError as exc:
                if exc.status == 404:
                    raise
                last = exc
        assert last is not None
        raise last

    async def search(self, query: str, limit: int, offset: int = 0, year_from: int | None = None,
                     year_to: int | None = None, venues: list[str] | None = None,
                     exclude_preprints: bool = False) -> tuple[list[Paper], int | None]:
        filtered = bool(venues or year_from or year_to or exclude_preprints)
        q = query if not (venues and len(venues) == 1) else f"{query} {venues[0]}"
        data = await self._get("/search/publ/api", {
            "q": q, "format": "json", "h": min(1000, limit * 4 if filtered else limit), "f": offset, "c": 0,
        })
        hits = ((data.get("result") or {}).get("hits") or {})
        papers = [hit_to_paper(h.get("info") or {}) for h in _as_list(hits.get("hit"))]
        papers = [p for p in papers if _venue_ok(p, venues) and _year_ok(p, year_from, year_to)
                  and not (exclude_preprints and p.venue_type == "preprint")]
        total = hits.get("@total")
        return papers[:limit], int(total) if str(total or "").isdigit() else None

    async def get(self, pid: PaperId) -> Paper:
        if pid.kind != "dblp":
            raise SourceError(NAME, f"cannot look up {pid.kind} ids (DBLP resolves DBLP keys; search by title instead)")
        text = await self._get(f"/rec/{pid.value}.xml", expect="text")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise SourceError(NAME, f"invalid XML: {exc}") from exc
        rec = root[0] if len(root) else None
        if rec is None:
            raise SourceError(NAME, "not found", 404)
        return xml_record_to_paper(rec)

    async def search_authors(self, query: str, limit: int) -> list[AuthorRecord]:
        data = await self._get("/search/author/api", {"q": query, "format": "json", "h": max(1, min(limit, 100))})
        out = []
        for h in _as_list(((data.get("result") or {}).get("hits") or {}).get("hit")):
            info = h.get("info") or {}
            url = info.get("url", "")
            pid = url.split("/pid/", 1)[1] if "/pid/" in url else url
            notes = [n.get("text") for n in _as_list((info.get("notes") or {}).get("note"))
                     if isinstance(n, dict) and n.get("@type") == "affiliation" and n.get("text")]
            aliases = [a for a in _as_list((info.get("aliases") or {}).get("alias")) if isinstance(a, str)]
            out.append(AuthorRecord(name=info.get("author", ""), source=NAME, id=pid, affiliations=notes,
                                    url=url or None, aliases=aliases))
        return out

    async def author_papers(self, pid: str, limit: int, offset: int) -> tuple[list[Paper], int | None]:
        text = await self._get(f"/pid/{pid}.xml", expect="text")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise SourceError(NAME, f"invalid XML: {exc}") from exc
        recs = [r[0] for r in root.findall("r") if len(r)]
        return [xml_record_to_paper(r) for r in recs[offset:offset + limit]], len(recs)
