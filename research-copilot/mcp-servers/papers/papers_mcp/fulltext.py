"""Open-access PDF → text, saved into the agent's workspace (corpus/papers/<id>/)."""
from __future__ import annotations

import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .http import HttpClient, SourceError
from .models import Paper

_HEADING = re.compile(r"^(?:\d+(?:\.\d+){0,2}\.?|[IVX]+\.|[A-H]\.?)\s+[A-Z][A-Za-z0-9 ,:;&()\-–/]{2,80}$")
_HEADING_WORDS = re.compile(r"^(Abstract|Introduction|Related Work|Background|Method(s|ology)?|Experiments?|Evaluation|"
                            r"Results|Discussion|Conclusions?|References|Acknowledg(e)?ments|Appendix)\b", re.I)


def safe_dirname(paper_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", paper_id).strip("_")[:120] or "paper"


def resolve_out_dir(write_root: Path, out_dir: str, paper_id: str) -> Path:
    base = Path(out_dir).expanduser()
    target = (base if base.is_absolute() else write_root / base).resolve() / safe_dirname(paper_id)
    root = write_root.resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"out_dir must stay inside the workspace {root} (got {target})")
    return target


def pdf_candidates(p: Paper) -> list[str]:
    urls: list[str] = []
    if p.arxiv_id:
        urls.append(f"https://arxiv.org/pdf/{p.arxiv_id}")
    if p.pdf_url:
        urls.append(p.pdf_url.replace("http://arxiv.org", "https://arxiv.org"))
    seen: set[str] = set()
    return [u for u in urls if u and not (u in seen or seen.add(u))]


def extract_text(pdf_bytes: bytes, max_pages: int) -> tuple[str, int, int]:
    from pypdf import PdfReader  # imported lazily: only fetch_fulltext needs it

    reader = PdfReader(io.BytesIO(pdf_bytes))
    total = len(reader.pages)
    parts = []
    for i, page in enumerate(reader.pages[:max_pages]):
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # pypdf raises many types on malformed pages
            text = f"[page {i + 1}: extraction failed: {type(exc).__name__}]"
        text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)      # de-hyphenate line breaks
        text = re.sub(r"[ \t]+\n", "\n", text)
        parts.append(f"<!-- page {i + 1} -->\n{text.strip()}")
    return "\n\n".join(parts), total, min(total, max_pages)


def find_headings(text: str, limit: int = 40) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if 3 < len(line) < 90 and (_HEADING.match(line) or _HEADING_WORDS.match(line)) and line not in out:
            out.append(line)
        if len(out) >= limit:
            break
    return out


async def fetch_and_save(http: HttpClient, paper: Paper, write_root: Path, out_dir: str, *,
                         save_pdf: bool, max_pages: int, max_bytes: int) -> dict[str, Any]:
    target = resolve_out_dir(write_root, out_dir, paper.id)
    target.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = paper.to_dict(abstract_chars=None, max_authors=None)
    attempts: list[dict[str, str]] = []
    for url in pdf_candidates(paper):
        try:
            data, ctype, final_url = await http.download(url, max_bytes)
        except SourceError as exc:
            attempts.append({"url": url, "error": str(exc)})
            continue
        if not data.startswith(b"%PDF"):
            attempts.append({"url": url, "error": f"not a PDF (content-type {ctype or 'unknown'})"})
            continue
        try:
            text, pages, extracted = extract_text(data, max_pages)
        except Exception as exc:
            attempts.append({"url": url, "error": f"PDF parse failed: {type(exc).__name__}: {exc}"})
            continue
        files = ["meta.json", "fulltext.md"]
        if save_pdf:
            (target / "paper.pdf").write_bytes(data)
            files.append("paper.pdf")
        header = f"# {paper.title}\n\nSource: {final_url}\nPages extracted: {extracted}/{pages}\n\n"
        (target / "fulltext.md").write_text(header + text, "utf-8")
        chars = len(text)
        meta["fulltext"] = {
            "status": "ok", "source_url": final_url, "pages": pages, "pages_extracted": extracted, "chars": chars,
            "extractor": "pypdf", "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
        warning = "very little text extracted (scanned or image-only PDF?)" if chars < 200 * max(1, extracted) else None
        return {
            "id": paper.id, "title": paper.title, "status": "ok", "dir": str(target), "files": files,
            "source_url": final_url, "pages": pages, "pages_extracted": extracted, "chars": chars,
            "headings": find_headings(text), "preview": text[:1200], "warning": warning,
            "failed_attempts": attempts or None,
        }
    meta["fulltext"] = {"status": "abstract_only", "attempts": attempts,
                        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
    return {
        "id": paper.id, "title": paper.title, "status": "abstract_only", "dir": str(target), "files": ["meta.json"],
        "reason": "no open-access PDF could be retrieved" if attempts else "no open-access PDF location known",
        "landing_page": paper.url, "abstract": paper.abstract, "failed_attempts": attempts or None,
    }
