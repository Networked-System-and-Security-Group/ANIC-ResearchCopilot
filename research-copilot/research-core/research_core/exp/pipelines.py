"""Experiment pipeline kinds (X2 env, X4 selftest, X5 run, X6 review, X7 analyze, X8 report) and the
`assemble_experiment` finalizer. They run in the rc-corpus server's background runner like every
pipeline; the experiment id comes from args.experiment or the run's inputs.experiment."""
from __future__ import annotations

import asyncio
from typing import Any

from ..pipelines import PipelineContext, pipeline
from ..runtime import register_finalizer
from ..textutil import clamp
from .executor import Executor
from .layout import configs_of, exp_rel, fill, ledger, plan_of, spec_of, xid_of
from .registry import env_manifest, runs_of, snapshot
from .report import analyze, write_report
from .review import run_review
from .selftest import run_once, run_selftest


def _executor(args: dict) -> Executor:
    return Executor.detect(args.get("executor", ""), args.get("image", ""))


@pipeline("exp_env", "X2 环境：检测容器运行时（podman/docker，运行时断网），按 Dockerfile 构建镜像（构建时联网），记录环境清单 env.json")
async def exp_env(ctx: PipelineContext, args: dict) -> dict:
    ws = ctx.ws
    xid = xid_of(ctx, args)
    spec = spec_of(ws, xid)
    ex = _executor(args)
    extra: dict[str, Any] = {}
    ok, err = True, ""
    if ex.runtime == "local" and spec.compute_tier not in ("A", "B"):
        ok, err = False, "没有容器运行时，算力等级 %s 的实验不能在本机运行；请安装 podman/docker 或改用 SSH 主机" % spec.compute_tier
    dockerfile = ws.path(exp_rel(xid, "Dockerfile"))
    if ok and ex.runtime != "local" and dockerfile.exists():
        tag = "rc-exp-%s" % xid.lower()
        ctx.progress("构建镜像 %s" % tag)
        proc = await asyncio.create_subprocess_exec(ex.runtime, "build", "-t", tag, "-f", str(dockerfile), str(ws.path(exp_rel(xid))),
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        log = out.decode("utf-8", "replace")
        ws.write_text(exp_rel(xid, "env_build.log"), log)
        if proc.returncode != 0:
            ok, err = False, "镜像构建失败：%s" % clamp(log[-600:], 600)
        else:
            ex.image = tag
            extra["image_built"] = tag
    elif ex.runtime == "local":
        extra["warning"] = "受限本机运行：只限制工作目录与超时，不隔离网络与进程，仅用于 A/B 级 CPU 实验"
    manifest = env_manifest(ex, extra)
    ws.write_json(exp_rel(xid, "env.json"), {"ok": ok, "error": err, **manifest})
    ledger(ws, xid, "env", ok=ok, runtime=ex.runtime, image=ex.image)
    return {"summary": "环境%s：%s%s" % ("就绪" if ok else "未就绪", ex.runtime, "（%s）" % err if err else ""), "outputs": [xid]}


@pipeline("exp_selftest", "X4 自检与试跑：通用自检、确认测试与期望判定、同种子复跑一致性、按试跑估算总耗时")
async def exp_selftest(ctx: PipelineContext, args: dict) -> dict:
    xid = xid_of(ctx, args)
    env = ctx.ws.read_json(exp_rel(xid, "env.json"), {}) or {}
    ex = Executor.detect(args.get("executor") or env.get("runtime", ""), env.get("image_built") or env.get("image") or "")
    res = await run_selftest(ctx, xid, ex, args)
    return {"summary": "自检%s；试跑 %s ms，预计总耗时 %ss%s" % ("通过" if res["passed"] else "未通过", res["pilot"]["ms"], res["pilot"]["est_total_s"],
                                                         "；问题：%s" % "；".join(res["problems"][:3]) if res["problems"] else ""), "outputs": [xid]}


@pipeline("exp_run", "X5 正式运行：配置×种子矩阵（已完成且代码未变的跳过），指标登记，失败有界重试，可取消")
async def exp_run(ctx: PipelineContext, args: dict) -> dict:
    ws = ctx.ws
    xid = xid_of(ctx, args)
    spec, plan = spec_of(ws, xid), plan_of(ws, xid)
    env = ws.read_json(exp_rel(xid, "env.json"), {}) or {}
    ex = Executor.detect(args.get("executor") or env.get("runtime", ""), env.get("image_built") or env.get("image") or "")
    from .contract import check_eval
    check_eval(ws, xid, stage="X5-run")
    sha = snapshot(ws, xid)["code_sha"]
    seeds = plan.get("seeds") or spec.seeds or [0]
    jobs = [(cfg, s) for cfg in configs_of(plan) for s in seeds]
    done = {(tuple(sorted((k, str(v)) for k, v in r.config.items() if k != "_kind")), r.seed) for r in runs_of(ws, xid) if r.status == "done" and r.code_sha == sha}
    retries = int(plan.get("retries", 1))
    timeout_s = float(plan.get("timeout_s") or 600)
    cancel = asyncio.Event()

    async def watch() -> None:
        while not cancel.is_set():
            if ctx.cancelled:
                cancel.set()
            await asyncio.sleep(1.0)

    watcher = asyncio.ensure_future(watch())
    ran = failed = skipped = 0
    try:
        for i, (cfg, seed) in enumerate(jobs, 1):
            if cancel.is_set():
                break
            key = (tuple(sorted((k, str(v)) for k, v in cfg.items())), seed)
            if key in done:
                skipped += 1
                continue
            cmd = fill(plan["command"], {**cfg, "seed": seed})
            for attempt in range(retries + 1):
                ctx.progress("运行 %d/%d：%s seed=%s%s" % (i, len(jobs), cfg, seed, "（重试 %d）" % attempt if attempt else ""))
                run, res, _ = await run_once(ws, xid, ex, cmd, cfg, seed, "main", spec.compute_tier, timeout_s, ctx.by(), cancel=cancel)
                if res.ok or res.killed:
                    break
                ledger(ws, xid, "run_failed", run=run.id, exit_code=res.exit_code, timed_out=res.timed_out, tail=clamp(res.tail(), 300))
            ran += 1
            failed += 0 if res.ok else 1
    finally:
        cancel.set()
        watcher.cancel()
    if ctx.cancelled:
        raise asyncio.CancelledError()
    total = len([r for r in runs_of(ws, xid) if r.status == "done" and r.code_sha == sha])
    return {"summary": "正式运行：新跑 %d（失败 %d），跳过已完成 %d；当前代码版本已完成 %d/%d" % (ran, failed, skipped, total, len(jobs)), "outputs": [xid]}


@pipeline("exp_review", "X6 审查：对照契约审查代码与结果，四条件裁决（原文、实际输入或位置、应得≠实际、修改要点），不满足的记入台账不采纳")
async def exp_review(ctx: PipelineContext, args: dict) -> dict:
    xid = xid_of(ctx, args)
    r = await run_review(ctx, xid, args)
    return {"summary": "审查第 %d 轮：%s；采纳 %d 条，不采纳 %d 条" % (r["rounds"], r["verdict"], len(r["adopted"]), len(r["not_adopted"])), "outputs": [xid]}


@pipeline("exp_analyze", "X7 分析：各配置多种子均值与置信区间、配对或 Welch 比较、效应量、按最小有意义差的三分判定")
async def exp_analyze(ctx: PipelineContext, args: dict) -> dict:
    xid = xid_of(ctx, args)
    a = analyze(ctx.ws, xid)
    from ..feedback import notification, summary_line
    fb = a.get("feedback") or {}
    note = notification(ctx.ws, experiment=xid, mark_seen=False)
    return {"summary": "分析：%s；%s" % ("；".join("%s=%s" % (h["id"], h["verdict"]) for h in a["hypotheses"]) or "无假设", summary_line(fb)),
            "outputs": [h["id"] for h in a["hypotheses"]], "experiment": xid,
            "feedback": {**note, "claims": fb.get("claims", []), "decisions": fb.get("decisions_flagged", [])}}


@pipeline("exp_report", "X8 报告：正文数字只用指标引用并由程序渲染，程序插入结果表与判定表，检查未溯源数字与过强措辞")
async def exp_report(ctx: PipelineContext, args: dict) -> dict:
    xid = xid_of(ctx, args)
    r = await write_report(ctx, xid, args)
    return {"summary": "报告%s（指标引用 %d 处%s）" % ("可溯源" if r["traceable"] else "未通过检查", r["metric_refs"],
                                               "；未溯源数字 %s；过强措辞 %s" % (r["untraced"][:5], r["strength_violations"]) if not r["traceable"] else ""),
            "outputs": [xid], "file": exp_rel(xid, "REPORT.md")}


@register_finalizer("assemble_experiment")
def assemble_experiment(ws: Any, state: dict) -> dict:
    xid = (state.get("inputs") or {}).get("experiment", "")
    level = state.get("level") or ""
    if not xid:
        return {"deliverable": None}
    head = "> 可交付级别：%s\n\n" % (level or "无")
    if level.startswith("E5") and ws.path(exp_rel(xid, "REPORT.md")).exists():
        body = ws.read_text(exp_rel(xid, "REPORT.md"))
    elif level.startswith("E4") or level.startswith("E3"):
        a = analyze(ws, xid)
        from .report import tables
        from ..verify.render import render_metric_refs
        body = render_metric_refs(ws, tables(ws, xid, a))[0]
    elif level.startswith("E2"):
        st = ws.read_json(exp_rel(xid, "selftest.json"), {}) or {}
        body = "## 自检结果\n\n- 通过：%s\n- 问题：%s\n- 试跑：%s\n" % (st.get("passed"), st.get("problems"), st.get("pilot"))
    elif level.startswith("E1"):
        body = "## 实验契约\n\n```json\n%s\n```\n" % ws.read_text(exp_rel(xid, "spec.json"))
    else:
        body = "尚未达到任何可交付级别。\n"
    ws.write_text(exp_rel(xid, "deliverable.md"), head + body)
    return {"deliverable": exp_rel(xid, "deliverable.md"), "deliverable_level": level or None}
