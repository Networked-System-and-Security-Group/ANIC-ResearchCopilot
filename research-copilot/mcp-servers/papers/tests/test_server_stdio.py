"""Spawn server.py over stdio (fixture mode) and call tools through a real MCP client."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.asyncio

EXPECTED_TOOLS = {"list_sources", "search_papers", "get_paper", "get_papers", "get_references", "get_citations",
                  "get_related", "search_authors", "get_author_papers", "fetch_fulltext"}


def _attr(obj, *names):
    for n in names:  # mcp 2.x uses snake_case attributes, 1.x camelCase
        if hasattr(obj, n):
            return getattr(obj, n)
    raise AttributeError(names)


def _payload(result) -> dict:
    sc = _attr(result, "structured_content", "structuredContent")
    if sc:
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    return json.loads(result.content[0].text)


async def test_stdio_roundtrip(tmp_path: Path) -> None:
    env = {**os.environ, "RC_PAPERS_FIXTURE_DIR": str(ROOT / "tests" / "fixtures"), "RC_PAPERS_CACHE_TTL_S": "0",
           "RC_PAPERS_WRITE_ROOT": str(tmp_path)}
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")], env=env, cwd=str(tmp_path))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            assert "OpenAlex" in (init.instructions or "")
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert names == EXPECTED_TOOLS
            search = next(t for t in tools.tools if t.name == "search_papers")
            assert _attr(search, "input_schema", "inputSchema")["properties"]["sources"]["anyOf"][0]["items"]["enum"] == [
                "openalex", "arxiv", "semantic_scholar", "dblp"]
            res = await session.call_tool("search_papers", {"query": "flash attention", "sources": ["openalex", "dblp"], "limit": 3})
            assert not _attr(res, "is_error", "isError"), res
            data = _payload(res)
            assert data["per_source"]["openalex"]["returned"] == 2
            res = await session.call_tool("fetch_fulltext", {"id": "arxiv:2205.14135", "out_dir": "corpus/papers"})
            data = _payload(res)
            assert data["status"] == "ok" and (tmp_path / "corpus/papers/arxiv_2205.14135/fulltext.md").exists()
            res = await session.call_tool("search_papers", {"query": "x", "sources": ["google"]})
            assert _attr(res, "is_error", "isError")
