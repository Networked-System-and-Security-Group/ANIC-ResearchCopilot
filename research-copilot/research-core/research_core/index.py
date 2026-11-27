"""SQLite index over the workspace (rebuildable cache; principle P7).

Tables: objects (latest revision of every object), edges (typed relations) and an
FTS5 table over pre-tokenized text so that BM25 works for English and Chinese.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Iterable, Iterator

from .schemas import RObject, type_of_id
from .textutil import fts_query, fts_text

SCHEMA = """
CREATE TABLE IF NOT EXISTS objects(
  id TEXT PRIMARY KEY, type TEXT NOT NULL, pid TEXT, rev INTEGER, updated_at TEXT, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS objects_type ON objects(type);
CREATE INDEX IF NOT EXISTS objects_pid ON objects(pid);
CREATE TABLE IF NOT EXISTS edges(src TEXT NOT NULL, rel TEXT NOT NULL, dst TEXT NOT NULL, owner TEXT NOT NULL, PRIMARY KEY(src, rel, dst, owner));
CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst, rel);
CREATE INDEX IF NOT EXISTS edges_owner ON edges(owner);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(body, oid UNINDEXED, otype UNINDEXED, pid UNINDEXED, tokenize='unicode61');
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def derive_edges(obj: RObject) -> list[tuple[str, str, str]]:
    d = obj.model_dump()
    oid = obj.id
    out: list[tuple[str, str, str]] = [(oid, ln["rel"], ln["dst"]) for ln in d.get("links") or []]
    pid = d.get("pid") or ""
    if pid and obj.type != "source":
        out.append((oid, "in_paper", pid))
    # D2: an experiment's conclusion strengthens / weakens / overturns this evidence or claim
    out += [(f["claim"], f["effect"], oid) for f in d.get("feedback") or [] if isinstance(f, dict) and f.get("claim") and f.get("effect")]
    t = obj.type
    if t == "claim":
        out += [(e, "supports", oid) for e in d.get("evidence") or []]
        out += [(oid, "reports", m) for m in d.get("metrics") or []]
    elif t == "chain":
        for h in d.get("hops") or []:
            out += [(e, "hop_of", oid) for e in h.get("evidence") or []]
    elif t == "conflict":
        pair = d.get("pair") or []
        if len(pair) == 2:
            out.append((pair[0], "conflicts_with", pair[1]))
    elif t == "entity":
        out += [(o, "mentions", oid) for o in d.get("occurrences") or []]
    elif t == "idea":
        out += [(oid, "addresses", g) for g in d.get("source_gaps") or []]
    elif t == "metric":
        if d.get("run"):
            out.append((d["run"], "produced", oid))
    elif t == "run":
        if d.get("experiment"):
            out.append((oid, "of_experiment", d["experiment"]))
    elif t == "experiment":
        out += [(oid, "tests", h) for h in d.get("hypotheses") or []]
    elif t == "handoff":
        out += [(oid, "handoff", r) for r in d.get("refs") or []]
    elif t == "gap":
        out += [(e, "supports", oid) for e in d.get("evidence") or []]
        out += [(r, "suggests", oid) for r in d.get("relations") or []]
    elif t == "relation":
        from .schemas import REL_EDGE
        if d.get("src") and d.get("dst"):
            out.append((d["src"], REL_EDGE.get(d.get("kind") or "related", "related_to"), d["dst"]))
            out.append((oid, "about", d["dst"]))
            out.append((oid, "in_paper", d["src"]))
        out += [(e, "supports", oid) for e in d.get("evidence") or []]
    elif t == "evidence":
        for n in d.get("numbers") or []:
            if pid and n.get("dataset"):
                out.append((pid, "uses_dataset", n["dataset"]))
            if pid and n.get("metric"):
                out.append((pid, "reports_metric", n["metric"]))
            if n.get("method"):
                out.append((oid, "about_method", n["method"]))
    return out


