"""Topic results bundle (implementation plan F4; overall plan §3.8 "成果与导出").

One zip with what a topic produced — question card, survey, lineage, core papers, ideas with their novelty
contrast, experiment reports with the reproduction comparison, retrieval protocol, run report and trust
statistics — stamped with the generation time and the running version.

Every number the exporter writes carries its source on the same line: a workspace object id (resolved in
`data/objects.jsonl`) or a bundle file with a JSON pointer, written `〔来源 data/<file>#/<pointer>〕`.
`check(files)` verifies each number against its sources and each object id against the bundled objects,
using only the bundle (so a reader can re-check a downloaded bundle: `python -m research_core.export check
<zip>`). Files under `deliverables/` are copies of the workspace's own reports; their numbers were checked
when they were written (survey verification, experiment report check) and the manifest records that state.

The overview refreshes the bundle when its inputs changed (`maybe_export`, at most every MIN_INTERVAL_S
per workspace; a pipeline end forces the check); the overview page's export button downloads
`report/export/rc-results.zip`. `rc_export` regenerates on request.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Iterable, Optional

from .buildinfo import build_info
from .schemas import now_iso

EXPORT_DIR = "report/export"
ZIP = "report/export/rc-results.zip"
LATEST = "report/export/latest.json"
ROOT = "rc-results"
MIN_INTERVAL_S = 30.0
MAX_COPY_BYTES = 5_000_000
_LAST: dict[str, float] = {}

#: Inputs whose change makes the bundle stale (workspace-relative globs; report/export is never an input).
INPUT_GLOBS = [
    "RC.md", "brief/*.jsonl", "evidence/*.jsonl", "analysis/*.json", "analysis/*.jsonl", "report/*.json", "report/*.md",
    "ideas/*.json", "ideas/*.jsonl", "ideas/*/*.json", "ideas/*/*.md", "experiments/*.jsonl", "experiments/*/*.json",
    "experiments/*/*.md", "handoffs/*.jsonl", ".rc/feedback.json", ".rc/memory/decisions.jsonl", ".rc/runs/*/state.json",
    "corpus/papers/*/meta.json",
]
#: Object stores bundled in data/objects.jsonl (paper text, tables and figures stay in the workspace).
OBJECT_TYPES = ["qcard", "requirement", "source", "evidence", "claim", "relation", "conflict", "gap", "chain", "idea", "hypothesis",
                "experiment", "run", "metric", "handoff", "entity"]
#: Workspace reports copied as they are (relative globs).
DELIVERABLES = ["report/survey.md", "report/protocol.md", "report/run_report.md", "report/deliverable.md", "ideas/deliverable.md",
                "ideas/*/idea.md", "experiments/*/REPORT.md"]
#: Workspace data files copied under data/ (relative globs).
DATA = ["report/survey.json", "report/protocol.json", "analysis/lineage.json", "analysis/core_papers.json", "analysis/taxonomy.json",
        "ideas/ranking.json", "ideas/*/contrast.json", "experiments/*/analysis.json", "experiments/*/reproduction.json",
        "experiments/*/report_check.json", ".rc/feedback.json", ".rc/memory/decisions.jsonl"]

ID_RE = re.compile(r"\b(?:PS|EQ|EN|EV|RQ|CL|CHN|CF|RUN|HO|RL|DEC|FB|P|T|F|C|G|I|H|X|M|Q)-\d{4}(?:-\d+)*\b")
REF_RE = re.compile(r"〔来源 ([^〕]+)〕")
_MASK = [re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][0-9:.]+(?:Z|[+-]\d{2}:?\d{2})?)?"),     # dates and times
         re.compile(r"\b[0-9a-f]{7,64}\b"),                                              # hashes and commits
         re.compile(r"\b[A-Za-z][A-Za-z_]*[-_./@][\w./@-]*\d[\w./@-]*"),                 # identifiers with digits (run-…, eval_x@1)
         re.compile(r"\bv?\d+\.\d+\.\d+\b")]                                             # versions
_NUM_RE = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?%?")

STATUS = {"confirmed": "已确认", "draft": "草稿", "verified": "全文核验通过", "partial": "部分支持", "unverifiable": "仅摘要可定位",
          "unsupported": "不支持", "model_knowledge": "模型知识", "pending": "未核验", "n/a": "不适用"}
IDEA_STATUS = {"draft": "草稿", "reviewed": "已评审", "selected": "已选中", "testing": "检验中", "supported": "实验支持", "refuted": "实验反驳",
               "insufficient": "证据不足", "killed": "已否决"}
VERDICT = {"supported": "支持", "refuted": "反驳", "insufficient": "证据不足", "untested": "未检验"}
EFFECT = {"strengthens": "加强", "weakens": "削弱", "overturns": "推翻"}
STRENGTH = {"establish": "确立", "show": "表明", "suggest": "提示", "conjecture": "推测"}
RELATION = {"improves": "改进", "compares": "对比", "extends": "沿用", "refutes": "反驳", "combines": "组合", "related": "相关"}
LOCATED = {"verified": "原句已定位", "pending": "未定位", "failed": "定位失败"}
NOVELTY = {"novel": "在检索到的工作中未见相同工作", "incremental": "与最相近工作相比为增量改进", "done": "已有相同工作", "needs_check": "待人工核对"}
TRIAL = {"supported": "支持", "refuted": "反驳", "insufficient": "证据不足", "not_run": "未运行"}
REPRO = {"reproduced": "复现", "gap": "有差距", "not_run": "未运行"}
CAUSE = {"randomness": "随机性", "setting": "设置（按假设取值）", "version": "版本", "unknown": "未明，需人工分析"}


# ── inputs ─────────────────────────────────────────────────────────────────
def _glob(ws: Any, patterns: Iterable[str]) -> list[str]:
    out: list[str] = []
    root = Path(ws.root)
    for pat in patterns:
        for p in sorted(root.glob(pat)):
            rel = p.relative_to(root).as_posix()
            if p.is_file() and not rel.startswith(EXPORT_DIR) and rel not in out:
                out.append(rel)
    return out


def fingerprint(ws: Any) -> str:
    """Hash of the inputs' names, sizes and modification times, and of the running version."""
    h = hashlib.sha256(json.dumps(build_info(), sort_keys=True).encode())
    root = Path(ws.root)
    for rel in _glob(ws, INPUT_GLOBS):
        st = (root / rel).stat()
        h.update(("%s|%d|%d\n" % (rel, st.st_size, st.st_mtime_ns)).encode())
    return h.hexdigest()[:20]


