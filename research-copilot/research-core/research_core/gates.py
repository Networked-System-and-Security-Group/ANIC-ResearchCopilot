"""Gate checks (design v0.2 §4.5): program decisions on whether a stage's output may
pass. Each gate reads workspace files, so gates work regardless of who produced
them (the agent, a pipeline or the user). Returns (ok, message, fixes), or
(ok, message, fixes, BLOCKING) when the stage produced nothing the next stages can
use (no included papers, no evidence, no outline): such a failure never turns into
`passed_with_issues` on a stage that is not degradable, whatever the round count."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Optional

from .workspace import Workspace

GateFn = Callable[[Workspace, dict, dict], tuple]
GATES: dict[str, GateFn] = {}
BLOCKING = "blocking"


def gate(name: str) -> Callable[[GateFn], GateFn]:
    def deco(fn: GateFn) -> GateFn:
        GATES[name] = fn
        return fn
    return deco


def run_gate(name: str, ws: Workspace, run: dict, outputs: dict) -> dict:
    fn = GATES.get(name)
    if fn is None:
        return {"gate": name, "ok": False, "message": "gate not implemented: %s" % name, "fixes": []}
    blocking = False
    try:
        res = fn(ws, run, outputs)
        ok, msg, fixes = res[0], res[1], res[2]
        blocking = len(res) > 3 and res[3] == BLOCKING and not ok
    except Exception as exc:  # noqa: BLE001
        ok, msg, fixes = False, "gate error: %s: %s" % (type(exc).__name__, exc), []
    out = {"gate": name, "ok": bool(ok), "message": msg, "fixes": list(fixes)}
    if name == "answer_verified" and not ok:
        blocking = True
    if blocking:
        out["blocking"] = True
    return out


def _json(ws: Workspace, rel: str) -> Any:
    return ws.read_json(rel, None)


def _xid(run: dict, outputs: dict) -> str:
    return outputs.get("experiment") or run.get("inputs", {}).get("experiment") or ""


def _iid(run: dict, outputs: dict) -> str:
    return outputs.get("idea") or run.get("inputs", {}).get("idea") or ""


# ── generic ───────────────────────────────────────────────────────────────
@gate("submitted")
def _submitted(ws, run, outputs):
    return (bool(outputs), "已提交" if outputs else "没有提交任何产出", [] if outputs else ["在 outputs 中给出本阶段产出（文件路径或摘要）"])


# ── chat ──────────────────────────────────────────────────────────────────
@gate("qcard_complete")
def _qcard_complete(ws, run, outputs):
    from .qcard import check, latest
    card = ws.get(outputs.get("qcard") or "") if outputs.get("qcard") else latest(ws)
    if card is None or getattr(card, "type", "") != "qcard":
        return False, "还没有研究问题卡", ["用 rc_qcard_update 写下研究对象、问题、范围、评价标准与最相近工作"]
    c = check(card)
    if c["complete"]:
        return True, "研究问题卡 %s 已完整" % card.id, []
    names = {"object": "研究对象", "question": "问题", "scope": "范围", "criteria": "评价标准", "nearest": "最相近工作及区别（附论文或证据 ID）"}
    return False, "研究问题卡缺：%s" % "、".join(names[m] for m in c["missing"]), ["继续与研究者讨论，补齐后用 rc_qcard_update 更新"]


def _card_for(ws, outputs):
    from .qcard import latest
    card = ws.get(outputs.get("qcard") or "") if outputs.get("qcard") else latest(ws)
    return card if card is not None and getattr(card, "type", "") == "qcard" else None


@gate("qcard_core")
def _qcard_core(ws, run, outputs):
    """Mentor M1: the research object and the question are settled (written, not a placeholder)."""
    from .qcard import NAMES, filled
    card = _card_for(ws, outputs)
    if card is None:
        return False, "还没有研究问题卡", ["继续向研究者提问，把研究者说清的研究对象与问题用 rc_qcard_update 写入"], BLOCKING
    missing = [k for k in ("object", "question") if not filled(card, k)]
    if missing:
        return (False, "问题卡 %s 还缺：%s" % (card.id, "、".join(NAMES[k] for k in missing)),
                ["继续向研究者提问，研究者说清后用 rc_qcard_update 写入；未定的内容放 open_points，不要写占位语"], BLOCKING)
    return True, "问题卡 %s 已写明研究对象与问题" % card.id, []


@gate("qcard_nearest")
def _qcard_nearest(ws, run, outputs):
    """Mentor M2: at least one closest work with its id and how the question differs."""
    card = _card_for(ws, outputs)
    if card is None:
        return False, "还没有研究问题卡", ["先完成澄清并用 rc_qcard_update 写入问题卡"], BLOCKING
    good = [n for n in card.nearest if n.get("ref") and n.get("difference")]
    if not good:
        return (False, "问题卡 %s 还没有最相近工作及区别" % card.id,
                ["轻量检索后用命中的工作追问区别，把研究者确认的区别连同论文或证据 ID 写入 nearest"], BLOCKING)
    return True, "问题卡 %s 已有 %d 项最相近工作及区别" % (card.id, len(good)), []


@gate("answer_verified")
def _answer_verified(ws, run, outputs):
    aid = outputs.get("answer_id") or ""
    if aid:
        rec = ws.read_json(".rc/answers/%s.json" % aid, None)
        if rec is None:
            return False, "未找到回答记录 %s" % aid, ["用 rc_answer 核验回答，提交它返回的 answer_id"]
        if rec.get("unknown_ids"):
            return False, "引用了不存在的证据 %s" % rec["unknown_ids"][:5], ["删除或替换这些证据 ID 后重新 rc_answer"]
        if rec.get("tier") == "verified" and not (rec.get("verification") or {}).get("passed", False):
            return False, "语义核验未通过或未完成", ["检查核验状态，补充证据或降低断言强度后重新 rc_answer"]
        uns = [s["index"] for s in rec.get("sentences", []) if s.get("status") == "unsupported"]
        if uns and rec.get("tier") != "quick":
            return False, "有 %d 句未获支持" % len(uns), ["修订或删除未获支持的句子 %s，再 rc_answer(revision=1)" % uns[:10]]
        return True, "核验通过（%s）" % rec.get("tier", ""), []
    return False, "需要已保存的 answer_id；自报 summary 不能替代核验记录", ["调用 rc_answer 后提交返回的 answer_id"]


# ── deep research ─────────────────────────────────────────────────────────
@gate("brief_has_scope")
def _brief(ws, run, outputs):
    t = ws.read_text("brief/brief.md")
    if len(t.strip()) < 80:
        return False, "brief/brief.md 缺失或过短", ["写出研究问题、范围（年份/领域）、纳入与排除条件、分面"]
    missing = [k for k, ws_ in (("范围", ("范围", "scope")), ("纳入", ("纳入", "inclusion")), ("排除", ("排除", "exclusion"))) if not any(w in t.lower() for w in ws_)]
    return (not missing, "简报完整" if not missing else "简报缺少：%s" % "、".join(missing), ["补充：%s" % m for m in missing])


@gate("requirements_have_quotes")
def _req(ws, run, outputs):
    reqs = ws.query("requirement")
    if not reqs:
        return False, "没有需求条目", ["用 rc_add_requirements 把用户要求拆成原子需求（每条带用户原话）"]
    bad = [r.id for r in reqs if not r.user_quote.strip()]
    return (not bad, "%d 条需求均有原话出处" % len(reqs) if not bad else "需求缺少用户原话：%s" % bad, ["为 %s 补上用户原话" % b for b in bad])


@gate("query_plan_valid")
def _qp(ws, run, outputs):
    qp = _json(ws, "brief/query_plan.json") or {}
    facets = qp.get("facets") or []
    probes = qp.get("probes") or []
    fixes = []
    if not facets or any(not f.get("queries") for f in facets):
        fixes.append("每个分面至少一组查询（facets[].queries）")
    if len(probes) < 3:
        fixes.append("给出至少 3 篇召回探针（probes：题名或 DOI/arXiv ID；可请用户提供）")
    return (not fixes, "检索计划有效" if not fixes else "检索计划不完整", fixes)


@gate("recall_probes_found")
def _probes(ws, run, outputs):
    rep = _json(ws, "corpus/retrieval_report.json") or {}
    probes = rep.get("probes") or []
    missed = [p for p in probes if not p.get("found")]
    if not probes:
        return False, "检索报告缺少探针结果", ["运行 retrieve 流水线"], BLOCKING
    if missed and not all(p.get("analysis") for p in missed):
        return False, "%d/%d 篇探针未命中且未分析原因" % (len(missed), len(probes)), ["对未命中探针补检或写明漏检原因"]
    return True, "探针命中 %d/%d" % (len(probes) - len(missed), len(probes)), []


@gate("saturation_or_budget")
def _sat(ws, run, outputs):
    rep = _json(ws, "corpus/retrieval_report.json") or {}
    reason = rep.get("stop_reason")
    return (reason in ("saturated", "budget", "max_rounds"), "停止原因：%s" % reason, [] if reason else ["检索尚未结束"])


@gate("screening_grounded")
def _screen(ws, run, outputs):
    rows = ws.read_jsonl("corpus/screening.jsonl")
    inc = [r for r in rows if r.get("decision") == "include"]
    if not inc:
        rep = _json(ws, "corpus/screening_report.json") or {}
        fixes = []
        for item in rep.get("requirements") or []:
            if item.get("rq") in (rep.get("suspect") or []):
                fixes.append("%s（硬性）在 %d 篇中没有一篇判为符合：若它是对报告本身的要求，rc_add_requirements(items=[{\"id\": \"%s\", "
                             "\"applies_to\": \"report\"}])；若是论文条件，考虑改为 soft 或放宽表述。然后重跑 screen 流水线"
                             % (item["rq"], item.get("yes", 0) + item.get("no", 0) + item.get("unclear", 0), item["rq"]))
        if not rows:
            fixes.append("运行 screen 流水线（rc_pipeline_start(kind=\"screen\", stage=\"R3-screen\")）")
        return False, "没有纳入的论文（筛选 %d 篇）" % len(rows), fixes or ["检查需求与检索结果后重跑 screen 流水线"], BLOCKING
    bad = [r.get("pid") for r in inc if any(j.get("verdict") == "yes" and not j.get("quote_ok") for j in r.get("judgements", []))]
    return (not bad, "纳入 %d 篇，判定均有原文依据" % len(inc) if not bad else "这些论文的“符合”判定缺原文依据：%s" % bad[:10], ["重判或剔除 %s" % b for b in bad[:10]])


@gate("evidence_located")
def _ev(ws, run, outputs):
    evs = ws.query("evidence")
    if not evs:
        return False, "没有证据", ["运行 extract 流水线"], BLOCKING
    located = sum(1 for e in evs if e.verify.status in ("verified", "unverifiable"))
    ratio = located / len(evs)
    return (ratio >= 0.8, "证据定位通过率 %.0f%%" % (100 * ratio), [] if ratio >= 0.8 else ["对未定位的证据重新定位或删除"])


@gate("every_paper_classified")
def _tax(ws, run, outputs):
    tax = _json(ws, "analysis/taxonomy.json") or {}
    inc = {r.get("pid") for r in ws.read_jsonl("corpus/screening.jsonl") if r.get("decision") == "include"}
    placed = {p for fam in tax.get("families", []) for p in fam.get("papers", [])}
    miss = sorted(inc - placed)
    return (bool(tax) and not miss, "全部归类" if not miss else "%d 篇未归入方法家族" % len(miss), ["为 %s 归类" % m for m in miss[:10]])


@gate("lineage_quoted")
def _lineage(ws, run, outputs):
    """Every relation edge of the technical lineage has a located citing sentence (C2)."""
    lin = _json(ws, "analysis/lineage.json")
    if lin is None:
        return False, "没有技术脉络（analysis/lineage.json）", ["重跑 R5 综合（rc_pipeline_start kind=\"synthesize\"）"]
    bad = [e["id"] for e in lin.get("edges", []) if not e.get("evidence") or not e.get("quote")]
    return not bad, ("论文关系 %d 条，均有原句" % len(lin.get("edges", [])) if not bad else "%d 条关系缺少原句" % len(bad)), ["核对 %s" % b for b in bad[:10]]


@gate("matrix_numbers_verified")
def _matrix(ws, run, outputs):
    m = _json(ws, "analysis/matrix.json") or {}
    cells = [c for row in m.get("rows", []) for c in row.get("cells", []) if c.get("value") is not None]
    bad = [c for c in cells if not c.get("evidence")]
    return (bool(m) and not bad, "矩阵数字均来自证据" if not bad else "%d 个数字缺证据" % len(bad), [])


@gate("requirements_covered")
def _cov(ws, run, outputs):
    o = _json(ws, "report/outline.json") or {}
    covered = {r for sec in o.get("sections", []) for r in sec.get("requirements", [])}
    reqs = [r.id for r in ws.query("requirement") if r.kind != "exclude" and getattr(r, "text", "").strip()]
    miss = [r for r in reqs if r not in covered]
    if not o:
        return False, "没有大纲", ["写 report/outline.json"], BLOCKING
    return (not miss, "需求全部覆盖" if not miss else "未覆盖的需求：%s" % miss, ["为 %s 安排章节" % m for m in miss])


@gate("guards_passed")
def _guards(ws, run, outputs):
    g = _json(ws, "report/guards.json") or {}
    return (bool(g.get("passed")), "写作守卫通过" if g.get("passed") else "守卫未通过：%s" % g.get("counts"), [] if g.get("passed") else ["执行修复后重写受影响章节"])


@gate("no_unsupported_claims")
def _nouns(ws, run, outputs):
    s = (_json(ws, "report/survey.json") or {}).get("verification") or {}
    uns = s.get("unsupported")
    if uns is None:
        return False, "综述没有核验结果", ["运行 review 流水线"]
    return (not uns, "无未处理的“不支持”论断" if not uns else "%d 句未获支持" % len(uns), [])


# ── experiment ────────────────────────────────────────────────────────────
@gate("spec_has_falsifiers")
def _spec(ws, run, outputs):
    xid = _xid(run, outputs)
    spec = ws.get(xid) if xid else None
    if spec is None:
        return False, "没有登记实验契约", ["用 rc_exp_create 登记 ExperimentSpec，并在 outputs.experiment 给出 X-id"]
    hyps = ws.get_many(spec.hypotheses)
    bad = [h.id for h in hyps if not getattr(h, "falsify", "")]
    if not hyps:
        return False, "契约没有假设", ["至少一个假设，含预测与证伪判据"]
    return (not bad, "假设均有证伪判据" if not bad else "缺证伪判据：%s" % bad, [])


@gate("spec_has_simple_baseline")
def _simple(ws, run, outputs):
    spec = ws.get(_xid(run, outputs) or "")
    ok = spec is not None and any(b.get("simple") for b in spec.baselines)
    return ok, "有简单替代对照" if ok else "缺简单替代对照（baselines[].simple=true）", []


@gate("tuning_fair")
def _tuning(ws, run, outputs):
    """C9: every compared method has a tuning budget (trials, search space, config source); equal unless the
    researcher accepted the difference at a decision card."""
    spec = ws.get(_xid(run, outputs) or "")
    if spec is None or spec.type != "experiment":
        return False, "没有实验契约", ["先 rc_exp_create"]
    from .exp.contract import tuning_check
    r = tuning_check(spec)
    return r["ok"], r["message"], r["fixes"]


@gate("protocol_exists")
def _proto(ws, run, outputs):
    xid = _xid(run, outputs)
    ok = bool(xid) and ws.path("experiments/%s/protocol.md" % xid).exists()
    return ok, "方案已写" if ok else "缺 experiments/<xid>/protocol.md", []


@gate("env_ready")
def _env(ws, run, outputs):
    env = _json(ws, "experiments/%s/env.json" % _xid(run, outputs)) or {}
    return bool(env.get("ok")), "环境就绪" if env.get("ok") else "环境未就绪：%s" % env.get("error", ""), []


@gate("code_snapshot")
def _code(ws, run, outputs):
    src = ws.path("experiments/%s/src" % _xid(run, outputs))
    ok = src.is_dir() and any(src.rglob("*"))
    return ok, "代码已就位" if ok else "src 目录为空", []


@gate("selftest_passed")
def _self(ws, run, outputs):
    st = _json(ws, "experiments/%s/selftest.json" % _xid(run, outputs)) or {}
    return bool(st.get("passed")), "自检通过" if st.get("passed") else "自检未通过：%s" % st.get("problems", []), []


@gate("pilot_within_budget")
def _pilot(ws, run, outputs):
    st = _json(ws, "experiments/%s/selftest.json" % _xid(run, outputs)) or {}
    p = st.get("pilot") or {}
    return bool(p.get("within_budget")), "试跑估算在预算内" if p.get("within_budget") else "试跑估算超预算或缺失，回到方案阶段", []


@gate("runs_complete")
def _runs(ws, run, outputs):
    xid = _xid(run, outputs)
    cells: dict = {}
    for r in ws.query("run"):  # main runs only; a cell (config × seed) is complete when any attempt finished
        if r.experiment == xid and r.config.get("_kind", "main") == "main":
            key = (tuple(sorted((k, str(v)) for k, v in r.config.items() if k != "_kind")), r.seed)
            cells[key] = cells.get(key, False) or r.status == "done"
    done = sum(cells.values())
    return (bool(cells) and done == len(cells), "运行完成 %d/%d" % (done, len(cells)), [] if done == len(cells) else ["重跑 exp_run（已完成的会跳过）"])


@gate("review_clear")
def _rev(ws, run, outputs):
    r = _json(ws, "experiments/%s/review.json" % _xid(run, outputs)) or {}
    ok = r.get("verdict") in ("pass", "pass_with_limits") or r.get("rounds_exhausted")
    return bool(ok), "审查结论：%s" % r.get("verdict"), []


@gate("hypotheses_judged")
def _judged(ws, run, outputs):
    a = _json(ws, "experiments/%s/analysis.json" % _xid(run, outputs)) or {}
    hs = a.get("hypotheses") or []
    ok = bool(hs) and all(h.get("verdict") in ("supported", "refuted", "insufficient") for h in hs)
    return ok, "假设均已判定" if ok else "有假设未判定", []


@gate("report_traceable")
def _rep(ws, run, outputs):
    r = _json(ws, "experiments/%s/report_check.json" % _xid(run, outputs)) or {}
    return bool(r.get("traceable")), "报告数字 100%% 可溯源" if r.get("traceable") else "报告中有未溯源数字：%s" % r.get("untraced", []), []


# ── idea ──────────────────────────────────────────────────────────────────
@gate("min_gaps")
def _gaps(ws, run, outputs):
    from .idea.context import evidenced_gaps
    n = len(evidenced_gaps(ws))
    other = len([g for g in ws.query("gap") if g.evidence]) - n
    msg = "可作依据的缺口 %d 个（证据经全文核验）" % n + ("；另有 %d 个缺口的证据未经全文核验，不能作想法来源" % other if other > 0 else "")
    return n >= 3, msg, [] if n >= 3 else ["补充缺口或扩大语料；仅摘要的论文用 rc_import 补全文后重新抽取"]


@gate("seeds_have_sources")
def _seeds(ws, run, outputs):
    seeds = ws.read_jsonl("ideas/seeds.jsonl")
    bad = [s.get("id") for s in seeds if not (s.get("gaps") or s.get("evidence"))]
    weak = [s.get("id") for s in seeds if s.get("id") in bad and s.get("not_basis")]
    msg = "%d 个种子均有经全文核验的出处" % len(seeds) if not bad else "无出处的种子：%s%s" % (
        bad, "（其中 %s 的出处未经全文核验，不能作依据）" % weak if weak else "")
    return (bool(seeds) and not bad, msg, [] if not bad else ["只引用经全文核验的证据与缺口后重跑 idea_lenses"])


@gate("plans_structured")
def _plans(ws, run, outputs):
    ideas = [i for i in ws.query("idea") if i.status != "killed"]
    bad = [i.id for i in ideas if not (i.plan.get("check") or {}).get("ok")]
    return (bool(ideas) and not bad, "蓝图结构检查通过" if not bad else "结构检查未通过：%s" % bad, [])


@gate("novelty_checked")
def _nov(ws, run, outputs):
    ideas = [i for i in ws.query("idea") if i.status != "killed"]
    bad = [i.id for i in ideas if not ws.path("ideas/%s/contrast.json" % i.id).exists()]
    return (bool(ideas) and not bad, "新颖性对照完成" if not bad else "缺对照：%s" % bad, [])


@gate("no_high_severity")
def _sev(ws, run, outputs):
    ideas = [i for i in ws.query("idea") if i.status != "killed"]
    bad = []
    for i in ideas:
        r = ws.read_json("ideas/%s/review.json" % i.id, {}) or {}
        if any(x.get("severity") == "high" and not x.get("resolved") for x in r.get("issues", [])):
            bad.append(i.id)
    return (not bad, "无未处理的高严重度意见" if not bad else "有未处理的高严重度意见：%s" % bad, [])


@gate("ranking_exists")
def _rank(ws, run, outputs):
    r = _json(ws, "ideas/ranking.json") or {}
    return bool(r.get("order")), "已排序" if r.get("order") else "没有排序结果", []


@gate("idea_doc_checked")
def _doc(ws, run, outputs):
    iid = _iid(run, outputs) or next((i.id for i in ws.query("idea") if i.status == "selected"), "")
    if not iid or not ws.path("ideas/%s/idea.md" % iid).exists():
        return False, "缺 idea.md", ["运行 idea_write（args.idea 指定想法）"]
    chk = _json(ws, "ideas/%s/idea_check.json" % iid) or {}
    if chk.get("ok"):
        return True, "想法文档通过结构与措辞检查", []
    probs = ["%d 句论断未获支持" % chk.get("unsupported", 0)] if chk.get("unsupported") else []
    probs += ["残留结果式措辞 %d 句" % len(chk.get("result_wording_left", []))] if chk.get("result_wording_left") else []
    probs += ["缺小节：%s" % "、".join(chk.get("missing_sections", []))] if chk.get("missing_sections") else []
    probs += ["不存在的证据：%s" % chk.get("unknown_ids")] if chk.get("unknown_ids") else []
    return False, "想法文档未通过检查：%s" % ("；".join(probs) or "缺检查结果"), ["补充证据或改写对应句子后重跑 idea_write"]


@gate("handoff_exists")
def _ho(ws, run, outputs):
    ok = any(h.from_mode == "idea" for h in ws.query("handoff"))
    return ok, "已交接实验" if ok else "尚未交接", []
