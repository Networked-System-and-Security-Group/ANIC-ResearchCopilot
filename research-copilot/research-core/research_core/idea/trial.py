"""Trial runs in idea screening (overall plan §3.5.3; implementation plan C7) and the researcher's
first-of-its-kind judgement (C6b).

Trial: after ranking (I5), the top k ideas (default 2) each get their minimal falsification experiment
registered with rc-exp at compute tier A (`plan_trials`); the agent implements and runs it with the
experiment pipelines (exp_selftest → exp_run → exp_analyze, args.experiment). `collect_trials` attaches
each result to the ranking and the idea: supported / refuted / insufficient from the experiment's
statistical verdict, with the metric ids its numbers come from, or "not_run" with the reason (no
execution environment, not implemented, failed). A missing trial never blocks; the selection decision
card shows every result.

First-of-its-kind: the program only claims "not found among the retrieved works"; whether an idea is
first of its kind is the researcher's judgement, recorded through a decision card (`judge_first`)."""
from __future__ import annotations

from typing import Any, Optional

from ..exp.layout import exp_rel
from ..memory import Memory
from ..resilience import INPUT, RCError
from ..schemas import ExperimentSpec, Idea, now_iso
from ..textutil import clamp
from .common import idea_rel

RANKING = "ideas/ranking.json"
FIRST = ("first_in_scope", "not_first", "undecided")
FIRST_LABEL = {"first_in_scope": "研究者判断：首创（在其所知范围内）", "not_first": "研究者判断：非首创", "undecided": "研究者暂不判断"}


def _ranking(ws: Any) -> dict:
    r = ws.read_json(RANKING, None)
    if not isinstance(r, dict) or not r.get("order"):
        raise RCError(INPUT, "no ranking yet: run I5 (idea_tournament) first", field_name="ranking")
    return r


def plan_trials(ws: Any, k: int = 2, by: Optional[dict] = None) -> list[dict]:
    """Register (or reuse) a tier-A trial experiment for each of the top-k ranked ideas."""
    from ..exp.registry import create_experiment
    from .write import experiment_draft
    out = []
    for iid in _ranking(ws)["order"][:max(0, k)]:
        idea = ws.get(iid)
        if not isinstance(idea, Idea) or idea.status == "killed":
            continue
        trial = idea.plan.get("trial") or {}
        if trial.get("experiment") and isinstance(ws.get(trial["experiment"]), ExperimentSpec):
            out.append({"idea": iid, "experiment": trial["experiment"], "new": False})
            continue
        draft = experiment_draft(ws, idea)
        spec = {**draft["spec"], "compute_tier": "A", "stop_rules": {**draft["spec"].get("stop_rules", {}), "trial_for": iid}}
        x = create_experiment(ws, spec, draft["hypotheses"] or [{"statement": idea.title, "prediction": "", "falsify": ""}], by=by)
        idea.plan["trial"] = {"experiment": x["experiment"], "status": "planned", "at": now_iso()}
        ws.put(idea, by=by)
        out.append({"idea": iid, "experiment": x["experiment"], "new": True})
    return out


def trial_result(ws: Any, xid: str) -> dict:
    a = ws.read_json(exp_rel(xid, "analysis.json"), None)
    if not isinstance(a, dict) or not a.get("hypotheses"):
        runs = [r for r in ws.query("run") if getattr(r, "experiment", "") == xid]
        why = "未实现或未运行" if not runs else "运行未完成分析（%d 次运行，失败 %d）" % (len(runs), sum(1 for r in runs if r.status == "failed"))
        env = ws.read_json(exp_rel(xid, "env.json"), {}) or {}
        if env and not env.get("ok", True):
            why = "无可用执行环境：%s" % clamp(str(env.get("error", "")), 120)
        return {"experiment": xid, "result": "not_run", "reason": why, "metrics": []}
    h = a["hypotheses"][0]
    from ..exp.registry import metrics_of
    run_ids = {r.id for r in ws.query("run") if getattr(r, "experiment", "") == xid and r.status == "done"}
    return {"experiment": xid, "result": h["verdict"], "reason": h.get("reason", ""), "hypothesis": h["id"],
            "metrics": [m.id for m in metrics_of(ws, run_ids)][:20], "runs": len(run_ids)}