# ── rendering helpers ──────────────────────────────────────────────────────
def src(path: str, pointer: str = "") -> str:
    """Source marker for a bundle file (and JSON pointer) on the line it backs."""
    return "〔来源 %s%s〕" % (path, "#" + pointer if pointer else "")


def _cell(v: Any) -> str:
    return str(v if v not in (None, "") else "—").replace("|", "\\|").replace("\n", " ")


def _num(v: Any, nd: int = 3) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, float):
        return ("%." + str(nd) + "f") % v if abs(v - round(v)) > 1e-9 else str(int(round(v)))
    return str(v)


def _pct(v: Any) -> str:
    return "—" if not isinstance(v, (int, float)) else "%d%%" % round(v * 100)


def _jsonl_rows(text: str) -> list[Any]:
    out = []
    for line in text.splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


# ── sections ───────────────────────────────────────────────────────────────
class _Ctx:
    def __init__(self, ws: Any) -> None:
        self.ws = ws
        self.objs: dict[str, dict] = {}
        for t in OBJECT_TYPES:
            try:
                for o in ws.query(t):
                    self.objs[o.id] = o.model_dump(mode="json")
            except Exception:  # noqa: BLE001
                continue

    def j(self, rel: str, default: Any = None) -> Any:
        return self.ws.read_json(rel, default)

    def title(self, pid: str) -> str:
        o = self.objs.get(pid) or {}
        return o.get("title") or pid


def _question(c: _Ctx) -> Optional[str]:
    cards = [o for o in c.objs.values() if o.get("type") == "qcard"]
    if not cards:
        return None
    q = cards[-1]
    lines = ["# 研究问题卡", "", "%s · %s · 修改记录 %d 条（%s）" % (q["id"], STATUS.get(q.get("status", ""), q.get("status", "")), len(q.get("history") or []), q["id"]), ""]
    for label, key in (("研究对象", "object"), ("问题", "question"), ("范围", "scope"), ("评价标准", "criteria")):
        lines.append("- **%s：** %s（%s）" % (label, q.get(key) or "（未填）", q["id"]))
    near = q.get("nearest") or []
    if near:
        lines += ["", "## 最相近工作及区别", "", "| 工作 | 区别 | 依据 |", "|---|---|---|"]
        for n in near:
            ref = n.get("ref") or n.get("pid") or n.get("evidence") or n.get("id") or n.get("external") or ""
            lines.append("| %s | %s | %s %s |" % (_cell(n.get("title") or c.title(ref)), _cell(n.get("difference") or n.get("diff")), _cell(ref), q["id"]))
    if q.get("open_points"):
        lines += ["", "## 待澄清", ""] + ["- %s（%s）" % (p, q["id"]) for p in q["open_points"]]
    return "\n".join(lines) + "\n"


def _survey(c: _Ctx) -> Optional[str]:
    sv = c.j("report/survey.json")
    if not sv:
        return None
    f = "data/report/survey.json"
    secs = sv.get("sections") or []
    lines = ["# 综述", "", "全文见 `deliverables/report/survey.md`；逐句证据见 `%s`。" % f, "",
             "共 %d 节 %s。" % (len(secs), src(f, "/sections")), "", "| 节 | 句子数 | 来源 |", "|---|---|---|"]
    for i, s in enumerate(secs):
        lines.append("| %s | %d | %s |" % (_cell(s.get("heading")), len(s.get("sentences") or []), src(f, "/sections/%d/sentences" % i)))
    ver = sv.get("verification") or {}
    if ver:
        lines += ["", "## 核验", "", "句子 %s 条 %s；降级 %s，删除 %s %s。" % (_num(ver.get("sentences")), src(f, "/verification/sentences"),
                                                                   _num(ver.get("downgraded", 0)), _num(ver.get("removed", 0)), src(f, "/verification"))]
        for k, v in (ver.get("by_status") or {}).items():
            lines.append("- %s：%s %s" % (STATUS.get(k, k), _num(v), src(f, "/verification/by_status/%s" % k)))
    scope = (sv.get("scope") or {}).get("text")
    if scope:
        lines += ["", "**范围说明：** %s %s" % (scope, src(f, "/scope"))]
    return "\n".join(lines) + "\n"


