"""Hybrid retrieval over the topic corpus (design v0.2 §4.1.3).

BM25 (SQLite FTS5 over pre-tokenized text, passages + table rows + captions +
formulas) fused with optional embeddings by reciprocal-rank fusion; queries are
expanded with entity aliases; graph expansion walks typed edges from seed
objects (same entity, same dataset, citations) to reach second-hop material.
"""
from __future__ import annotations

import asyncio
import json
import math
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .entities import EntityRegistry, norm_key
from .schemas import Table
from .textutil import normalize, tokenize
from .workspace import Workspace

CONTENT_TYPES = ["passage", "table", "figure", "formula"]
RRF_K = 60


@dataclass
class Hit:
    id: str
    type: str
    score: float
    pid: str = ""
    page: int = 0
    snippet: str = ""
    rows: list[int] = field(default_factory=list)   # matching table rows
    via: str = "bm25"

    def to_dict(self) -> dict:
        d = {"id": self.id, "type": self.type, "score": round(self.score, 4), "pid": self.pid, "page": self.page,
             "snippet": self.snippet, "via": self.via}
        if self.rows:
            d["rows"] = self.rows
        return d


#: Edge types graph expansion may follow: object-in-paper, entity edges, citations and typed paper relations.
GRAPH_RELS: tuple[str, ...] = ("in_paper", "uses_dataset", "reports_metric", "mentions", "about_method", "cites", "improves",
                               "compares_with", "extends", "refutes", "combines", "related_to")


def rrf(rankings: list[list[str]], k: int = RRF_K) -> dict[str, float]:
    out: dict[str, float] = {}
    for ranking in rankings:
        for r, oid in enumerate(ranking):
            out[oid] = out.get(oid, 0.0) + 1.0 / (k + r + 1)
    return out


class EmbeddingStore:
    def __init__(self, ws: Workspace):
        self.db = sqlite3.connect(str(ws.rc_dir / "cache" / "emb.sqlite"), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS emb(id TEXT PRIMARY KEY, sha TEXT, vec TEXT)")

    def get(self, ids: Iterable[str]) -> dict[str, list[float]]:
        ids = list(ids)
        out = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for oid, vec in self.db.execute("SELECT id, vec FROM emb WHERE id IN (%s)" % ",".join("?" * len(chunk)), chunk):
                out[oid] = json.loads(vec)
        return out

    def put(self, items: dict[str, tuple[str, list[float]]]) -> None:
        self.db.executemany("INSERT OR REPLACE INTO emb(id, sha, vec) VALUES(?,?,?)", [(k, sha, json.dumps(v)) for k, (sha, v) in items.items()])
        self.db.commit()

    def all(self) -> dict[str, list[float]]:
        return {oid: json.loads(v) for oid, v in self.db.execute("SELECT id, vec FROM emb")}


def _cos(a: list[float], b: list[float]) -> float:
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a)) or 1.0
    db = math.sqrt(sum(y * y for y in b)) or 1.0
    return num / (da * db)


