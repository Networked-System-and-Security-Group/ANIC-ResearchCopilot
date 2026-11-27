"""Source-neutral paper / author records, identity keys and merging."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .ids import normalize_doi, normalize_title, strip_arxiv_version

SOURCES = ("openalex", "arxiv", "semantic_scholar", "dblp")


@dataclass
class Author:
    name: str
    ids: dict[str, str] = field(default_factory=dict)  # {"openalex": "A..", "semantic_scholar": "..", "dblp": "pid", "orcid": ".."}


@dataclass
class Paper:
    title: str = ""
    year: int | None = None
    publication_date: str | None = None
    venue: str | None = None
    venue_type: str | None = None  # journal | conference | preprint | book | other
    authors: list[Author] = field(default_factory=list)
    abstract: str | None = None
    tldr: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    s2_id: str | None = None
    s2_corpus_id: str | None = None
    dblp_key: str | None = None
    pmid: str | None = None
    url: str | None = None
    pdf_url: str | None = None
    is_open_access: bool | None = None
    citation_count: int | None = None
    influential_citation_count: int | None = None
    reference_count: int | None = None
    fields: list[str] = field(default_factory=list)
    arxiv_categories: list[str] = field(default_factory=list)
    publication_types: list[str] = field(default_factory=list)
    comment: str | None = None  # e.g. arXiv author comment ("Accepted at NeurIPS 2022")
    sources: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.doi:
            self.doi = normalize_doi(self.doi)
        if self.arxiv_id:
            self.arxiv_id = strip_arxiv_version(self.arxiv_id)

    # --- identity -------------------------------------------------------
    @property
    def id(self) -> str:
        if self.doi and not self.doi.startswith("10.48550/arxiv."):
            return f"doi:{self.doi}"
        if self.arxiv_id:
            return f"arxiv:{self.arxiv_id}"
        if self.doi:
            return f"doi:{self.doi}"
        if self.openalex_id:
            return f"openalex:{self.openalex_id}"
        if self.s2_id:
            return f"s2:{self.s2_id}"
        if self.dblp_key:
            return f"dblp:{self.dblp_key}"
        return f"title:{normalize_title(self.title)[:80]}"

    def match_keys(self) -> list[str]:
        keys = []
        if self.doi:
            keys.append(f"doi:{self.doi}")
        if self.arxiv_id:
            keys.append(f"arxiv:{self.arxiv_id}")
            keys.append(f"doi:10.48550/arxiv.{self.arxiv_id.lower()}")
        if self.openalex_id:
            keys.append(f"openalex:{self.openalex_id}")
        if self.s2_id:
            keys.append(f"s2:{self.s2_id}")
        if self.dblp_key:
            keys.append(f"dblp:{self.dblp_key}")
        t = normalize_title(self.title)
        if len(t) >= 20:  # short titles are too ambiguous to merge on
            keys.append(f"title:{t}")
        return keys

    # --- merge ----------------------------------------------------------
    def merge(self, other: "Paper") -> "Paper":
        """Fill gaps from `other`; keep the longest abstract and the max counts."""
        for name in ("title", "year", "publication_date", "venue", "venue_type", "tldr", "doi", "arxiv_id",
                     "openalex_id", "s2_id", "s2_corpus_id", "dblp_key", "pmid", "url", "pdf_url", "comment"):
            if not getattr(self, name) and getattr(other, name):
                setattr(self, name, getattr(other, name))
        # Prefer a peer-reviewed venue over a preprint label.
        if self.venue_type == "preprint" and other.venue_type in ("conference", "journal") and other.venue:
            self.venue, self.venue_type = other.venue, other.venue_type
        if other.abstract and len(other.abstract) > len(self.abstract or ""):
            self.abstract = other.abstract
        for name in ("citation_count", "influential_citation_count", "reference_count"):
            a, b = getattr(self, name), getattr(other, name)
            if b is not None and (a is None or b > a):
                setattr(self, name, b)
        if other.is_open_access:
            self.is_open_access = True
        elif self.is_open_access is None:
            self.is_open_access = other.is_open_access
        # Keep the longer author list (some sources truncate) and carry over per-source author ids.
        if len(other.authors) > len(self.authors):
            self.authors = _merge_authors(list(other.authors), self.authors)
        else:
            self.authors = _merge_authors(self.authors, other.authors)
        for name in ("fields", "arxiv_categories", "publication_types", "sources"):
            current = getattr(self, name)
            for item in getattr(other, name):
                if item not in current:
                    current.append(item)
        return self

    # --- output ---------------------------------------------------------
    def to_dict(self, abstract_chars: int | None = None, max_authors: int | None = 15) -> dict[str, Any]:
        d = asdict(self)
        d = {"id": self.id, **{k: v for k, v in d.items() if v not in (None, [], "")}}
        authors = d.get("authors", [])
        if max_authors is not None and len(authors) > max_authors:
            d["authors"] = authors[:max_authors] + [{"name": f"... (+{len(authors) - max_authors} more)", "ids": {}}]
        if abstract_chars is not None and d.get("abstract") and len(d["abstract"]) > abstract_chars:
            d["abstract"] = d["abstract"][:abstract_chars].rstrip() + " …"
        for a in d.get("authors", []):
            if not a.get("ids"):
                a.pop("ids", None)
        return d


def _merge_authors(base: list[Author], extra: list[Author]) -> list[Author]:
    by_name = {normalize_title(a.name): a for a in base}
    for a in extra:
        hit = by_name.get(normalize_title(a.name))
        if hit is not None:
            for k, v in a.ids.items():
                hit.ids.setdefault(k, v)
    return base


@dataclass
class AuthorRecord:
    name: str
    source: str
    id: str
    affiliations: list[str] = field(default_factory=list)
    works_count: int | None = None
    cited_by_count: int | None = None
    h_index: int | None = None
    orcid: str | None = None
    url: str | None = None
    aliases: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in (None, [], "")}


def dedupe(papers: list[Paper]) -> list[Paper]:
    """Merge records that share a DOI, arXiv id, source id or (long) normalized title. Order is kept."""
    out: list[Paper] = []
    index: dict[str, Paper] = {}
    for p in papers:
        target = next((index[k] for k in p.match_keys() if k in index), None)
        if target is None:
            out.append(p)
            target = p
        else:
            target.merge(p)
        for k in target.match_keys():
            index.setdefault(k, target)
    return out
