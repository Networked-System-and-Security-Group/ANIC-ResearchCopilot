"""Screenshot every preview view and report console errors and empty views (F5).

    python3 packages/research/ui-research/preview/shoot.py <out-dir> [view …]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

VIEWS = ["overview", "turn", "mode-chat", "mode-research", "mode-idea", "mode-experiment"] + ["tab-" + t for t in (
    "overview", "memory", "qcard-Q-0001", "survey", "outline", "protocol", "lineage", "core", "matrix", "conflicts", "ideas", "novelty-I-0001",
    "experiment-X-0002", "reproduction-X-0002", "map", "evidence-EV-0006", "answer-ANS-0001", "trace-R-0001")]


def main(out: str, views: list[str]) -> int:
    dst = Path(out)
    dst.mkdir(parents=True, exist_ok=True)
    report = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        for i, v in enumerate(views or VIEWS, 1):
            page = b.new_page(viewport={"width": 1200 if not v.startswith("tab-") else 500, "height": 900}, device_scale_factor=2)
            errors: list[str] = []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto("http://localhost:5199/?view=%s" % v)
            page.wait_for_timeout(1500)
            frame = page.locator(".frame")
            text = frame.inner_text() if frame.count() else ""
            name = "%02d-%s.png" % (i, v)
            (frame if frame.count() else page).screenshot(path=str(dst / name))
            problems = [e for e in errors if "favicon" not in e]
            if "加载" in text[:200] and len(text) < 120:
                problems.append("view still loading")
            if "读取失败" in text or "rc.tab.failed" in text:
                problems.append("read failed")
            import re
            for pat, what in ((r"\bundefined\b|\bNaN\b", "undefined/NaN shown"), (r"\b(?:rc|ov|nov|exp|mem|qc|page|mode)\.[a-z][\w.]*", "untranslated key"),
                              (r"\{[a-z_]+\}", "unfilled placeholder")):
                hits = sorted(set(re.findall(pat, text)))
                if hits:
                    problems.append("%s: %s" % (what, ", ".join(hits[:5])))
            report.append({"view": v, "file": name, "chars": len(text), "problems": problems})
            page.close()
        b.close()
    (dst / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in report:
        print("%-28s %6d chars  %s" % (r["view"], r["chars"], "; ".join(r["problems"])[:200]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2:]))
