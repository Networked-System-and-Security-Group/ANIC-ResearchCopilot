"""Run trajectory (design v0.2 §4.8): Run → Stage → Step → object changes.

Each step records who did what with which inputs and outputs, tokens, time,
status and any error class / recovery action. Steps go to
`.rc/runs/<run>/trace.jsonl`; objects reference their step in `created_by.step`.
"""
from __future__ import annotations

import contextlib
import contextvars
import itertools
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Iterator, Optional

from .schemas import now_iso

_current: contextvars.ContextVar[Optional["Trace"]] = contextvars.ContextVar("rc_trace", default=None)
_current_stage: contextvars.ContextVar[str] = contextvars.ContextVar("rc_stage", default="")


class Step:
    def __init__(self, trace: "Trace", sid: str, kind: str, name: str, stage: str, inputs: list[str], meta: dict):
        self.trace, self.id, self.kind, self.name, self.stage = trace, sid, kind, name, stage
        self.inputs = list(inputs)
        self.outputs: list[str] = []
        self.meta = dict(meta)
        self.status = "ok"
        self.error_class = ""
        self.error = ""
        self.recovery: list[str] = []
        self.tokens = 0
        self.t0 = time.time()

    def record(self) -> dict:
        return {
            "step": self.id, "run": self.trace.run_id, "stage": self.stage, "kind": self.kind, "name": self.name,
            "inputs": self.inputs, "outputs": self.outputs, "status": self.status, "error_class": self.error_class,
            "error": self.error[:500], "recovery": self.recovery, "tokens": self.tokens,
            "ms": int((time.time() - self.t0) * 1000), "at": now_iso(), **({"meta": self.meta} if self.meta else {}),
        }


class Trace:
    """Append-only trajectory of one run. Thread-safe."""

    def __init__(self, path: Path | str | None, run_id: str = ""):
        self.path = Path(path) if path else None
        self.run_id = run_id
        self._lock = threading.Lock()
        self._seq = itertools.count(self._next_seq())
        self.memory: list[dict] = []   # used when path is None (tests, ad-hoc calls)

    @classmethod
    def for_run(cls, ws_root: Path | str, run_id: str) -> "Trace":
        return cls(Path(ws_root) / ".rc" / "runs" / run_id / "trace.jsonl", run_id)

    def _next_seq(self) -> int:
        if self.path and self.path.exists():
            with self.path.open(encoding="utf-8") as f:
                return sum(1 for _ in f) + 1
        return 1

    def _write(self, rec: dict) -> None:
        with self._lock:
            if self.path is None:
                self.memory.append(rec)
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())

    @contextlib.contextmanager
    def step(self, kind: str, name: str, inputs: Optional[list[str]] = None, stage: str = "", **meta: Any) -> Iterator[Step]:
        st = Step(self, "S-%04d" % next(self._seq), kind, name, stage or _current_stage.get(), inputs or [], meta)
        try:
            yield st
        except BaseException as exc:  # noqa: BLE001
            st.status = "error"
            st.error = "%s: %s" % (type(exc).__name__, exc)
            if not st.error_class:
                from .resilience import classify
                st.error_class = classify(exc)
            self._write(st.record())
            raise
        else:
            if st.recovery and st.status == "ok":
                st.status = "recovered"
            self._write(st.record())

    def event(self, kind: str, name: str, **fields: Any) -> dict:
        rec = {"step": "S-%04d" % next(self._seq), "run": self.run_id, "stage": _current_stage.get(), "kind": kind,
               "name": name, "at": now_iso(), **fields}
        self._write(rec)
        return rec

    def read(self) -> list[dict]:
        if self.path is None:
            return list(self.memory)
        if not self.path.exists():
            return []
        out = []
        with self.path.open(encoding="utf-8") as f:
            for line in f:
                with contextlib.suppress(ValueError):
                    out.append(json.loads(line))
        return out

    def summary(self) -> dict:
        recs = self.read()
        by_status: dict[str, int] = {}
        for r in recs:
            by_status[r.get("status", "event")] = by_status.get(r.get("status", "event"), 0) + 1
        fails = [r for r in recs if r.get("status") in ("error", "recovered")]
        recovered = sum(1 for r in fails if r.get("status") == "recovered")
        return {"steps": len(recs), "by_status": by_status, "tokens": sum(int(r.get("tokens") or 0) for r in recs),
                "failures": len(fails), "self_heal_rate": round(recovered / len(fails), 3) if fails else None}


def current() -> Optional[Trace]:
    return _current.get()


@contextlib.contextmanager
def use(trace: Optional[Trace], stage: str = "") -> Iterator[Optional[Trace]]:
    tok = _current.set(trace)
    tok2 = _current_stage.set(stage) if stage else None
    try:
        yield trace
    finally:
        _current.reset(tok)
        if tok2 is not None:
            _current_stage.reset(tok2)


@contextlib.contextmanager
def maybe_step(kind: str, name: str, inputs: Optional[list[str]] = None, **meta: Any) -> Iterator[Optional[Step]]:
    """Record a step if a trace is active, otherwise do nothing."""
    tr = current()
    if tr is None:
        yield None
        return
    with tr.step(kind, name, inputs, **meta) as st:
        yield st
