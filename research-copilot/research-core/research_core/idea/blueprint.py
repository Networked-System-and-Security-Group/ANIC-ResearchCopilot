"""I2 blueprint (design v0.2 §5.4.3, §5.4.5): an IdeaPlan for every shortlisted seed, the program's
structure check with problems mapped to fields, and one targeted rewrite per failing field (only that
field changes). Each plan becomes an Idea object (`ideas/ideas.jsonl`) mirrored to `ideas/<I-id>/plan.json`."""
from __future__ import annotations

import asyncio
from typing import Any

from ..resilience import FATAL, RCError
from ..schemas import Idea, now_iso
from ..textutil import clamp
from .common import PLAN_SCHEMA_HINT, IdeaPlan, check_plan, context_lines, fix_field, idea_rel, split_basis, valid_ids

PROMPT = """把研究想法种子展开成可检验的蓝图（IdeaPlan）。要求：
- source_gaps 写来源缺口或冲突 ID，evidence 写支撑证据 ID；只能用给出的 ID。
- mechanism：failure（现有方法为什么失败，附证据 ID）→ change（机制改变哪个环节）→ observable（预期出现的可观察变化，写成预测）。
- hypotheses：每条有 prediction、falsify（证伪判据）、eval_unit、rivals（对立解释与对立对照 control）、fairness。
- minimal_experiment：能证伪 H1 的最小实验（data、baselines、metrics、scale、cost）；kill_criteria：出现哪些结果就放弃。
- resources_risks.settings 中每个数值设定写 basis：paper（论文）、resource（资源约束）或 pilot（预实验）。
- related_roles：相关论文的角色（core/evaluation/baseline/limitation），interfaces：成对说明接口是否兼容。
- novelty_claims：本想法的新颖点（将与最近邻工作逐条对照）。
- 观察与预期不写成已获得的结果。
只输出 JSON，结构：%s"""


def _context(ws: Any, pack: dict, seed: dict) -> str:
    gaps = [g for g in pack.get("gaps", []) if g["id"] in seed.get("gaps", [])] or pack.get("gaps", [])[:8]
    pids = {getattr(ws.get(e), "pid", "") for e in seed.get("evidence", [])}
    cards = [c for c in pack.get("cards", []) if c["pid"] in pids] + [c for c in pack.get("cards", []) if c["pid"] not in pids][:8]
    return context_lines(ws, {"gaps": gaps, "conflicts": [c for c in pack.get("conflicts", []) if c["id"] in seed.get("gaps", [])], "cards": cards})


async def build_plan(ctx: Any, seed: dict, pack: dict) -> dict:
    """Plan, check, targeted rewrite of failing fields, check again; returns {plan, check, rewrites}."""
    ws, llm = ctx.ws, ctx.llm
    material = _context(ws, pack, seed)
    body = "[种子]%s\n%s\n[来源]%s %s\n[可引用的材料]\n%s" % (seed["title"], seed.get("insight", ""), seed.get("gaps", []), seed.get("evidence", []), material)
    try:
        out = await llm.chat_json("planner", [{"role": "system", "content": PROMPT % PLAN_SCHEMA_HINT}, {"role": "user", "content": body}], IdeaPlan,
                                  max_tokens=3500, prompt_id="idea_plan@1")
        plan = out.model_dump()
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        plan = IdeaPlan(title=seed["title"], insight=seed.get("insight", ""), source_gaps=seed.get("gaps", []), evidence=seed.get("evidence", [])).model_dump()
    plan["title"] = plan.get("title") or seed["title"]
    # the seed's sources are the floor of the plan's sources
    plan["source_gaps"] = list(dict.fromkeys(valid_ids(ws, plan.get("source_gaps", []), ("G-", "CF-")) + seed.get("gaps", [])))
    plan["evidence"] = list(dict.fromkeys(valid_ids(ws, plan.get("evidence", []), ("EV-",)) + seed.get("evidence", [])))
    split_basis(ws, plan)
    problems = check_plan(ws, plan)
    rewrites = []
    for field in dict.fromkeys(p["field"] for p in problems):
        value = await fix_field(llm, plan, field, [p["problem"] for p in problems if p["field"] == field], material)
        if value is not None:
            plan[field] = value
            rewrites.append(field)
    if rewrites:
        split_basis(ws, plan)
        problems = check_plan(ws, plan)
    return {"plan": plan, "check": {"ok": not [p for p in problems if p["severity"] == "high"], "problems": problems, "at": now_iso()}, "rewrites": rewrites}


async def run_blueprint(ctx: Any, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    if llm is None:
        raise RCError(FATAL, "no model configured for blueprints (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    pack = ws.read_json("ideas/context.json", {}) or {}
    seeds = {s["id"]: s for s in ws.read_jsonl("ideas/seeds.jsonl")}
    wanted = list(args.get("seeds") or (ws.read_json("ideas/shortlist.json", {}) or {}).get("shortlist", []))
    todo = [seeds[i] for i in wanted if i in seeds]
    if not todo:
        raise RCError("input", "no shortlisted seeds: run idea_lenses first (or pass args.seeds)", field_name="seeds")
    done_seeds = {i.plan.get("seed") for i in ws.query("idea") if isinstance(i, Idea)}
    sem = asyncio.Semaphore(int(args.get("concurrency") or 3))
    made: list[Idea] = []
    n = 0

    async def one(seed: dict) -> None:
        nonlocal n
        if seed["id"] in done_seeds and not args.get("redo"):
            return
        async with sem:
            ctx.check_cancel()
            res = await build_plan(ctx, seed, pack)
            plan = {**res["plan"], "seed": seed["id"], "lenses": seed.get("lenses", [seed.get("lens")]), "check": res["check"], "rewrites": res["rewrites"]}
            idea = ws.put(Idea(title=clamp(plan["title"], 200), plan=plan, source_gaps=plan["source_gaps"]), by=ctx.by())
            ws.write_json(idea_rel(idea.id, "plan.json"), plan)
            made.append(idea)  # type: ignore[arg-type]
            n += 1
            ctx.progress("蓝图 %d/%d" % (n, len(todo)))

    await asyncio.gather(*(one(s) for s in todo))
    ok = sum(1 for i in made if i.plan["check"]["ok"])
    return {"summary": "蓝图 %d 个，结构检查通过 %d，定点改写字段 %d 处" % (len(made), ok, sum(len(i.plan["rewrites"]) for i in made)),
            "outputs": sorted(i.id for i in made), "file": "ideas/ideas.jsonl"}
