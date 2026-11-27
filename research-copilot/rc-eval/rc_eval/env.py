"""Evaluation environment: one research workspace per corpus (built once, reused across configs), the
model client with a per-run usage ledger, per-case cost accounting, and gold-locator resolution."""
from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from research_core.budget import UsageLedger
from research_core.evidence import evidence_from_cell, evidence_from_passage, locate_in_passage
from research_core.parse import import_pdf, parse_paper
from research_core.resilience import RCError
from research_core.schemas import Evidence, Passage, Table
from research_core.textutil import normalize
from research_core.workspace import Workspace

from .datasets import Locator, Paper, corpus_key


@dataclass
class Cost:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    ms: int = 0
    wall_ms: int = 0

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class EvalEnv:
    root: Path
    llm_factory: Callable[[UsageLedger], Any]
    ledger: UsageLedger = field(default_factory=lambda: UsageLedger(None))
    _llm: Any = None
    _ws: dict[str, Workspace] = field(default_factory=dict)

    @property
    def llm(self) -> Any:
        if self._llm is None:
            self._llm = self.llm_factory(self.ledger)
        return self._llm

    def llm_with(self, **kw: Any) -> Any:
        """A separate client (e.g. another retry guard) that reports to the same ledger."""
        from research_core.llm import LLM
        base = self.llm
        return LLM(base.roles, ledger=self.ledger, **kw) if type(base) is LLM else base

    @contextmanager
    def measure(self) -> Iterator[Cost]:
        start = len(self.ledger.read())
        t0 = time.time()
        cost = Cost()
        try:
            yield cost
        finally:
            for r in self.ledger.read()[start:]:
                cost.calls += 1
                cost.input_tokens += int(r.get("input_tokens") or 0)
                cost.output_tokens += int(r.get("output_tokens") or 0)
                cost.cached_tokens += int(r.get("cached_tokens") or 0)
                cost.ms += int(r.get("ms") or 0)
            cost.wall_ms = int((time.time() - t0) * 1000)

    def workspace(self, corpus: list[Paper], variant: str = "") -> tuple[Workspace, list[str]]:
        """Workspace holding the corpus (parsed); returns it and the paper ids in corpus order."""
        key = corpus_key(corpus) + ("-" + variant if variant else "")
        ws = self._ws.get(key)
        if ws is None:
            ws = Workspace(str(self.root / "ws" / key))
            if not ws.exists():
                ws.init()
            self._ws[key] = ws
        pids = (ws.read_json(".rc/eval_corpus.json", {}) or {}).get("pids")
        if not pids:
            pids = []
            for p in corpus:
                if not p.pdf:
                    raise RCError("input", "offline evaluation needs local PDFs (paper %s has no pdf)" % (p.id or p.title))
                src = import_pdf(ws, p.pdf, meta={"title": p.title} if p.title else None)
                parse_paper(ws, src.id)
                pids.append(src.id)
            if variant == "text-only":
                for pid in pids:
                    text_only(ws, pid)
            ws.write_json(".rc/eval_corpus.json", {"pids": pids})
        return ws, pids


def text_only(ws: Workspace, pid: str, size: int = 900) -> None:
    """S−mm ablation: plain page text in fixed-size chunks; no table, figure or formula objects."""
    pages = ws.read_jsonl("corpus/papers/%s/pages.jsonl" % pid)
    chunks: list[Passage] = []
    for i, pg in enumerate(pages, 1):
        text = pg.get("text", "")
        pos = 0
        while pos < len(text):
            piece = text[pos:pos + size]
            chunks.append(Passage(page=pg.get("page", i), section="", span=[pos, pos + len(piece)], text=piece))
            pos += size
    ws.replace_paper_objects(pid, "passage", chunks)
    for t in ("table", "figure", "formula"):
        ws.replace_paper_objects(pid, t, [])


def find_table(ws: Workspace, pid: str, caption: str, page: int = 0) -> Optional[Table]:
    for t in ws.query("table", pid=pid):
        if isinstance(t, Table) and (not caption or normalize(caption) in normalize(t.caption)) and (not page or t.page == page):
            return t
    return None


def cell_of(t: Table, row: str, col: str) -> Optional[tuple[int, int]]:
    r = next((i for i in range(t.n_rows) if row and normalize(row) in normalize(t.row_header(i))), None)
    c = next((j for j in range(t.n_cols) if col and any(normalize(col) in normalize(h) for h in t.col_header(j))), None)
    return (r, c) if r is not None and c is not None else None


def evidence_for(ws: Workspace, pids: list[str], loc: Locator) -> Optional[Evidence]:
    """Create (or reuse) the evidence a gold locator points to; None when the parse lost it."""
    pid = pids[loc.paper] if 0 <= loc.paper < len(pids) else ""
    if not pid:
        return None
    if loc.table_caption or (loc.row and loc.col):
        t = find_table(ws, pid, loc.table_caption, loc.page)
        rc = cell_of(t, loc.row, loc.col) if t is not None else None
        if t is None or rc is None:
            return None
        for e in ws.query("evidence", pid=pid):
            if isinstance(e, Evidence) and e.anchor.table == t.id and (e.anchor.row, e.anchor.col) == rc:
                return e
        try:
            return evidence_from_cell(ws, t.id, rc[0], rc[1], by={"stage": "eval"})
        except RCError:
            return None
    if loc.quote:
        for p in ws.query("passage", pid=pid):
            if isinstance(p, Passage) and (not loc.page or p.page == loc.page) and locate_in_passage(p, loc.quote) is not None:
                try:
                    return evidence_from_passage(ws, p.id, loc.quote, by={"stage": "eval"})
                except RCError:
                    return None
    return None
