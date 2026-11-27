"""Metric registration with provenance (design v0.2 §5.3.3 (7)). A run reports metrics by printing
`RC_METRIC {"name": "acc", "value": 0.91, "split": "test"}` lines (the `rcmetric.py` helper does it) or by
writing `metrics.json` in its run folder ($RC_RUN_DIR); every registered Metric records where it came from (log file and
line, or file and JSON pointer). Reports may only cite metrics, never hand-written numbers."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional

from ..schemas import Metric, Run
from ..workspace import Workspace

PREFIX = "RC_METRIC "
HELPER = '''"""ResearchCopilot metric logging: rc_metric("acc", 0.91, split="test"). One JSON line per metric on stdout."""
import json


def rc_metric(name, value, split="", unit="", **extra):
    print("RC_METRIC " + json.dumps({"name": str(name), "value": float(value), "split": str(split), "unit": str(unit), **extra}), flush=True)
'''


def _ok(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def parse_stdout(path: Path, rel: str) -> list[dict]:
    out = []
    if not path.exists():
        return out
    for i, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.startswith(PREFIX):
            continue
        try:
            d = json.loads(line[len(PREFIX):])
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict) and d.get("name") and _ok(d.get("value")):
            out.append({**d, "source": {"file": rel, "line": i}})
    return out


def parse_json(path: Path, rel: str) -> list[dict]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    out = []
    if isinstance(data, dict):
        for k, v in data.items():
            if _ok(v):
                out.append({"name": k, "value": v, "source": {"file": rel, "pointer": "/" + k}})
            elif isinstance(v, dict):
                for split, x in v.items():
                    if _ok(x):
                        out.append({"name": k, "value": x, "split": split, "source": {"file": rel, "pointer": "/%s/%s" % (k, split)}})
    elif isinstance(data, list):
        for i, d in enumerate(data):
            if isinstance(d, dict) and d.get("name") and _ok(d.get("value")):
                out.append({**d, "source": {"file": rel, "pointer": "/%d" % i}})
    return out


def register(ws: Workspace, run: Run, run_dir: Path, by: Optional[dict] = None) -> list[Metric]:
    rel = lambda p: str(p.relative_to(ws.root))  # noqa: E731
    found = parse_stdout(run_dir / "stdout.log", rel(run_dir / "stdout.log")) + parse_json(run_dir / "metrics.json", rel(run_dir / "metrics.json"))
    ms = [Metric(run=run.id, experiment=run.experiment, name=str(d["name"]), value=float(d["value"]), split=str(d.get("split", "")),
                 seed=run.seed, unit=str(d.get("unit", "")), source=d["source"]) for d in found]
    return ws.put_many(ms, by=by) if ms else []  # type: ignore[return-value]


def install_helper(src_dir: Path) -> Path:
    src_dir.mkdir(parents=True, exist_ok=True)
    p = src_dir / "rcmetric.py"
    if not p.exists():
        p.write_text(HELPER, encoding="utf-8")
    return p
