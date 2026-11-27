"""Offline transport for tests: serves recorded responses listed in <fixture_dir>/routes.json.

routes.json: [{"method": "GET", "host": "api.openalex.org", "path": "/works", "query_contains": ["search="],
               "file": "openalex_search.json", "status": 200, "content_type": "application/json"}, ...]
The first matching route wins; `path` matches exactly or as a prefix when it ends with '*'.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import unquote

import httpx


class FixtureTransport(httpx.AsyncBaseTransport):
    def __init__(self, fixture_dir: str | Path) -> None:
        self.dir = Path(fixture_dir)
        self.routes = json.loads((self.dir / "routes.json").read_text("utf-8"))
        self.calls: list[str] = []

    def _match(self, request: httpx.Request) -> dict | None:
        query = unquote(request.url.query.decode() if isinstance(request.url.query, bytes) else str(request.url.query))
        for route in self.routes:
            if route.get("method", "GET") != request.method:
                continue
            if route.get("host") and route["host"] != request.url.host:
                continue
            path = route.get("path", "")
            if path.endswith("*"):
                if not request.url.path.startswith(path[:-1]):
                    continue
            elif path and request.url.path != path:
                continue
            if not all(s in query for s in route.get("query_contains", [])):
                continue
            return route
        return None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url}")
        route = self._match(request)
        if route is None:
            return httpx.Response(404, json={"error": f"no fixture for {request.method} {request.url}"}, request=request)
        body = (self.dir / route["file"]).read_bytes() if route.get("file") else b""
        return httpx.Response(route.get("status", 200), content=body, request=request,
                              headers={"content-type": route.get("content_type", "application/json")})