def _lineage(c: _Ctx) -> Optional[str]:
    lin = c.j("analysis/lineage.json")
    if not lin:
        return None
    f = "data/analysis/lineage.json"
    st = lin.get("stats") or {}
    lines = ["# 技术脉络", "", "论文 %s 篇，关系 %s 条（有类型 %s 条），分支 %s 个 %s。" % (
        _num(st.get("papers")), _num(st.get("relations")), _num(st.get("typed")), _num(st.get("branches")), src(f, "/stats")), ""]
    if st.get("by_kind"):
        lines += ["| 关系类型 | 条数 | 来源 |", "|---|---|---|"]
        lines += ["| %s | %s | %s |" % (RELATION.get(k, k), _num(v), src(f, "/stats/by_kind/%s" % _esc(k))) for k, v in st["by_kind"].items()]
    fams = lin.get("families") or []
    if fams:
        lines += ["", "## 方法家族", "", "| 家族 | 论文数 | 最早 | 最新 | 成员 | 来源 |", "|---|---|---|---|---|---|"]
        for i, fa in enumerate(fams):
            lines.append("| %s | %d | %s | %s | %s | %s |" % (_cell(fa.get("name")), len(fa.get("papers") or []), _cell(fa.get("first")), _cell(fa.get("latest")),
                                                          " ".join(fa.get("papers") or []), src(f, "/families/%d" % i)))
    edges = lin.get("edges") or []
    if edges:
        lines += ["", "## 关系（每条有引用处原句）", "", "| 关系 | 引用方 → 被引方 | 类型 | 成立条件 | 原句状态 |", "|---|---|---|---|---|"]
        for e in edges[:60]:
            lines.append("| %s | %s → %s | %s | %s | %s |" % (e.get("id"), e.get("src"), e.get("dst"), RELATION.get(e.get("kind", ""), _cell(e.get("kind"))),
                                                             _cell(e.get("condition")), LOCATED.get(e.get("status", ""), e.get("status", ""))))
        if len(edges) > 60:
            lines.append("\n另有 %d 条见 `%s` %s。" % (len(edges) - 60, f, src(f, "/edges")))
    return "\n".join(lines) + "\n"


def _core(c: _Ctx) -> Optional[str]:
    cp = c.j("analysis/core_papers.json")
    if not cp:
        return None
    f = "data/analysis/core_papers.json"
    papers = [p for p in cp.get("papers") or [] if p.get("state") != "removed"]
    lines = ["# 核心论文", "", "状态：%s；共 %d 篇 %s。核心论文按角色识别，由研究者确认。" % (
        "研究者已确认" if cp.get("status") == "confirmed" else "待研究者确认", len(papers), src(f, "/papers")), "",
        "| 论文 | 年份 | 家族 | 角色 | 状态 | 来源 |", "|---|---|---|---|---|---|"]
    for i, p in enumerate(cp.get("papers") or []):
        if p.get("state") == "removed":
            continue
        roles = "、".join(r.get("label", r.get("role", "")) if isinstance(r, dict) else str(r) for r in p.get("roles") or [])
        lines.append("| %s %s | %s | %s | %s | %s | %s |" % (p.get("pid"), _cell(p.get("title")), _num(p.get("year")), _cell(p.get("family")), _cell(roles),
                                                          _cell(p.get("state")), src(f, "/papers/%d" % i)))
    return "\n".join(lines) + "\n"