class Retriever:
    def __init__(self, ws: Workspace, llm: Any = None):
        self.ws = ws
        self.llm = llm
        self.entities = EntityRegistry(ws)

    # ── query rewriting ───────────────────────────────────────────────────
    def expand_query(self, query: str) -> str:
        """Add aliases of entities named in the query (no domain word lists: aliases come from the corpus)."""
        nq = norm_key(query)
        extra: list[str] = []
        for e in self.ws.query("entity"):
            names = [e.canonical] + e.aliases
            if any(norm_key(n) and norm_key(n) in nq for n in names):
                extra += [n for n in names if norm_key(n) not in nq]
        return query if not extra else query + " " + " ".join(dict.fromkeys(extra))

    # ── search ────────────────────────────────────────────────────────────
    def bm25(self, query: str, k: int = 20, types: Optional[list[str]] = None, pids: Optional[list[str]] = None) -> list[tuple[str, float]]:
        return self.ws.index.search(query, k=k, types=types or CONTENT_TYPES, pids=pids)

    async def vector(self, query: str, k: int = 20, types: Optional[list[str]] = None, pids: Optional[list[str]] = None) -> list[tuple[str, float]]:
        if self.llm is None or "embed" not in getattr(self.llm, "roles", {}):
            return []
        store = EmbeddingStore(self.ws)
        await self.ensure_embeddings(store, types or CONTENT_TYPES, pids)
        qv = (await self.llm.embed([query]))[0]
        allowed = set()
        for t in types or CONTENT_TYPES:
            allowed.update(self.ws.index.ids(t))
        if pids:
            allowed = {i for i in allowed if (self.ws.index.get_raw(i) or {}).get("pid") in pids}
        scored = [(oid, _cos(qv, v)) for oid, v in store.all().items() if oid in allowed]
        return sorted(scored, key=lambda x: -x[1])[:k]

    async def ensure_embeddings(self, store: EmbeddingStore, types: list[str], pids: Optional[list[str]] = None, batch: int = 64) -> int:
        todo: list[tuple[str, str, str]] = []
        have = store.all()
        for t in types:
            for raw in self.ws.index.iter_raw(t):
                if pids and raw.get("pid") not in pids:
                    continue
                if raw["id"] in have:
                    continue
                obj = self.ws.get(raw["id"])
                text = obj.text_for_index()[:2000] if obj else ""
                if text.strip():
                    todo.append((raw["id"], str(raw.get("rev", 1)), text))
        for i in range(0, len(todo), batch):
            chunk = todo[i:i + batch]
            vecs = await self.llm.embed([c[2] for c in chunk])
            store.put({c[0]: (c[1], v) for c, v in zip(chunk, vecs)})
        return len(todo)

    def search(self, query: str, k: int = 10, types: Optional[list[str]] = None, pids: Optional[list[str]] = None,
               expand_aliases: bool = True, use_vectors: bool = True, graph_hops: int = 0) -> list[Hit]:
        q = self.expand_query(query) if expand_aliases else query
        rankings = [[oid for oid, _ in self.bm25(q, k=max(k * 3, 30), types=types, pids=pids)]]
        if use_vectors and self.llm is not None and "embed" in getattr(self.llm, "roles", {}):
            try:
                vec = _run(self.vector(query, k=max(k * 3, 30), types=types, pids=pids))
                rankings.append([oid for oid, _ in vec])
            except Exception:  # noqa: BLE001  - embeddings are optional; BM25 alone still answers
                pass
        fused = rrf(rankings)
        via = {oid: "bm25" for oid in rankings[0]}
        if graph_hops:
            seeds = sorted(fused, key=lambda x: -fused[x])[:k]
            for oid, d in self.graph_expand(seeds, hops=graph_hops).items():
                if oid not in fused and (not types or self.ws.index.get_raw(oid) and self.ws.index.get_raw(oid)["type"] in types):
                    fused[oid] = 0.5 / (RRF_K + 10 * d)
                    via[oid] = "graph"
        ordered = sorted(fused.items(), key=lambda x: -x[1])[:k]
        return [self._hit(oid, s, query, via.get(oid, "vector")) for oid, s in ordered]

    def _hit(self, oid: str, score: float, query: str, via: str) -> Hit:
        obj = self.ws.get(oid)
        if obj is None:
            return Hit(id=oid, type="", score=score, via=via)
        pid = getattr(obj, "pid", "") or (oid if obj.type == "source" else "")
        page = getattr(obj, "page", 0) or 0
        rows: list[int] = []
        if isinstance(obj, Table):
            rows = table_rows_matching(obj, query)
            grid = obj.grid()
            heads = " | ".join(grid[0]) if grid else ""
            body = [" | ".join(grid[r]) for r in rows[:3]] or [" | ".join(x) for x in grid[obj.header_rows:obj.header_rows + 2]]
            snippet = "%s\n%s\n%s" % (obj.caption, heads, "\n".join(body))
        else:
            snippet = best_window(obj.text_for_index(), query)
        return Hit(id=oid, type=obj.type, score=score, pid=pid, page=page, snippet=snippet.strip(), rows=rows, via=via)

    # ── graph ─────────────────────────────────────────────────────────────
    def graph_expand(self, seeds: list[str], hops: int = 2, fanout: int = 20,
                     rels: tuple[str, ...] = GRAPH_RELS) -> dict[str, int]:
        """Breadth-first walk over typed edges in both directions; returns object -> distance. Only edge
        types that exist in the graph are followed (`cites` and the relation edges appear once B7 / R5 ran)."""
        present = self.ws.index.rel_types()
        rels = tuple(r for r in rels if r in present)
        dist: dict[str, int] = {s: 0 for s in seeds}
        frontier = list(seeds)
        for d in range(1, hops + 1):
            nxt: list[str] = []
            for oid in frontier:
                neigh: list[str] = []
                for src, rel, dst in self.ws.index.edges_of(oid):
                    if rel in rels:
                        neigh.append(dst if src == oid else src)
                for n in neigh[:fanout]:
                    if n not in dist:
                        dist[n] = d
                        nxt.append(n)
            frontier = nxt
        for s in seeds:
            dist.pop(s, None)
        # content of reached papers/entities: add their tables and passages
        out: dict[str, int] = {}
        for oid, d in dist.items():
            raw = self.ws.index.get_raw(oid) or {}
            t = raw.get("type")
            if t in CONTENT_TYPES or t == "evidence":
                out[oid] = d
            elif t == "source":
                for cid in self.ws.index.ids("table", pid=oid)[:fanout]:
                    out.setdefault(cid, d + 1)
            elif t == "entity":
                for occ in raw.get("occurrences", [])[:fanout]:
                    out.setdefault(occ, d + 1)
        return out

    def papers_with_entity(self, entity_id: str, rel: str = "uses_dataset") -> list[str]:
        e = self.ws.get(entity_id)
        pids = set(self.ws.index.neighbors(entity_id, rel, direction="in"))
        if e is not None:
            for occ in getattr(e, "occurrences", []):
                raw = self.ws.index.get_raw(occ) or {}
                if raw.get("pid"):
                    pids.add(raw["pid"])
        return sorted(pids)


def table_rows_matching(t: Table, query: str) -> list[int]:
    qt = set(tokenize(query, drop_stop=True))
    scored = []
    for r, row in enumerate(t.grid()):
        if r < t.header_rows:
            continue
        rt = set(tokenize(" ".join(row)))
        s = len(qt & rt)
        if s:
            scored.append((s, r))
    return [r for _, r in sorted(scored, key=lambda x: (-x[0], x[1]))]


def best_window(text: str, query: str, width: int = 360) -> str:
    if len(text) <= width:
        return text
    qt = set(tokenize(query, drop_stop=True))
    nt = normalize(text)
    best, best_i = -1, 0
    step = max(40, width // 4)
    for i in range(0, max(1, len(text) - width), step):
        s = len(qt & set(tokenize(nt[i:i + width])))
        if s > best:
            best, best_i = s, i
    return ("…" if best_i else "") + text[best_i:best_i + width] + ("…" if best_i + width < len(text) else "")


def _run(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(1) as ex:
        return ex.submit(asyncio.run, coro).result()