def collect_trials(ws: Any, k: int = 2, by: Optional[dict] = None) -> dict:
    """Attach trial results to `ideas/ranking.json` and to each idea; ideas without a trial are "not_run"."""
    ranking = _ranking(ws)
    results = {}
    for iid in ranking["order"][:max(0, k)]:
        idea = ws.get(iid)
        if not isinstance(idea, Idea):
            continue
        xid = (idea.plan.get("trial") or {}).get("experiment")
        res = trial_result(ws, xid) if xid else {"experiment": "", "result": "not_run", "reason": "没有试跑实验", "metrics": []}
        res["at"] = now_iso()
        idea.plan["trial"] = {**(idea.plan.get("trial") or {}), **res, "status": "done" if res["result"] != "not_run" else "not_run"}
        ws.put(idea, by=by)
        results[iid] = res
    for row in ranking.get("table", []):
        if row.get("id") in results:
            row["trial"] = results[row["id"]]
    ranking["trials"] = {"k": k, "at": now_iso(), "results": results}
    ws.write_json(RANKING, ranking)
    return results


TRIAL_LABEL = {"supported": "试跑支持", "refuted": "试跑推翻", "insufficient": "试跑证据不足", "not_run": "未试跑"}


def selection_proposal(ws: Any) -> dict:
    """Decision card for choosing the idea to pursue, with every trial result in view."""
    r = ws.read_json(RANKING, {}) or {}
    rows = r.get("table", [])[:5]
    if not rows:
        return {}
    lines = []
    for x in rows:
        t = x.get("trial")
        lines.append("%s《%s》%.1f 分%s" % (x["id"], clamp(x.get("title", ""), 40), x.get("points", 0),
                                         "，%s（%s）" % (TRIAL_LABEL.get(t["result"], t["result"]), t.get("experiment") or "—") if t else ""))
    best = next((x for x in rows if (x.get("trial") or {}).get("result") != "refuted"), rows[0])
    refuted = [x["id"] for x in rows if (x.get("trial") or {}).get("result") == "refuted"]
    return {"suggestion": "推进 %s《%s》" % (best["id"], clamp(best.get("title", ""), 50)),
            "reason": "排序与试跑结果：%s%s" % ("；".join(lines), "。%s 的试跑结果推翻了其预测" % "、".join(refuted) if refuted else ""),
            "evidence": [m for x in rows for m in ((x.get("trial") or {}).get("metrics") or [])[:3]][:12],
            "alternatives": [{"option": "推进 %s《%s》" % (x["id"], clamp(x.get("title", ""), 40)),
                              "impact": TRIAL_LABEL.get((x.get("trial") or {}).get("result", ""), "未试跑")} for x in rows if x is not best][:3]
                            or [{"option": "暂不推进，回到发散", "impact": "重新生成想法"}],
            "judge": ["试跑规模小，结果只是初步信号：是否据此调整选择", "被推翻的想法是否值得修改后再试"]}


def judge_first(ws: Any, iid: str, decision_id: str, judgement: str, by: Optional[dict] = None) -> dict:
    """Record the researcher's first-of-its-kind judgement; it must come from a decision card about this idea."""
    if judgement not in FIRST:
        raise RCError(INPUT, "judgement must be one of %s" % ", ".join(FIRST), field_name="judgement")
    idea = ws.get(iid)
    if not isinstance(idea, Idea):
        raise RCError(INPUT, "unknown idea %s" % iid, field_name="idea")
    try:
        dec = Memory(ws).get(decision_id)
    except RCError:
        raise RCError(INPUT, "unknown decision %s: open a decision card about %s first" % (decision_id, iid), field_name="decision_id") from None
    if dec.get("status") != "active" or iid not in (dec.get("refs") or []) or dec.get("by", "researcher") != "researcher":
        raise RCError(INPUT, "decision %s is not the researcher's active decision about %s" % (decision_id, iid), field_name="decision_id")
    idea.plan["first_judgement"] = {"judgement": judgement, "label": FIRST_LABEL[judgement], "by": "researcher", "decision": decision_id,
                                    "reason": clamp(dec.get("reason") or dec.get("chosen", ""), 300), "at": now_iso(),
                                    "scope": (idea.plan.get("novelty") or {}).get("scope", "")}
    ws.put(idea, by=by)
    ws.write_json(idea_rel(iid, "plan.json"), idea.plan)
    return {"idea": iid, "first_judgement": idea.plan["first_judgement"]}
