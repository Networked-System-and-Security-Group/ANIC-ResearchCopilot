"""X6 review with the four-condition rule (design v0.2 §5.3.3 (4)).

A critic reviews the code and results against the contract. A finding drives a change only when all four
hold: (1) it quotes the contract or material verbatim, (2) it names a concrete input that was run or a file
location that exists, (3) it gives an expected and an actual value that differ, (4) it says what to change.
Everything else is recorded in the ledger as "not adopted" and the code stays as it is."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..resilience import FATAL, RCError
from ..schemas import now_iso
from ..textutil import clamp, normalize
from .layout import exp_rel, ledger, spec_of
from .registry import metrics_of, runs_of

MAX_CODE = 14000


class Finding(BaseModel):
    issue: str
    quote: str = ""                       # verbatim from the contract / protocol / material
    location: str = ""                    # run id, input name, or src/<file>[:line]
    expected: str = ""
    actual: str = ""
    fix: str = ""
    severity: Literal["high", "medium", "low"] = "medium"


class ReviewOut(BaseModel):
    findings: list[Finding] = Field(default_factory=list)
    summary: str = ""


PROMPT = """你是严格的实验审查者。对照实验契约审查代码与结果：数据泄漏、在测试集上调参、对照不公平（数据/信息/预算/调参机会不同）、
指标实现错误、种子与重复不足、结论超出证据。每条问题必须给出：
- quote：契约、方案或材料中的原文（逐字）；
- location：实际跑过的运行 ID / 输入名，或 src/<文件>:<行号>；
- expected 与 actual：应得值与实际值（不同）；
- fix：修改要点。
给不出这四项的问题不要写。只输出 JSON：{"findings":[{"issue":"…","quote":"…","location":"…","expected":"…","actual":"…","fix":"…","severity":"high|medium|low"}],"summary":"…"}"""


def _code(src: Path) -> str:
    out, size = [], 0
    for p in sorted(src.rglob("*.py")):
        if "__pycache__" in p.parts or p.name == "rcmetric.py":
            continue
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        body = "\n".join("%4d %s" % (i, l) for i, l in enumerate(lines, 1))
        chunk = "### src/%s\n%s" % (p.relative_to(src), body)
        if size + len(chunk) > MAX_CODE:
            out.append("### src/%s（略，%d 行）" % (p.relative_to(src), len(lines)))
            continue
        out.append(chunk)
        size += len(chunk)
    return "\n\n".join(out)


def check_finding(f: Finding, material: str, ws: Any, xid: str, run_ids: set[str]) -> list[str]:
    """Which of the four conditions fail (empty = adopted)."""
    fails = []
    if not f.quote.strip() or normalize(f.quote) not in normalize(material):
        fails.append("1:原文不可核对")
    loc = f.location.strip()
    ok_loc = False
    if loc:
        head = loc.split(":", 1)[0].strip()
        if head in run_ids or head.startswith("RUN-") and head in run_ids:
            ok_loc = True
        elif head.startswith("src/"):
            p = ws.path(exp_rel(xid, head))
            if p.is_file():
                ok_loc = True
                if ":" in loc:
                    try:
                        ok_loc = 1 <= int(loc.split(":", 1)[1].split("-")[0]) <= len(p.read_text(encoding="utf-8", errors="replace").splitlines())
                    except ValueError:
                        ok_loc = True
        else:
            confirm = {t.get("name") for t in (ws.read_json(exp_rel(xid, "plan.json"), {}) or {}).get("confirm") or []}
            ok_loc = head in confirm
    if not ok_loc:
        fails.append("2:位置不存在或未实际运行")
    if not f.expected.strip() or not f.actual.strip() or normalize(f.expected) == normalize(f.actual):
        fails.append("3:应得值与实际值缺失或相同")
    if not f.fix.strip():
        fails.append("4:缺修改要点")
    return fails


async def run_review(ctx: Any, xid: str, args: dict) -> dict:
    ws, llm = ctx.ws, ctx.llm
    spec = spec_of(ws, xid)
    prev = ws.read_json(exp_rel(xid, "review.json"), {}) or {}
    rounds = int(prev.get("rounds", 0)) + 1
    max_rounds = int((spec.stop_rules or {}).get("review_rounds", 2))
    if llm is None:
        raise RCError(FATAL, "no model configured for the review (set RC_LLM_BASE_URL / RC_LLM_MODELS)")
    material = "\n".join([ws.read_text(exp_rel(xid, "spec.json")), ws.read_text(exp_rel(xid, "protocol.md")), ws.read_text(exp_rel(xid, "plan.json")),
                          "\n".join(ws.read_text(str(p.relative_to(ws.root))) for p in ws.path(exp_rel(xid, "materials")).glob("*.md")) if ws.path(exp_rel(xid, "materials")).is_dir() else ""])
    runs = runs_of(ws, xid, kind="")
    run_ids = {r.id for r in runs}
    res_lines = []
    for r in runs_of(ws, xid):
        ms = metrics_of(ws, {r.id})
        res_lines.append("%s %s seed=%s %s: %s" % (r.id, {k: v for k, v in r.config.items() if k != "_kind"}, r.seed, r.status,
                                                   ", ".join("%s%s=%.4g" % (m.name, "/" + m.split if m.split else "", m.value) for m in ms)))
    selftest = ws.read_json(exp_rel(xid, "selftest.json"), {}) or {}
    body = "[契约与方案]\n%s\n\n[代码]\n%s\n\n[运行结果]\n%s\n\n[自检]\n%s" % (
        clamp(material, 8000), _code(ws.path(exp_rel(xid, "src"))), "\n".join(res_lines[-60:]) or "（无）",
        clamp(str({k: selftest.get(k) for k in ("passed", "problems", "confirm")}), 2000))
    try:
        out = await llm.chat_json("critic", [{"role": "system", "content": PROMPT}, {"role": "user", "content": body}], ReviewOut,
                                  max_tokens=3000, prompt_id="exp_review@1")
    except RCError as exc:
        if exc.error_class == FATAL:
            raise
        out = ReviewOut(summary="审查输出无法解析")
    adopted, rejected = [], []
    for f in out.findings:
        fails = check_finding(f, material, ws, xid, run_ids)
        rec = {**f.model_dump(), "fails": fails}
        (rejected if fails else adopted).append(rec)
        if fails:
            ledger(ws, xid, "review_not_adopted", issue=clamp(f.issue, 200), fails=fails)
    high = [a for a in adopted if a["severity"] == "high"]
    if not adopted:
        verdict = "pass"
    elif rounds >= max_rounds:
        verdict = "pass_with_limits" if not high else "revise"
    else:
        verdict = "revise"
    review = {"at": now_iso(), "rounds": rounds, "max_rounds": max_rounds, "verdict": verdict, "adopted": adopted, "not_adopted": rejected,
              "summary": out.summary, "rounds_exhausted": rounds >= max_rounds and verdict != "pass", "history": (prev.get("history") or []) + [
                  {"round": rounds, "adopted": len(adopted), "not_adopted": len(rejected), "verdict": verdict}]}
    ws.write_json(exp_rel(xid, "review.json"), review)
    return review