def _ideas(c: _Ctx) -> Optional[str]:
    ideas = [o for o in c.objs.values() if o.get("type") == "idea"]
    if not ideas:
        return None
    rk = c.j("ideas/ranking.json", {}) or {}
    trials = ((rk.get("trials") or {}).get("results")) or {}
    lines = ["# 想法与查新对照", "", "新颖性只主张“在检索到的工作中未见”；是否首创由研究者判断。", ""]
    if rk.get("order"):
        lines += ["排序：%s %s" % (" > ".join(rk["order"]), src("data/ideas/ranking.json", "/order")), ""]
    for i in ideas:
        iid = i["id"]
        plan = i.get("plan") or {}
        lines += ["## %s %s" % (iid, i.get("title", "")), "",
                  "- 状态：%s（%s）" % (IDEA_STATUS.get(i.get("status", ""), i.get("status", "")), iid)]
        if i.get("source_gaps"):
            lines.append("- 来源缺口：%s" % " ".join(i["source_gaps"]))
        if i.get("kill_reason"):
            lines.append("- 否决原因：%s（%s）" % (i["kill_reason"], iid))
        ct = c.j("ideas/%s/contrast.json" % iid)
        if ct:
            f = "data/ideas/%s/contrast.json" % iid
            sc = ct.get("scope") or {}
            scope_txt = sc.get("text") if isinstance(sc, dict) else str(sc)
            lines.append("- 查新：检索 %d 条查询，对照 %d 项最相近工作 %s" % (len(ct.get("queries") or []), len(ct.get("neighbours") or []), src(f)))
            if scope_txt:
                lines.append("- 查新范围：%s %s" % (scope_txt, src(f, "/scope")))
            lines.append("- 对照结论：%s；原文核对 %s/%s 条 %s" % (NOVELTY.get(ct.get("verdict") or "", _cell(ct.get("verdict"))), _num((ct.get("quotes") or {}).get("verified")),
                                                           _num((ct.get("quotes") or {}).get("total")), src(f, "/quotes")))
            for k, n in enumerate(ct.get("neighbours") or []):
                lines.append("  - %s %s（%s）%s" % (n.get("ref"), _cell(n.get("title")), _num(n.get("year")), src(f, "/neighbours/%d" % k)))
        fj = plan.get("first_judgement")
        if fj:
            lines.append("- %s（%s，%s）" % (fj.get("label", ""), fj.get("decision", ""), iid))
        tr = trials.get(iid)
        if tr:
            lines.append("- 试跑：%s%s %s" % (TRIAL.get(tr.get("result", ""), tr.get("result", "—")), "（%s）" % tr["reason"] if tr.get("reason") else "",
                                           src("data/ideas/ranking.json", "/trials/results/%s" % iid)))
        lines.append("")
    return "\n".join(lines) + "\n"


def _experiments(c: _Ctx) -> Optional[str]:
    exps = [o for o in c.objs.values() if o.get("type") == "experiment"]
    if not exps:
        return None
    fb = c.j(".rc/feedback.json", {}) or {}
    lines = ["# 实验报告与复现对比", "", "报告中的数字由程序从运行日志填入；完整报告见 `deliverables/experiments/<编号>/REPORT.md`。", ""]
    for x in exps:
        xid = x["id"]
        lines += ["## %s %s" % (xid, x.get("question", "")), ""]
        ev = x.get("evaluation") or {}
        lines.append("- 评测锁定：%s（%s）" % ("已锁定" if ev.get("sha") else "未锁定", xid))
        lines.append("- 随机种子 %d 个（%s）" % (len(x.get("seeds") or []), xid))
        a = c.j("experiments/%s/analysis.json" % xid)
        if a:
            f = "data/experiments/%s/analysis.json" % xid
            lines.append("- 运行 %s 次，指标 %s 条 %s" % (_num(a.get("runs")), _num(a.get("metrics")), src(f)))
            hyps = a.get("hypotheses") or []
            if hyps:
                lines += ["", "| 假设 | 判定 | 理由 | 来源 |", "|---|---|---|---|"]
                for k, h in enumerate(hyps):
                    lines.append("| %s | %s | %s | %s |" % (h.get("id"), VERDICT.get(h.get("verdict", ""), h.get("verdict", "")), _cell(h.get("reason")), src(f, "/hypotheses/%d" % k)))
            arms = a.get("arms") or []
            if arms:
                lines += ["", "| 组别 | 指标 | 划分 | 次数 | 均值 | 标准差 | 95% 置信区间 | 来源 |", "|---|---|---|---|---|---|---|---|"]
                for k, r in enumerate(arms):
                    ci = r.get("ci95") or []
                    lines.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (_cell(r.get("label")), _cell(r.get("metric")), _cell(r.get("split")), _num(r.get("n")),
                                                                          _num(r.get("mean")), _num(r.get("sd")),
                                                                          "[%s, %s]" % (_num(ci[0]), _num(ci[1])) if len(ci) == 2 else "—", src(f, "/arms/%d" % k)))
            abl = a.get("ablations") or []
            if abl:
                lines += ["", "| 消融 | 组件 | 判定 | 解读 | 来源 |", "|---|---|---|---|---|"]
                for k, b in enumerate(abl):
                    lines.append("| %s | %s | %s | %s | %s |" % (b.get("id"), _cell(b.get("component")), VERDICT.get(b.get("verdict", ""), b.get("verdict", "")),
                                                              _cell(b.get("reading")), src(f, "/ablations/%d" % k)))
        rp = c.j("experiments/%s/reproduction.json" % xid)
        if rp:
            f = "data/experiments/%s/reproduction.json" % xid
            s = rp.get("summary") or {}
            lines += ["", "### 复现对比", "", "目标 %s 个：复现 %s，有差距 %s，未运行 %s %s。" % (_num(s.get("targets")), _num(s.get("reproduced")), _num(s.get("gaps")),
                                                                                _num(s.get("not_run")), src(f, "/summary")),
                      "", "| 证据 | 指标 | 原文数值 | 我们的结果 | 差值 | 容差 | 状态 | 差距原因 | 来源 |", "|---|---|---|---|---|---|---|---|---|"]
            for k, t in enumerate(rp.get("targets") or []):
                ours = t.get("ours") or {}
                lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                    t.get("evidence"), _cell(t.get("metric")), _num((t.get("paper") or {}).get("value")), _num(ours.get("mean")), _num(t.get("diff")),
                    _num(t.get("tolerance")), REPRO.get(t.get("status", ""), _cell(t.get("status"))), CAUSE.get(t.get("cause") or "", _cell(t.get("cause"))),
                    src(f, "/targets/%d" % k)))
            for k, asm in enumerate(rp.get("assumptions") or []):
                lines.append("- 假设 %s：%s = %s（依据：%s）%s" % (asm.get("id"), _cell(asm.get("detail")), _cell(asm.get("value")), _cell(asm.get("basis")),
                                                          src(f, "/assumptions/%d" % k)))
        changes = [(k, ch) for k, ch in enumerate(fb.get("changes") or []) if ch.get("experiment") == xid]
        if changes:
            lines += ["", "### 回流到文献论断", "", "| 变化 | 作用 | 对象 | 理由 | 来源 |", "|---|---|---|---|---|"]
            for k, ch in changes:
                lines.append("| %s | %s | %s | %s | %s |" % (ch.get("id"), EFFECT.get(ch.get("effect", ""), ch.get("effect", "")), " ".join(ch.get("targets") or []),
                                                          _cell(ch.get("reason")), src("data/.rc/feedback.json", "/changes/%d" % k)))
        lines.append("")
    return "\n".join(lines) + "\n"


