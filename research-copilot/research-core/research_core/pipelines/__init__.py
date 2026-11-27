"""Long pipelines run in the background of the rc-corpus server (design v0.2 §2.2
decision D-C). Each run writes `.rc/pipelines/<PL-id>.json` (status, progress)
and `<PL-id>.result.json`; the dsh plugin polls the status file and turns the
pipeline into a dsh job, so the agent is notified on completion without polling."""
from __future__ import annotations

import asyncio
import json
import os
import re
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from .. import trace as _trace
from ..resilience import INPUT, RCError, structured_error
from ..schemas import now_iso
from ..workspace import Workspace

PipelineFn = Callable[["PipelineContext", dict], Awaitable[dict]]

#: Identifies this server process; a running pipeline whose status file names another
#: instance whose process is gone was orphaned by a restart.
INSTANCE = "%d-%s" % (os.getpid(), uuid.uuid4().hex[:8])
PIPELINES: dict[str, tuple[PipelineFn, str]] = {}


def pipeline(kind: str, description: str) -> Callable[[PipelineFn], PipelineFn]:
    def deco(fn: PipelineFn) -> PipelineFn:
        PIPELINES[kind] = (fn, description)
        return fn
    return deco


@dataclass
class PipelineContext:
    ws: Workspace
    llm: Any
    pid: str
    kind: str
    run_id: str = ""
    stage: str = ""
    _cancel: asyncio.Event = field(default_factory=asyncio.Event)
    _progress: str = ""

    def progress(self, line: str) -> None:
        self._progress = line
        st = self.ws.read_json(".rc/pipelines/%s.json" % self.pid, {}) or {}
        st.update(progress=line, updated_at=now_iso())
        self.ws.write_json(".rc/pipelines/%s.json" % self.pid, st)

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set() or self.ws.path(".rc/pipelines/%s.cancel" % self.pid).exists()

    def check_cancel(self) -> None:
        if self.cancelled:
            raise asyncio.CancelledError()

    def by(self) -> dict:
        return {"mode": "", "run": self.run_id, "stage": self.stage or self.kind}


_STATUS_NAME = re.compile(r"PL-(\d+)\.json")


def last_pipeline_number(ws: Workspace) -> int:
    """Highest pipeline number in `.rc/pipelines` (only `PL-<n>.json` status files count, not
    `PL-<n>.result.json`, so numbers no longer skip after a pipeline with a result file)."""
    d = ws.path(".rc/pipelines")
    if not d.is_dir():
        return 0
    nums = [int(m.group(1)) for f in d.iterdir() if (m := _STATUS_NAME.fullmatch(f.name))]
    return max(nums, default=0)


