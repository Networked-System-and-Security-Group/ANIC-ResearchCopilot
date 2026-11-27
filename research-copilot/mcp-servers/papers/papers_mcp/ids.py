"""Parse the many ways a paper can be identified into one typed identifier."""
from __future__ import annotations

import re
from dataclasses import dataclass

# New-style arXiv ids (2007+): 0704.0001 .. 2510.12345, optional version.
_ARXIV_NEW = re.compile(r"^(\d{4}\.\d{4,5})(v\d+)?$", re.I)
# Old-style: cs/0112017, math.GT/0309136
_ARXIV_OLD = re.compile(r"^([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?$", re.I)
_DOI = re.compile(r"^10\.\d{4,9}/\S+$")
_OPENALEX_WORK = re.compile(r"^W\d+$", re.I)
_OPENALEX_AUTHOR = re.compile(r"^A\d+$", re.I)
_S2_SHA = re.compile(r"^[0-9a-f]{40}$")
_DBLP_KEY = re.compile(r"^(conf|journals|books|series|phd|reference|tr|persons|homepages|ms)/\S+$")

KINDS = ("doi", "arxiv", "openalex", "s2", "s2_corpus", "dblp", "pmid", "title")


@dataclass(frozen=True)
class PaperId:
    kind: str  # one of KINDS
    value: str

    def label(self) -> str:
        return f"{self.kind}:{self.value}"


def normalize_doi(doi: str) -> str:
    doi = doi.strip()
    doi = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", doi, flags=re.I)
    doi = re.sub(r"^doi:\s*", "", doi, flags=re.I)
    return doi.lower()


def arxiv_from_doi(doi: str) -> str | None:
    m = re.match(r"^10\.48550/arxiv\.(.+)$", normalize_doi(doi), re.I)
    return strip_arxiv_version(m.group(1)) if m else None


def strip_arxiv_version(arxiv_id: str) -> str:
    return re.sub(r"v\d+$", "", arxiv_id.strip(), flags=re.I)


def parse_paper_id(raw: str) -> PaperId:
    """Accepts DOI / arXiv / OpenAlex / Semantic Scholar / DBLP ids, prefixed ids, or URLs.

    Anything unrecognized is treated as a title.
    """
    s = raw.strip()
    if not s:
        raise ValueError("empty paper id")
    low = s.lower()

    # Explicit prefixes.
    prefixes = {
        "doi:": "doi", "arxiv:": "arxiv", "openalex:": "openalex", "s2:": "s2",
        "corpusid:": "s2_corpus", "dblp:": "dblp", "pmid:": "pmid", "title:": "title",
    }
    for prefix, kind in prefixes.items():
        if low.startswith(prefix):
            value = s[len(prefix):].strip()
            if kind == "doi":
                value = normalize_doi(value)
                arx = arxiv_from_doi(value)
                return PaperId("doi", value) if arx is None else PaperId("arxiv", arx)
            if kind == "arxiv":
                value = strip_arxiv_version(value)
            if kind == "openalex":
                value = value.rsplit("/", 1)[-1].upper()
            return PaperId(kind, value)

    # URLs.
    m = re.match(r"^https?://(www\.)?(export\.)?arxiv\.org/(abs|pdf|html)/(.+?)(\.pdf)?/?$", s, re.I)
    if m:
        return PaperId("arxiv", strip_arxiv_version(m.group(4)))
    if re.match(r"^(https?://)?(dx\.)?doi\.org/", s, re.I):
        doi = normalize_doi(s)
        arx = arxiv_from_doi(doi)
        return PaperId("arxiv", arx) if arx else PaperId("doi", doi)
    m = re.match(r"^https?://(api\.)?openalex\.org/(works/)?(W\d+)", s, re.I)
    if m:
        return PaperId("openalex", m.group(3).upper())
    m = re.match(r"^https?://(www\.)?semanticscholar\.org/paper/(?:[^/]+/)?([0-9a-f]{40})", s, re.I)
    if m:
        return PaperId("s2", m.group(2).lower())
    m = re.match(r"^https?://dblp\.(org|uni-trier\.de)/rec/(.+?)(\.html|\.xml|\.bib)?$", s, re.I)
    if m:
        return PaperId("dblp", m.group(2))

    # Bare ids.
    if _DOI.match(s):
        doi = normalize_doi(s)
        arx = arxiv_from_doi(doi)
        return PaperId("arxiv", arx) if arx else PaperId("doi", doi)
    m = _ARXIV_NEW.match(s) or _ARXIV_OLD.match(s)
    if m:
        return PaperId("arxiv", m.group(1))
    if _OPENALEX_WORK.match(s):
        return PaperId("openalex", s.upper())
    if _S2_SHA.match(low):
        return PaperId("s2", low)
    if _DBLP_KEY.match(s):
        return PaperId("dblp", s)
    return PaperId("title", s)


def normalize_title(title: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (title or "").lower())


def is_openalex_author(raw: str) -> bool:
    return bool(_OPENALEX_AUTHOR.match(raw.rsplit("/", 1)[-1]))
