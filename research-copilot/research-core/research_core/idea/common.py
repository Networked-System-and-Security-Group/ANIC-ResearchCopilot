"""Shared pieces of the Idea pipelines (design v0.2 §5.4): the IdeaPlan schema, paths, id checks, the
structure check, wording checks, and the targeted field rewrite."""
from __future__ import annotations

import json
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..resilience import FATAL, RCError
from ..schemas import Idea
from ..textutil import clamp, tokenize

PLAN_FIELDS = ("insight", "source_gaps", "evidence", "assumptions", "mechanism", "hypotheses", "related_roles", "interfaces",
               "minimal_experiment", "kill_criteria", "resources_risks", "novelty_claims")
BASIS = ("paper", "resource", "pilot")
# observations and predictions must not read as obtained results
RESULT_WORDS = re.compile(r"证明|证实|结果表明|实验表明|已经验证|已验证|显著(?:提升|优于|高于|降低)|大幅|"
                          r"\b(?:proves?|proven|demonstrated|significantly (?:improves?|outperforms?))\b", re.I)
SOFTEN = [(re.compile(r"结果表明|实验表明"), "预期"), (re.compile(r"证明|证实"), "提示"), (re.compile(r"已经验证|已验证"), "有待验证"),
          (re.compile(r"显著(提升|优于|高于|降低)"), r"\1"), (re.compile(r"大幅"), ""),
          (re.compile(r"\bproves?\b|\bproven\b|\bdemonstrated\b", re.I), "suggests"),
          (re.compile(r"\bsignificantly (improves?|outperforms?)\b", re.I), r"\1")]


class Rival(BaseModel):
    explanation: str = ""
    control: str = ""


class PlanHypothesis(BaseModel):
    statement: str = ""
    prediction: str = ""
    falsify: str = ""
    eval_unit: str = ""
    rivals: list[Rival] = Field(default_factory=list)
    fairness: str = ""


class Failure(BaseModel):
    text: str = ""
    evidence: list[str] = Field(default_factory=list)


class Mechanism(BaseModel):
    failure: Failure = Field(default_factory=Failure)      # why current methods fail (with evidence)
    change: str = ""                                       # which step the mechanism changes
    observable: str = ""                                   # the observable change we expect


class Role(BaseModel):
    pid: str = ""
    role: Literal["core", "evaluation", "baseline", "limitation"] = "core"
    note: str = ""


class Interface(BaseModel):
    a: str = ""
    b: str = ""
    compatible: str = ""        # yes / no / partial, with the reason in note
    note: str = ""


class MinimalExperiment(BaseModel):
    hypothesis: str = "H1"
    data: str = ""
    baselines: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    scale: str = ""
    cost: str = ""


class Setting(BaseModel):
    name: str = ""
    value: str = ""
    basis: str = ""             # paper / resource / pilot


class Resources(BaseModel):
    resources: str = ""
    risks: list[str] = Field(default_factory=list)
    settings: list[Setting] = Field(default_factory=list)


class IdeaPlan(BaseModel):
    title: str = ""
    insight: str = ""
    source_gaps: list[str] = Field(default_factory=list)        # G-… and CF-…
    evidence: list[str] = Field(default_factory=list)           # EV-…
    assumptions: list[str] = Field(default_factory=list)
    mechanism: Mechanism = Field(default_factory=Mechanism)
    hypotheses: list[PlanHypothesis] = Field(default_factory=list)
    related_roles: list[Role] = Field(default_factory=list)
    interfaces: list[Interface] = Field(default_factory=list)
    minimal_experiment: MinimalExperiment = Field(default_factory=MinimalExperiment)
    kill_criteria: list[str] = Field(default_factory=list)
    resources_risks: Resources = Field(default_factory=Resources)
    novelty_claims: list[str] = Field(default_factory=list)
    # D1: evidence not verified in the full text, kept as background only (set by the program)
    background_evidence: list[str] = Field(default_factory=list)


PLAN_SCHEMA_HINT = json.dumps(IdeaPlan().model_dump(), ensure_ascii=False)


def idea_rel(iid: str, *parts: str) -> str:
    return "/".join(["ideas", iid, *parts])


