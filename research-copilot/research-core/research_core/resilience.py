"""Tool guard and self-healing (design v0.2 §4.6).

Errors are classified and handled per class instead of blind retries:

| class     | examples                              | strategy                                   |
|-----------|---------------------------------------|--------------------------------------------|
| transient | timeout, 429, 5xx, connection reset   | exponential backoff + jitter, alternate source, breaker |
| input     | bad parameters, unknown id            | program-side fix if possible, else structured error to the agent |
| schema    | truncated / invalid model JSON        | local repair → one re-ask → skip & record  |
| resource  | PDF parse failure, missing dependency | degradation chain                          |
| code      | experiment code raised                | bounded repair loop (experiment module)    |
| fatal     | auth failure, quota exhausted, denied | stop the branch, keep results, explain     |

Also: repeated-error interception (same tool + class + similar args twice in a row
blocks a third identical call) and per-source circuit breakers.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional, TypeVar

from . import trace as _trace

T = TypeVar("T")

TRANSIENT, INPUT, SCHEMA, RESOURCE, CODE, FATAL = "transient", "input", "schema", "resource", "code", "fatal"
CLASSES = (TRANSIENT, INPUT, SCHEMA, RESOURCE, CODE, FATAL)


class RCError(Exception):
    """Structured error carrying its class and repair hints for the agent."""

    def __init__(self, error_class: str, message: str, *, field_name: str = "", expected: str = "", example: str = "",
                 retry_after: float | None = None, source: str = ""):
        super().__init__(message)
        self.error_class = error_class if error_class in CLASSES else FATAL
        self.field_name, self.expected, self.example = field_name, expected, example
        self.retry_after, self.source = retry_after, source

    def to_dict(self) -> dict:
        d = {"error_class": self.error_class, "message": str(self)}
        for k, v in (("field", self.field_name), ("expected", self.expected), ("example", self.example), ("source", self.source)):
            if v:
                d[k] = v
        if self.retry_after is not None:
            d["retry_after"] = self.retry_after
        return d


class CircuitOpen(RCError):
    def __init__(self, key: str, until: float):
        super().__init__(TRANSIENT, "circuit open for %s; retry after %.0fs" % (key, max(0.0, until - time.time())),
                         retry_after=max(0.0, until - time.time()), source=key)


class RepeatedError(RCError):
    def __init__(self, tool: str, error_class: str):
        super().__init__(INPUT, "the same %s error from %s happened twice with similar arguments; change the approach instead of retrying" % (error_class, tool), source=tool)


def classify(exc: BaseException) -> str:
    if isinstance(exc, RCError):
        return exc.error_class
    name = type(exc).__name__
    try:
        import httpx
        if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)):
            return TRANSIENT
        if isinstance(exc, httpx.HTTPStatusError):
            code = exc.response.status_code
            if code == 429 or code >= 500:
                return TRANSIENT
            if code in (401, 403):
                return FATAL
            return INPUT
    except ImportError:  # pragma: no cover
        pass
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError)):
        return TRANSIENT
    if isinstance(exc, (json.JSONDecodeError,)) or name in ("ValidationError", "SchemaError"):
        return SCHEMA
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        return INPUT
    if isinstance(exc, (FileNotFoundError, PermissionError, ImportError, MemoryError, OSError)):
        return RESOURCE
    return FATAL


def structured_error(exc: BaseException) -> dict:
    if isinstance(exc, RCError):
        return exc.to_dict()
    return {"error_class": classify(exc), "message": "%s: %s" % (type(exc).__name__, exc)}


@dataclass
class RetryPolicy:
    attempts: dict[str, int] = field(default_factory=lambda: {TRANSIENT: 3, INPUT: 1, SCHEMA: 2, RESOURCE: 1, CODE: 1, FATAL: 1})
    base_delay: float = 0.5
    max_delay: float = 20.0
    jitter: float = 0.3

    def delay(self, attempt: int, retry_after: float | None = None) -> float:
        if retry_after:
            return min(self.max_delay, retry_after)
        d = min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))
        return d * (1 + random.uniform(-self.jitter, self.jitter))


class CircuitBreaker:
    """Opens after `threshold` consecutive transient failures; stays open `cooldown` seconds."""

    def __init__(self, threshold: int = 4, cooldown: float = 60.0):
        self.threshold, self.cooldown = threshold, cooldown
        self._fails: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        with self._lock:
            until = self._open_until.get(key, 0.0)
        if until > time.time():
            raise CircuitOpen(key, until)

    def is_open(self, key: str) -> bool:
        with self._lock:
            return self._open_until.get(key, 0.0) > time.time()

    def success(self, key: str) -> None:
        with self._lock:
            self._fails[key] = 0
            self._open_until.pop(key, None)

    def failure(self, key: str) -> bool:
        with self._lock:
            n = self._fails.get(key, 0) + 1
            self._fails[key] = n
            if n >= self.threshold:
                self._open_until[key] = time.time() + self.cooldown
                self._fails[key] = 0
                return True
        return False


def _fingerprint(args: Any) -> str:
    try:
        s = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    except TypeError:
        s = repr(args)
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


class RepeatGuard:
    """Blocks a third identical failing call (same tool, error class and argument fingerprint)."""

    def __init__(self, limit: int = 2):
        self.limit = limit
        self._last: dict[str, tuple[str, str, int]] = {}
        self._lock = threading.Lock()

    def check(self, tool: str, args: Any) -> None:
        fp = _fingerprint(args)
        with self._lock:
            last = self._last.get(tool)
        if last and last[1] == fp and last[2] >= self.limit:
            raise RepeatedError(tool, last[0])

    def failed(self, tool: str, args: Any, error_class: str) -> None:
        fp = _fingerprint(args)
        with self._lock:
            last = self._last.get(tool)
            n = last[2] + 1 if last and last[0] == error_class and last[1] == fp else 1
            self._last[tool] = (error_class, fp, n)

    def succeeded(self, tool: str) -> None:
        with self._lock:
            self._last.pop(tool, None)


class Guard:
    """Shared guard: retry policy + breakers + repeat guard, with trace records."""

    def __init__(self, policy: Optional[RetryPolicy] = None, breaker: Optional[CircuitBreaker] = None,
                 repeat: Optional[RepeatGuard] = None, sleep: Callable[[float], None] = time.sleep):
        self.policy = policy or RetryPolicy()
        self.breaker = breaker or CircuitBreaker()
        self.repeat = repeat or RepeatGuard()
        self._sleep = sleep
        self.stats = {"calls": 0, "failures": 0, "recovered": 0, "gave_up": 0}

    def call(self, fn: Callable[..., T], *args: Any, tool: str, source: str = "", fallbacks: Optional[list[tuple[str, Callable[..., T]]]] = None,
             fix_input: Optional[Callable[[BaseException, tuple, dict], Optional[tuple[tuple, dict]]]] = None, **kwargs: Any) -> T:
        """Run fn with classified retries. `fallbacks` = [(label, alt_fn)] tried in order when fn
        keeps failing with a transient/resource error (alternate source, degradation chain).
        `fix_input(exc, args, kwargs)` may return corrected (args, kwargs) for input errors."""
        self.stats["calls"] += 1
        self.repeat.check(tool, [args, kwargs])
        chain: list[tuple[str, Callable[..., T]]] = [("primary", fn)] + list(fallbacks or [])
        recovery: list[str] = []
        last_exc: Optional[BaseException] = None
        with _trace.maybe_step("tool", tool, meta_source=source) as st:
            for label, f in chain:
                key = source if label == "primary" else "%s:%s" % (source, label)
                attempt = 0
                while True:
                    attempt += 1
                    try:
                        if key:
                            self.breaker.check(key)
                        out = f(*args, **kwargs)
                        if key:
                            self.breaker.success(key)
                        self.repeat.succeeded(tool)
                        if recovery:
                            self.stats["recovered"] += 1
                            if st is not None:
                                st.recovery = recovery
                        return out
                    except BaseException as exc:  # noqa: BLE001
                        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                            raise
                        last_exc = exc
                        cls = classify(exc)
                        self.stats["failures"] += 1
                        if st is not None:
                            st.error_class = cls
                        if isinstance(exc, CircuitOpen):
                            break  # skip to the next fallback
                        if cls == TRANSIENT and key and self.breaker.failure(key):
                            recovery.append("breaker_open:%s" % key)
                            break
                        if cls == INPUT and fix_input is not None and attempt == 1:
                            fixed = fix_input(exc, args, kwargs)
                            if fixed is not None:
                                args, kwargs = fixed
                                recovery.append("input_fixed")
                                continue
                        if attempt < self.policy.attempts.get(cls, 1) and cls in (TRANSIENT, SCHEMA):
                            recovery.append("retry:%s" % cls)
                            self._sleep(self.policy.delay(attempt, getattr(exc, "retry_after", None)))
                            continue
                        break
                if label != chain[-1][0] and last_exc is not None and classify(last_exc) in (TRANSIENT, RESOURCE):
                    recovery.append("fallback:%s" % chain[chain.index((label, f)) + 1][0])
                    continue
                break
            self.stats["gave_up"] += 1
            assert last_exc is not None
            self.repeat.failed(tool, [args, kwargs], classify(last_exc))
            if st is not None:
                st.recovery = recovery
            raise last_exc

    async def acall(self, fn: Callable[..., Awaitable[T]], *args: Any, tool: str, source: str = "", **kwargs: Any) -> T:
        """Async variant (retries transient/schema errors with backoff; breaker per source)."""
        self.stats["calls"] += 1
        self.repeat.check(tool, [args, kwargs])
        attempt, recovery = 0, []
        while True:
            attempt += 1
            try:
                if source:
                    self.breaker.check(source)
                out = await fn(*args, **kwargs)
                if source:
                    self.breaker.success(source)
                self.repeat.succeeded(tool)
                if recovery:
                    self.stats["recovered"] += 1
                    tr = _trace.current()
                    if tr is not None:
                        tr.event("recovery", tool, recovery=recovery)
                return out
            except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
                raise
            except BaseException as exc:  # noqa: BLE001
                cls = classify(exc)
                self.stats["failures"] += 1
                if not isinstance(exc, CircuitOpen) and cls == TRANSIENT and source:
                    self.breaker.failure(source)
                if not isinstance(exc, CircuitOpen) and cls in (TRANSIENT, SCHEMA) and attempt < self.policy.attempts.get(cls, 1):
                    recovery.append("retry:%s" % cls)
                    await asyncio.sleep(self.policy.delay(attempt, getattr(exc, "retry_after", None)))
                    continue
                self.stats["gave_up"] += 1
                self.repeat.failed(tool, [args, kwargs], cls)
                raise


_default: Optional[Guard] = None


def default_guard() -> Guard:
    global _default
    if _default is None:
        _default = Guard()
    return _default
