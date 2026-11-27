"""Evidence-chain multi-hop reasoning (design v0.2 §4.2).

A multi-hop question is decomposed (planner) into at most `max_hops` sub-questions
forming a DAG with bridge slots (`{h1.dataset}`); the program validates the DAG,
runs ready hops concurrently, fills bridges from upstream answers, retrieves per
hop (hybrid + graph expansion + papers that use the bridge entity), lets the
worker answer each hop only from numbered snippets with verbatim quotes or table
cells, turns those into Evidence and verifies them. Comparison hops are computed
by the program after a comparability check. A hop without verified evidence is a
broken link: repaired by alias/graph expansion, optional external search, else
marked; never filled from model memory. The conclusion's strength is that of the
weakest hop.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Awaitable, Callable, Optional

from pydantic import BaseModel, Field

from . import trace as _trace
from .entities import EntityRegistry
from .evidence import evidence_from_cell, evidence_from_passage
from .resilience import RCError
from .retrieval import Hit, Retriever
from .schemas import Claim, Evidence, Hop, ReasoningChain, Table
from .verify.comparable import comparable
from .verify.contract import locate_evidence, parse_marked_text, verify_sentences
from .verify.strength import ORDER
from .workspace import Workspace

SLOT = re.compile(r"\{(h\d+)\.([A-Za-z_][\w]*)\}")
MULTIHOP_HINT = re.compile(r"(后来|之后|随后|此后).*(哪些|谁|什么)|哪些.*(超过|优于|超越|改进)|在.*(数据集|基准).*(哪些|谁)|"
                           r"使用的.*(数据集|方法).*上|相比.*(提升|差距)|差距(是)?多(少|大)|"
                           r"\b(which|what)\b.*\b(later|subsequent|outperform|surpass|beat)\b|\bon the (dataset|benchmark) (used|introduced) by\b|"
                           r"\bcompared (with|to)\b.*\bhow much\b", re.I)


class HopPlan(BaseModel):
    id: str
    subq: str
    depends_on: list[str] = Field(default_factory=list)
    expects: str = "evidence_set"
    op: str = ""


class Decomposition(BaseModel):
    multi_hop: bool = True
    hops: list[HopPlan] = Field(default_factory=list)


class EvPick(BaseModel):
    source: str
    quote: str = ""
    row: Optional[int] = None
    col: Optional[int] = None


class HopAnswer(BaseModel):
    answer: str = ""
    premise_ok: bool = True
    evidence: list[EvPick] = Field(default_factory=list)
    bridge: dict[str, str] = Field(default_factory=dict)


class Conclusion(BaseModel):
    text: str


DECOMPOSE = """把下面的研究问题分解为不超过 {max_hops} 步的子问题链。
- 每步一个能用文献原文直接回答的子问题；后一步要用前一步答案时，用 {h1.槽位名} 引用（如 {h1.dataset}、{h1.metric}、{h2.methods}），并在 depends_on 写上依赖的步。
- expects 取 entity（得到名称，如数据集/指标/方法）、number、claim、entity_set、evidence_set 之一。
- 需要比较两步得到的数值时，最后一步 op 写 "compare"，subq 说明比较什么。
- 一步就能回答的问题：multi_hop=false，只给一步。
只输出 JSON：{"multi_hop": true, "hops": [{"id": "h1", "subq": "...", "depends_on": [], "expects": "entity", "op": ""}]}

问题：{question}"""

HOP = """只根据下面编号的材料回答子问题。不要使用材料以外的知识。
- evidence：每条给出 source（材料编号，如 S2）和 quote（从该材料逐字复制的一句原文）；表格材料改为给 row 与 col（行号、列号，见材料中的 r/c 标注）。
- bridge：下一步需要的名称，键名用子问题里提到的槽位（如 dataset、metric、methods），值写材料中的原名。
- 材料说明子问题的前提不成立（例如该论文没有在该数据集上实验）时，premise_ok=false。
- 材料不足以回答时 answer 写空字符串，evidence 为空。
只输出 JSON：{"answer": "...", "premise_ok": true, "evidence": [{"source": "S1", "quote": "..."}], "bridge": {}}

子问题：{subq}

