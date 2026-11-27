"""Citations between corpus papers (overall plan §3.4; implementation plan B7).

The parser keeps each paper's reference list (`corpus/papers/<pid>/references.jsonl`; for papers parsed
before that, the list is cut from `pages.jsonl` after the "References" heading). A reference entry is
matched to a corpus paper by DOI, arXiv id, or the paper's full normalized title appearing in the entry.
Citations found by the search APIs during snowballing (`refs of` / `cites of` in a candidate's
`found_by`) count too. Every citation becomes a `cites` link on the citing paper's Source (so it is in
the object graph and survives an index rebuild) and a row of `corpus/citations.jsonl` with how it was
matched and, for numbered reference lists, the entry number used to find the citing sentences."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Optional

from .schemas import Link, Source
from .textutil import clamp

CITATIONS = "corpus/citations.jsonl"
_REF_HEAD = re.compile(r"^\s*(references|bibliography|参考文献)\s*$", re.I | re.M)
_NUMBERED = re.compile(r"(?:^|\s)\[(\d{1,3})\]\s+")
_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s,;]+)", re.I)
_ARXIV = re.compile(r"(?:arxiv[:\s/]*(?:abs/)?)(\d{4}\.\d{4,5})", re.I)
_AUTHOR_START = re.compile(r"\n(?=[A-Z][A-Za-z'`\-]+,\s+(?:[A-Z]\.\s*)+|(?:[A-Z]\.\s*)+[A-Z][a-z]+[,\s])")
MIN_TITLE = 16


def norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = re.sub(r"-\s*\n\s*", "", t)            # hyphenation across lines
    return re.sub(r"[^0-9a-z一-鿿]+", " ", t).strip()


def _entry(text: str, n: Optional[int] = None) -> Optional[dict]:
    t = re.sub(r"\s+", " ", text).strip()
    if len(t) < 20:
        return None
    out: dict[str, Any] = {"text": clamp(t, 600)}
    if n is not None:
        out["n"] = n
    m = _DOI.search(t)
    if m:
        out["doi"] = m.group(1).rstrip(".").lower()
    m = _ARXIV.search(t)
    if m:
        out["arxiv"] = m.group(1)
    return out


def split_references(blocks: Iterable[str]) -> list[dict]:
    """Reference entries from the reference-section text blocks: numbered `[n]` lists are split at the
    numbers; otherwise at lines that start like an author list, else one entry per block."""
    blocks = [b for b in blocks if b and b.strip()]
    text = "\n".join(blocks)
    parts = _NUMBERED.split("\n" + text)
    out: list[dict] = []
    if len(parts) >= 3:
        for i in range(1, len(parts) - 1, 2):
            e = _entry(parts[i + 1], int(parts[i]))
            if e:
                out.append(e)
        return out
    for b in blocks:
        for piece in _AUTHOR_START.split(b):
            e = _entry(piece)
            if e:
                out.append(e)
    return out


def references_of(ws: Any, pid: str) -> list[dict]:
    rel = "corpus/papers/%s/references.jsonl" % pid
    if ws.path(rel).exists():
        return ws.read_jsonl(rel)
    pages = ws.read_jsonl("corpus/papers/%s/pages.jsonl" % pid)
    if not pages:
        return []
    full = "\n".join(str(p.get("text") or "") for p in pages)
    heads = list(_REF_HEAD.finditer(full))
    if not heads:
        return []
    refs = split_references(full[heads[-1].end():].split("\n\n") if "\n\n" in full[heads[-1].end():] else [full[heads[-1].end():]])
    ws.write_jsonl(rel, refs)
    return refs


def _ids(src: Source) -> dict[str, str]:
    return {k: str(v).lower() for k, v in (src.external_ids or {}).items() if v}


def match_entry(entry: dict, target: Source) -> str:
    """How a reference entry refers to `target` ("doi" / "arxiv" / "title"), or "" when it does not."""
    ids = _ids(target)
    if entry.get("doi") and ids.get("doi") and entry["doi"].rstrip(".") == ids["doi"].rstrip("."):
        return "doi"
    if entry.get("arxiv") and ids.get("arxiv") and ids["arxiv"].split("v")[0] == entry["arxiv"]:
        return "arxiv"
    t = norm(target.title)
    if len(t) >= MIN_TITLE and " %s " % t in " %s " % norm(entry.get("text", "")):
        return "title"
    return ""


def from_references(ws: Any, pid: str, targets: dict[str, Source]) -> list[dict]:
    out: dict[str, dict] = {}
    for e in references_of(ws, pid):
        for q, s in targets.items():
            if q == pid or q in out:
                continue
            how = match_entry(e, s)
            if how:
                out[q] = {"src": pid, "dst": q, "how": how, "n": e.get("n"), "ref": clamp(e.get("text", ""), 300)}
    return list(out.values())


def from_candidates(ws: Any, pids: set[str]) -> list[dict]:
    """Citations the search APIs reported while snowballing: `refs of K` (K cites the row) and
    `cites of K` (the row cites K), where both papers are in the corpus."""
    key2pid: dict[str, str] = {}
    for r in ws.read_jsonl("corpus/screening.jsonl"):
        if r.get("pid") and r.get("key"):
            key2pid[r["key"]] = r["pid"]
    for r in ws.read_jsonl("corpus/candidates.jsonl"):
        if r.get("pid") and r.get("key"):
            key2pid.setdefault(r["key"], r["pid"])
    out = []
    for r in ws.read_jsonl("corpus/candidates.jsonl"):
        me = key2pid.get(r.get("key", ""))
        if not me or me not in pids:
            continue
        for fb in r.get("found_by") or []:
            fb = str(fb)
            for label, mine_cites in (("refs of ", False), ("cites of ", True)):
                if fb.startswith(label):
                    other = key2pid.get(fb[len(label):].strip())
                    if other and other in pids and other != me:
                        a, b = (me, other) if mine_cites else (other, me)
                        out.append({"src": a, "dst": b, "how": "api", "n": None, "ref": ""})
    return out


def link_citations(ws: Any, pids: Iterable[str], by: Optional[dict] = None) -> list[dict]:
    """Match citations among `pids`, record them in `corpus/citations.jsonl` and as `cites` links."""
    pids = [p for p in dict.fromkeys(pids)]
    targets = {p: s for p in pids if isinstance((s := ws.get(p)), Source)}
    rows: dict[tuple[str, str], dict] = {}
    for p in targets:
        for r in from_references(ws, p, targets):
            rows[(r["src"], r["dst"])] = r
    for r in from_candidates(ws, set(targets)):
        rows.setdefault((r["src"], r["dst"]), r)
    old = {(r.get("src"), r.get("dst")): r for r in ws.read_jsonl(CITATIONS)}
    for k, r in old.items():           # keep citations of papers outside this call
        if k not in rows and (k[0] not in targets or k[1] not in targets):
            rows[k] = r
    ws.write_jsonl(CITATIONS, list(rows.values()))
    by_src: dict[str, set[str]] = {}
    for a, b in rows:
        by_src.setdefault(a, set()).add(b)
    changed = []
    for a, dsts in by_src.items():
        s = targets.get(a) or ws.get(a)
        if not isinstance(s, Source):
            continue
        have = {ln.dst for ln in s.links if ln.rel == "cites"}
        new = sorted(dsts - have)
        if new:
            s.links = list(s.links) + [Link(rel="cites", dst=d) for d in new]
            changed.append(s)
    if changed:
        ws.put_many(changed, by=by)
    return list(rows.values())


def citations(ws: Any) -> list[dict]:
    return ws.read_jsonl(CITATIONS)