class Index:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ── writes ────────────────────────────────────────────────────────────
    def upsert(self, obj: RObject) -> None:
        self.upsert_many([obj])

    def upsert_many(self, objs: Iterable[RObject]) -> None:
        with self._lock:
            cur = self._db.cursor()
            cur.execute("BEGIN")
            try:
                for obj in objs:
                    d = obj.model_dump(mode="json")
                    pid = d.get("pid") or (obj.id if obj.type == "source" else "")
                    cur.execute("INSERT OR REPLACE INTO objects(id,type,pid,rev,updated_at,data) VALUES(?,?,?,?,?,?)",
                                (obj.id, obj.type, pid, obj.rev, obj.updated_at, json.dumps(d, ensure_ascii=False)))
                    cur.execute("DELETE FROM edges WHERE owner=?", (obj.id,))
                    for src, rel, dst in derive_edges(obj):
                        cur.execute("INSERT OR IGNORE INTO edges(src,rel,dst,owner) VALUES(?,?,?,?)", (src, rel, dst, obj.id))
                    cur.execute("DELETE FROM fts WHERE oid=?", (obj.id,))
                    body = obj.text_for_index()
                    if body.strip():
                        cur.execute("INSERT INTO fts(body,oid,otype,pid) VALUES(?,?,?,?)", (fts_text(body), obj.id, obj.type, pid))
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise

    def delete(self, oid: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM objects WHERE id=?", (oid,))
            self._db.execute("DELETE FROM edges WHERE owner=? OR src=? OR dst=?", (oid, oid, oid))
            self._db.execute("DELETE FROM fts WHERE oid=?", (oid,))

    def add_edge(self, src: str, rel: str, dst: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO edges(src,rel,dst,owner) VALUES(?,?,?,?)", (src, rel, dst, src))

    def clear(self) -> None:
        with self._lock:
            self._db.executescript("DELETE FROM objects; DELETE FROM edges; DELETE FROM fts; DELETE FROM meta;")

    # ── reads ─────────────────────────────────────────────────────────────
    def get_raw(self, oid: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM objects WHERE id=?", (oid,)).fetchone()
        return json.loads(row[0]) if row else None

    def ids(self, type_name: str | None = None, pid: str | None = None) -> list[str]:
        q, args = "SELECT id FROM objects WHERE 1=1", []
        if type_name:
            q += " AND type=?"
            args.append(type_name)
        if pid:
            q += " AND pid=?"
            args.append(pid)
        with self._lock:
            return [r[0] for r in self._db.execute(q + " ORDER BY id", args)]

    def iter_raw(self, type_name: str | None = None, pid: str | None = None) -> Iterator[dict]:
        q, args = "SELECT data FROM objects WHERE 1=1", []
        if type_name:
            q += " AND type=?"
            args.append(type_name)
        if pid:
            q += " AND pid=?"
            args.append(pid)
        with self._lock:
            rows = self._db.execute(q + " ORDER BY id", args).fetchall()
        for (data,) in rows:
            yield json.loads(data)

    def count(self, type_name: str | None = None) -> int:
        with self._lock:
            if type_name:
                return self._db.execute("SELECT COUNT(*) FROM objects WHERE type=?", (type_name,)).fetchone()[0]
            return self._db.execute("SELECT COUNT(*) FROM objects").fetchone()[0]

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {t: n for t, n in self._db.execute("SELECT type, COUNT(*) FROM objects GROUP BY type")}

    def neighbors(self, oid: str, rel: str | None = None, direction: str = "out") -> list[str]:
        col_from, col_to = ("src", "dst") if direction == "out" else ("dst", "src")
        q = "SELECT DISTINCT %s FROM edges WHERE %s=?" % (col_to, col_from)
        args: list = [oid]
        if rel:
            q += " AND rel=?"
            args.append(rel)
        with self._lock:
            return [r[0] for r in self._db.execute(q, args)]

    def rel_types(self) -> set[str]:
        """Edge types present in the graph (graph expansion follows only these)."""
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT DISTINCT rel FROM edges")}

    def edges_of(self, oid: str) -> list[tuple[str, str, str]]:
        with self._lock:
            return list(self._db.execute("SELECT DISTINCT src,rel,dst FROM edges WHERE src=? OR dst=?", (oid, oid)))

    def search(self, query: str, k: int = 20, types: list[str] | None = None, pids: list[str] | None = None) -> list[tuple[str, float]]:
        """BM25 search; returns (object id, score) with higher = better."""
        q = fts_query(query)
        if not q:
            return []
        sql = "SELECT oid, bm25(fts) AS s FROM fts WHERE fts MATCH ?"
        args: list = [q]
        if types:
            sql += " AND otype IN (%s)" % ",".join("?" * len(types))
            args += types
        if pids:
            sql += " AND pid IN (%s)" % ",".join("?" * len(pids))
            args += pids
        sql += " ORDER BY s LIMIT ?"
        args.append(int(k))
        with self._lock:
            try:
                rows = self._db.execute(sql, args).fetchall()
            except sqlite3.OperationalError:
                return []
        return [(oid, -float(s)) for oid, s in rows]

    def set_meta(self, k: str, v: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, v))

    def get_meta(self, k: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row[0] if row else None


def object_type(oid: str) -> str:
    return type_of_id(oid)
