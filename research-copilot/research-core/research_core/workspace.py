"""Topic workspace (design v0.2 §4.1.1): directory layout, atomic file writes,
append-only JSONL object stores with revisions, ID allocation and the index.

Files are the source of truth. Every write goes through this module, is
validated against the object schema and lands atomically; the SQLite index is
updated as a cache and can be rebuilt from the files at any time.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from .index import Index
from .schemas import PREFIX, Provenance, RObject, model_for, now_iso, type_of_id

try:  # POSIX advisory locks; on other platforms only the in-process lock applies
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore

LAYOUT_DIRS = [
    "brief", "corpus/papers", "evidence", "reasoning", "analysis", "report", "ideas",
    "experiments", "chat", "handoffs", ".rc/runs", ".rc/cache",
]

# where each type lives; {pid} is the owning paper's id
STORE: dict[str, str] = {
    "source": "corpus/papers/{pid}/meta.json",
    "card": "corpus/papers/{pid}/card.json",
    "passage": "corpus/papers/{pid}/passages.jsonl",
    "table": "corpus/papers/{pid}/tables.jsonl",
    "figure": "corpus/papers/{pid}/figures.jsonl",
    "formula": "corpus/papers/{pid}/formulas.jsonl",
    "entity": "evidence/entities.jsonl",
    "evidence": "evidence/evidence.jsonl",
    "claim": "evidence/claims.jsonl",
    "requirement": "brief/requirements.jsonl",
    "chain": "reasoning/chains.jsonl",
    "conflict": "analysis/conflicts.jsonl",
    "gap": "analysis/gaps.jsonl",
    "idea": "ideas/ideas.jsonl",
    "hypothesis": "ideas/hypotheses.jsonl",
    "experiment": "experiments/specs.jsonl",
    "run": "experiments/runs.jsonl",
    "metric": "experiments/metrics.jsonl",
    "handoff": "handoffs/handoffs.jsonl",
    "qcard": "brief/qcards.jsonl",
    "relation": "analysis/relations.jsonl",
}
SINGLE_FILE_TYPES = {"source", "card"}

_PAPER_SCOPED = re.compile(r"^(PS|T|F|EQ|C)-(\d+)-")


class WorkspaceError(Exception):
    pass


def atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # a torn last line from a crash is skipped, not fatal
    return out


class Workspace:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self._tlock = threading.RLock()
        self._index: Optional[Index] = None

    # ── layout ────────────────────────────────────────────────────────────
    @property
    def rc_dir(self) -> Path:
        return self.root / ".rc"

    def path(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise WorkspaceError("path escapes workspace: %s" % rel)
        return p

    def exists(self) -> bool:
        return (self.root / "RC.md").exists() and self.rc_dir.is_dir()

    def init(self, topic: str = "", language: str = "zh") -> dict:
        self.root.mkdir(parents=True, exist_ok=True)
        for d in LAYOUT_DIRS:
            (self.root / d).mkdir(parents=True, exist_ok=True)
        rc_md = self.root / "RC.md"
        if not rc_md.exists():
            atomic_write(rc_md, "# %s\n\n课题工作区（ResearchCopilot）。\n\n- 语言：%s\n- 创建：%s\n\n## 课题偏好与规则\n\n（用户在检查点的修改会沉淀到 .rc/prefs.json）\n" % (topic or "未命名课题", language, now_iso()))
        prefs = self.rc_dir / "prefs.json"
        if not prefs.exists():
            atomic_write(prefs, json.dumps({"language": language, "rules": [], "excluded_sources": [], "terms": {}}, ensure_ascii=False, indent=2))
        self.index  # create db
        return self.status()

    @property
    def index(self) -> Index:
        if self._index is None:
            self.rc_dir.mkdir(parents=True, exist_ok=True)
            self._index = Index(self.rc_dir / "rc.db")
        return self._index

    def close(self) -> None:
        if self._index is not None:
            self._index.close()
            self._index = None

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """Re-entrant lock: thread lock plus a POSIX flock held by the outermost holder."""
        with self._tlock:
            depth = getattr(self, "_lock_depth", 0)
            fh = None
            if depth == 0:
                self.rc_dir.mkdir(parents=True, exist_ok=True)
                fh = open(self.rc_dir / "lock", "a+")
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            self._lock_depth = depth + 1
            try:
                yield
            finally:
                self._lock_depth = depth
                if fh is not None:
                    if fcntl is not None:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    fh.close()

    # ── generic files ─────────────────────────────────────────────────────
    def write_json(self, rel: str, data: Any) -> Path:
        p = self.path(rel)
        atomic_write(p, json.dumps(data, ensure_ascii=False, indent=2))
        return p

    def read_json(self, rel: str, default: Any = None) -> Any:
        p = self.path(rel)
        if not p.exists():
            return default
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return default

    def write_text(self, rel: str, text: str) -> Path:
        p = self.path(rel)
        atomic_write(p, text)
        return p

    def read_text(self, rel: str, default: str = "") -> str:
        p = self.path(rel)
        return p.read_text(encoding="utf-8") if p.exists() else default

    def append_jsonl(self, rel: str, records: Iterable[dict]) -> None:
        p = self.path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        with self.lock(), p.open("a", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def read_jsonl(self, rel: str) -> list[dict]:
        return read_jsonl(self.path(rel))

    def write_jsonl(self, rel: str, records: Iterable[dict]) -> None:
        atomic_write(self.path(rel), "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))

    # ── ids ───────────────────────────────────────────────────────────────
    def next_seq(self, key: str) -> int:
        """Next value of a named counter in `.rc/ids.json` (ids of records that are not ROG objects)."""
        with self.lock():
            counters = self.read_json(".rc/ids.json", {}) or {}
            n = int(counters.get(key, 0)) + 1
            counters[key] = n
            self.write_json(".rc/ids.json", counters)
        return n

    def new_id(self, type_name: str, pid: str = "") -> str:
        prefix = PREFIX[type_name]
        with self.lock():
            counters = self.read_json(".rc/ids.json", {}) or {}
            key = prefix if not (pid and prefix in ("PS", "T", "F", "EQ", "C")) else "%s:%s" % (prefix, pid)
            n = int(counters.get(key, 0)) + 1
            counters[key] = n
            self.write_json(".rc/ids.json", counters)
        if key != prefix:
            return "%s-%s-%d" % (prefix, pid.split("-", 1)[1], n)
        return "%s-%04d" % (prefix, n)

    # ── objects ───────────────────────────────────────────────────────────
    def _store_rel(self, type_name: str, pid: str = "") -> str:
        tmpl = STORE[type_name]
        if "{pid}" in tmpl:
            if not pid:
                raise WorkspaceError("%s needs pid" % type_name)
            tmpl = tmpl.replace("{pid}", pid)
        return tmpl

    @staticmethod
    def _pid_of(obj: RObject) -> str:
        if obj.type == "source":
            return obj.id
        return getattr(obj, "pid", "") or ""

    def put(self, obj: RObject, by: Optional[Provenance | dict] = None) -> RObject:
        return self.put_many([obj], by=by)[0]

    def put_many(self, objs: list[RObject], by: Optional[Provenance | dict] = None) -> list[RObject]:
        """Validate, assign ids/revisions/provenance and persist; returns stored objects."""
        if not objs:
            return []
        prov = Provenance.model_validate(by) if isinstance(by, dict) else by
        stored: list[RObject] = []
        with self.lock():
            for obj in objs:
                if not obj.type:
                    raise WorkspaceError("object without type")
                model = model_for(obj.type)
                obj = model.model_validate(obj.model_dump())
                if not obj.id:
                    obj.id = self.new_id(obj.type, getattr(obj, "pid", "") or "")
                    if obj.type == "source":
                        pass
                old = self.index.get_raw(obj.id)
                ts = now_iso()
                if old is not None:
                    obj.rev = int(old.get("rev", 1)) + 1
                    obj.created_at = old.get("created_at", obj.created_at)
                else:
                    obj.rev = max(1, obj.rev)
                obj.updated_at = ts
                if prov is not None:
                    obj.created_by = prov
                rel = self._store_rel(obj.type, self._pid_of(obj))
                rec = obj.model_dump(mode="json")
                if obj.type in SINGLE_FILE_TYPES:
                    self.write_json(rel, rec)
                else:
                    p = self.path(rel)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    with p.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        f.flush()
                        os.fsync(f.fileno())
                stored.append(obj)
            self.index.upsert_many(stored)
        return stored

    def replace_paper_objects(self, pid: str, type_name: str, objs: list[RObject], by: Optional[Provenance | dict] = None) -> list[RObject]:
        """Rewrite a per-paper store wholesale (used by the parser on re-parse)."""
        prov = Provenance.model_validate(by) if isinstance(by, dict) else by
        model = model_for(type_name)
        rel = self._store_rel(type_name, pid)
        with self.lock():
            for oid in self.index.ids(type_name, pid=pid):
                self.index.delete(oid)
            out = []
            for o in objs:
                o = model.model_validate(o.model_dump())
                o.pid = pid  # type: ignore[attr-defined]
                if not o.id:
                    o.id = self.new_id(type_name, pid)
                if prov is not None:
                    o.created_by = prov
                o.updated_at = now_iso()
                out.append(o)
            self.write_jsonl(rel, [o.model_dump(mode="json") for o in out])
            self.index.upsert_many(out)
        return out

    def get(self, oid: str) -> Optional[RObject]:
        raw = self.index.get_raw(oid)
        if raw is None:
            return None
        return model_for(raw.get("type") or type_of_id(oid)).model_validate(raw)

    def get_many(self, ids: Iterable[str]) -> list[RObject]:
        return [o for o in (self.get(i) for i in ids) if o is not None]

    def query(self, type_name: str, where: Optional[dict] = None, limit: int = 0, pid: str | None = None) -> list[RObject]:
        model = model_for(type_name)
        out = []
        for raw in self.index.iter_raw(type_name, pid=pid):
            if where and any(raw.get(k) != v for k, v in where.items()):
                continue
            out.append(model.model_validate(raw))
            if limit and len(out) >= limit:
                break
        return out

    def delete(self, oid: str) -> bool:
        """Tombstone an object (JSONL stores keep history; the index forgets it)."""
        obj = self.get(oid)
        if obj is None:
            return False
        with self.lock():
            if obj.type not in SINGLE_FILE_TYPES:
                rel = self._store_rel(obj.type, self._pid_of(obj))
                self.append_jsonl(rel, [{"id": oid, "type": obj.type, "_deleted": True, "updated_at": now_iso()}])
            self.index.delete(oid)
        return True

    # ── index maintenance ─────────────────────────────────────────────────
    def iter_files(self) -> Iterator[tuple[str, Path]]:
        for type_name, tmpl in STORE.items():
            if "{pid}" in tmpl:
                papers = self.root / "corpus/papers"
                if not papers.is_dir():
                    continue
                for d in sorted(papers.iterdir()):
                    p = self.root / tmpl.replace("{pid}", d.name)
                    if p.exists():
                        yield type_name, p
            else:
                p = self.root / tmpl
                if p.exists():
                    yield type_name, p

    def load_latest(self) -> dict[str, dict]:
        latest: dict[str, dict] = {}
        for type_name, p in self.iter_files():
            recs = [json.loads(p.read_text(encoding="utf-8"))] if type_name in SINGLE_FILE_TYPES else read_jsonl(p)
            for r in recs:
                oid = r.get("id")
                if not oid:
                    continue
                if r.get("_deleted"):
                    latest.pop(oid, None)
                    continue
                prev = latest.get(oid)
                if prev is None or int(r.get("rev", 1)) >= int(prev.get("rev", 1)):
                    r.setdefault("type", type_name)
                    latest[oid] = r
        return latest

    def rebuild_index(self) -> dict[str, int]:
        latest = self.load_latest()
        objs = [model_for(r["type"]).model_validate(r) for r in latest.values()]
        with self.lock():
            self.index.clear()
            self.index.upsert_many(objs)
        return self.index.counts()

    def compact(self) -> None:
        """Rewrite JSONL stores keeping only the latest revision of live objects."""
        latest = self.load_latest()
        by_file: dict[Path, list[dict]] = {}
        for r in latest.values():
            t = r["type"]
            if t in SINGLE_FILE_TYPES:
                continue
            pid = r.get("pid", "")
            by_file.setdefault(self.path(self._store_rel(t, pid)), []).append(r)
        with self.lock():
            for _, p in self.iter_files():
                if p.suffix == ".jsonl":
                    atomic_write(p, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sorted(by_file.get(p, []), key=lambda x: x["id"])))

    def status(self) -> dict:
        return {
            "root": str(self.root),
            "initialized": self.exists(),
            "topic": (self.read_text("RC.md").splitlines() or [""])[0].lstrip("# ").strip(),
            "counts": self.index.counts(),
            "runs": sorted(p.name for p in (self.rc_dir / "runs").iterdir()) if (self.rc_dir / "runs").is_dir() else [],
        }

    def prefs(self) -> dict:
        return self.read_json(".rc/prefs.json", {}) or {}

    def add_rule(self, rule: str, source: str = "checkpoint") -> dict:
        with self.lock():
            prefs = self.prefs()
            rules = prefs.setdefault("rules", [])
            if not any(r.get("text") == rule for r in rules):
                rules.append({"text": rule, "source": source, "at": now_iso()})
            self.write_json(".rc/prefs.json", prefs)
        return prefs


def pid_of_scoped_id(oid: str) -> str:
    m = _PAPER_SCOPED.match(oid)
    return "P-%s" % m.group(2) if m else ""
