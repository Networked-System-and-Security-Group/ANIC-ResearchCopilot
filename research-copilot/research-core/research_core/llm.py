"""Model access for research-core (design v0.2 §2.2 decision D-A, §4.7.3).

Batch calls (screening, extraction, per-hop answers, entailment, conflict judging)
go straight to the user's OpenAI-compatible gateway from here, with role routing,
JSON validation and repair, bounded concurrency, classified retries, parameter
degradation for picky gateways, a streaming output cap and a usage ledger.

Environment (same names as start-web.sh):
  RC_LLM_BASE_URL, RC_LLM_API_KEY, RC_LLM_MODELS (first is the default model)
  RC_MODEL_<ROLE>=<model> or <provider>/<model>      role override
  RC_MODEL_<ROLE>_BASE_URL / RC_MODEL_<ROLE>_API_KEY  per-role gateway (optional)
  RC_LLM_CONCURRENCY (default 6), RC_LLM_TIMEOUT (s, default 180), RC_LLM_STREAM (0/1)
  RC_LLM_THINKING_PARAM  none | reasoning_effort | enable_thinking   (default none)
  RC_EMBED_MODEL / RC_EMBED_BASE_URL                  optional embeddings
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Type, TypeVar, Union

import httpx
from pydantic import BaseModel, ValidationError

from . import trace as _trace
from .budget import Budget, UsageLedger
from .resilience import SCHEMA, Guard, RCError, RetryPolicy
from .textutil import extract_json

M = TypeVar("M", bound=BaseModel)
ROLES = ("planner", "worker", "writer", "critic", "coder", "embed")
THINKING = {"planner": "high", "worker": "off", "writer": "low", "critic": "high", "coder": "medium"}


@dataclass
class RoleConfig:
    model: str
    base_url: str
    api_key: str = ""
    thinking: str = "off"


@dataclass
class LLMResult:
    text: str
    model: str
    finish_reason: Optional[str] = None
    usage: dict[str, int] = field(default_factory=dict)
    ms: int = 0


def load_roles(env: Optional[dict[str, str]] = None) -> dict[str, RoleConfig]:
    env = dict(os.environ if env is None else env)
    base = env.get("RC_LLM_BASE_URL", "").rstrip("/")
    key = env.get("RC_LLM_API_KEY", "")
    models = [m.strip() for m in (env.get("RC_LLM_MODELS") or env.get("RC_LLM_MODEL") or "").split(",") if m.strip()]
    default = models[0] if models else ""
    out: dict[str, RoleConfig] = {}
    for role in ROLES:
        spec = env.get("RC_MODEL_%s" % role.upper(), "")
        model = spec.split("/", 1)[1] if "/" in spec and not env.get("RC_MODEL_KEEP_PREFIX") else spec
        if role == "embed":
            model = env.get("RC_EMBED_MODEL", "") or model
            rb = (env.get("RC_EMBED_BASE_URL") or env.get("RC_MODEL_EMBED_BASE_URL") or base).rstrip("/")
        else:
            rb = (env.get("RC_MODEL_%s_BASE_URL" % role.upper()) or base).rstrip("/")
        if role != "embed":
            model = model or default
        if not model or not rb:
            continue
        out[role] = RoleConfig(model=model, base_url=rb, api_key=env.get("RC_MODEL_%s_API_KEY" % role.upper(), key),
                               thinking=THINKING.get(role, "off"))
    return out


class LLM:
    def __init__(self, roles: Optional[dict[str, RoleConfig]] = None, *, ledger: Optional[UsageLedger] = None,
                 budget: Optional[Budget] = None, concurrency: Optional[int] = None, timeout: Optional[float] = None,
                 stream: Optional[bool] = None, thinking_param: Optional[str] = None, transport: Optional[httpx.AsyncBaseTransport] = None,
                 guard: Optional[Guard] = None, max_output_chars: int = 200_000):
        self.roles = roles if roles is not None else load_roles()
        self.ledger = ledger or UsageLedger(None)
        self.budget = budget
        self.concurrency = concurrency or int(os.environ.get("RC_LLM_CONCURRENCY", "6"))
        self.timeout = timeout or float(os.environ.get("RC_LLM_TIMEOUT", "180"))
        self.stream = bool(int(os.environ.get("RC_LLM_STREAM", "0"))) if stream is None else stream
        self.thinking_param = thinking_param or os.environ.get("RC_LLM_THINKING_PARAM", "none")
        self.guard = guard or Guard(policy=RetryPolicy(base_delay=1.0))
        self.max_output_chars = max_output_chars
        self._transport = transport
        self._sem: Optional[asyncio.Semaphore] = None
        self._client: Optional[httpx.AsyncClient] = None
        self._degraded: set[str] = set()   # parameters this gateway rejected
        self._last_prompt: dict[str, str] = {}   # B6: last serialized prompt per prompt_id, for the prefix audit

    def prefix_stats(self, prompt_id: str, messages: list[dict]) -> dict[str, Any]:
        """B6 prompt-structure audit, recorded with every call: prompt length, a short hash of the system
        messages, and how many leading characters this prompt shares with the previous call of the same
        prompt_id (stable content first gives long shared prefixes, which gateways cache)."""
        text = "\n".join("%s:%s" % (m.get("role", ""), m.get("content", "") if isinstance(m.get("content"), str) else json.dumps(m.get("content"), ensure_ascii=False))
                         for m in messages)
        system = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "system")
        key = prompt_id or "-"
        prev = self._last_prompt.get(key)
        shared = None
        tail = None
        if prev is not None:
            shared = _common(prev, text)
            # stable text after the first difference (the same ending) is content that could have come first
            tail = _common(prev[shared:][::-1], text[shared:][::-1])
        self._last_prompt[key] = text
        return {"prompt_chars": len(text), "system_sha": hashlib.sha1(system.encode("utf-8")).hexdigest()[:10],
                **({"prefix_shared": shared, "suffix_shared": tail} if shared is not None else {})}

    @property
    def available(self) -> bool:
        return any(r in self.roles for r in ("planner", "worker", "writer"))

    def role(self, role: str) -> RoleConfig:
        cfg = self.roles.get(role) or self.roles.get("worker") or self.roles.get("planner")
        if cfg is None:
            raise RCError("fatal", "no model configured: set RC_LLM_BASE_URL and RC_LLM_MODELS (or RC_MODEL_%s)" % role.upper())
        return cfg

    def _client_get(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=20.0), transport=self._transport)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _semaphore(self) -> asyncio.Semaphore:
        if self._sem is None:
            self._sem = asyncio.Semaphore(max(1, self.concurrency))
        return self._sem

    # ── chat ──────────────────────────────────────────────────────────────
    def _payload(self, cfg: RoleConfig, messages: list[dict], max_tokens: int, temperature: Optional[float], json_mode: bool, stream: bool) -> dict:
        p: dict[str, Any] = {"model": cfg.model, "messages": messages}
        p["max_tokens"] = max_tokens
        if temperature is not None and "temperature" not in self._degraded:
            p["temperature"] = temperature
        if json_mode and "response_format" not in self._degraded:
            p["response_format"] = {"type": "json_object"}
        if self.thinking_param == "reasoning_effort" and cfg.thinking != "off" and "reasoning_effort" not in self._degraded:
            p["reasoning_effort"] = {"high": "high", "medium": "medium", "low": "low"}.get(cfg.thinking, "low")
        elif self.thinking_param == "enable_thinking" and "enable_thinking" not in self._degraded:
            p["enable_thinking"] = cfg.thinking != "off"
        if stream:
            p["stream"] = True
            if "stream_options" not in self._degraded:
                p["stream_options"] = {"include_usage": True}
        return p

    def _degrade(self, body: str, payload: dict) -> bool:
        """A 400/415/422 that names a parameter we sent: drop it for this gateway and resend."""
        low = body.lower()
        for param in ("stream_options", "response_format", "reasoning_effort", "enable_thinking", "temperature"):
            if param in payload and param.replace("_", "") in low.replace("_", ""):
                self._degraded.add(param)
                return True
        for param in ("response_format", "stream_options"):
            if param in payload and param not in self._degraded:
                self._degraded.add(param)
                return True
        return False

    async def _post_once(self, cfg: RoleConfig, payload: dict) -> LLMResult:
        url = cfg.base_url + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if cfg.api_key:
            headers["Authorization"] = "Bearer " + cfg.api_key
        client = self._client_get()
        t0 = time.time()
        if not payload.get("stream"):
            r = await client.post(url, headers=headers, json=payload)
            if r.status_code >= 400:
                raise httpx.HTTPStatusError(r.text[:500], request=r.request, response=r)
            data = r.json()
            choice = (data.get("choices") or [{}])[0]
            text = (choice.get("message") or {}).get("content") or ""
            return LLMResult(text=text, model=data.get("model", cfg.model), finish_reason=choice.get("finish_reason"),
                             usage=_usage(data.get("usage")), ms=int((time.time() - t0) * 1000))
        parts: list[str] = []
        usage: dict[str, int] = {}
        finish = None
        async with client.stream("POST", url, headers=headers, json=payload) as r:
            if r.status_code >= 400:
                body = (await r.aread()).decode("utf-8", "replace")
                raise httpx.HTTPStatusError(body[:500], request=r.request, response=r)
            size = 0
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    break
                try:
                    ev = json.loads(chunk)
                except ValueError:
                    continue
                if ev.get("usage"):
                    usage = _usage(ev["usage"])
                for ch in ev.get("choices") or []:
                    delta = (ch.get("delta") or {}).get("content") or ""
                    if delta:
                        parts.append(delta)
                        size += len(delta)
                    finish = ch.get("finish_reason") or finish
                if size > self.max_output_chars:
                    finish = "cap"
                    break
        return LLMResult(text="".join(parts), model=cfg.model, finish_reason=finish, usage=usage, ms=int((time.time() - t0) * 1000))

    async def chat(self, role: str, messages: list[dict], *, max_tokens: int = 2048, temperature: Optional[float] = 0.2,
                   json_mode: bool = False, prompt_id: str = "") -> LLMResult:
        cfg = self.role(role)
        stage = _trace._current_stage.get()
        if self.budget is not None and self.budget.exhausted():
            raise RCError("fatal", "run budget exhausted", source="budget")

        async def attempt() -> LLMResult:
            for _ in range(4):
                payload = self._payload(cfg, messages, max_tokens, temperature, json_mode, self.stream and "stream" not in self._degraded)
                try:
                    return await self._post_once(cfg, payload)
                except httpx.HTTPStatusError as exc:
                    code = exc.response.status_code
                    if code in (400, 415, 422) and self._degrade(str(exc), payload):
                        continue
                    if code in (400, 415, 422) and payload.get("stream") and "stream" not in self._degraded:
                        self._degraded.add("stream")
                        continue
                    raise
            raise RCError("input", "gateway rejected the request after parameter degradation")

        async with self._semaphore():
            ok, res, err = True, None, ""
            try:
                with _trace.maybe_step("llm", prompt_id or role, role=role, model=cfg.model) as st:
                    res = await self.guard.acall(attempt, tool="llm:%s" % role, source=cfg.base_url)
                    if st is not None:
                        st.tokens = int(res.usage.get("output_tokens", 0))
                return res
            except Exception as exc:  # noqa: BLE001
                ok, err = False, "%s: %s" % (type(exc).__name__, str(exc)[:200])
                raise
            finally:
                u = res.usage if res else {}
                self.ledger.add({"role": role, "model": cfg.model, "prompt_id": prompt_id, "stage": stage, "ok": ok, "error": err,
                                 "finish_reason": res.finish_reason if res else None, "ms": res.ms if res else 0, **u,
                                 **self.prefix_stats(prompt_id, messages)})
                if self.budget is not None:
                    self.budget.charge(stage, tokens=int(u.get("input_tokens", 0)) + int(u.get("output_tokens", 0)), calls=1)

    async def chat_json(self, role: str, messages: list[dict], schema: Optional[Type[M]] = None, *, max_tokens: int = 2048,
                        temperature: Optional[float] = 0.1, prompt_id: str = "", retries: int = 1) -> Union[M, dict, list]:
        """JSON output validated against `schema`; local repair first, then one re-ask with the error."""
        msgs = list(messages)
        last_err = ""
        for i in range(retries + 1):
            res = await self.chat(role, msgs, max_tokens=max_tokens, temperature=temperature, json_mode=True, prompt_id=prompt_id)
            data = extract_json(res.text)
            if data is None:
                last_err = "output is not JSON"
            elif schema is None:
                return data
            else:
                try:
                    return schema.model_validate(data)
                except ValidationError as exc:
                    last_err = "schema validation failed: %s" % str(exc)[:600]
            if i < retries:
                msgs = msgs + [{"role": "assistant", "content": res.text[:4000]},
                               {"role": "user", "content": "上一条输出无法使用（%s）。请只输出一个符合要求的 JSON 对象，不要任何其他文字。" % last_err}]
        raise RCError(SCHEMA, last_err or "invalid JSON", source=prompt_id or role)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        cfg = self.roles.get("embed")
        if cfg is None:
            raise RCError("resource", "no embedding model configured (RC_EMBED_MODEL)")
        headers = {"Authorization": "Bearer " + cfg.api_key} if cfg.api_key else {}

        async def go() -> list[list[float]]:
            r = await self._client_get().post(cfg.base_url + "/embeddings", headers=headers, json={"model": cfg.model, "input": texts})
            if r.status_code >= 400:
                raise httpx.HTTPStatusError(r.text[:300], request=r.request, response=r)
            return [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d.get("index", 0))]

        async with self._semaphore():
            return await self.guard.acall(go, tool="embed", source=cfg.base_url)


def _common(a: str, b: str) -> int:
    """Length of the longest common prefix, by bisection (slice comparisons run in C)."""
    lo, hi = 0, min(len(a), len(b))
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if a[:mid] == b[:mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _usage(u: Optional[dict]) -> dict[str, int]:
    if not u:
        return {}
    details = u.get("prompt_tokens_details") or {}
    out_details = u.get("completion_tokens_details") or {}
    return {"input_tokens": int(u.get("prompt_tokens") or u.get("input_tokens") or 0),
            "cached_tokens": int(details.get("cached_tokens") or u.get("prompt_cache_hit_tokens") or 0),
            "output_tokens": int(u.get("completion_tokens") or u.get("output_tokens") or 0),
            "reasoning_tokens": int(out_details.get("reasoning_tokens") or 0)}


class FakeLLM(LLM):
    """Scripted model for tests and offline runs: `handler(role, messages, prompt_id)` returns str or JSON-able."""

    def __init__(self, handler: Callable[[str, list[dict], str], Any], **kw: Any):
        roles = {r: RoleConfig(model="fake-%s" % r, base_url="fake://") for r in ROLES}
        super().__init__(roles, **kw)
        self.handler = handler
        self.calls: list[dict] = []

    async def chat(self, role: str, messages: list[dict], *, max_tokens: int = 2048, temperature: Optional[float] = 0.2,
                   json_mode: bool = False, prompt_id: str = "") -> LLMResult:
        self.calls.append({"role": role, "prompt_id": prompt_id, "messages": messages})
        out = self.handler(role, messages, prompt_id)
        if asyncio.iscoroutine(out):
            out = await out
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        stage = _trace._current_stage.get()
        self.ledger.add({"role": role, "model": "fake", "prompt_id": prompt_id, "stage": stage, "ok": True, "output_tokens": len(text) // 3,
                         **self.prefix_stats(prompt_id, messages)})
        if self.budget is not None:
            self.budget.charge(stage, tokens=len(text) // 3, calls=1)
        return LLMResult(text=text, model="fake-%s" % role, finish_reason="stop", usage={"output_tokens": len(text) // 3})
