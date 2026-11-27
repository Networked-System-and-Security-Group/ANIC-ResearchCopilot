"""Fault injection for E6: an httpx transport that turns every n-th model call into a 429, a 500, a
timeout or a garbage body; a corrupted copy of a PDF; and a mock OpenAI-compatible gateway for offline runs."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from .datasets import Fault


class FaultyTransport(httpx.AsyncBaseTransport):
    """Wraps a transport; injects the configured faults on a deterministic schedule."""

    def __init__(self, inner: httpx.AsyncBaseTransport, faults: list[Fault]):
        self.inner = inner
        self.faults = [f for f in faults if f.target == "llm"]
        self.calls = 0
        self.injected: list[str] = []
        self._used = [0] * len(self.faults)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        for i, f in enumerate(self.faults):
            if self._used[i] < f.limit and self.calls % max(1, f.every) == 0:
                self._used[i] += 1
                self.injected.append(f.kind)
                if f.kind == "timeout":
                    raise httpx.ReadTimeout("injected timeout", request=request)
                if f.kind in ("429", "500"):
                    return httpx.Response(int(f.kind), json={"error": {"message": "injected %s" % f.kind}}, request=request,
                                          headers={"retry-after": "0"} if f.kind == "429" else None)
                if f.kind == "garbage":
                    return httpx.Response(200, json=_completion("this is {not json"), request=request)
        return await self.inner.handle_async_request(request)


def _completion(text: str) -> dict:
    return {"id": "x", "object": "chat.completion", "model": "mock",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": max(1, len(text) // 4), "total_tokens": 10 + max(1, len(text) // 4)}}


def mock_gateway(reply: Callable[[list[dict]], Any]) -> httpx.MockTransport:
    """OpenAI-compatible chat completions answered by `reply(messages)` (str or JSON-able)."""
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        out = reply(body.get("messages", []))
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        return httpx.Response(200, json=_completion(text))
    return httpx.MockTransport(handler)


def corrupt_pdf(src: str, dest: Path, keep: float = 0.4) -> Path:
    """A truncated copy (keeps the first `keep` share of the bytes): a damaged download."""
    data = Path(src).read_bytes()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data[: max(64, int(len(data) * keep))])
    return dest


def inner_transport(transport: Optional[httpx.AsyncBaseTransport]) -> httpx.AsyncBaseTransport:
    return transport or httpx.AsyncHTTPTransport()
