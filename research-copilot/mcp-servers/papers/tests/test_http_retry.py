"""An invalid JSON body (e.g. DBLP answering 200 with HTML) is retried before giving up."""
from __future__ import annotations

import httpx
import pytest

from papers_mcp.config import Settings
from papers_mcp.http import HttpClient, SourceError


def _client(tmp_path, bodies: list[str]) -> HttpClient:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        i = min(calls["n"], len(bodies) - 1)
        calls["n"] += 1
        return httpx.Response(200, text=bodies[i])

    s = Settings(cache_dir=tmp_path / "cache", cache_ttl_s=0)
    c = HttpClient(s, transport=httpx.MockTransport(handler))
    c._calls = calls  # type: ignore[attr-defined]
    for p in c.policies.values():
        p.min_interval_s = 0.0
    return c


async def test_invalid_json_then_valid(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("papers_mcp.http.asyncio.sleep", _no_sleep)
    c = _client(tmp_path, ["<html>busy</html>", '{"ok": 1}'])
    data = await c.request("dblp", "GET", "https://dblp.org/search/publ/api", params={"q": "x"}, cache=False)
    assert data == {"ok": 1} and c._calls["n"] == 2  # type: ignore[attr-defined]


async def test_invalid_json_gives_up(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("papers_mcp.http.asyncio.sleep", _no_sleep)
    c = _client(tmp_path, ["<html>busy</html>"])
    with pytest.raises(SourceError) as ei:
        await c.request("dblp", "GET", "https://dblp.org/search/publ/api", params={"q": "x"}, cache=False)
    assert "invalid JSON" in str(ei.value)


async def _no_sleep(_s: float) -> None:
    return None
