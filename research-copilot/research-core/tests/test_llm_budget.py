import asyncio
import json

import httpx
import pytest
from pydantic import BaseModel

from research_core import trace as tr
from research_core.budget import Budget, UsageLedger
from research_core.llm import LLM, FakeLLM, RoleConfig, load_roles
from research_core.resilience import Guard, RCError, RetryPolicy


def test_load_roles():
    env = {"RC_LLM_BASE_URL": "https://gw/v1/", "RC_LLM_API_KEY": "k", "RC_LLM_MODELS": "big, small",
           "RC_MODEL_WORKER": "rc-gateway/small", "RC_EMBED_MODEL": "emb"}
    roles = load_roles(env)
    assert roles["planner"].model == "big" and roles["worker"].model == "small"
    assert roles["planner"].base_url == "https://gw/v1" and roles["embed"].model == "emb"
    assert load_roles({}) == {}


class Out(BaseModel):
    verdict: str
    score: int


def _transport(handler):
    return httpx.MockTransport(handler)


def test_chat_json_repair_degrade_and_ledger(tmp_path):
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "response_format is not supported"}})
        n = len(seen)
        if n == 2:  # first real answer: invalid against schema
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"verdict": "yes"}'}, "finish_reason": "stop"}],
                                             "usage": {"prompt_tokens": 100, "completion_tokens": 5}})
        return httpx.Response(200, json={"choices": [{"message": {"content": '```json\n{"verdict": "yes", "score": 7}\n```'}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 120, "completion_tokens": 9, "prompt_tokens_details": {"cached_tokens": 100}}})

    ledger = UsageLedger(tmp_path / "usage.jsonl")
    budget = Budget(tokens=10_000, calls=10)
    llm = LLM({"worker": RoleConfig(model="m", base_url="https://gw/v1", api_key="k")}, ledger=ledger, budget=budget,
              transport=_transport(handler), stream=False)
    with tr.use(None, stage="R3-screen"):
        out = asyncio.run(llm.chat_json("worker", [{"role": "user", "content": "judge"}], Out, prompt_id="screen@1"))
    assert out.score == 7 and "response_format" in llm._degraded
    s = ledger.summary(prices={"m": {"input": 1.0, "cached": 0.1, "output": 2.0}})
    assert s["calls"] == 2 and s["cached_tokens"] == 100 and s["cache_hit_rate"] == round(100 / 220, 3) and "cost_usd" in s
    assert budget.used["R3-screen"]["calls"] == 2


def test_stream_cap_and_retry():
    state = {"n": 0}

    def handler(req):
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(503, text="busy")
        lines = "".join('data: {"choices":[{"delta":{"content":"%s"}}]}\n\n' % ("x" * 50) for _ in range(10))
        return httpx.Response(200, text=lines + "data: [DONE]\n\n", headers={"content-type": "text/event-stream"})

    llm = LLM({"writer": RoleConfig(model="m", base_url="https://gw")}, transport=_transport(handler), stream=True,
              guard=Guard(policy=RetryPolicy(base_delay=0)), max_output_chars=120)
    res = asyncio.run(llm.chat("writer", [{"role": "user", "content": "go"}]))
    assert res.finish_reason == "cap" and 120 < len(res.text) <= 200


def test_budget_exhausted_and_borrow():
    b = Budget(tokens=1000, calls=100, shares={"a": 0.5, "b": 0.5}, degradable=["b"])
    b.charge("a", tokens=600)
    assert b.stage_over("a") and not b.exhausted()
    assert b.borrow("a", 200) == 200 and not b.stage_over("a")
    b.charge("b", tokens=500)
    assert b.exhausted()
    llm = FakeLLM(lambda r, m, p: "x", budget=Budget(tokens=0, calls=0))
    assert llm.available
    with pytest.raises(RCError):
        asyncio.run(LLM({"worker": RoleConfig("m", "https://gw")}, budget=Budget(tokens=0)).chat("worker", []))
    b2 = Budget.from_dict(b.to_dict())
    assert b2.total_used()["tokens"] == 1100


def test_fake_llm_json():
    llm = FakeLLM(lambda role, msgs, pid: {"verdict": "no", "score": 1})
    out = asyncio.run(llm.chat_json("critic", [{"role": "user", "content": "?"}], Out))
    assert out.verdict == "no" and llm.calls[0]["role"] == "critic"