def _protocol(c: _Ctx) -> Optional[str]:
    p = c.j("report/protocol.json")
    if not p:
        return None
    f = "data/report/protocol.json"
    fl = p.get("flow") or {}
    lines = ["# 检索协议", "", "完整协议见 `deliverables/report/protocol.md`（若有）与 `%s`。" % f, "",
             "- 检索来源：%s；检索时间：%s %s" % ("、".join(p.get("sources") or []) or "—", p.get("searched_at") or "—", src(f)),
             "- 识别 %s → 初筛通过 %s → 全文筛选 %s → 纳入 %s（排除 %s，备选 %s）%s" % (
                 _num(fl.get("identified")), _num(fl.get("prefilter_passed")), _num(fl.get("screened")), _num(fl.get("included")),
                 _num(fl.get("excluded")), _num(fl.get("reserve")), src(f, "/flow")),
             "- 停止原因：%s %s" % (p.get("stop_reason") or "—", src(f, "/stop_reason"))]
    for k, v in (p.get("channels") or {}).items():
        lines.append("- 途径 %s：%s 篇 %s" % (k, _num(v), src(f, "/channels/%s" % k)))
    me = p.get("missing_estimate") or {}
    if me.get("text"):
        lines.append("- 漏检估计：%s %s" % (me["text"], src(f, "/missing_estimate")))
    for k, r in enumerate(p.get("exclusion_reasons") or []):
        if isinstance(r, dict):
            lines.append("- 排除原因 %s：%s %s" % (_cell(r.get("reason")), _num(r.get("n") or r.get("count")), src(f, "/exclusion_reasons/%d" % k)))
    return "\n".join(lines) + "\n"


def _runs(c: _Ctx) -> tuple[Optional[str], list[dict]]:
    runs = []
    d = Path(c.ws.root) / ".rc" / "runs"
    if d.is_dir():
        for p in sorted(d.iterdir()):
            f = p / "state.json"
            if f.exists():
                try:
                    s = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                runs.append({k: s.get(k) for k in ("run_id", "mode", "graph", "status", "level", "stage", "started_at", "ended_at")})
    if not runs and not c.ws.path("report/run_report.md").exists():
        return None, runs
    lines = ["# 运行报告", "", "运行报告全文见 `deliverables/report/run_report.md`（若有）；每次运行的步骤轨迹在工作区 `.rc/runs/<运行>/`。", ""]
    if runs:
        lines += ["| 运行 | 模式 | 阶段图 | 状态 | 开始 | 结束 |", "|---|---|---|---|---|---|"]
        lines += ["| %s | %s | %s | %s | %s | %s |" % (r.get("run_id"), _cell(r.get("mode")), _cell(r.get("graph")), _cell(r.get("status")),
                                                 _cell(r.get("started_at")), _cell(r.get("ended_at"))) for r in runs]
    return "\n".join(lines) + "\n", runs


