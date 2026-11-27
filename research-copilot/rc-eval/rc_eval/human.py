"""Human-judgement procedures (overall plan §6; implementation plan D3). The program prepares the material and
scores what people recorded; it never fills in a judgement.

Expert blind review (research question cards, ideas):

    python -m rc_eval blind make --items items.jsonl --out review/      # packets.md, ratings.csv, key.json
    python -m rc_eval blind score --key review/key.json --ratings review/ratings-*.csv

`items.jsonl`: one line per case, `{"id": "...", "kind": "qcard"|"idea", "arms": {"system": {...}, "baseline": {...}}}`
(arm contents are card fields or idea fields, rendered as text). The two arms of a case appear as A and B in a
seeded random order; `key.json` (kept by the organiser, not given to raters) maps them back. Raters score each
option 1–5 on clarity, researchability and novelty and name the option they prefer.

Researcher verification time:

    python -m rc_eval timing make <workspace> --n 20 --out timing/      # tasks.csv, instructions.md
    python -m rc_eval timing score timing/tasks.csv

Tasks are factual sentences sampled from the survey and checked answers, each with its evidence ids, assigned
alternately (seeded) to `system` (the researcher uses the evidence view: quote, table cell, page crop) or `raw`
(only the paper titles; the researcher opens the PDFs). The researcher writes the start and end times and a
verdict; scoring reports seconds per sentence by condition and the agreement with the program's verdict.
"""
from __future__ import annotations

import csv
import json
import random
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from .metrics import bootstrap_ci, mean, percentile, ratio

CRITERIA = ("clarity", "researchability", "novelty")
LABELS = {"object": "研究对象", "question": "问题", "scope": "范围", "criteria": "评价标准", "nearest": "最相近工作及区别",
          "title": "想法", "insight": "核心思路", "minimal_experiment": "最小实验", "hypotheses": "假设"}


def _render(arm: dict) -> str:
    out = []
    for k, v in arm.items():
        if k.startswith("_") or k in ("id", "status", "history"):
            continue
        if isinstance(v, list):
            v = "；".join(("%s：%s" % (x.get("title") or x.get("ref") or "", x.get("difference") or x.get("statement") or "")) if isinstance(x, dict) else str(x) for x in v)
        elif isinstance(v, dict):
            v = "；".join("%s=%s" % kv for kv in v.items())
        out.append("- **%s：** %s" % (LABELS.get(k, k), v or "（空）"))
    return "\n".join(out)


