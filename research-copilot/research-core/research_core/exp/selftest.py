"""X4 self-test and pilot (design v0.2 §5.3.3 (2)(3)(5)).

General checks: the pilot runs and exits 0 within its timeout; it reports metrics, including every
primary metric of the contract; the code has no placeholders; re-running the same seed gives the same
metrics (for deterministic code). Confirmation tests: the agent lists inputs with hand-computed
expectations in plan.json; the program runs them on this code version. A mismatch gets one expectation
judgement (is the code or the expectation wrong?); inputs whose expectation was wrong go to
`expectations.json` and are never re-checked. The pilot's time × the planned runs must fit the budget."""
from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel

from ..resilience import FATAL, RCError
from ..schemas import now_iso
from ..textutil import clamp
from .executor import Executor, Limits
from .layout import configs_of, exp_rel, expectations, fill, ledger, plan_of, spec_of
from .metrics import register
from .registry import new_run, snapshot

PLACEHOLDER = re.compile(r"\bTODO\b|NotImplementedError|raise NotImplemented|<placeholder>|FIXME|\bpass\s*#\s*placeholder", re.I)


class ExpectJudgement(BaseModel):
    wrong: Literal["code", "expectation", "unclear"] = "unclear"
    reason: str = ""


JUDGE = """一个确认测试的程序输出与手算期望不一致。根据测试说明、命令、期望与实际输出，判断是代码错了（code）还是期望算错了（expectation），无法判断写 unclear。
只输出 JSON：{"wrong":"code|expectation|unclear","reason":"…"}"""


def _same(actual: str, expected: str, tol: float = 1e-6) -> bool:
    a, e = actual.strip(), str(expected).strip()
    try:
        return abs(float(a) - float(e)) <= tol * max(1.0, abs(float(e)))
    except ValueError:
        return a == e


async def run_once(ws: Any, xid: str, executor: Executor, cmd: str, config: dict, seed: Optional[int], kind: str, tier: str,
                   timeout_s: float, by: Optional[dict], cancel: Any = None) -> tuple[Any, Any, list]:
    env = ws.read_json(exp_rel(xid, "env.json"), {}) or {}
    run = new_run(ws, xid, config, seed, cmd, env, by=by, kind=kind)
    run.status, run.started_at = "running", now_iso()
    ws.put(run, by=by)
    out = ws.path(exp_rel(xid, "runs", run.id))
    data = ws.path(exp_rel(xid, "data"))
    from .contract import eval_dir, eval_intact
    ed = eval_dir(ws, xid)
    res = await executor.run(cmd, ws.path(exp_rel(xid)), out, data=data if data.is_dir() else None,
                             limits=Limits(timeout_s=timeout_s), compute_tier=tier, cancel=cancel, readonly=[ed] if ed.is_dir() else None)
    run.status = "done" if res.ok else ("stopped" if res.killed else "failed")
    if run.status == "done" and not eval_intact(ws, xid):
        # the run changed the locked evaluation code: its numbers are not admitted
        run.status = "failed"
        from .layout import ledger
        ledger(ws, xid, "eval_modified_during_run", run=run.id)
    run.exit_code, run.ended_at = res.exit_code, now_iso()
    ws.put(run, by=by)
    ws.write_json(exp_rel(xid, "runs", run.id, "config.json"), {"config": config, "seed": seed, "cmd": cmd, "ms": res.ms, "timed_out": res.timed_out})
    ms = register(ws, run, out, by=by) if run.status == "done" else []
    return run, res, ms