def _trust(c: _Ctx) -> tuple[str, dict]:
    """Trust statistics, derived from the objects; data/trust.json lists the ids behind every count."""
    groups: dict[str, dict[str, list[str]]] = {"evidence": {}, "claims": {}, "relations": {}, "feedback": {}}
    for o in c.objs.values():
        t = o.get("type")
        if t == "evidence" and not o.get("_deleted"):
            groups["evidence"].setdefault((o.get("verify") or {}).get("status") or "pending", []).append(o["id"])
        elif t == "claim":
            groups["claims"].setdefault(o.get("strength") or "—", []).append(o["id"])
        elif t == "relation":
            groups["relations"].setdefault(o.get("status") or "pending", []).append(o["id"])
    for ch in (c.j(".rc/feedback.json", {}) or {}).get("changes") or []:
        groups["feedback"].setdefault(ch.get("effect", "—"), []).append(ch.get("id", ""))
    f = "data/trust.json"
    label = {"evidence": "证据核验状态", "claims": "论断强度", "relations": "关系原句定位", "feedback": "实验回流"}
    lines = ["# 可信统计", "", "每个计数都列出对应的对象编号，见 `%s`。" % f, ""]
    for g, by in groups.items():
        if not by:
            continue
        lines += ["## %s" % label[g], "", "| 状态 | 数量 | 来源 |", "|---|---|---|"]
        for k, ids in sorted(by.items()):
            name = {"claims": STRENGTH, "relations": LOCATED, "feedback": EFFECT}.get(g, STATUS).get(k, k)
            lines.append("| %s | %d | %s |" % (name, len(ids), src(f, "/%s/%s" % (g, _esc(k)))))
        lines.append("")
    sv = (c.j("report/survey.json", {}) or {}).get("verification") or {}
    if sv:
        lines.append("综述核验：降级 %s 句，删除 %s 句 %s。" % (_num(sv.get("downgraded", 0)), _num(sv.get("removed", 0)), src("data/report/survey.json", "/verification")))
    return "\n".join(lines) + "\n", groups


def _esc(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


SECTIONS = [("01-question.md", "研究问题卡", _question), ("02-survey.md", "综述", _survey), ("03-lineage.md", "技术脉络", _lineage),
            ("04-core-papers.md", "核心论文", _core), ("05-ideas.md", "想法与查新对照", _ideas), ("06-experiments.md", "实验报告与复现对比", _experiments),
            ("07-protocol.md", "检索协议", _protocol)]


# ── traceability check (bundle only) ───────────────────────────────────────
_MISSING = object()
_META = ("rev", "created_by", "created_at", "updated_at", "links", "at")


def _pointer(doc: Any, ptr: str) -> Any:
    """Value at a JSON pointer, or _MISSING."""
    cur = doc
    for raw in [p for p in ptr.split("/") if p != ""]:
        key = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, list):
            try:
                cur = cur[int(key)]
            except (ValueError, IndexError):
                return _MISSING
        elif isinstance(cur, dict):
            if key not in cur:
                return _MISSING
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _leaves(v: Any, out: list[float]) -> list[float]:
    if isinstance(v, bool):
        return out
    if isinstance(v, (int, float)):
        out.append(float(v))
    elif isinstance(v, str):
        out += [float(m.group(0).rstrip("%")) for m in _NUM_RE.finditer(v)]
    elif isinstance(v, dict):
        for x in v.values():
            _leaves(x, out)
    elif isinstance(v, list):
        out.append(float(len(v)))
        for x in v:
            _leaves(x, out)
    return out


def _matches(token: str, values: list[float]) -> bool:
    pct = token.endswith("%")
    t = token.rstrip("%")
    x = float(t)
    nd = len(t.split(".")[1]) if "." in t else 0
    tol = 0.5 * 10 ** -nd + 1e-9
    for v in values:
        if abs(x - v) <= tol or abs(x - round(v, nd)) <= 1e-9:
            return True
        if pct and abs(x - v * 100) <= tol:
            return True
    return False