材料：
{snippets}"""

CONCLUDE = """根据推理链各步的结果回答原问题。每个事实句末尾用 [[证据ID]] 标注依据（只能用下面列出的证据 ID，多条用逗号分隔）。
断链的步骤要明确说明“现有语料中未找到依据”，不要补全。措辞强度不超过证据：单一来源用“表明/报告”，间接证据用“提示/可能”。
只输出 JSON：{"text": "..."}

原问题：{question}

各步结果：
{hops}"""


def is_multihop(question: str) -> bool:
    return bool(MULTIHOP_HINT.search(question or ""))


def validate_plan(plan: Decomposition, max_hops: int) -> list[str]:
    errs: list[str] = []
    ids = [h.id for h in plan.hops]
    if not plan.hops:
        errs.append("no hops")
    if len(plan.hops) > max_hops:
        errs.append("too many hops (%d > %d)" % (len(plan.hops), max_hops))
    if len(set(ids)) != len(ids):
        errs.append("duplicate hop ids")
    seen: set[str] = set()
    for h in plan.hops:
        for dep in h.depends_on:
            if dep not in seen:
                errs.append("%s depends on %s which is not an earlier hop" % (h.id, dep))
        for hid, _ in SLOT.findall(h.subq):
            if hid not in h.depends_on:
                errs.append("%s uses a slot of %s without depending on it" % (h.id, hid))
        if h.op == "compare" and len(h.depends_on) < 1:
            errs.append("%s compares nothing" % h.id)
        seen.add(h.id)
    return errs


class ChainEngine:
    def __init__(self, ws: Workspace, llm: Any, retriever: Optional[Retriever] = None, *, max_hops: int = 4, max_calls: int = 12,
                 concurrency: int = 3, k: int = 6, external_search: Optional[Callable[[str], Awaitable[list[str]]]] = None,
                 allow_external: bool = False, by: Optional[dict] = None):
        self.ws, self.llm = ws, llm
        self.retriever = retriever or Retriever(ws, llm)
        self.max_hops, self.max_calls, self.k = max_hops, max_calls, k
        self.sem = asyncio.Semaphore(concurrency)
        self.external_search, self.allow_external = external_search, allow_external
        self.by = by or {"stage": "reason"}
        self.calls = 0
        self.registry = EntityRegistry(ws)

    async def _llm(self, role: str, prompt: str, schema: Any, prompt_id: str) -> Any:
        if self.calls >= self.max_calls:
            raise RCError("fatal", "chain call budget exhausted", source="reason")
        self.calls += 1
        return await self.llm.chat_json(role, [{"role": "user", "content": prompt}], schema, max_tokens=1200, prompt_id=prompt_id)

    async def decompose(self, question: str) -> Decomposition:
        prompt = DECOMPOSE.replace("{max_hops}", str(self.max_hops)).replace("{question}", question)
        plan = await self._llm("planner", prompt, Decomposition, "decompose@1")
        errs = validate_plan(plan, self.max_hops)
        if errs:
            plan = await self._llm("planner", prompt + "\n\n上一次的分解有问题：%s。请修正。" % "；".join(errs), Decomposition, "decompose@1")
            if validate_plan(plan, self.max_hops):
                return Decomposition(multi_hop=False, hops=[HopPlan(id="h1", subq=question)])
        return plan

    # ── snippets ──────────────────────────────────────────────────────────
    def _snippets(self, hits: list[Hit]) -> tuple[str, dict[str, Hit]]:
        lines, label = [], {}
        for i, h in enumerate(hits, 1):
            sid = "S%d" % i
            label[sid] = h
            obj = self.ws.get(h.id)
            src = self.ws.get(h.pid) if h.pid else None
            head = "[%s] (%s %s，论文 %s《%s》，第 %s 页)" % (sid, h.type, h.id, h.pid, getattr(src, "title", "")[:80], h.page)
            if isinstance(obj, Table):
                grid = obj.grid()
                rows = list(range(obj.header_rows)) + (h.rows[:6] or list(range(obj.header_rows, min(obj.n_rows, obj.header_rows + 6))))
                body = "\n".join("r%d: %s" % (r, " | ".join("c%d=%s" % (c, v) for c, v in enumerate(grid[r]) if v)) for r in dict.fromkeys(rows) if r < len(grid))
                lines.append("%s %s\n%s" % (head, obj.caption, body))
            else:
                lines.append("%s\n%s" % (head, h.snippet))
        return "\n\n".join(lines), label

    def _hits_for(self, subq: str, bridge_ids: list[str], graph_hops: int) -> list[Hit]:
        hits = self.retriever.search(subq, k=self.k, graph_hops=graph_hops)
        have = {h.id for h in hits}
        for eid in bridge_ids:   # second hop: tables of papers that use the bridge entity
            for pid in self.retriever.papers_with_entity(eid):
                for tid in self.ws.index.ids("table", pid=pid):
                    if tid not in have:
                        hits.append(self.retriever._hit(tid, 0.0, subq, "bridge"))
                        have.add(tid)
        return hits[: self.k + 4]

    async def _answer_hop(self, hop: Hop, subq: str, bridge_ids: list[str], graph_hops: int) -> tuple[HopAnswer, list[Evidence], list[str]]:
        hits = self._hits_for(subq, bridge_ids, graph_hops)
        if not hits:
            return HopAnswer(), [], []
        text, label = self._snippets(hits)
        ans: HopAnswer = await self._llm("worker", HOP.replace("{subq}", subq).replace("{snippets}", text), HopAnswer, "hop_answer@1")
        evs, notes = [], []
        for pick in ans.evidence:
            h = label.get(pick.source.strip())
            if h is None:
                notes.append("unknown source %s" % pick.source)
                continue
            try:
                if h.type == "table" and pick.row is not None and pick.col is not None:
                    evs.append(evidence_from_cell(self.ws, h.id, int(pick.row), int(pick.col), registry=self.registry, by=self.by))
                elif h.type == "passage" and pick.quote:
                    ev = evidence_from_passage(self.ws, h.id, pick.quote.strip(), by=self.by)
                    evs.append(ev)
                else:
                    notes.append("unusable pick %s" % pick.source)
            except RCError as exc:
                notes.append(str(exc))
        good = [e for e in evs if locate_evidence(self.ws, e)[0]]
        return ans, good, notes

    async def _run_hop(self, hop: Hop, done: dict[str, Hop]) -> None:
        async with self.sem:
            with _trace.maybe_step("hop", hop.id, inputs=[e for d in hop.depends_on for e in done[d].evidence]) as st:
                if hop.op == "compare":
                    self._compare(hop, done)
                else:
                    subq = SLOT.sub(lambda m: str(done.get(m.group(1), Hop(id="", subq="")).bridge_out.get(m.group(2), m.group(0))), hop.subq)
                    hop.subq = subq
                    bridge_ids = [v for d in hop.depends_on for k, v in done[d].bridge_out.items() if k.endswith("_id") and v]
                    ans, evs, notes = await self._answer_hop(hop, subq, bridge_ids, graph_hops=1 if hop.depends_on else 0)
                    if not evs:
                        hop.repair.append("graph_expand")
                        ans, evs, notes = await self._answer_hop(hop, subq, bridge_ids, graph_hops=2)
                    if not evs and self.allow_external and self.external_search is not None:
                        hop.repair.append("external_search")
                        imported = await self.external_search(subq)
                        if imported:
                            ans, evs, notes = await self._answer_hop(hop, subq, bridge_ids, graph_hops=1)
                    hop.answer = ans.answer
                    hop.evidence = [e.id for e in evs]
                    for k, v in ans.bridge.items():
                        hop.bridge_out[k] = v
                        ent = self.registry.find(v)
                        if ent is not None:
                            hop.bridge_out[k + "_id"] = ent.id
                    if not ans.premise_ok:
                        hop.status = "premise_failed"
                    elif evs and ans.answer:
                        hop.status = "verified" if not notes else "partial"
                    else:
                        hop.status = "broken"
                if st is not None:
                    st.outputs = list(hop.evidence)
                    st.meta["status"] = hop.status

    def _compare(self, hop: Hop, done: dict[str, Hop]) -> None:
        evs = [e for d in hop.depends_on for e in self.ws.get_many(done[d].evidence) if isinstance(e, Evidence)]
        nums = [(e, n) for e in evs for n in e.numbers]
        if len(nums) < 2:
            hop.status, hop.answer = "broken", "可比较的数值不足"
            return
        base = [x for x in nums if x[0].subject == "this_paper" and x[0].id in done[hop.depends_on[0]].evidence] or nums[:1]
        lines, all_ok = [], True
        names = {e.id: e.canonical for e in self.ws.query("entity")}
        for be, bn in base:
            for oe, on in nums:
                if oe.id == be.id:
                    continue
                ok, diffs = comparable(bn, on)
                all_ok &= ok
                who = names.get(on.method, oe.row_header or oe.pid)
                ref = names.get(bn.method, be.row_header or be.pid)
                if ok:
                    lines.append("%s %s vs %s %s：差 %+.4g" % (who, on.raw or on.value, ref, bn.raw or bn.value, on.value - bn.value))
                else:
                    lines.append("%s 与 %s 不可比（%s）" % (who, ref, ",".join(diffs)))
        hop.comparable = all_ok
        hop.answer = "；".join(lines)
        hop.evidence = list(dict.fromkeys(e.id for e, _ in nums))
        hop.status = "verified" if all_ok else "partial"

    async def run(self, question: str, force_multihop: Optional[bool] = None, plan: Optional[Decomposition] = None) -> ReasoningChain:
        multi = is_multihop(question) if force_multihop is None else force_multihop
        if plan is None:
            plan = await self.decompose(question) if multi else Decomposition(multi_hop=False, hops=[HopPlan(id="h1", subq=question)])
        hops = {p.id: Hop(id=p.id, subq=p.subq, depends_on=p.depends_on, expects=p.expects, op=p.op) for p in plan.hops}
        replanned = False
        done: dict[str, Hop] = {}
        while len(done) < len(hops):
            ready = [h for h in hops.values() if h.id not in done and all(d in done for d in h.depends_on)]
            if not ready:
                break
            try:
                await asyncio.gather(*(self._run_hop(h, done) for h in ready))
            except RCError as exc:
                for h in ready:
                    if h.status == "pending":
                        h.status, h.answer = "skipped", str(exc)
            for h in ready:
                done[h.id] = h
            failed = [h for h in ready if h.status == "premise_failed"]
            if failed and not replanned and self.calls < self.max_calls:
                replanned = True
                new = await self.decompose(question + "\n（注意：上一次分解中“%s”的前提不成立，请换一种分解。）" % failed[0].subq)
                hops = {p.id: Hop(id=p.id, subq=p.subq, depends_on=p.depends_on, expects=p.expects, op=p.op) for p in new.hops}
                done = {}
        chain = ReasoningChain(question=question, hops=list(hops.values()),
                               budget={"max_hops": self.max_hops, "max_calls": self.max_calls, "used_calls": self.calls})
        await self._conclude(chain)
        return self.ws.put(chain, by=self.by)  # type: ignore[return-value]

    async def _conclude(self, chain: ReasoningChain) -> None:
        broken = [h.id for h in chain.hops if h.status in ("broken", "skipped", "premise_failed")]
        weakest = "show"
        if broken:
            weakest = "conjecture"
        elif any(h.status == "partial" for h in chain.hops):
            weakest = "suggest"
        lines = []
        for h in chain.hops:
            lines.append("%s [%s] %s → %s；证据：%s" % (h.id, h.status, h.subq, h.answer or "（无）", ", ".join(h.evidence) or "无"))
        try:
            c = await self._llm("writer", CONCLUDE.replace("{question}", chain.question).replace("{hops}", "\n".join(lines)), Conclusion, "chain_conclude@1")
            text = c.text
        except RCError:
            text = "；".join("%s：%s" % (h.subq, h.answer or "现有语料中未找到依据") for h in chain.hops)
        sents = parse_marked_text(text)
        allowed_ids = {e for h in chain.hops for e in h.evidence}
        for s in sents:
            s.evidence = [e for e in s.evidence if e in allowed_ids]
        report = await verify_sentences(self.ws, sents, tier="grounded", allow_model_knowledge=False)
        written_strength = weakest
        claims = []
        for s, r in zip(sents, report["results"]):
            if s.evidence and r["status"] in ("verified", "partial"):
                strength = min((r["allowed_strength"], weakest), key=ORDER.index)
                claims.append(Claim(text=s.text, evidence=s.evidence, strength=strength, origin="chain"))
        stored = self.ws.put_many(claims, by=self.by) if claims else []
        chain.conclusion = {"text": text, "strength": written_strength, "broken_hops": broken, "claims": [c.id for c in stored],
                            "verification": report["summary"], "sentences": report["results"]}
