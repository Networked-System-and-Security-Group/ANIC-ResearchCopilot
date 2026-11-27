"""Entailment by the worker model under a strict rubric; called only after the
quote was located (cheap checks first)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

PROMPT = """你是严格的事实核查员。判断【证据】是否支持【论断】。
- supported：论断的每个事实要素（主体、对象、数值、条件、方向）都能从证据直接读出。
- partial：论断的一部分能从证据读出，另一部分（如条件、程度、主体）证据没有给出或更弱。
- unsupported：证据没有说、说的是别的主体或条件，或与论断相反。
不要使用证据之外的知识。只输出 JSON：{"verdict": "supported|partial|unsupported", "reason": "一句话"}

【论断】{claim}

【证据】
{evidence}"""


class Verdict(BaseModel):
    verdict: Literal["supported", "partial", "unsupported"]
    reason: str = ""


async def entail(llm: Any, claim: str, quotes: list[str], prompt_id: str = "entail@1") -> Verdict:
    ev = "\n".join("- %s" % q for q in quotes) or "（无）"
    msg = PROMPT.replace("{claim}", claim).replace("{evidence}", ev)
    return await llm.chat_json("worker", [{"role": "user", "content": msg}], Verdict, max_tokens=300, prompt_id=prompt_id)  # type: ignore[return-value]


PROMPT_EVIDENCE_FIRST = """你是严格的事实核查员。先读【证据】，再判断它是否支持【论断】。
- supported：论断的每个事实要素（主体、对象、数值、条件、方向）都能从证据直接读出。
- partial：论断的一部分能从证据读出，另一部分（如条件、程度、主体）证据没有给出或更弱。
- unsupported：证据没有说、说的是别的主体或条件，或与论断相反。
不要使用证据之外的知识。只输出 JSON：{"verdict": "supported|partial|unsupported", "reason": "一句话"}

【证据】
{evidence}

【论断】{claim}"""


class DoubleVerdict(Verdict):
    judgements: list[dict] = []


async def entail_double(llm: Any, claim: str, quotes: list[str]) -> DoubleVerdict:
    """Two judgements (overall plan §4.1): the worker with the claim first, then the critic role with the
    evidence first (the same model when no critic is configured, still in swapped order). The verdict holds
    only when both agree; a disagreement counts as `partial`, so the wording is downgraded one level."""
    ev = "\n".join("- %s" % q for q in quotes) or "（无）"
    first = await entail(llm, claim, quotes, prompt_id="entail@1")
    msg = PROMPT_EVIDENCE_FIRST.replace("{claim}", claim).replace("{evidence}", ev)
    second: Verdict = await llm.chat_json("critic", [{"role": "user", "content": msg}], Verdict, max_tokens=300, prompt_id="entail_swap@1")  # type: ignore[assignment]
    js = [{"role": "worker", "order": "claim_first", "verdict": first.verdict, "reason": first.reason},
          {"role": "critic", "order": "evidence_first", "verdict": second.verdict, "reason": second.reason}]
    if first.verdict == second.verdict:
        return DoubleVerdict(verdict=first.verdict, reason=first.reason, judgements=js)
    worst = "unsupported" if "unsupported" in (first.verdict, second.verdict) and "supported" not in (first.verdict, second.verdict) else "partial"
    return DoubleVerdict(verdict=worst, reason="两次判定不一致：%s / %s" % (first.verdict, second.verdict), judgements=js)