def _resolver(files: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    ids: dict[str, Any] = {}
    for row in _jsonl_rows(files.get("data/objects.jsonl", "")):
        if isinstance(row, dict) and row.get("id"):
            ids[row["id"]] = row
    for row in _jsonl_rows(files.get("data/.rc/memory/decisions.jsonl", "")):
        if isinstance(row, dict) and str(row.get("id", "")).startswith("DEC-"):
            ids[row["id"]] = row
    try:
        for ch in json.loads(files.get("data/.rc/feedback.json") or "{}").get("changes") or []:
            ids[ch.get("id", "")] = ch
    except ValueError:
        pass
    docs: dict[str, Any] = {}
    for path, text in files.items():
        if path.endswith(".json"):
            try:
                docs[path] = json.loads(text)
            except ValueError:
                continue
        elif path.endswith(".jsonl"):
            docs[path] = _jsonl_rows(text)
    return ids, docs


def check(files: dict[str, str], number_paths: Optional[Iterable[str]] = None) -> dict:
    """Check a bundle: every object id resolves; every number in the generated files (`number_paths`; default
    README.md and sections/) matches a source marked on its line (a JSON pointer value, a list length, or a
    number inside a cited object)."""
    ids, docs = _resolver(files)
    paths = list(number_paths) if number_paths is not None else [p for p in files if p == "README.md" or p.startswith("sections/")]
    out: dict[str, Any] = {"files": len(paths), "numbers": 0, "untraced": [], "ids": 0, "unresolved": [], "bad_sources": []}
    seen_ids: set[str] = set()
    for path in sorted(files):
        if not path.endswith(".md"):
            continue
        all_lines = files[path].splitlines()
        for n, line in enumerate(all_lines, 1):
            header = n < len(all_lines) and re.fullmatch(r"\s*\|?[-:| ]+\|?\s*", all_lines[n]) is not None
            for oid in ID_RE.findall(line):
                if oid not in seen_ids:
                    seen_ids.add(oid)
                    if oid not in ids:
                        out["unresolved"].append({"file": path, "line": n, "id": oid})
            if path not in paths or header or line.lstrip().startswith("#") or re.fullmatch(r"\s*\|?[-:| ]+\|?\s*", line):
                continue
            values: list[float] = []
            for ref in REF_RE.findall(line):
                fpath, _, ptr = ref.partition("#")
                if fpath not in docs:
                    out["bad_sources"].append({"file": path, "line": n, "source": ref})
                    continue
                v = _pointer(docs[fpath], ptr) if ptr else docs[fpath]
                if v is _MISSING:
                    out["bad_sources"].append({"file": path, "line": n, "source": ref})
                    continue
                _leaves(v, values)
            body = REF_RE.sub(" ", line)
            for oid in ID_RE.findall(body):          # objects named in the text (not inside a source path)
                if oid in ids:
                    _leaves({k: v for k, v in ids[oid].items() if k not in _META} if isinstance(ids[oid], dict) else ids[oid], values)
            body = ID_RE.sub(" ", body)
            for rx in _MASK:
                body = rx.sub(" ", body)
            for m in _NUM_RE.finditer(body):
                out["numbers"] += 1
                if not _matches(m.group(0), values):
                    out["untraced"].append({"file": path, "line": n, "number": m.group(0), "text": line.strip()[:160]})
    out["ids"] = len(seen_ids)
    out["ok"] = not out["untraced"] and not out["unresolved"] and not out["bad_sources"]
    return out


# ── bundle ─────────────────────────────────────────────────────────────────
def _read(ws: Any, rel: str) -> Optional[str]:
    p = ws.path(rel)
    try:
        if p.stat().st_size > MAX_COPY_BYTES:
            return None
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def build_files(ws: Any) -> tuple[dict[str, str], dict]:
    """All bundle files (path inside the bundle → text) and the manifest (without its own trace result)."""
    c = _Ctx(ws)
    files: dict[str, str] = {}
    skipped: list[dict] = []
    sources: list[dict] = []
    for kind, globs, prefix in (("deliverable", DELIVERABLES, "deliverables/"), ("data", DATA, "data/")):
        for rel in _glob(ws, globs):
            text = _read(ws, rel)
            if text is None:
                skipped.append({"path": rel, "reason": "too large or not text"})
                continue
            files[prefix + rel] = text
            sources.append({"bundle": prefix + rel, "source": rel, "kind": kind, "sha256": hashlib.sha256(text.encode()).hexdigest(), "bytes": len(text.encode())})
    files["data/objects.jsonl"] = "".join(json.dumps(o, ensure_ascii=False) + "\n" for o in c.objs.values())
    trust_md, groups = _trust(c)
    files["data/trust.json"] = json.dumps(groups, ensure_ascii=False, indent=1)
    run_md, runs = _runs(c)
    files["data/runs.json"] = json.dumps(runs, ensure_ascii=False, indent=1)
    toc: list[tuple[str, str]] = []
    for name, label, fn in SECTIONS:
        try:
            text = fn(c)
        except Exception as exc:  # noqa: BLE001 - one broken section must not lose the bundle
            skipped.append({"path": "sections/" + name, "reason": "render failed: %s" % exc})
            continue
        if text:
            files["sections/" + name] = text
            toc.append(("sections/" + name, label))
    if run_md:
        files["sections/08-run-report.md"] = run_md
        toc.append(("sections/08-run-report.md", "运行报告"))
    files["sections/09-trust.md"] = trust_md
    toc.append(("sections/09-trust.md", "可信统计"))
    checks = {"survey": ((c.j("report/survey.json", {}) or {}).get("verification") or {}).get("by_status"),
              "experiments": {x["id"]: (c.j("experiments/%s/report_check.json" % x["id"], {}) or {}).get("ok")
                              for x in c.objs.values() if x.get("type") == "experiment"}}
    topic = (ws.read_text("RC.md").splitlines() or [""])[0].lstrip("# ").strip() if ws.path("RC.md").exists() else ""
    manifest = {"generated_at": now_iso(), "topic": topic, "workspace": Path(ws.root).name, "build": build_info(), "fingerprint": fingerprint(ws),
                "sections": [{"file": f, "label": lb} for f, lb in toc], "sources": sources, "skipped": skipped,
                "objects": len(c.objs), "deliverable_checks": checks}
    return files, manifest


def _readme(manifest: dict) -> str:
    b = manifest["build"]
    tr = manifest["trace"]
    lines = ["# 课题成果包：%s" % (manifest["topic"] or manifest["workspace"]), "",
             "- 生成时间：%s（内容为该时刻的课题工作区）" % manifest["generated_at"],
             "- 运行版本：research-core %s · 提交 %s%s" % (b.get("version"), b.get("commit"), "（有未提交改动）" if b.get("dirty") else ""),
             "- 工作区：%s；输入指纹 %s" % (manifest["workspace"], manifest["fingerprint"]), "", "## 内容", "", "| 部分 | 文件 |", "|---|---|"]
    lines += ["| %s | `%s` |" % (s["label"], s["file"]) for s in manifest["sections"]]
    lines += ["| 原有成果副本 | `deliverables/` |", "| 来源数据（对象、文件） | `data/` |", "", "## 可追溯性", "",
              "导出程序写出的每个数字都在同一行标注来源（对象编号，或 `data/` 下的文件与 JSON 指针）。程序逐一核对：数字 %d 个，未能追溯 %d 个 %s；"
              "出现的对象编号 %d 个，未能在 `data/objects.jsonl` 等来源中找到的 %d 个 %s。" % (
                  tr["numbers"], len(tr["untraced"]), src("manifest.json", "/trace"), tr["ids"], len(tr["unresolved"]), src("manifest.json", "/trace")),
              "`deliverables/` 下是工作区原有成果的副本，其数字在生成时已由程序核对（综述逐句核验、实验报告检查），状态见 `manifest.json` 的 deliverable_checks。",
              "重新核对：`python -m research_core.export check <本包.zip>`。", "",
              "本成果包为内部研究资料；对外使用前需按单位规定审核。", ""]
    return "\n".join(lines)


def export(ws: Any, force: bool = False) -> dict:
    """Write report/export/rc-results.zip and latest.json when the inputs changed (or `force`); returns latest.json."""
    latest = ws.read_json(LATEST, None)
    fp = fingerprint(ws)
    if not force and latest and latest.get("fingerprint") == fp and ws.path(ZIP).exists():
        return {**latest, "regenerated": False}
    files, manifest = build_files(ws)
    manifest["trace"] = check(files, [p for p in files if p.startswith("sections/")])
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=1)
    files["README.md"] = _readme(manifest)
    readme_check = check(files, ["README.md"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(files):
            z.writestr("%s/%s" % (ROOT, path), files[path])
    target = ws.path(ZIP)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".zip.tmp")
    tmp.write_bytes(buf.getvalue())
    os.replace(tmp, target)
    tr = manifest["trace"]
    out = {"at": manifest["generated_at"], "file": ZIP, "bytes": len(buf.getvalue()), "fingerprint": manifest["fingerprint"], "build": manifest["build"],
           "sections": manifest["sections"], "files": len(files), "objects": manifest["objects"], "skipped": manifest["skipped"],
           "trace": {"ok": tr["ok"] and readme_check["ok"], "numbers": tr["numbers"] + readme_check["numbers"], "ids": tr["ids"],
                     "untraced": (tr["untraced"] + readme_check["untraced"])[:20], "unresolved": tr["unresolved"][:20],
                     "bad_sources": (tr["bad_sources"] + readme_check["bad_sources"])[:20]}}
    ws.write_json(LATEST, out)
    return {**out, "regenerated": True}


def maybe_export(ws: Any, force: bool = False) -> Optional[dict]:
    """Refresh the bundle from the overview: at most every MIN_INTERVAL_S per workspace unless forced; only when
    there is something to export and the inputs changed. Never raises."""
    key = str(ws.root)
    now = time.monotonic()
    if not force and now - _LAST.get(key, -1e9) < MIN_INTERVAL_S:
        return None
    _LAST[key] = now
    try:
        if not any(ws.path(p).exists() for p in ("report/survey.json", "brief/qcards.jsonl", "ideas/ideas.jsonl", "experiments/specs.jsonl", "analysis/lineage.json")):
            return None
        return export(ws)
    except Exception:  # noqa: BLE001 - exporting must never fail a tool call
        return None


def status(ws: Any) -> Optional[dict]:
    """Overview block: the latest bundle and whether the workspace changed since (by fingerprint)."""
    latest = ws.read_json(LATEST, None)
    if not latest:
        return None
    try:
        stale = latest.get("fingerprint") != fingerprint(ws)
    except Exception:  # noqa: BLE001
        stale = None
    return {"at": latest.get("at"), "file": latest.get("file"), "bytes": latest.get("bytes"), "files": latest.get("files"),
            "sections": [s.get("label") for s in latest.get("sections") or []], "trace": {k: (latest.get("trace") or {}).get(k) for k in ("ok", "numbers", "ids")},
            "untraced": len((latest.get("trace") or {}).get("untraced") or []), "unresolved": len((latest.get("trace") or {}).get("unresolved") or []),
            "stale": stale, "commit": (latest.get("build") or {}).get("commit")}


def read_zip(path: str | Path) -> dict[str, str]:
    files: dict[str, str] = {}
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            rel = name.split("/", 1)[1] if "/" in name else name
            files[rel] = z.read(name).decode("utf-8")
    return files


def main(argv: Optional[list[str]] = None) -> int:
    """`python -m research_core.export <workspace> [--force]` or `python -m research_core.export check <bundle.zip>`."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["check"] and len(args) == 2:
        files = read_zip(args[1])
        res = check(files)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 1
    if not args:
        print(main.__doc__)
        return 2
    from .workspace import Workspace
    ws = Workspace(args[0])
    res = export(ws, force="--force" in args)
    print(json.dumps({k: v for k, v in res.items() if k != "sections"}, ensure_ascii=False, indent=1))
    return 0 if res["trace"]["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
