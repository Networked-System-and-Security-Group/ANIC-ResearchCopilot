"""Pipelines shared by all modes: parse, reason, conflicts, index maintenance, embeddings."""
from __future__ import annotations

import asyncio

from ..conflicts import detect_claims, detect_numeric
from ..entities import EntityRegistry
from ..parse import parse_paper
from ..reasoning import ChainEngine
from ..retrieval import CONTENT_TYPES, EmbeddingStore, Retriever
from . import PipelineContext, pipeline


@pipeline("parse", "解析工作区中尚未解析（或指定）的论文 PDF，登记表格中的实体")
async def parse_all(ctx: PipelineContext, args: dict) -> dict:
    ws = ctx.ws
    pids = args.get("pids") or [s.id for s in ws.query("source") if s.pdf_path and (args.get("force") or not ws.path("corpus/papers/%s/parse_report.json" % s.id).exists())]
    reports, failed = [], []
    reg = EntityRegistry(ws)
    for i, pid in enumerate(pids, 1):
        ctx.check_cancel()
        ctx.progress("%d/%d %s" % (i, len(pids), pid))
        try:
            rep = await asyncio.to_thread(parse_paper, ws, pid, by=ctx.by())
            reports.append({"pid": pid, "passages": rep["passages"], "tables": rep["tables"], "figures": rep["figures"], "formulas": rep["formulas"],
                            "quality": rep["quality"]})
            src = ws.get(pid)
            for t in ws.query("table", pid=pid):
                reg.from_table(t, getattr(src, "title", ""))
        except Exception as exc:  # noqa: BLE001  - one bad PDF must not stop the batch
            failed.append({"pid": pid, "error": str(exc)[:300]})
    return {"summary": "解析 %d 篇，失败 %d 篇" % (len(reports), len(failed)), "reports": reports, "failed": failed,
            "outputs": [r["pid"] for r in reports]}


@pipeline("reason", "证据链多跳推理：args.question（必填）、force_multihop、allow_external")
async def reason(ctx: PipelineContext, args: dict) -> dict:
    eng = ChainEngine(ctx.ws, ctx.llm, max_hops=int(args.get("max_hops", 4)), max_calls=int(args.get("max_calls", 12)),
                      allow_external=bool(args.get("allow_external")), by=ctx.by())
    chain = await eng.run(args["question"], force_multihop=args.get("force_multihop"))
    return {"summary": "推理链 %s：%s" % (chain.id, "，".join("%s=%s" % (h.id, h.status) for h in chain.hops)),
            "chain": chain.model_dump(mode="json"), "outputs": [chain.id]}


@pipeline("conflicts", "检测数值冲突；args.claims=true 时再用模型判定论断冲突")
async def conflicts(ctx: PipelineContext, args: dict) -> dict:
    found = detect_numeric(ctx.ws)
    if args.get("claims") and ctx.llm is not None:
        found += await detect_claims(ctx.ws, ctx.llm, max_pairs=int(args.get("max_pairs", 40)))
    return {"summary": "新发现冲突 %d 个" % len(found), "conflicts": [c.id for c in found], "outputs": [c.id for c in found]}


@pipeline("rebuild_index", "从文件重建 SQLite 索引（索引损坏或手工改过文件后使用）")
async def rebuild(ctx: PipelineContext, args: dict) -> dict:
    counts = await asyncio.to_thread(ctx.ws.rebuild_index)
    return {"summary": "索引已重建：%s" % counts, "counts": counts}


@pipeline("embed", "为语料计算向量（需要 RC_EMBED_MODEL）")
async def embed(ctx: PipelineContext, args: dict) -> dict:
    r = Retriever(ctx.ws, ctx.llm)
    n = await r.ensure_embeddings(EmbeddingStore(ctx.ws), args.get("types") or CONTENT_TYPES)
    return {"summary": "新增向量 %d 条" % n}
