"""Shared HTTP client: per-host politeness intervals, retries, response cache."""
from __future__ import annotations

import asyncio
import email.utils
import json
import os
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from .cache import DiskCache
from .config import Settings

RETRY_STATUS = {429, 500, 502, 503, 504}


class SourceError(Exception):
    """A source failed in a way the agent should see (status, rate limit, parse error)."""

    def __init__(self, source: str, message: str, status: int | None = None) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source
        self.status = status


@dataclass
class HostPolicy:
    min_interval_s: float
    max_retries: int = 3


def normalize_no_proxy() -> None:
    """Rewrite bracketed IPv6 entries ("[::1]") in NO_PROXY/no_proxy as bare literals.

    dsh appends `::1,[::1]` to NO_PROXY for its child processes whenever a proxy is
    configured; httpx treats "[::1]" as a hostname suffix and fails every client
    construction with `InvalidURL: Invalid port`. The bare form keeps the bypass.
    """
    for key in ("NO_PROXY", "no_proxy"):
        value = os.environ.get(key)
        if not value:
            continue
        entries: list[str] = []
        for entry in value.split(","):
            entry = entry.strip()
            if entry.startswith("[") and entry.endswith("]"):
                entry = entry[1:-1]
            if entry and entry not in entries:
                entries.append(entry)
        os.environ[key] = ",".join(entries)


class HttpClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        normalize_no_proxy()
        self.cache = DiskCache(settings.cache_dir, 0 if settings.fixture_dir else settings.cache_ttl_s)
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=settings.http_timeout_s,
            headers={"User-Agent": settings.user_agent},
            follow_redirects=True,
        )
        s2_interval = 0.15 if settings.s2_api_key else 1.1
        self.policies: dict[str, HostPolicy] = {
            "api.openalex.org": HostPolicy(0.12),
            "export.arxiv.org": HostPolicy(3.1),
            "arxiv.org": HostPolicy(1.0),
            "api.semanticscholar.org": HostPolicy(s2_interval, max_retries=4),
            "dblp.org": HostPolicy(1.0),
            "dblp.uni-trier.de": HostPolicy(1.0),
        }
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _wait_turn(self, host: str) -> None:
        policy = self.policies.get(host)
        if policy is None or self.settings.fixture_dir:
            return
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            wait = self._last.get(host, 0.0) + policy.min_interval_s - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last[host] = time.monotonic()

    @staticmethod
    def _retry_after(resp: httpx.Response, attempt: int) -> float:
        raw = resp.headers.get("retry-after")
        if raw:
            try:
                return min(float(raw), 30.0)
            except ValueError:
                parsed = email.utils.parsedate_to_datetime(raw)
                if parsed is not None:
                    return max(0.0, min(parsed.timestamp() - time.time(), 30.0))
        return min(2.0 * (2 ** attempt), 20.0)

    async def request(
        self,
        source: str,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        cache: bool = True,
        expect: str = "json",
    ) -> Any:
        """Return parsed JSON (expect='json') or text (expect='text')."""
        clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        full_url = f"{url}?{urlencode(clean, doseq=True)}" if clean else url
        cache_key = f"{method} {full_url} {json.dumps(json_body, sort_keys=True) if json_body is not None else ''}"
        if cache:
            hit = self.cache.get(cache_key)
            if hit is not None:
                return json.loads(hit) if expect == "json" else hit
        host = urlsplit(url).hostname or ""
        policy = self.policies.get(host, HostPolicy(0.0))
        last_error = ""
        for attempt in range(policy.max_retries + 1):
            await self._wait_turn(host)
            try:
                resp = await self._client.request(method, full_url, json=json_body, headers=headers)
            except httpx.TimeoutException:
                last_error = "timeout"
                await asyncio.sleep(min(2.0 * (attempt + 1), 6.0))
                continue
            except httpx.HTTPError as exc:
                last_error = f"network error: {type(exc).__name__}"
                if attempt >= 1:  # unreachable host / proxy refusal: one retry is enough
                    break
                await asyncio.sleep(2.0)
                continue
            if resp.status_code in RETRY_STATUS and attempt < policy.max_retries:
                await asyncio.sleep(self._retry_after(resp, attempt))
                last_error = f"HTTP {resp.status_code}"
                continue
            if resp.status_code == 404:
                raise SourceError(source, "not found", 404)
            if resp.status_code >= 400:
                hint = " (rate limited; set S2_API_KEY or retry later)" if resp.status_code == 429 and source == "semantic_scholar" else ""
                raise SourceError(source, f"HTTP {resp.status_code}{hint}: {resp.text[:200]}", resp.status_code)
            body = resp.text
            if expect == "json":
                try:
                    data = json.loads(body)
                except ValueError as exc:
                    # Some providers (DBLP) occasionally answer 200 with an HTML or truncated body;
                    # treat it as transient and retry before giving up.
                    last_error = f"invalid JSON: {exc}; body starts {body[:80]!r}"
                    await asyncio.sleep(min(2.0 * (attempt + 1), 6.0))
                    continue
            else:
                data = body
            if cache:
                self.cache.put(cache_key, body)
            return data
        raise SourceError(source, f"gave up after retries ({last_error})")

    async def download(self, url: str, max_bytes: int) -> tuple[bytes, str, str]:
        """Stream a file; returns (bytes, content_type, final_url). Raises SourceError when too large."""
        host = urlsplit(url).hostname or ""
        await self._wait_turn(host)
        try:
            async with self._client.stream("GET", url) as resp:
                if resp.status_code >= 400:
                    raise SourceError("download", f"HTTP {resp.status_code} for {url}", resp.status_code)
                chunks: list[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise SourceError("download", f"file exceeds {max_bytes // (1024 * 1024)} MB limit")
                    chunks.append(chunk)
                return b"".join(chunks), resp.headers.get("content-type", ""), str(resp.url)
        except httpx.HTTPError as exc:
            raise SourceError("download", f"network error: {type(exc).__name__}") from exc
