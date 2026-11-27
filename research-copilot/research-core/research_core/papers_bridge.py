"""The papers MCP code used as a library (design v0.2 §3.4 “dual identity”): the
same source adapters serve the agent's ad-hoc searches (as an MCP server) and the
research-core pipelines (imported here), so there is one implementation."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any, Optional

from .parse import parse_paper
from .resilience import INPUT, RESOURCE, RCError
from .schemas import Source
from .workspace import Workspace

_svc: Any = None


def papers_dir() -> Path:
    env = os.environ.get("RC_PAPERS_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "mcp-servers" / "papers"


def service() -> Any:
    global _svc
    if _svc is None:
        d = papers_dir()
        if not (d / "papers_mcp").is_dir():
            raise RCError(RESOURCE, "papers library not found at %s (set RC_PAPERS_DIR)" % d)
        if str(d) not in sys.path:
            sys.path.insert(0, str(d))
        from papers_mcp.service import PapersService  # type: ignore
        _svc = PapersService()
    return _svc


def reset_service() -> None:
    global _svc
    _svc = None


def source_from_paper(p: Any) -> Source:
    ids = {k: v for k, v in (("doi", p.doi), ("arxiv", p.arxiv_id), ("openalex", p.openalex_id), ("s2", p.s2_id), ("dblp", p.dblp_key)) if v}
    return Source(title=p.title or "", authors=[a.name for a in (p.authors or []) if getattr(a, "name", "")], year=p.year,
                  venue=p.venue or "", abstract=p.abstract or "", oa_url=p.pdf_url or "", external_ids=ids, access="abstract_only",
                  versions=[{"comment": p.comment}] if p.comment else [])


def find_existing(ws: Workspace, src: Source) -> Optional[Source]:
    want = {(k, str(v).lower()) for k, v in src.external_ids.items() if k != "file"}
    for s in ws.query("source"):
        have = {(k, str(v).lower()) for k, v in s.external_ids.items()}
        if want & have:
            return s
    return None


async def import_external(ws: Workspace, raw_id: str, *, fetch_pdf: bool = True, parse: bool = True, by: Optional[dict] = None) -> dict:
    """Resolve an external id (doi:/arxiv:/openalex:/s2:/dblp: or a title), register the Source,
    fetch the open-access PDF into the workspace and parse it."""
    svc = service()
    paper, info = await svc.get_paper_obj(raw_id, ["openalex", "arxiv", "semantic_scholar"])
    if paper is None:
        raise RCError(INPUT, "paper not found: %s" % raw_id, field_name="id", example="arxiv:2205.14135")
    src = source_from_paper(paper)
    old = find_existing(ws, src)
    if old is not None:
        src = old
    else:
        src = ws.put(src, by=by)
    out: dict[str, Any] = {"pid": src.id, "title": src.title, "status": "registered", "access": src.access}
    if fetch_pdf and src.access != "fulltext":
        from papers_mcp.fulltext import fetch_and_save  # type: ignore
        res = await fetch_and_save(svc.http, paper, ws.root, ".rc/cache/fetch", save_pdf=True, max_pages=60,
                                   max_bytes=svc.settings.max_pdf_bytes)
        out["fetch"] = {k: res.get(k) for k in ("status", "reason", "source_url", "pages")}
        pdf = Path(res.get("dir", "")) / "paper.pdf"
        if res.get("status") == "ok" and pdf.exists():
            dest = ws.path("corpus/papers/%s/source.pdf" % src.id)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(pdf, dest)
            src.pdf_path = str(dest.relative_to(ws.root))
            src = ws.put(src, by=by)
            if parse:
                out["parse"] = parse_paper(ws, src.id, by=by)
                src = ws.get(src.id)
    out["access"] = src.access
    out["status"] = "fulltext" if src.access == "fulltext" else "abstract_only"
    return out


async def search(query: str, **kw: Any) -> dict:
    return await service().search(query, **kw)


async def references(raw_id: str, source: str = "openalex", limit: int = 50) -> dict:
    return await service().references(raw_id, source=source, limit=limit)


async def citations(raw_id: str, source: str = "openalex", limit: int = 50) -> dict:
    return await service().citations(raw_id, source=source, limit=limit)
