"""Shared pieces of the Deep Research pipelines (design v0.2 §5.2): depth targets, the candidate
store, requirement access, lexical prefiltering, quote checks, and Source registration from search rows."""
from __future__ import annotations

import difflib
import math
import re
from typing import Any, Iterable, Optional

from ..resilience import INPUT, RCError
from ..schemas import Requirement, Source
from ..textutil import normalize, tokenize
from ..workspace import Workspace

# included papers per depth (design §5.2.2) and the matching search/screen scales
DEPTH = {
    "quick": {"include": 10, "per_query": 10, "rounds": 2, "snowball": 2, "screen_max": 40, "deep_read": 4, "cells_per_paper": 24, "audit": 6},
    "standard": {"include": 25, "per_query": 20, "rounds": 3, "snowball": 3, "screen_max": 100, "deep_read": 10, "cells_per_paper": 40, "audit": 12},
    "deep": {"include": 50, "per_query": 30, "rounds": 4, "snowball": 5, "screen_max": 200, "deep_read": 20, "cells_per_paper": 60, "audit": 20},
}
EXTRA_STOP = frozenset("based using via towards toward approach approaches method methods new study analysis "
                       "model models learning paper survey review results".split())


def depth_of(ctx: Any, args: dict) -> str:
    """Depth from the args, else the run's depth, else standard."""
    d = args.get("depth")
    if not d and getattr(ctx, "run_id", ""):
        from ..runtime import RunManager
        try:
            d = RunManager(ctx.ws).load(ctx.run_id).get("depth")
        except RCError:
            d = None
    return d if d in DEPTH else "standard"


def scale(ctx: Any, args: dict, key: str) -> int:
    return int(args.get(key) or DEPTH[depth_of(ctx, args)][key])


def requirements(ws: Workspace) -> list[Requirement]:
    """Recorded requirements; entries without text (e.g. left by a malformed update) are ignored."""
    return [r for r in ws.query("requirement") if isinstance(r, Requirement) and r.text.strip()]


def paper_requirements(ws: Workspace) -> list[Requirement]:
    """Requirements a single paper can be judged against (screening and the exclusion prefilter).
    Requirements with `applies_to="report"` (structure, format, process of the review) are left to the
    outline, writing and conformity stages; undecided ones count as paper-level until R3 decides them."""
    return [r for r in requirements(ws) if getattr(r, "applies_to", "") != "report"]


_REPORT_HINT = re.compile(
    r"报告|大纲|提纲|章节|格式|篇幅|字数|中文|英文|语言|确认|流水线|阶段图|阶段|检查点|交付|输出|引用(格式|方式|编号)|参考文献|原话|原子需求|召回探针|"
    r"\breport\b|\boutline\b|\bsections?\b|\bformat\b|\blanguage\b|\bdeliverable|\bpipeline|\bcheckpoint|\bconfirm", re.I)
_COUNT_HINT = re.compile(r"\d+\s*篇|\d+\s*(?:core |key )?papers\b", re.I)
_PAPER_HINT = re.compile(r"论文|文献|方法|模型|算法|系统|数据集|基准|实验|评测|场景|任务|\bpapers?\b|\bmethods?\b|\bdatasets?\b|\bbenchmarks?\b", re.I)


def scope_by_rule(req: Requirement) -> str:
    """Lexical fallback for `applies_to`: exclusions are paper-level; a requirement that talks about the
    report, its form or the workflow and not about papers or their content is report-level."""
    if req.kind == "exclude":
        return "paper"
    text = "%s %s" % (req.text, req.user_quote)
    if _COUNT_HINT.search(text):  # how many papers the review covers is about the review, not about one paper
        return "report"
    return "report" if _REPORT_HINT.search(text) and not _PAPER_HINT.search(text) else "paper"


# ── year window ───────────────────────────────────────────────────────────
def year_window(plan: Optional[dict], args: Optional[dict] = None) -> tuple[Optional[int], Optional[int]]:
    """(year_from, year_to) from the args, else from `brief/query_plan.json`; None where unbounded."""
    def num(v: Any) -> Optional[int]:
        try:
            return int(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None
    a, p = args or {}, plan or {}
    y0 = num(a.get("year_from")) if a.get("year_from") not in (None, "") else num(p.get("year_from"))
    y1 = num(a.get("year_to")) if a.get("year_to") not in (None, "") else num(p.get("year_to"))
    return y0, y1


def in_years(row: dict, y0: Optional[int], y1: Optional[int]) -> bool:
    """Whether a candidate's year lies in the window; an unknown year is kept."""
    try:
        y = int(row.get("year")) if row.get("year") not in (None, "") else None
    except (TypeError, ValueError):
        y = None
    if y is None:
        return True
    return (y0 is None or y >= y0) and (y1 is None or y <= y1)


def pinned(row: dict) -> bool:
    """Seeds and recall probes are kept whatever the filters say (rows from before the `seed` flag
    are recognized by their `found_by` entry)."""
    if row.get("seed") or row.get("probe"):
        return True
    fb = row.get("found_by")
    return isinstance(fb, list) and any(isinstance(f, str) and f.startswith("seed ") for f in fb)


def require_json(ws: Workspace, rel: str, hint: str) -> Any:
    data = ws.read_json(rel, None)
    if data is None:
        raise RCError(INPUT, "%s is missing" % rel, field_name=rel, example=hint)
    return data


# ── candidates ────────────────────────────────────────────────────────────
def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9一-鿿]+", "", (t or "").lower())


