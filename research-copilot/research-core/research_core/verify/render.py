"""Program-rendered citations (design v0.2 §4.4.1): evidence ids → [n] numbered by
first appearance of each source, a reference list built from Source objects, an
evidence map for sentence-level provenance, and `{{M-…}}` metric references."""
from __future__ import annotations

import re
import statistics
from typing import Any, Optional

from ..schemas import Evidence, Metric, Source
from ..workspace import Workspace
from .contract import SentenceClaim

METRIC_REF = re.compile(r"\{\{\s*(M-\d+)\s*\}\}")
METRIC_AGG = re.compile(r"\{\{\s*(mean|std|max|min|count|median)\(\s*M:([\w.\-]+)\s*(?:,\s*([^}]*))?\)\s*\}\}")
_END = re.compile(r"([。．.!?！？；;]\s*)$")


def reference_line(n: int, src: Source) -> str:
    authors = src.authors[:3]
    a = ", ".join(authors) + (" et al." if len(src.authors) > 3 else "")
    parts = [p.rstrip(".") for p in (a, src.title, src.venue, str(src.year) if src.year else "") if p]
    ident = src.external_ids.get("doi") and "doi:%s" % src.external_ids["doi"] or src.external_ids.get("arxiv") and "arXiv:%s" % src.external_ids["arxiv"] or ""
    return "[%d] %s%s" % (n, ". ".join(parts), (". " + ident) if ident else "")


def _fmt(v: float) -> str:
    return ("%.4g" % v) if abs(v) < 1e5 else ("%.3e" % v)


def render_metric_refs(ws: Workspace, text: str) -> tuple[str, list[str]]:
    """Replace {{M-0042}} and {{mean(M:acc, exp=X-0003, split=test, method=ours, code=<sha>)}} with values from the metric registry
    (filters: exp, split, run, seed, code = the run's code snapshot, any other key = the run's configuration)."""
    used: list[str] = []
    errors: list[str] = []

    def one(m: re.Match) -> str:
        obj = ws.get(m.group(1))
        if not isinstance(obj, Metric):
            errors.append(m.group(1))
            return "[缺失指标 %s]" % m.group(1)
        used.append(obj.id)
        return _fmt(obj.value) + (obj.unit if obj.unit == "%" else (" " + obj.unit if obj.unit else ""))

    def agg(m: re.Match) -> str:
        fn, name, args = m.group(1), m.group(2), m.group(3) or ""
        filt = {k.strip(): v.strip() for k, v in (kv.split("=", 1) for kv in [a.strip() for a in args.split(",") if "=" in a])}
        conf = {k: v for k, v in filt.items() if k not in ("exp", "split", "run", "seed", "code")}
        runs: dict[str, Any] = {}

        def config_ok(x: Metric) -> bool:
            if not conf and "code" not in filt:
                return True
            if x.run not in runs:
                runs[x.run] = ws.get(x.run)
            if "code" in filt and getattr(runs[x.run], "code_sha", None) != filt["code"]:
                return False
            cfg = getattr(runs[x.run], "config", {}) or {}
            return all(str(cfg.get(k)) == v for k, v in conf.items())

        ms = [x for x in ws.query("metric") if x.name == name and filt.get("exp") in (None, x.experiment) and filt.get("split") in (None, x.split)
              and filt.get("run") in (None, x.run) and filt.get("seed") in (None, str(x.seed)) and config_ok(x)]
        if not ms:
            errors.append(m.group(0))
            return "[无匹配指标 %s]" % name
        vals = [x.value for x in ms]
        used.extend(x.id for x in ms)
        if fn == "count":
            return str(len(vals))
        if fn == "std":
            return _fmt(statistics.stdev(vals)) if len(vals) > 1 else "n/a"
        return _fmt({"mean": statistics.fmean, "max": max, "min": min, "median": statistics.median}[fn](vals))

    text = METRIC_AGG.sub(agg, METRIC_REF.sub(one, text))
    return text, used if not errors else used + ["ERROR:" + e for e in errors]


def render_markdown(ws: Workspace, sections: list[dict], *, ref_heading: str = "参考文献", drop_status: tuple[str, ...] = ()) -> dict:
    """sections: [{"heading": str, "sentences": [SentenceClaim | dict], "results": optional per-sentence results}]
    Returns {"markdown", "references": [{n, pid, line}], "evidence_map": [...], "unknown_ids": [...]}."""
    numbers: dict[str, int] = {}
    evidence_map: list[dict] = []
    unknown: list[str] = []
    out_lines: list[str] = []
    ev_cache: dict[str, Any] = {}
    for si, sec in enumerate(sections):
        if sec.get("heading"):
            out_lines.append("%s %s" % ("#" * int(sec.get("level", 2)), sec["heading"]))
            out_lines.append("")
        statuses = [r.get("status") for r in sec.get("results", [])]
        para: list[str] = []
        for k, s in enumerate(sec.get("sentences", [])):
            s = s if isinstance(s, SentenceClaim) else SentenceClaim(**{kk: v for kk, v in s.items() if kk in SentenceClaim.__dataclass_fields__})
            if k < len(statuses) and statuses[k] in drop_status:
                continue
            nums: list[int] = []
            anchors = []
            for eid in s.evidence:
                if eid not in ev_cache:
                    ev_cache[eid] = ws.get(eid)
                ev = ev_cache[eid]
                if ev is None:
                    unknown.append(eid)
                    continue
                evs = [ev] if isinstance(ev, Evidence) else [x for x in ws.get_many(getattr(ev, "evidence", [])) if isinstance(x, Evidence)]
                for e in evs:
                    if e.pid not in numbers:
                        numbers[e.pid] = len(numbers) + 1
                    if numbers[e.pid] not in nums:
                        nums.append(numbers[e.pid])
                    anchors.append({"evidence": e.id, "pid": e.pid, "page": e.anchor.page, "kind": e.anchor.kind,
                                    "table": e.anchor.table, "row": e.anchor.row, "col": e.anchor.col, "quote": e.quote})
            text, _ = render_metric_refs(ws, s.text)
            marker = "".join("[%d]" % n for n in sorted(nums))
            m = _END.search(text)
            sent = (text[:m.start()].rstrip() + marker + m.group(1)) if (m and marker) else (text + marker)
            para.append(sent.strip())
            evidence_map.append({"section": si, "sentence": k, "text": text, "refs": sorted(nums), "anchors": anchors,
                                 "status": statuses[k] if k < len(statuses) else None})
        if para:
            joiner = "" if any("一" <= ch <= "鿿" for ch in "".join(para)) else " "
            out_lines.append(joiner.join(para))
            out_lines.append("")
    refs = []
    for pid, n in sorted(numbers.items(), key=lambda x: x[1]):
        src = ws.get(pid)
        line = reference_line(n, src) if isinstance(src, Source) else "[%d] %s" % (n, pid)
        refs.append({"n": n, "pid": pid, "line": line})
    if refs:
        out_lines += ["## %s" % ref_heading, ""] + [r["line"] for r in refs]
    return {"markdown": "\n".join(out_lines).strip() + "\n", "references": refs, "evidence_map": evidence_map, "unknown_ids": sorted(set(unknown))}
