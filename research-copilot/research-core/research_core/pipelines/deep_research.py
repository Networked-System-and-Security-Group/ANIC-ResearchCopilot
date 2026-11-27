"""Deep Research pipeline kinds (design v0.2 §5.2.3): one per pipeline stage of the deep-research graph,
plus the outline draft the R6 agent stage starts from. Importing this module also registers the
`assemble_survey` finalizer."""
from __future__ import annotations

from ..survey import assemble as _assemble  # noqa: F401  (registers the finalizer)
from ..survey.extract import run_extract
from ..survey.outline import run_outline
from ..survey.retrieve import run_retrieve
from ..survey.review import run_review
from ..survey.screen import run_screen
from ..survey.synthesize import run_synthesize
from ..survey.write import run_write
from . import PipelineContext, pipeline


@pipeline("retrieve", "R2 覆盖驱动检索：查询矩阵、种子、有界滚雪球、饱和停止、召回探针（读 brief/query_plan.json）")
async def retrieve(ctx: PipelineContext, args: dict) -> dict:
    return await run_retrieve(ctx, args)


@pipeline("screen", "R3 两级筛选：标题摘要逐需求判定（原文依据）→ 不确定者全文精读重判；按深度档纳入")
async def screen(ctx: PipelineContext, args: dict) -> dict:
    return await run_screen(ctx, args)


@pipeline("extract", "R4 解析与证据抽取：全文获取与解析、表格实体与单元格证据、论文卡片（主体感知）、缺维补读、证据核验")
async def extract(ctx: PipelineContext, args: dict) -> dict:
    return await run_extract(ctx, args)


@pipeline("synthesize", "R5 综合：方法家族、时间线、可比性对比矩阵、冲突与成因、研究缺口（args.claims=true 加做论断冲突）")
async def synthesize(ctx: PipelineContext, args: dict) -> dict:
    return await run_synthesize(ctx, args)


@pipeline("outline", "R6 大纲草稿：论断优先（章节→论断→证据），需求→章节映射；写入 report/outline.json 供修改与确认")
async def outline(ctx: PipelineContext, args: dict) -> dict:
    return await run_outline(ctx, args)


@pipeline("write", "R7 写作：分节句级写作、程序渲染引用、守卫与修复、冲突与缺口专节、覆盖提示（args.sections 只重写指定节）")
async def write(ctx: PipelineContext, args: dict) -> dict:
    return await run_write(ctx, args)


@pipeline("review", "R8 审查：最终引用核验并删除未获支持的句子、逐需求符合度、参考文献、证据映射与证据视图")
async def review(ctx: PipelineContext, args: dict) -> dict:
    return await run_review(ctx, args)


@pipeline("incremental", "增量重跑：新纳入或 args.pids 手动加入的论文抽取证据，复用已有卡片重做综合，报告新增的列、冲突、缺口与需要重写的章节")
async def incremental(ctx: PipelineContext, args: dict) -> dict:
    from ..survey.incremental import run_incremental
    return await run_incremental(ctx, args)