async def run_selftest(ctx: Any, xid: str, executor: Executor, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    spec, plan = spec_of(ws, xid), plan_of(ws, xid)
    by = ctx.by()
    problems: list[str] = []
    checks: dict[str, Any] = {}
    from .contract import check_eval
    checks["evaluation"] = check_eval(ws, xid, stage="X4-selftest")   # locks on first use; refuses a changed evaluation
    snap = snapshot(ws, xid)
    if not snap["n_files"]:
        problems.append("src 为空")
    # placeholders
    src = ws.path(exp_rel(xid, "src"))
    ph = [str(p.relative_to(src)) for p in src.rglob("*.py") if p.name != "rcmetric.py" and PLACEHOLDER.search(p.read_text(encoding="utf-8", errors="replace"))]
    checks["placeholders"] = ph
    if ph:
        problems.append("代码含占位符：%s" % "、".join(ph[:5]))
    # pilot
    pilot = plan.get("pilot") or {}
    seeds = pilot.get("seeds") or (plan.get("seeds") or spec.seeds or [0])[:1]
    cfg = {**(configs_of(plan)[0]), **(pilot.get("config") or {})}
    cmd = fill(pilot.get("command") or plan["command"], {**cfg, "seed": seeds[0]})
    timeout_s = float(pilot.get("timeout_s") or plan.get("timeout_s") or 600)
    ctx.progress("试跑：%s" % clamp(cmd, 80))
    run1, res1, ms1 = await run_once(ws, xid, executor, cmd, cfg, seeds[0], "pilot", spec.compute_tier, timeout_s, by)
    checks["pilot_run"] = {"run": run1.id, "exit_code": res1.exit_code, "timed_out": res1.timed_out, "ms": res1.ms}
    if not res1.ok:
        problems.append("试跑失败（exit %s%s）：%s" % (res1.exit_code, "，超时" if res1.timed_out else "", clamp(res1.tail(), 600)))
    names = {m.name for m in ms1}
    primary = [m.get("name") for m in spec.metrics if m.get("primary", True) and m.get("name")]
    missing = [n for n in primary if n not in names]
    checks["metrics"] = sorted(names)
    if res1.ok and not ms1:
        problems.append("试跑没有报告任何指标（用 rcmetric.rc_metric 或写 metrics.json）")
    elif missing:
        problems.append("缺少主指标：%s" % "、".join(missing))
    # determinism
    if res1.ok and ms1 and plan.get("deterministic", True):
        run2, res2, ms2 = await run_once(ws, xid, executor, cmd, cfg, seeds[0], "pilot", spec.compute_tier, timeout_s, by)
        a = {(m.name, m.split): m.value for m in ms1}
        b = {(m.name, m.split): m.value for m in ms2}
        diff = [k[0] for k in a if k not in b or abs(a[k] - b[k]) > 1e-9 * max(1.0, abs(a[k]))]
        checks["determinism"] = {"rerun": run2.id, "differs": diff}
        if diff:
            problems.append("同一种子复跑结果不同：%s（若本就不确定，在 plan.json 设 deterministic=false）" % "、".join(diff[:5]))
    # confirmation tests
    wrong = expectations(ws, xid)
    confirm_out = []
    for t in plan.get("confirm") or []:
        name = t.get("name") or t.get("cmd", "")[:40]
        if name in wrong:
            confirm_out.append({"name": name, "skipped": "期望已判定有误，不再核对"})
            continue
        run_t, res_t, _ = await run_once(ws, xid, executor, t["cmd"], {"confirm": name}, None, "confirm", spec.compute_tier, float(t.get("timeout_s", 120)), by)
        actual = (res_t.stdout.read_text(encoding="utf-8", errors="replace").strip().splitlines() or [""])[-1]
        rec: dict[str, Any] = {"name": name, "expected": t.get("expect"), "actual": clamp(actual, 200), "ok": res_t.ok and _same(actual, t.get("expect", "")),
                               "run": run_t.id}
        if not res_t.ok:
            rec["crash"] = clamp(res_t.tail(), 400)
            problems.append("确认测试 %s 运行失败" % name)
        elif not rec["ok"]:
            j = ExpectJudgement()
            if llm is not None:
                try:
                    j = await llm.chat_json("critic", [{"role": "system", "content": JUDGE},
                                                       {"role": "user", "content": "说明：%s\n命令：%s\n期望：%s\n实际：%s" % (t.get("why", ""), t["cmd"], t.get("expect"), actual)}],
                                            ExpectJudgement, max_tokens=300, prompt_id="exp_expect@1")
                except RCError as exc:
                    if exc.error_class == FATAL:
                        raise
            rec["judgement"] = j.model_dump()
            if j.wrong == "expectation":
                wrong[name] = {"input": name, "expected": t.get("expect"), "actual": actual, "reason": j.reason, "at": now_iso()}
                ledger(ws, xid, "expectation_wrong", test=name, reason=j.reason)
            else:
                problems.append("确认测试 %s：期望 %s，实际 %s%s" % (name, t.get("expect"), clamp(actual, 80), "（判定代码有误）" if j.wrong == "code" else ""))
        confirm_out.append(rec)
    ws.write_json(exp_rel(xid, "expectations.json"), {"wrong": list(wrong.values())})
    # time budget
    n_runs = len(configs_of(plan)) * len(plan.get("seeds") or spec.seeds or [0])
    budget_s = float(plan.get("budget_s") or (spec.stop_rules or {}).get("max_wall_s") or 3600)
    est = res1.ms / 1000.0 * n_runs * float(plan.get("scale_factor", 1.0))
    pilot_rec = {"ms": res1.ms, "planned_runs": n_runs, "est_total_s": round(est, 1), "budget_s": budget_s, "within_budget": res1.ok and est <= budget_s}
    if res1.ok and est > budget_s:
        problems.append("按试跑估算总耗时 %.0fs 超过预算 %.0fs：缩小矩阵或规模，或回到方案阶段" % (est, budget_s))
    out = {"at": now_iso(), "passed": not problems, "problems": problems, "checks": checks, "confirm": confirm_out, "pilot": pilot_rec,
           "code_sha": snap["code_sha"], "executor": executor.describe()}
    ws.write_json(exp_rel(xid, "selftest.json"), out)
    return out