class PipelineRunner:
    def __init__(self) -> None:
        self.tasks: dict[str, tuple[asyncio.Task, PipelineContext]] = {}

    def start(self, ws: Workspace, kind: str, args: Optional[dict], llm: Any, run_id: str = "", stage: str = "") -> dict:
        _load_builtin()
        if kind not in PIPELINES:
            raise RCError(INPUT, "unknown pipeline kind %s" % kind, field_name="kind", expected=", ".join(sorted(PIPELINES)))
        n = last_pipeline_number(ws)
        pid = "PL-%04d" % (n + 1)
        while ws.path(".rc/pipelines/%s.json" % pid).exists():
            n += 1
            pid = "PL-%04d" % (n + 1)
        ctx = PipelineContext(ws=ws, llm=llm, pid=pid, kind=kind, run_id=run_id, stage=stage)
        status = {"id": pid, "kind": kind, "args": args or {}, "status": "running", "progress": "", "run_id": run_id, "stage": stage,
                  "started_at": now_iso(), "status_file": str(ws.path(".rc/pipelines/%s.json" % pid)), "workspace": str(ws.root),
                  "instance": INSTANCE, "server_pid": os.getpid()}
        ws.write_json(".rc/pipelines/%s.json" % pid, status)
        fn = PIPELINES[kind][0]

        async def go() -> None:
            tr = _trace.Trace.for_run(ws.root, run_id) if run_id else _trace.Trace(ws.rc_dir / "pipelines" / ("%s.trace.jsonl" % pid), pid)
            final: dict[str, Any] = {}
            try:
                with _trace.use(tr, stage=stage or kind):
                    with tr.step("pipeline", kind, inputs=[]) as st:
                        res = await fn(ctx, args or {})
                        st.outputs = list(res.get("outputs", []))[:50] if isinstance(res, dict) else []
                ws.write_json(".rc/pipelines/%s.result.json" % pid, res)
                final = {"status": "done", "summary": (res or {}).get("summary", ""), "result_file": str(ws.path(".rc/pipelines/%s.result.json" % pid))}
                refresh_map(ws)
            except asyncio.CancelledError:
                final = {"status": "cancelled"}
            except Exception as exc:  # noqa: BLE001
                final = {"status": "failed", "error": structured_error(exc), "trace": traceback.format_exc()[-1500:]}
            st2 = ws.read_json(".rc/pipelines/%s.json" % pid, {}) or {}
            st2.update(final, ended_at=now_iso())
            ws.write_json(".rc/pipelines/%s.json" % pid, st2)
            try:
                from ..overview import refresh
                refresh(ws, force=True)
            except Exception:  # noqa: BLE001 - the overview must not affect the pipeline result
                pass

        task = asyncio.get_running_loop().create_task(go())
        self.tasks[pid] = (task, ctx)
        return status

    def status(self, ws: Workspace, pid: str) -> dict:
        st = ws.read_json(".rc/pipelines/%s.json" % pid)
        if st is None:
            raise RCError(INPUT, "unknown pipeline %s" % pid, field_name="pipeline_id")
        if self._orphaned(st):
            st = self._mark_interrupted(ws, pid, st)
        return st

    def _orphaned(self, st: dict) -> bool:
        """A running pipeline is orphaned when no task of this process runs it and the server process
        that started it is gone (a restart). Status files from before this field existed count as
        orphaned only when this process does not run them."""
        if st.get("status") != "running" or st.get("id") in self.tasks:
            return False
        if st.get("instance") == INSTANCE:
            return False
        spid = st.get("server_pid")
        if isinstance(spid, int) and spid != os.getpid() and _alive(spid):
            return False  # another live server process (e.g. a second session) owns it
        return True

    def _mark_interrupted(self, ws: Workspace, pid: str, st: dict) -> dict:
        st = dict(st)
        st.update(status="failed", interrupted=True, ended_at=now_iso(),
                  error={"error_class": "interrupted", "message": "服务重启或进程退出，流水线已中断；已保存的中间结果仍在工作区，可重新启动该阶段"})
        ws.write_json(".rc/pipelines/%s.json" % pid, st)
        return st

    def sweep(self, ws: Workspace) -> list[str]:
        """Mark every orphaned running pipeline of a workspace as interrupted; returns their ids."""
        d = ws.rc_dir / "pipelines"
        out: list[str] = []
        if not d.is_dir():
            return out
        for f in sorted(d.iterdir()):
            if _STATUS_NAME.fullmatch(f.name):
                st = ws.read_json(".rc/pipelines/%s" % f.name) or {}
                if self._orphaned(st):
                    self._mark_interrupted(ws, f.name[:-5], st)
                    out.append(f.name[:-5])
        return out

    def result(self, ws: Workspace, pid: str) -> dict:
        st = self.status(ws, pid)
        if st["status"] == "running":
            return {"status": "running", "progress": st.get("progress", "")}
        return {"status": st["status"], "result": ws.read_json(".rc/pipelines/%s.result.json" % pid), "error": st.get("error")}

    def cancel(self, ws: Workspace, pid: str) -> dict:
        self.status(ws, pid)
        ws.write_text(".rc/pipelines/%s.cancel" % pid, now_iso())
        t = self.tasks.get(pid)
        if t is not None:
            t[1]._cancel.set()
            t[0].cancel()
        return {"id": pid, "status": "cancelling"}

    async def wait(self, pid: str) -> None:
        t = self.tasks.get(pid)
        if t is not None:
            try:
                await t[0]
            except asyncio.CancelledError:
                pass


def refresh_map(ws: Workspace) -> None:
    """Rebuild `.rc/map.json` after a pipeline changed the workspace (best effort: never fails the pipeline)."""
    try:
        from ..research_map import build_map
        build_map(ws)
    except Exception:  # noqa: BLE001
        pass


def _load_builtin() -> None:
    from . import builtin  # noqa: F401  (registers kinds)
    try:  # mode pipelines register themselves when present
        from . import deep_research  # noqa: F401
    except ImportError:
        pass
    try:
        from . import idea  # noqa: F401
    except ImportError:
        pass
    try:
        from ..exp import pipelines as _exp  # noqa: F401
    except ImportError:
        pass


def describe() -> dict[str, str]:
    _load_builtin()
    return {k: d for k, (_, d) in sorted(PIPELINES.items())}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True
