"""Aggregate per-case records into a summary per configuration, with costs, and write the run folder:
`meta.json`, `cases.jsonl`, `summary.json`, `report.md`."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .configs import CONFIGS
from .metrics import bootstrap_ci, mean, percentile, prf, ratio


def _cost(rows: list[dict]) -> dict:
    c = [r.get("cost") or {} for r in rows]
    tok = [x.get("input_tokens", 0) + x.get("output_tokens", 0) for x in c]
    return {"cases": len(rows), "tokens_mean": mean(tok), "tokens_total": sum(tok), "calls_mean": mean([x.get("calls", 0) for x in c]),
            "wall_ms_p50": percentile([x.get("wall_ms", 0) for x in c], 0.5), "wall_ms_p90": percentile([x.get("wall_ms", 0) for x in c], 0.9)}


def summarize(set_id: str, rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for cfg in dict.fromkeys(r["config"] for r in rows):
        rs = [r for r in rows if r["config"] == cfg and not r.get("skipped")]
        s: dict[str, Any] = {}
        if set_id == "E1":
            ans = [r for r in rs if "unmarked_broken" not in r]
            una = [r for r in rs if "unmarked_broken" in r]
            acc = [1.0 if r.get("correct") else 0.0 for r in ans]
            s.update(accuracy=mean(acc), accuracy_ci=bootstrap_ci(acc), answerable=len(ans), abstain_accuracy=ratio(sum(1 for r in una if r.get("correct")), len(una)),
                     unmarked_broken=sum(1 for r in una if r.get("unmarked_broken")))
            hops = [h for r in rs for h in r.get("hops", [])]
            if hops:
                s["broken_hop_rate"] = ratio(sum(1 for h in hops if h["status"] == "broken"), len(hops))
        elif set_id == "E2":
            cells = sum(r["cells"] for r in rs)
            s.update(cell_accuracy=ratio(sum(r["cells_correct"] for r in rs), cells), cell_locate_rate=ratio(sum(r["cells_located"] for r in rs), cells),
                     cell_text_present=ratio(sum(r["cells_text_present"] for r in rs), cells),
                     formula_fidelity=ratio(sum(r["formulas_ok"] for r in rs), sum(r["formulas"] for r in rs)),
                     caption_recall=ratio(sum(r["captions_ok"] for r in rs), sum(r["captions"] for r in rs)))
        elif set_id == "E3":
            tp = sum(1 for r in rs if r["gold"] == "unsupported" and r["pred"] == "unsupported")
            fp = sum(1 for r in rs if r["gold"] != "unsupported" and r["pred"] == "unsupported")
            fn = sum(1 for r in rs if r["gold"] == "unsupported" and r["pred"] != "unsupported")
            sup = [r for r in rs if r["gold"] == "supported"]
            s.update(accuracy=mean([1.0 if r["correct"] else 0.0 for r in rs]), unsupported_detection=prf(tp, fp, fn),
                     false_alarm_rate=ratio(sum(1 for r in sup if r["pred"] == "unsupported"), len(sup)),
                     evidence_missing=sum(r.get("evidence_missing", 0) for r in rs))
        elif set_id == "E4":
            tp = sum(1 for r in rs if r["gold"] == "conflict" and r.get("pred") == "conflict")
            fp = sum(1 for r in rs if r["gold"] != "conflict" and r.get("pred") == "conflict")
            fn = sum(1 for r in rs if r["gold"] == "conflict" and r.get("pred") != "conflict")
            causes = [r["cause_correct"] for r in rs if r.get("cause_correct") is not None]
            inc = [r for r in rs if r["gold"] == "incomparable"]
            s.update(conflict=prf(tp, fp, fn), cause_accuracy=ratio(sum(1 for c in causes if c), len(causes)),
                     incomparable_recall=ratio(sum(1 for r in inc if r.get("pred") == "incomparable"), len(inc)),
                     unresolved=sum(1 for r in rs if r.get("pred") == "unresolved"))
        elif set_id == "E5":
            s.update(recall=mean([r.get("recall") for r in rs]), recall_relevant=mean([r.get("recall_relevant") for r in rs]),
                     probe_hit_rate=ratio(sum(r["probes_found"] for r in rs), sum(r["probes"] for r in rs)),
                     candidates_mean=mean([r["candidates"] for r in rs]), queries_mean=mean([r.get("queries") or 0 for r in rs]))
        elif set_id == "E6":
            faulted = [r for r in rs if r.get("injected")]
            s.update(recovery_rate=ratio(sum(1 for r in faulted if r.get("ok")), len(faulted)),
                     interruption_rate=ratio(sum(1 for r in rs if not r.get("ok")), len(rs)), injected=sum(len(r.get("injected", [])) for r in rs))
        elif set_id == "E8":
            from .datasets import DIMS
            per: dict[str, Any] = {}
            for d in DIMS:
                tp = sum(1 for r in rs if d in r["gold"] and d in r["pred"])
                fn = sum(1 for r in rs if d in r["gold"] and d not in r["pred"])
                fp = sum(1 for r in rs if d not in r["gold"] and d in r["pred"])
                per[d] = {"detection_rate": ratio(tp, tp + fn), "miss_rate": ratio(fn, tp + fn), "false_alarms": fp, "errors": tp + fn}
            clean = [r for r in rs if not r["gold"]]
            allerr = [r for r in rs if r["gold"]]
            s.update(dims=per, detection_rate=ratio(sum(len(set(r["gold"]) & set(r["pred"])) for r in allerr), sum(len(r["gold"]) for r in allerr)),
                     miss_rate=ratio(sum(len(set(r["gold"]) - set(r["pred"])) for r in allerr), sum(len(r["gold"]) for r in allerr)),
                     false_alarm_rate=ratio(sum(1 for r in clean if r["pred"]), len(clean)), evidence_missing=sum(r.get("evidence_missing", 0) for r in rs))
        elif set_id == "E9":
            s.update(branch_coverage=mean([r.get("branch_coverage") for r in rs]), core_hit_rate=mean([r["core"].get("recall") for r in rs]),
                     core_precision=mean([r["core"].get("precision") for r in rs]), relation_recall=mean([r.get("relation_recall") for r in rs]),
                     relation_type_accuracy=mean([r.get("relation_type_accuracy") for r in rs]), relation_located=mean([r.get("relation_located") for r in rs]))
        elif set_id == "E10":
            s.update(before=mean([r["before"] for r in rs]), after=mean([r["after"] for r in rs]), delta=mean([r["delta"] for r in rs]),
                     complete_after=ratio(sum(1 for r in rs if r["complete_after"]), len(rs)), confirmed=ratio(sum(1 for r in rs if r["confirmed"]), len(rs)))
        s["cost"] = _cost(rs)
        s["skipped"] = sum(1 for r in rows if r["config"] == cfg and r.get("skipped"))
        out[cfg] = s
    return out


def _fmt(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return "%.3f" % v
    if isinstance(v, dict):
        if all(isinstance(x, dict) for x in v.values()):        # E8 per-dimension rates
            return "; ".join("%s %s" % (k, _fmt(x.get("detection_rate"))) for k, x in v.items())
        return ", ".join("%s=%s" % (k, _fmt(x)) for k, x in v.items() if k in ("precision", "recall", "f1"))
    if isinstance(v, list):
        return "[%s]" % ", ".join(_fmt(x) for x in v)
    return str(v)


def render(meta: dict, summary: dict[str, dict]) -> str:
    keys = [k for k in next(iter(summary.values()), {}) if k not in ("cost", "skipped")]
    lines = ["# rc-eval %s · %s" % (meta["set"], meta["run_id"]), "",
             "- 数据：`%s`（%d 个用例）" % (meta["data"], meta["cases"]),
             "- 模型：%s" % ", ".join("%s=%s" % kv for kv in sorted(meta.get("models", {}).items())) or "- 模型：—",
             "- 代码版本：%s；开始 %s；结束 %s" % (meta.get("commit") or "—", meta.get("started"), meta.get("ended")), "",
             "| 配置 | 说明 | " + " | ".join(keys) + " | tokens/例 | 调用/例 | 用时 p50 (ms) |",
             "|---|---|" + "---|" * len(keys) + "---|---|---|"]
    for cfg, s in summary.items():
        c = s["cost"]
        lines.append("| %s | %s | %s | %s | %s | %s |" % (cfg, CONFIGS.get(cfg, ""), " | ".join(_fmt(s.get(k)) for k in keys),
                                                     _fmt(c["tokens_mean"]), _fmt(c["calls_mean"]), _fmt(c["wall_ms_p50"])))
    lines += ["", "每个数字都来自本次运行（`cases.jsonl` 为逐例记录）；各配置使用同一模型、同一语料与同一预算上限。单个用例不用于推断整体效果。", ""]
    return "\n".join(lines)


def write(out_dir: Path, meta: dict, rows: list[dict]) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(meta["set"], rows)
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "cases.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "report.md").write_text(render(meta, summary), encoding="utf-8")
    return summary