def active_ideas(ws: Any) -> list[Idea]:
    return [i for i in ws.query("idea") if isinstance(i, Idea) and i.status != "killed"]


def toks(text: str) -> set[str]:
    return {t for t in tokenize(text or "", drop_stop=True) if len(t) >= 2}


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def valid_ids(ws: Any, ids: list[str], prefixes: tuple[str, ...]) -> list[str]:
    return [i for i in dict.fromkeys(ids or []) if isinstance(i, str) and i.startswith(prefixes) and ws.get(i) is not None]


def plan_text(plan: dict) -> str:
    """Readable plan for prompts."""
    return clamp(json.dumps({k: plan.get(k) for k in ("title",) + PLAN_FIELDS if k in plan}, ensure_ascii=False, indent=1), 6000)


def soften(text: str) -> str:
    out = text
    for pat, rep in SOFTEN:
        out = pat.sub(rep, out)
    return out


def split_basis(ws: Any, plan: dict) -> dict:
    """D1: keep in `evidence` only evidence verified in the full text; move the rest to
    `background_evidence` (citable as background, never as a basis), and drop source gaps / conflicts
    that may not serve as a basis (listed in `excluded_sources`). Returns the plan."""
    from ..trust import basis_evidence, basis_sources
    ok, rest = basis_evidence(ws, plan.get("evidence") or [])
    plan["evidence"] = ok
    plan["background_evidence"] = list(dict.fromkeys(list(plan.get("background_evidence") or []) + [x["id"] for x in rest]))
    gaps_ok, gaps_bad = basis_sources(ws, valid_ids(ws, plan.get("source_gaps") or [], ("G-", "CF-")))
    unknown = [g for g in plan.get("source_gaps") or [] if ws.get(g) is None]
    plan["source_gaps"] = gaps_ok + unknown      # unknown ids stay so the check reports them
    if gaps_bad:
        plan["excluded_sources"] = gaps_bad
    return plan


def check_plan(ws: Any, plan: dict) -> list[dict]:
    """Structure completeness, evidence anchoring, and wording (design v0.2 §5.4.5): problems mapped to fields."""
    p = IdeaPlan.model_validate(plan)
    out: list[dict] = []

    def bad(field: str, problem: str, severity: str = "high") -> None:
        out.append({"field": field, "problem": problem, "severity": severity})

    if not p.insight.strip():
        bad("insight", "缺一句话核心洞见")
    from ..trust import STATUS_ZH, basis_evidence, basis_sources
    gaps_ok, gaps_bad = basis_sources(ws, valid_ids(ws, p.source_gaps, ("G-", "CF-")))
    if not gaps_ok:
        bad("source_gaps", "没有可作依据的来源缺口或冲突（G-…/CF-…，至少一条证据经全文核验）" +
            ("：%s" % "；".join("%s %s" % (x["id"], x["note"]) for x in gaps_bad[:3]) if gaps_bad else ""))
    _, ev_bad = basis_evidence(ws, p.evidence)
    if ev_bad:
        bad("evidence", "未经全文核验的证据不能作来源依据：%s（移到背景或补全文后重核）" %
            "、".join("%s %s" % (x["id"], STATUS_ZH.get(x["status"], x["status"])) for x in ev_bad[:5]))
    unknown = [i for i in p.source_gaps + p.evidence if ws.get(i) is None]
    if unknown:
        bad("evidence" if all(i.startswith("EV-") for i in unknown) else "source_gaps", "不存在的对象：%s" % unknown[:5], "medium")
    m = p.mechanism
    if not (m.failure.text.strip() and m.change.strip() and m.observable.strip()):
        bad("mechanism", "机制链不完整：需要现有方法的失败原因、改变的环节、预期的可观察变化")
    if m.failure.text.strip() and not valid_ids(ws, m.failure.evidence, ("EV-",)):
        bad("mechanism", "失败原因没有引用证据（EV-…）")
    elif m.failure.text.strip() and not basis_evidence(ws, m.failure.evidence)[0]:
        bad("mechanism", "失败原因的证据都未经全文核验（仅摘要或未能定位），不能作依据")
    if RESULT_WORDS.search(m.observable) or RESULT_WORDS.search(p.insight):
        bad("mechanism" if RESULT_WORDS.search(m.observable) else "insight", "预期写成了已获得的结果", "medium")
    if not p.hypotheses:
        bad("hypotheses", "没有假设")
    for k, h in enumerate(p.hypotheses, 1):
        if not h.falsify.strip():
            bad("hypotheses", "H%d 缺证伪判据" % k)
        if not any(r.control.strip() for r in h.rivals):
            bad("hypotheses", "H%d 缺对立解释与对立对照" % k)
    e = p.minimal_experiment
    missing = [n for n, v in (("数据", e.data.strip()), ("基线", e.baselines), ("指标", e.metrics)) if not v]
    if missing:
        bad("minimal_experiment", "最小实验缺%s" % "、".join(missing))
    if e.hypothesis and p.hypotheses:
        n = re.sub(r"\D", "", e.hypothesis)
        if n and not 1 <= int(n) <= len(p.hypotheses):
            bad("minimal_experiment", "最小实验指向不存在的假设 %s" % e.hypothesis, "medium")
    if not p.kill_criteria:
        bad("kill_criteria", "缺放弃判据")
    for s in p.resources_risks.settings:
        if s.basis not in BASIS:
            bad("resources_risks", "设定 %s 缺依据标签（paper/resource/pilot）" % (s.name or s.value), "medium")
    for r in p.related_roles:
        if r.pid and ws.get(r.pid) is None:
            bad("related_roles", "不存在的论文 %s" % r.pid, "medium")
    if not p.novelty_claims:
        bad("novelty_claims", "没有列出新颖点", "medium")
    return out