def blind_make(items_path: str | Path, out: str | Path, seed: int = 7) -> dict:
    items = [json.loads(x) for x in Path(items_path).read_text(encoding="utf-8").splitlines() if x.strip()]
    rng = random.Random(seed)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    key: dict[str, dict[str, str]] = {}
    md = ["# 专家盲评材料", "", "每个案例有 A、B 两个方案，来源已隐去，顺序随机。请按 1–5 分评价清晰度、可研究性、新颖性，并选出更好的一个。", ""]
    rows = []
    for it in items:
        arms = list(it["arms"].items())
        if len(arms) != 2:
            raise ValueError("case %s needs exactly two arms" % it.get("id"))
        rng.shuffle(arms)
        key[it["id"]] = {"A": arms[0][0], "B": arms[1][0]}
        md += ["## 案例 %s（%s）" % (it["id"], {"qcard": "研究问题卡", "idea": "研究想法"}.get(it.get("kind", ""), it.get("kind", ""))), ""]
        for label, (_, arm) in zip("AB", arms):
            md += ["### 方案 %s" % label, "", _render(arm), ""]
            rows.append({"case": it["id"], "option": label, **{c: "" for c in CRITERIA}, "preferred": "", "comment": ""})
    (out / "packets.md").write_text("\n".join(md), encoding="utf-8")
    with (out / "ratings.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["case", "option", *CRITERIA, "preferred", "comment"], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    (out / "key.json").write_text(json.dumps({"seed": seed, "key": key}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"cases": len(items), "packets": str(out / "packets.md"), "ratings": str(out / "ratings.csv"), "key": str(out / "key.json")}


def _num(x: Any) -> Optional[float]:
    try:
        v = float(str(x).strip())
    except ValueError:
        return None
    return v if 1 <= v <= 5 else None


def blind_score(key_path: str | Path, ratings: Iterable[str | Path]) -> dict:
    key = json.loads(Path(key_path).read_text(encoding="utf-8"))["key"]
    scores: dict[str, dict[str, list[float]]] = {}
    prefs: list[dict] = []
    raters = 0
    for path in ratings:
        raters += 1
        with Path(path).open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                arm = key.get(row["case"], {}).get(row["option"])
                if arm is None:
                    continue
                for c in CRITERIA:
                    v = _num(row.get(c))
                    if v is not None:
                        scores.setdefault(arm, {}).setdefault(c, []).append(v)
                p = (row.get("preferred") or "").strip().upper()
                if p in ("A", "B") and row["option"] == "A":
                    prefs.append({"rater": str(path), "case": row["case"], "arm": key[row["case"]][p]})
    arms = {a: {c: {"mean": mean(v), "ci95": bootstrap_ci(v), "n": len(v)} for c, v in by.items()} for a, by in scores.items()}
    wins: dict[str, int] = {}
    for p in prefs:
        wins[p["arm"]] = wins.get(p["arm"], 0) + 1
    by_case: dict[str, set] = {}
    for p in prefs:
        by_case.setdefault(p["case"], set()).add(p["arm"])
    multi = [c for c in by_case if sum(1 for p in prefs if p["case"] == c) > 1]
    return {"raters": raters, "cases": len(key), "scores": arms, "preferences": len(prefs),
            "win_rate": {a: ratio(n, len(prefs)) for a, n in wins.items()},
            "agreement": ratio(sum(1 for c in multi if len(by_case[c]) == 1), len(multi)) if multi else None}


def _sentences(ws: Path) -> list[dict]:
    out = []
    sv = ws / "report" / "survey.json"
    if sv.exists():
        doc = json.loads(sv.read_text(encoding="utf-8"))
        for i, sec in enumerate(doc.get("sections") or []):
            for j, s in enumerate(sec.get("sentences") or []):
                if s.get("evidence") and s.get("kind") != "transition":
                    out.append({"source": "survey §%d.%d" % (i + 1, j + 1), "text": s.get("text", ""), "evidence": s["evidence"], "system": s.get("status", "")})
    for f in sorted((ws / ".rc" / "answers").glob("ANS-*.json")) if (ws / ".rc" / "answers").is_dir() else []:
        doc = json.loads(f.read_text(encoding="utf-8"))
        for s in doc.get("sentences") or []:
            if s.get("evidence"):
                out.append({"source": f.stem, "text": s.get("text", ""), "evidence": s["evidence"], "system": s.get("status", "")})
    return out


TIMING_FIELDS = ["task", "condition", "source", "sentence", "evidence", "system_verdict", "started_at", "ended_at", "verdict", "issue", "note"]


def timing_make(ws_path: str | Path, out: str | Path, n: int = 20, seed: int = 7) -> dict:
    ws = Path(ws_path)
    pool = _sentences(ws)
    rng = random.Random(seed)
    rng.shuffle(pool)
    pool = pool[:n]
    conds = ["system", "raw"] * ((len(pool) + 1) // 2)
    rng.shuffle(conds)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "tasks.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TIMING_FIELDS, lineterminator="\n")
        w.writeheader()
        for i, (s, c) in enumerate(zip(pool, conds), 1):
            w.writerow({"task": "T%02d" % i, "condition": c, "source": s["source"], "sentence": s["text"], "evidence": " ".join(s["evidence"]),
                        "system_verdict": s["system"] if c == "system" else "", "started_at": "", "ended_at": "", "verdict": "", "issue": "", "note": ""})
    (out / "instructions.md").write_text("\n".join([
        "# 研究者核验时间：计时说明", "",
        "1. 按 tasks.csv 的顺序逐条核验句子是否被所引证据支持。",
        "2. condition=system：在 ResearchCopilot 中打开证据（侧栏证据卡：原文、表格单元格、页面截图）核验；condition=raw：只用论文 PDF 核验，不打开证据卡。",
        "3. 开始时在 started_at 写入时间（如 14:05:30），得出结论时在 ended_at 写入时间；中途被打断请在 note 说明，该条不计时。",
        "4. verdict 填 supported / partial / unsupported；issue 可填 attribution / condition / strength / scope（可多个，用空格分隔）。",
        "5. 不要事先浏览其他任务；system 条的 system_verdict 仅供对照，请独立判断。", ""]), encoding="utf-8")
    return {"tasks": len(pool), "file": str(out / "tasks.csv"), "available": len(_sentences(ws))}


def _secs(a: str, b: str) -> Optional[float]:
    fmts = ("%H:%M:%S", "%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")
    for fmt in fmts:
        try:
            d = (datetime.strptime(b.strip(), fmt) - datetime.strptime(a.strip(), fmt)).total_seconds()
            return d if d >= 0 else None
        except ValueError:
            continue
    return None


def timing_score(tasks_path: str | Path) -> dict:
    by: dict[str, list[float]] = {}
    agree = total = 0
    skipped = 0
    with Path(tasks_path).open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            s = _secs(row.get("started_at") or "", row.get("ended_at") or "")
            if s is None or (row.get("note") or "").strip().startswith("中断"):
                skipped += 1
                continue
            by.setdefault(row["condition"], []).append(s)
            if row.get("system_verdict") and row.get("verdict"):
                total += 1
                sv = {"verified": "supported", "unverifiable": "partial"}.get(row["system_verdict"], row["system_verdict"])
                agree += 1 if sv == row["verdict"].strip() else 0
    out = {c: {"n": len(v), "median_s": percentile(v, 0.5), "p90_s": percentile(v, 0.9), "mean_s": mean(v)} for c, v in by.items()}
    sys_m, raw_m = (out.get("system") or {}).get("median_s"), (out.get("raw") or {}).get("median_s")
    return {"by_condition": out, "skipped": skipped, "speedup": round(raw_m / sys_m, 3) if sys_m and raw_m else None,
            "agreement_with_system": ratio(agree, total)}
