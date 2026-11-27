#!/usr/bin/env python3
"""ResearchCopilot literature-search MCP server (stdio).

Sources: OpenAlex, arXiv, Semantic Scholar, DBLP. The calling agent chooses which
sources to use per task (see the `list_sources` tool and server instructions).
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Literal, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from papers_mcp.config import VERSION  # noqa: E402
from papers_mcp.service import PapersService  # noqa: E402

Source = Literal["openalex", "arxiv", "semantic_scholar", "dblp"]
GraphSource = Literal["openalex", "semantic_scholar"]
AuthorSource = Literal["openalex", "semantic_scholar", "dblp"]

INSTRUCTIONS = """Literature search over OpenAlex, arXiv, Semantic Scholar and DBLP.
Pick sources per task (call list_sources once if unsure):
- openalex: broad cross-discipline discovery, year/open-access filters, sort by citations, references/cited-by/related.
- arxiv: newest preprints, category filters (cs.DC, cs.LG, cs.OS...), free PDFs; rate-limited (1 call / 3 s), use sparingly.
- semantic_scholar: citing-sentence contexts and influential citations, TLDRs, recommendations, venue filter; may hit HTTP 429 without an API key.
- dblp: exact CS venue/year/author listings (e.g. all NSDI 2024 papers); no abstracts, so follow up with get_papers.
Workflow: search_papers (several phrasings, 2-3 fitting sources) -> get_papers for details of shortlisted ids ->
get_references / get_citations / get_related to snowball -> fetch_fulltext for papers to read in depth (saves
fulltext.md + meta.json under the workspace). Every result has an `id` (doi:/arxiv:/openalex:/s2:/dblp:) usable in
all tools. Per-source failures are reported in `per_source`/`errors` instead of failing the call; retry later or
switch source. Never invent bibliographic data: cite only what the tools returned."""

# Request URLs may carry api_key/mailto query parameters: keep HTTP client logs out of stderr.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

mcp = MCPServer("papers", instructions=INSTRUCTIONS, version=VERSION, log_level="WARNING")
_service: PapersService | None = None

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


def svc() -> PapersService:
    global _service
    if _service is None:
        _service = PapersService()
    return _service


@mcp.tool(annotations=READ_ONLY)
async def list_sources() -> dict[str, Any]:
    """Describe each source's strengths, coverage, limits and accepted id kinds, plus current configuration
    (API keys set or not, where fetch_fulltext writes). Use it to decide which sources fit the task."""
    return svc().describe_sources()


@mcp.tool(annotations=READ_ONLY)
async def search_papers(
    query: str,
    sources: Optional[list[Source]] = None,
    limit: int = 10,
    offset: int = 0,
    year_from: Optional[int] = None,
    year_to: Optional[int] = None,
    sort: Literal["relevance", "citations", "date"] = "relevance",
    open_access_only: bool = False,
    venues: Optional[list[str]] = None,
    arxiv_categories: Optional[list[str]] = None,
    fields_of_study: Optional[list[str]] = None,
    exclude_preprints: bool = False,
    merge: bool = True,
    abstract_chars: int = 500,
) -> dict[str, Any]:
    """Search papers in the chosen sources in parallel and merge duplicates (same DOI / arXiv id / title).

    Args:
        query: Keywords or a natural-language topic. For arXiv, field syntax (ti:, au:, abs:, cat:, AND/OR) is passed through.
        sources: Subset of openalex, arxiv, semantic_scholar, dblp. Default: all four.
        limit: Results per source (1-100).
        offset: Pagination offset per source; pass the returned next_offset to get the next page.
        year_from: Earliest publication year (inclusive).
        year_to: Latest publication year (inclusive).
        sort: relevance | citations (openalex only; others fall back to relevance) | date (openalex, arxiv).
        open_access_only: Keep only papers with a free full text (openalex, semantic_scholar).
        venues: Venue names or acronyms, e.g. ["OSDI", "SOSP"] (semantic_scholar filter; dblp substring match).
        arxiv_categories: arXiv categories, e.g. ["cs.DC", "cs.OS"] (arxiv only).
        fields_of_study: Semantic Scholar fields, e.g. ["Computer Science"].
        exclude_preprints: Drop records whose venue type is preprint (e.g. arXiv/CoRR entries).
        merge: Merge the same paper found in several sources into one record (default true).
        abstract_chars: Truncate abstracts to this many characters (0 = omit).
    """
    res = await svc().search(query, sources, limit, offset, year_from, year_to, sort, open_access_only, venues,
                             arxiv_categories, fields_of_study, exclude_preprints, merge, max(abstract_chars, 0))
    if abstract_chars <= 0:
        for r in res["results"]:
            r.pop("abstract", None)
    return res


@mcp.tool(annotations=READ_ONLY)
async def get_paper(id: str, sources: Optional[list[Source]] = None) -> dict[str, Any]:
    """Full metadata for one paper, merged across sources: abstract, TLDR, venue, authors (with per-source ids),
    all external ids, citation counts, open-access PDF link.

    Args:
        id: DOI, arXiv id, OpenAlex W-id, Semantic Scholar id, CorpusId:<n>, DBLP key, a URL from any of these sites,
            a prefixed id from another tool (doi:/arxiv:/openalex:/s2:/dblp:), or an exact title.
        sources: Sources to consult (default all four; each is used only if it can resolve a known id).
    """
    return await svc().get_paper(id, sources)


@mcp.tool(annotations=READ_ONLY)
async def get_papers(ids: list[str], sources: Optional[list[Source]] = None, abstract_chars: int = 800) -> dict[str, Any]:
    """Batch version of get_paper for up to 50 ids (e.g. to add abstracts to DBLP results or a shortlist).

    Args:
        ids: Paper ids in any format accepted by get_paper.
        sources: Sources to consult (default all four).
        abstract_chars: Truncate abstracts to this many characters.
    """
    return await svc().get_papers(ids, sources, abstract_chars)


@mcp.tool(annotations=READ_ONLY)
async def get_references(id: str, source: GraphSource = "openalex", limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """Backward snowballing: the papers this paper cites.

    Args:
        id: Paper id in any accepted format.
        source: openalex (complete reference lists, no key needed) or semantic_scholar (adds citing-sentence
            contexts, intents and influential flags).
        limit: Max references to return (1-200).
        offset: Pagination offset; use next_offset from the previous call.
    """
    return await svc().references(id, source, limit, offset)


@mcp.tool(annotations=READ_ONLY)
async def get_citations(
    id: str,
    source: GraphSource = "openalex",
    limit: int = 50,
    offset: int = 0,
    sort: Literal["citations", "date"] = "citations",
    year_from: Optional[int] = None,
    year_to: Optional[int] = None,
) -> dict[str, Any]:
    """Forward snowballing: papers that cite this paper.

    Args:
        id: Paper id in any accepted format.
        source: openalex (sortable by citations/date, year filter) or semantic_scholar (citing-sentence contexts,
            intents, influential flags; unsorted).
        limit: Max citing papers (1-200).
        offset: Pagination offset; use next_offset from the previous call.
        sort: openalex only: most-cited first (citations) or newest first (date).
        year_from: Only citing papers from this year on.
        year_to: Only citing papers up to this year.
    """
    return await svc().citations(id, source, limit, offset, sort, year_from, year_to)


@mcp.tool(annotations=READ_ONLY)
async def get_related(
    id: str,
    source: GraphSource = "semantic_scholar",
    limit: int = 20,
    pool: Literal["recent", "all-cs"] = "recent",
) -> dict[str, Any]:
    """Papers similar to this one (to widen a search beyond keyword matches).

    Args:
        id: Paper id in any accepted format.
        source: semantic_scholar (embedding-based recommendations) or openalex (related_works by shared concepts).
        limit: Max papers (1-100).
        pool: semantic_scholar only: recent papers or all computer-science papers.
    """
    return await svc().related(id, source, limit, pool)


@mcp.tool(annotations=READ_ONLY)
async def search_authors(name: str, sources: Optional[list[AuthorSource]] = None, limit: int = 5) -> dict[str, Any]:
    """Find authors and their ids (to disambiguate people before listing their papers).

    Args:
        name: Author name.
        sources: Subset of openalex, semantic_scholar, dblp (default all three).
        limit: Candidates per source (1-25).
    """
    return await svc().search_authors(name, sources, limit)


@mcp.tool(annotations=READ_ONLY)
async def get_author_papers(
    author_id: str,
    source: AuthorSource,
    limit: int = 50,
    offset: int = 0,
    sort: Literal["date", "citations"] = "date",
) -> dict[str, Any]:
    """List an author's papers.

    Args:
        author_id: Id from search_authors for the same source (OpenAlex A-id, Semantic Scholar authorId, DBLP pid).
        source: openalex | semantic_scholar | dblp (dblp gives the most complete CS list, newest first).
        limit: Max papers (1-200).
        offset: Pagination offset.
        sort: openalex only: newest first (date) or most-cited first (citations).
    """
    return await svc().author_papers(author_id, source, limit, offset, sort)


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True))
async def fetch_fulltext(id: str, out_dir: str = "papers", save_pdf: bool = True, max_pages: int = 60) -> dict[str, Any]:
    """Download the open-access PDF of a paper (arXiv, then publisher/repository OA copies), extract its text and save
    <out_dir>/<paper-id>/{fulltext.md, meta.json, paper.pdf}. Returns the directory, page/char counts, detected
    section headings and a short preview; read fulltext.md with your file tools. Paywalled papers return
    status=abstract_only with the abstract and landing page.

    Args:
        id: Paper id in any accepted format.
        out_dir: Directory relative to the workspace, e.g. "topic-x/corpus/papers". Must stay inside the workspace.
        save_pdf: Also keep the original PDF.
        max_pages: Extract at most this many pages (1-300).
    """
    return await svc().fetch_fulltext(id, out_dir, save_pdf, max_pages)


if __name__ == "__main__":
    mcp.run()
