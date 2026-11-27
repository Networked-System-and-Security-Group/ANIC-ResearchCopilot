"""I6 idea document and the I7 experiment draft (design v0.2 §5.4.2).

I6: the chosen idea is written along the argument chain phenomenon → gap → idea → test → boundary →
novelty, sentence by sentence. Claims about papers carry evidence ids and go through the grounded
evidence checks (unsupported ones are fixed once or deleted); design sentences and observations need no
evidence but must not read as obtained results (the program softens such wording and counts it).
Citations are rendered by the program. Output: `ideas/<I-id>/idea.md` and `idea_check.json`.

I7: the minimal falsification experiment of the idea as an ExperimentSpec draft (contract fields and
hypotheses) for the experiment mode; the handoff refers to the idea and the draft file."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..resilience import FATAL, INPUT, RCError
from ..retrieval import Retriever
from ..schemas import Evidence, Gap, Idea, now_iso
from ..textutil import clamp
from ..verify.contract import SentenceClaim
from ..verify.render import render_markdown
from .common import RESULT_WORDS, active_ideas, idea_rel, plan_text, soften

SECTIONS = (("phenomenon", "现象"), ("gap", "缺口"), ("idea", "想法"), ("test", "检验"), ("boundary", "边界"), ("novelty", "新意"))


class Sent(BaseModel):
    text: str
    evidence: list[str] = Field(default_factory=list)
    kind: Literal["claim", "design", "observation", "transition"] = "claim"


class Section(BaseModel):
    key: str
    sentences: list[Sent] = Field(default_factory=list)


class DocOut(BaseModel):
    title: str = ""
    sections: list[Section] = Field(default_factory=list)


PROMPT = """把研究想法写成论证文档，按六节：phenomenon（现象）、gap（缺口）、idea（想法：洞见与机制）、test（检验：假设、证伪判据、最小实验）、
boundary（边界：前提、放弃判据、风险）、novelty（新意：与最近邻工作的差异，只写对照支持的部分）。
句子类型：claim（关于已有论文的事实，evidence 列证据 ID，只能用给出的 ID）、design（本想法的设计、设定或预测，不需证据，写成“拟/预期/将”）、
observation（待解释的现象）、transition。设计、预测与观察不得写成已获得的结果；不写参考文献编号。语言：%s。
只输出 JSON：{"title":"…","sections":[{"key":"phenomenon","sentences":[{"text":"…","evidence":["EV-…"],"kind":"claim"}]}]}"""


def chosen(ws: Any, args: dict, run_inputs: Optional[dict] = None) -> Idea:
    iid = args.get("idea") or (run_inputs or {}).get("idea") or ""
    if iid:
        idea = ws.get(iid)
        if not isinstance(idea, Idea):
            raise RCError(INPUT, "unknown idea %s" % iid, field_name="idea")
        return idea
    sel = [i for i in active_ideas(ws) if i.status == "selected"]
    if sel:
        return sel[-1]
    order = (ws.read_json("ideas/ranking.json", {}) or {}).get("order", [])
    for i in order:
        idea = ws.get(i)
        if isinstance(idea, Idea) and idea.status != "killed":
            return idea
    raise RCError(INPUT, "no idea selected: record the user's choice with rc_idea_select, or pass args.idea", field_name="idea")


def _pool(ws: Any, idea: Idea) -> list[str]:
    p = idea.plan
    ids = list(p.get("evidence", [])) + list(((p.get("mechanism") or {}).get("failure") or {}).get("evidence", []))
    for g in ws.get_many(idea.source_gaps):
        ids += list(getattr(g, "evidence", []) or [])
        ids += list(getattr(g, "pair", []) or [])
    for oid, _ in Retriever(ws).bm25(idea.title + " " + p.get("insight", ""), k=10, types=["evidence"]):
        ids.append(oid)
    return [i for i in dict.fromkeys(ids) if isinstance(ws.get(i), Evidence)][:30]


def _ev_lines(ws: Any, ids: list[str]) -> str:
    out = []
    for i in ids:
        e = ws.get(i)
        src = ws.get(e.pid)
        out.append("%s | %s | %s | %s" % (e.id, clamp(getattr(src, "title", ""), 60), e.subject, clamp(e.quote, 220)))
    return "\n".join(out)


async def write_idea(ctx: Any, idea: Idea, lang: str = "中文") -> dict:
    from ..survey.write import check_and_fix
    ws, llm = ctx.ws, ctx.llm
    pool = _pool(ws, idea)
    contrast = ws.read_json(idea_rel(idea.id, "contrast.json"), {}) or {}
    nov = "\n".join("- %s：%s（%s）" % (c["status"], c["claim"], c.get("why", "")) for c in contrast.get("claims", []))
    gaps = "\n".join("- %s %s" % (g.id, g.description) for g in ws.get_many(idea.source_gaps) if isinstance(g, Gap))
    body = "[想法蓝图]\n%s\n[来源缺口]\n%s\n[新颖性对照结论]\n%s\n[证据清单]\n%s" % (plan_text(idea.plan), gaps or "（无）", nov or "（未对照）", _ev_lines(ws, pool))
    try:
        out = await llm.chat_json("writer", [{"role": "system", "content": PROMPT % lang}, {"role": "user", "content": body}], DocOut,
                                  max_tokens=4000, prompt_id="idea_write@1")
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        out = DocOut()
    by_key = {s.key: s for s in out.sections}
    secs, log = [], []
    softened = 0
    for key, heading in SECTIONS:
        sents: list[SentenceClaim] = []
        results: list[dict] = []
        for s in (by_key[key].sentences if key in by_key else []):
            text = s.text.strip()
            if not text:
                continue
            if s.kind == "claim":
                claim = SentenceClaim(text=text, evidence=[e for e in s.evidence if e.startswith(("EV-", "CL-"))], kind="claim")
                keep, res, lg = await check_and_fix(ws, [claim], pool)
                log += lg
                if keep:
                    sents.append(keep[0])
                    results.append(res[0])
                continue
            if RESULT_WORDS.search(text):
                text = soften(text)
                softened += 1
                log.append({"action": "soften", "kind": s.kind, "text": s.text})
            sents.append(SentenceClaim(text=text, evidence=[], kind="transition"))
            results.append({"status": "n/a", "kind": s.kind, "problems": []})
        secs.append({"key": key, "heading": heading, "level": 2, "sentences": sents, "results": results})
    title = out.title.strip() or idea.title
    rendered = render_markdown(ws, secs)
    head = "# %s\n\n> 想法 %s · 状态 %s · 新颖性 %s\n\n" % (title, idea.id, idea.status, (idea.plan.get("novelty") or {}).get("verdict", "未对照"))
    claims = [r for s in secs for r in s["results"] if r.get("status") != "n/a"]
    unsupported = [r for r in claims if r.get("status") == "unsupported"]
    leftover = [s.text for sec in secs for s, r in zip(sec["sentences"], sec["results"]) if r.get("status") == "n/a" and RESULT_WORDS.search(s.text)]
    missing = [h for (k, h), sec in zip(SECTIONS, secs) if not sec["sentences"]]
    check = {"at": now_iso(), "idea": idea.id, "sentences": sum(len(s["sentences"]) for s in secs), "claims": len(claims),
             "supported": sum(1 for r in claims if r.get("status") in ("verified", "partial")), "unsupported": len(unsupported),
             "deleted": sum(1 for x in log if x.get("action") == "delete"), "softened": softened, "result_wording_left": leftover,
             "missing_sections": missing, "unknown_ids": rendered["unknown_ids"],
             "ok": not unsupported and not leftover and not missing and not rendered["unknown_ids"]}
    ws.write_text(idea_rel(idea.id, "idea.md"), head + rendered["markdown"])
    ws.write_json(idea_rel(idea.id, "idea_check.json"), {**check, "log": log})
    ws.write_json(idea_rel(idea.id, "evidence_map.json"), rendered["evidence_map"])
    return check


async def run_write(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for writing (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    inputs = {}
    if getattr(ctx, "run_id", ""):
        from ..runtime import RunManager
        try:
            inputs = RunManager(ws).load(ctx.run_id).get("inputs") or {}
        except RCError:
            inputs = {}
    idea = chosen(ws, args, inputs)
    ctx.progress("成文：%s" % clamp(idea.title, 40))
    check = await write_idea(ctx, idea, args.get("language") or "中文")
    return {"summary": "想法文档 %s：%d 句，论断 %d（支持 %d，删除 %d），软化措辞 %d 处，检查%s" % (
        idea.id, check["sentences"], check["claims"], check["supported"], check["deleted"], check["softened"], "通过" if check["ok"] else "未通过"),
        "outputs": [idea.id], "file": idea_rel(idea.id, "idea.md")}


def experiment_draft(ws: Any, idea: Idea) -> dict:
    """ExperimentSpec draft for the idea's minimal falsification experiment (rc_exp_create arguments)."""
    p = idea.plan
    me = p.get("minimal_experiment") or {}
    hyps = p.get("hypotheses") or []
    settings = (p.get("resources_risks") or {}).get("settings") or []
    metrics = [{"name": str(m), "direction": "max", "mde": None, "mde_basis": "", "primary": k == 0} for k, m in enumerate(me.get("metrics", []))]
    baselines = [{"name": str(b), "simple": False} for b in me.get("baselines", [])]
    spec = {
        "question": "%s：%s" % (idea.title, me.get("hypothesis", "H1")),
        "datasets": [{"name": me.get("data", ""), "version": "", "license": "", "split": "", "test_isolation": ""}] if me.get("data") else [],
        "baselines": baselines,
        "metrics": metrics,
        "fairness": "; ".join(h.get("fairness", "") for h in hyps if h.get("fairness")),
        "eval_unit": next((h.get("eval_unit") for h in hyps if h.get("eval_unit")), ""),
        "seeds": [0, 1, 2],
        "compute_tier": "A",
        "success_criteria": {"supported": "; ".join(h.get("prediction", "") for h in hyps[:1]), "refuted": "; ".join(h.get("falsify", "") for h in hyps[:1]),
                             "insufficient": "置信区间跨过最小有意义差"},
        "stop_rules": {"kill_criteria": p.get("kill_criteria", []), "cost": me.get("cost", ""), "scale": me.get("scale", "")},
        # C9: equal tuning budgets for the method and every baseline; evaluation code apart from src/ (locked at confirmation)
        "tuning": [{"method": m, "trials": None, "space": "", "config_source": ""} for m in ["ours"] + [b["name"] for b in baselines]],
        "evaluation": {"path": "eval"},
        # C10: the component the mechanism claims to change, to be ablated
        "ablations": [{"component": (p.get("mechanism") or {}).get("change", ""), "claim": clamp(str(p.get("insight", "")), 200),
                       "full": {}, "ablated": {}, "metric": metrics[0]["name"] if metrics else "", "split": ""}]
                     if (p.get("mechanism") or {}).get("change") else [],
    }
    hypotheses = [{"statement": h.get("statement", ""), "prediction": h.get("prediction", ""), "falsify": h.get("falsify", ""),
                   "eval_unit": h.get("eval_unit", ""), "rivals": ["%s（对照：%s）" % (r.get("explanation", ""), r.get("control", "")) for r in h.get("rivals", [])]}
                  for h in hyps]
    todo = []
    if not any(b["simple"] for b in baselines):
        todo.append("标出或补充一个简单替代对照（baselines[].simple=true）")
    if any(m["mde"] is None for m in metrics):
        todo.append("为每个指标填写最小有意义差 mde 与依据 mde_basis（paper / resource / pilot）")
    if not spec["datasets"]:
        todo.append("补充数据集（版本、许可、划分、测试集隔离）")
    todo.append("为被测方法与每个基线填写相同的调参预算（tuning：trials、space、config_source）")
    if spec["ablations"]:
        todo.append("为消融项填写完整配置与移除该组件的配置（ablations[].full / ablated，需在 plan.json 的矩阵中）")
    todo.append("评测代码写在 eval/（研究者确认契约时锁定，之后不能修改）")
    todo.append("核对指标方向 direction 与算力等级 compute_tier")
    draft = {"at": now_iso(), "idea": idea.id, "spec": spec, "hypotheses": hypotheses, "idea_ref": idea.id, "settings": settings, "todo": todo}
    ws.write_json(idea_rel(idea.id, "experiment_draft.json"), draft)
    return draft
