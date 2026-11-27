"""Idea pipeline kinds (design v0.2 §5.4.2): one per pipeline stage of the idea graph. Importing this
module also registers the `assemble_ideas` finalizer."""
from __future__ import annotations

from ..idea import assemble as _assemble  # noqa: F401  (registers the finalizer)
from ..idea.blueprint import run_blueprint
from ..idea.context import run_context
from ..idea.lenses import run_lenses
from ..idea.novelty import run_novelty
from ..idea.review import run_review
from ..idea.tournament import run_tournament
from ..idea.write import run_write
from . import PipelineContext, pipeline


@pipeline("idea_context", "I0 语境：载入缺口、未解冲突、矩阵、方法家族与卡片；有证据的缺口不足 3 个时补建（已有语料则抽取+综合，否则按 args.topic 跑 quick 档子集）")
async def idea_context(ctx: PipelineContext, args: dict) -> dict:
    return await run_context(ctx, args)


@pipeline("idea_lenses", "I1 发散与初筛：六种视角并行生成种子（挂缺口与证据），去重、评分口径打分，保留约 2×args.count")
async def idea_lenses(ctx: PipelineContext, args: dict) -> dict:
    return await run_lenses(ctx, args)


@pipeline("idea_blueprint", "I2 蓝图：为入围种子写 IdeaPlan，结构检查，问题映射到字段并定点改写")
async def idea_blueprint(ctx: PipelineContext, args: dict) -> dict:
    return await run_blueprint(ctx, args)


@pipeline("novelty", "I3 新颖性核查：按机制检索最近邻（课题语料 + 文献 API），逐维度对照并核对原文；已有人做的淘汰并留记录")
async def novelty(ctx: PipelineContext, args: dict) -> dict:
    return await run_novelty(ctx, args)


@pipeline("idea_review", "I4 评审：程序跨部分检查 + critic，意见映射到字段并定点改写 1–2 轮")
async def idea_review(ctx: PipelineContext, args: dict) -> dict:
    return await run_review(ctx, args)


@pipeline("idea_trial", "I5 试跑（可选）：为排名前 args.k（默认 2）的想法登记 A 级最小证伪实验（实现与运行用 exp_* 流水线）；"
                        "args.collect=true 时收集结果（支持 / 推翻 / 证据不足 / 未试跑）写入排序结果与想法，选择决策卡据此显示")
async def idea_trial(ctx: PipelineContext, args: dict) -> dict:
    from ..idea.trial import collect_trials, plan_trials
    k = int(args.get("k") or 2)
    if args.get("collect"):
        res = collect_trials(ctx.ws, k, by=ctx.by())
        return {"summary": "试跑结果：%s" % "；".join("%s %s" % (i, r["result"]) for i, r in res.items()), "outputs": list(res)}
    planned = plan_trials(ctx.ws, k, by=ctx.by())
    return {"summary": "已登记试跑实验：%s；实现并运行（exp_selftest → exp_run → exp_analyze，args.experiment）后用 args.collect=true 收集；"
                       "没有执行环境时直接收集，记为未试跑" % "、".join("%s→%s" % (p["idea"], p["experiment"]) for p in planned),
            "outputs": [p["experiment"] for p in planned]}


@pipeline("idea_tournament", "I5 排序：评分口径初始分 + 瑞士制成对比较（每对换位各评一次，不一致记平局）")
async def idea_tournament(ctx: PipelineContext, args: dict) -> dict:
    return await run_tournament(ctx, args)


@pipeline("idea_write", "I6 成文：按“现象→缺口→想法→检验→边界→新意”写 idea.md，论断核验、程序渲染引用、结果式措辞软化")
async def idea_write(ctx: PipelineContext, args: dict) -> dict:
    return await run_write(ctx, args)
