import asyncio

import httpx
import pytest

from research_core import trace as tr
from research_core.resilience import (CircuitBreaker, Guard, RCError, RepeatedError, RetryPolicy, classify, structured_error,
                                      INPUT, RESOURCE, SCHEMA, TRANSIENT)


def _http_error(code):
    req = httpx.Request("GET", "https://x")
    return httpx.HTTPStatusError("e", request=req, response=httpx.Response(code, request=req))


def test_classify():
    assert classify(_http_error(429)) == TRANSIENT
    assert classify(_http_error(503)) == TRANSIENT
    assert classify(_http_error(401)) == "fatal"
    assert classify(_http_error(422)) == INPUT
    assert classify(httpx.ConnectTimeout("t")) == TRANSIENT
    assert classify(FileNotFoundError("x")) == RESOURCE
    assert structured_error(RCError(INPUT, "bad id", field_name="pid", example="P-0001"))["field"] == "pid"


def test_retry_then_success_and_trace(tmp_path):
    g = Guard(policy=RetryPolicy(base_delay=0), sleep=lambda s: None)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise _http_error(503)
        return "ok"

    t = tr.Trace(tmp_path / "trace.jsonl", "R-0001")
    with tr.use(t, stage="R2-retrieve"):
        assert g.call(flaky, tool="search", source="s2") == "ok"
    rec = t.read()[-1]
    assert rec["status"] == "recovered" and rec["recovery"] == ["retry:transient", "retry:transient"] and rec["stage"] == "R2-retrieve"
    assert t.summary()["self_heal_rate"] == 1.0


def test_fallback_source_and_breaker():
    g = Guard(policy=RetryPolicy(base_delay=0), breaker=CircuitBreaker(threshold=2, cooldown=60), sleep=lambda s: None)

    def down():
        raise _http_error(429)

    assert g.call(down, tool="search", source="s2", fallbacks=[("openalex", lambda: "from-openalex")]) == "from-openalex"
    assert g.breaker.is_open("s2")
    # breaker open: primary is skipped without calling it
    hits = {"n": 0}

    def counted():
        hits["n"] += 1
        return "x"

    assert g.call(counted, tool="search2", source="s2", fallbacks=[("openalex", lambda: "alt")]) == "alt"
    assert hits["n"] == 0


def test_input_fix_and_repeat_guard():
    g = Guard(sleep=lambda s: None)

    def get(pid):
        if not pid.startswith("P-"):
            raise RCError(INPUT, "unknown id", field_name="pid")
        return pid

    fixed = g.call(get, "7", tool="rc_get", fix_input=lambda e, a, k: (("P-%04d" % int(a[0]),), k))
    assert fixed == "P-0007"

    def bad(x):
        raise RCError(INPUT, "nope")

    for _ in range(2):
        with pytest.raises(RCError):
            g.call(bad, 1, tool="rc_x")
    with pytest.raises(RepeatedError):
        g.call(bad, 1, tool="rc_x")
    with pytest.raises(RCError):  # different arguments are allowed
        g.call(bad, 2, tool="rc_x")


def test_async_retry():
    g = Guard(policy=RetryPolicy(base_delay=0))
    n = {"i": 0}

    async def f():
        n["i"] += 1
        if n["i"] == 1:
            raise asyncio.TimeoutError()
        return 5

    assert asyncio.run(g.acall(f, tool="llm", source="gw")) == 5


def test_trace_error_step(tmp_path):
    t = tr.Trace(tmp_path / "t.jsonl", "R-1")
    with pytest.raises(ValueError):
        with t.step("tool", "x", inputs=["P-0001"]) as st:
            st.outputs.append("EV-1")
            raise ValueError("boom")
    r = t.read()[0]
    assert r["status"] == "error" and r["error_class"] == INPUT and r["inputs"] == ["P-0001"]
    t2 = tr.Trace(tmp_path / "t.jsonl", "R-1")
    with t2.step("llm", "screen") as st:
        st.tokens = 10
    assert t2.read()[-1]["step"] == "S-0002"