class FieldFix(BaseModel):
    value: Any = None


FIX_PROMPT = """只改写研究想法蓝图（IdeaPlan）中的一个字段，修正列出的问题，其余字段不动。
- 引用只能用给出的缺口、冲突、证据与论文 ID；不得编造。
- 预期与观察写成待检验的预测，不写成已获得的结果。
只输出 JSON：{"value": <该字段的新值，类型与原字段相同>}"""


async def fix_field(llm: Any, plan: dict, field: str, problems: list[str], context: str, prompt_id: str = "idea_fix_field@1") -> Optional[Any]:
    """Targeted rewrite of one plan field; None when the model fails or returns an invalid value."""
    if llm is None or field not in PLAN_FIELDS:
        return None
    body = "[字段]%s\n[问题]\n%s\n[当前值]\n%s\n[整份蓝图]\n%s\n[可用的出处]\n%s" % (
        field, "\n".join("- %s" % x for x in problems), json.dumps(plan.get(field), ensure_ascii=False), plan_text(plan), clamp(context, 4000))
    try:
        out = await llm.chat_json("writer", [{"role": "system", "content": FIX_PROMPT}, {"role": "user", "content": body}], FieldFix,
                                  max_tokens=1500, prompt_id=prompt_id)
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        return None
    try:
        merged = IdeaPlan.model_validate({**plan, field: out.value}).model_dump()
    except Exception:  # noqa: BLE001  (pydantic validation error: keep the old value)
        return None
    return merged[field]


def context_lines(ws: Any, ctx_pack: dict, limit: int = 40) -> str:
    """Gap / conflict / evidence lines the prompts may cite."""
    lines = ["%s [%s] %s 证据：%s" % (g["id"], g.get("kind", ""), clamp(g.get("description", ""), 200), ",".join(g.get("evidence", [])[:3]))
             for g in ctx_pack.get("gaps", [])[:limit]]
    lines += ["%s 冲突：%s；成因 %s；证据：%s" % (c["id"], clamp(c.get("summary", ""), 160), c.get("cause", ""), ",".join(c.get("evidence", [])[:2]))
              for c in ctx_pack.get("conflicts", [])[:limit // 2]]
    for card in ctx_pack.get("cards", [])[:limit]:
        for f in ("method", "assumptions", "limitations"):
            v = card.get(f)
            if v and v.get("text"):
                lines.append("%s %s（%s）：%s 证据：%s" % (card["pid"], f, clamp(card.get("title", ""), 50), clamp(v["text"], 200), ",".join(v.get("evidence", [])[:2])))
    return "\n".join(lines)
