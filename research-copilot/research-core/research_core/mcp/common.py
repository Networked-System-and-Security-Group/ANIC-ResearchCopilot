"""Shared plumbing for the research-core MCP servers: workspace cache, structured
errors, per-workspace model client and usage ledger."""
from __future__ import annotations

import functools
import inspect
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable

from mcp.server.mcpserver.exceptions import ToolError

from ..budget import UsageLedger
from ..llm import LLM
from ..resilience import RCError, default_guard, structured_error
from ..workspace import Workspace

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_WS: dict[str, Workspace] = {}
_LLM: dict[str, LLM] = {}


#: Called once per workspace when this server process first opens it (e.g. to mark
#: pipelines orphaned by a restart as interrupted).
ON_OPEN: list = []


def ws_for(workspace: str) -> Workspace:
    root = workspace or os.environ.get("RC_WORKSPACE") or os.getcwd()
    p = Path(root).expanduser()
    if not p.is_absolute():
        raise RCError("input", "workspace must be an absolute path (pass your working directory)", field_name="workspace", example="/home/me/topic")
    key = str(p.resolve())
    w = _WS.get(key)
    if w is None:
        w = Workspace(key)
        if not w.exists():
            w.init()
        _WS[key] = w
        for hook in ON_OPEN:
            try:
                hook(w)
            except Exception:  # noqa: BLE001 - a hook must not block opening the workspace
                pass
    return w


def llm_for(ws: Workspace) -> LLM:
    key = str(ws.root)
    if key not in _LLM:
        _LLM[key] = LLM(ledger=UsageLedger(ws.rc_dir / "usage.jsonl"))
    return _LLM[key]


def safe(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Turn exceptions into structured tool errors (error class, message, repair hints)."""
    tool = fn.__name__

    def raise_structured(exc: BaseException) -> None:
        if isinstance(exc, ToolError):
            raise exc
        raise ToolError(json.dumps({"tool": tool, **structured_error(exc)}, ensure_ascii=False)) from exc

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def aw(*a: Any, **k: Any) -> Any:
            try:
                default_guard().repeat.check(tool, [a, k])
                out = await fn(*a, **k)
                default_guard().repeat.succeeded(tool)
                _after(a, k)
                return out
            except Exception as exc:  # noqa: BLE001
                from ..resilience import RepeatedError, classify
                if not isinstance(exc, RepeatedError):
                    default_guard().repeat.failed(tool, [a, k], classify(exc))
                raise_structured(exc)
        return aw

    @functools.wraps(fn)
    def w(*a: Any, **k: Any) -> Any:
        try:
            out = fn(*a, **k)
            _after(a, k)
            return out
        except Exception as exc:  # noqa: BLE001
            raise_structured(exc)
    return w


def _after(a: tuple, k: dict) -> None:
    """Refresh the topic overview of the workspace a successful call touched (throttled; never fails the call)."""
    workspace = k.get("workspace") if isinstance(k.get("workspace"), str) else (a[0] if a and isinstance(a[0], str) else "")
    if not workspace:
        return
    try:
        from ..overview import refresh
        refresh(ws_for(workspace))
    except Exception:  # noqa: BLE001
        pass