def keys_of(row: dict) -> list[str]:
    keys = []
    if row.get("doi"):
        keys.append("doi:" + str(row["doi"]).lower())
    if row.get("arxiv_id"):
        a = re.sub(r"v\d+$", "", str(row["arxiv_id"]).lower())
        keys += ["arxiv:" + a, "doi:10.48550/arxiv." + a]
    for k in ("openalex_id", "s2_id", "dblp_key"):
        if row.get(k):
            keys.append("%s:%s" % (k.split("_")[0], str(row[k]).lower()))
    t = norm_title(row.get("title", ""))
    if len(t) >= 24:
        keys.append("title:" + t)
    return keys


def title_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, norm_title(a), norm_title(b)).ratio()


_ID_FIELDS = {"doi": "doi", "arxiv": "arxiv_id", "openalex": "openalex_id", "s2": "s2_id", "dblp": "dblp_key"}


def normalize_row(row: dict) -> dict:
    """Bring a candidate row written by other tools up to the store's schema.

    The literature-search skill (and older runs) write `corpus/candidates.jsonl` by hand with
    `id, title, …, found_by` but without `key`, external-id fields, or list-valued `found_by`; rows like
    that used to crash R2 (`KeyError: 'key'`). Missing fields are filled in place and marked `imported`."""
    if row.get("key") and isinstance(row.get("found_by"), list):
        return row
    rid = str(row.get("id") or "")
    if ":" in rid:
        prefix, val = rid.split(":", 1)
        field = _ID_FIELDS.get(prefix.lower())
        if field and val and not row.get(field):
            row[field] = val
    fb = row.get("found_by")
    row["found_by"] = [str(x) for x in fb if x] if isinstance(fb, list) else ([str(fb)] if fb else ["imported"])
    authors = row.get("authors") or []
    row["authors"] = [a.get("name", "") if isinstance(a, dict) else str(a) for a in authors][:12] if isinstance(authors, list) else [str(authors)]
    row.setdefault("title", "")
    row.setdefault("round", 0)
    if not isinstance(row.get("sources"), list):
        row["sources"] = [row["sources"]] if row.get("sources") else []
    if not row.get("key"):
        keys = keys_of(row)
        row["key"] = keys[0] if keys else ("id:" + rid.lower() if rid else "title:" + norm_title(row.get("title", "")))
        row["imported"] = True
    return row


class CandidateStore:
    """`corpus/candidates.jsonl`: one row per distinct paper, merged across queries and sources.
    Rows written by other tools are normalized on load (see `normalize_row`)."""

    REL = "corpus/candidates.jsonl"

    def __init__(self, ws: Workspace):
        self.ws = ws
        self.rows: list[dict] = [normalize_row(r) for r in ws.read_jsonl(self.REL) if isinstance(r, dict)]
        self.index: dict[str, int] = {}
        for i, r in enumerate(self.rows):
            for k in keys_of(r):
                self.index.setdefault(k, i)

    def find(self, row: dict) -> Optional[dict]:
        for k in keys_of(row):
            if k in self.index:
                return self.rows[self.index[k]]
        return None

    def add(self, paper: dict, found_by: str, rnd: int) -> tuple[dict, bool]:
        """Merge a search row; returns (row, is_new)."""
        old = self.find(paper)
        if old is not None:
            if found_by not in old["found_by"]:
                old["found_by"].append(found_by)
            for k, v in paper.items():
                if v and not old.get(k):
                    old[k] = v
            for k in keys_of(old):
                self.index.setdefault(k, self.rows.index(old))
            return old, False
        row = {
            "key": (keys_of(paper) or ["title:" + norm_title(paper.get("title", ""))])[0],
            "id": paper.get("id") or "", "title": paper.get("title") or "", "year": paper.get("year"),
            "venue": paper.get("venue") or "", "venue_type": paper.get("venue_type") or "",
            "authors": [a.get("name", "") if isinstance(a, dict) else str(a) for a in paper.get("authors") or []][:12],
            "abstract": paper.get("abstract") or paper.get("tldr") or "", "doi": paper.get("doi") or "",
            "arxiv_id": paper.get("arxiv_id") or "", "openalex_id": paper.get("openalex_id") or "", "s2_id": paper.get("s2_id") or "",
            "citation_count": paper.get("citation_count"), "pdf_url": paper.get("pdf_url") or "",
            "sources": paper.get("sources") or [], "found_by": [found_by], "round": rnd,
        }
        self.rows.append(row)
        for k in keys_of(row):
            self.index.setdefault(k, len(self.rows) - 1)
        return row, True

    def save(self) -> None:
        self.ws.write_jsonl(self.REL, self.rows)

    def relevant(self) -> list[dict]:
        return [r for r in self.rows if r.get("prefilter", {}).get("pass")]


# ── lexical prefilter (no model) ──────────────────────────────────────────
def terms(text: str, generic: bool = False) -> set[str]:
    """Content terms of a text; `generic=True` keeps words like "survey" or "method" (for exclusions)."""
    return {t for t in tokenize(text, drop_stop=True) if len(t) > 2 and (generic or t not in EXTRA_STOP)}


class Prefilter:
    """A candidate passes when its title+abstract touch at least half of the facets (by query terms),
    no exclusion requirement appears in its title, and its year lies in the plan's window (unknown
    years pass). Seeds and recall probes always pass."""

    def __init__(self, facets: list[dict], reqs: Iterable[Requirement], year_from: Optional[int] = None, year_to: Optional[int] = None):
        self.facets = [(f.get("name", "facet%d" % i), terms(" ".join(f.get("queries", [])) + " " + " ".join(f.get("terms", []))))
                       for i, f in enumerate(facets)]
        self.exclude = [terms(r.text, generic=True) for r in reqs if r.kind == "exclude" and getattr(r, "applies_to", "paper") != "report"]
        self.need = max(1, math.ceil(len(self.facets) / 2)) if self.facets else 0
        self.y0, self.y1 = year_from, year_to

    def __call__(self, row: dict) -> dict:
        toks = terms((row.get("title") or "") + " " + (row.get("abstract") or ""))
        hit = [name for name, ts in self.facets if ts & toks]
        title_toks = terms(row.get("title") or "", generic=True)
        excluded = any(ex and len(ex & title_toks) >= max(1, len(ex) // 2) for ex in self.exclude)
        score = (len(hit) / len(self.facets)) if self.facets else 0.0
        years_ok = in_years(row, self.y0, self.y1)
        ok = bool(len(hit) >= self.need and not excluded and years_ok)
        out = {"pass": ok or pinned(row), "facets": hit, "score": round(score, 3), "excluded": excluded}
        if not years_ok:
            out["year_out"] = True
        return out


def mine_terms(rows: list[dict], known: set[str], k: int = 3) -> list[str]:
    """Frequent title terms of relevant candidates that no query used yet (query expansion)."""
    freq: dict[str, int] = {}
    for r in rows:
        for t in terms(r.get("title") or ""):
            if t not in known:
                freq[t] = freq.get(t, 0) + 1
    return [t for t, n in sorted(freq.items(), key=lambda x: (-x[1], x[0])) if n >= 2][:k]


# ── quotes ────────────────────────────────────────────────────────────────
def quote_in(quote: str, *texts: str, min_len: int = 8) -> bool:
    q = normalize(quote or "")
    if len(q) < min_len:
        return False
    return any(q in normalize(t or "") for t in texts)


# ── sources from candidate rows ───────────────────────────────────────────
def source_from_row(row: dict) -> Source:
    ids = {k: str(row[f]) for k, f in (("doi", "doi"), ("arxiv", "arxiv_id"), ("openalex", "openalex_id"), ("s2", "s2_id")) if row.get(f)}
    return Source(title=row.get("title", ""), authors=list(row.get("authors") or []), year=row.get("year"), venue=row.get("venue", ""),
                  abstract=row.get("abstract", ""), oa_url=row.get("pdf_url", ""), external_ids=ids, access="abstract_only")


def register_source(ws: Workspace, row: dict, by: Optional[dict] = None) -> Source:
    """Find or create the Source of a candidate row (by external ids, then exact normalized title)."""
    src = source_from_row(row)
    want = {(k, v.lower()) for k, v in src.external_ids.items()}
    t = norm_title(src.title)
    for s in ws.query("source"):
        have = {(k, str(v).lower()) for k, v in s.external_ids.items()}
        if (want & have) or (t and len(t) >= 24 and norm_title(s.title) == t):
            return s  # type: ignore[return-value]
    return ws.put(src, by=by)  # type: ignore[return-value]


def external_id(src: Source) -> str:
    for k in ("doi", "arxiv", "openalex", "s2"):
        v = src.external_ids.get(k)
        if v:
            return "%s:%s" % (k, v)
    return ""


def included(ws: Workspace) -> list[dict]:
    return [r for r in ws.read_jsonl("corpus/screening.jsonl") if r.get("decision") == "include" and r.get("pid")]
