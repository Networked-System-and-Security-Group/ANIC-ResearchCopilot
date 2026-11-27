"""Run budget (design v0.2 §4.7.3): token / wall-clock / call limits split across
stages; an over-spending stage may borrow from later degradable stages; when the
total is exhausted the run goes to finalize and delivers its best level."""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .schemas import now_iso

DEPTH_BUDGETS = {  # rough defaults; replaced by measured values after M0
    "quick": {"tokens": 400_000, "wall_s": 30 * 60, "calls": 200},
    "standard": {"tokens": 1_500_000, "wall_s": 90 * 60, "calls": 600},
    "deep": {"tokens": 3_000_000, "wall_s": 180 * 60, "calls": 1200},
}


@dataclass
class Budget:
    tokens: int = 1_500_000
    wall_s: float = 5400.0
    calls: int = 600
    shares: dict[str, float] = field(default_factory=dict)       # stage -> fraction of the total
    degradable: list[str] = field(default_factory=list)          # stages that may lend budget
    used: dict[str, dict[str, float]] = field(default_factory=dict)
    started: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        self._lock = threading.Lock()

    @classmethod
    def for_depth(cls, depth: str, shares: Optional[dict[str, float]] = None, degradable: Optional[list[str]] = None) -> "Budget":
        b = DEPTH_BUDGETS.get(depth, DEPTH_BUDGETS["standard"])
        return cls(tokens=b["tokens"], wall_s=b["wall_s"], calls=b["calls"], shares=dict(shares or {}), degradable=list(degradable or []))

    def _stage(self, stage: str) -> dict[str, float]:
        return self.used.setdefault(stage, {"tokens": 0, "calls": 0, "borrowed_tokens": 0})

    def charge(self, stage: str, tokens: int = 0, calls: int = 0) -> None:
        with self._lock:
            u = self._stage(stage or "_")
            u["tokens"] += int(tokens)
            u["calls"] += int(calls)

    def total_used(self) -> dict[str, float]:
        return {"tokens": sum(u["tokens"] for u in self.used.values()), "calls": sum(u["calls"] for u in self.used.values()),
                "wall_s": round(time.time() - self.started, 1)}

    def allowance(self, stage: str) -> dict[str, float]:
        share = self.shares.get(stage)
        if share is None:
            return {"tokens": self.tokens, "calls": self.calls}
        u = self._stage(stage)
        return {"tokens": int(self.tokens * share) + u["borrowed_tokens"], "calls": int(self.calls * share) + 1}

    def remaining(self, stage: Optional[str] = None) -> dict[str, float]:
        tot = self.total_used()
        rem = {"tokens": self.tokens - tot["tokens"], "calls": self.calls - tot["calls"], "wall_s": self.wall_s - tot["wall_s"]}
        if stage:
            a, u = self.allowance(stage), self._stage(stage)
            rem["stage_tokens"] = a["tokens"] - u["tokens"]
            rem["stage_calls"] = a["calls"] - u["calls"]
        return rem

    def exhausted(self) -> bool:
        r = self.remaining()
        return r["tokens"] <= 0 or r["calls"] <= 0 or r["wall_s"] <= 0

    def stage_over(self, stage: str) -> bool:
        r = self.remaining(stage)
        return r.get("stage_tokens", 1) <= 0 or r.get("stage_calls", 1) <= 0

    def borrow(self, stage: str, tokens: int) -> int:
        """Move unused allowance from degradable stages to `stage`; returns tokens moved."""
        moved = 0
        with self._lock:
            for lender in self.degradable:
                if lender == stage or tokens - moved <= 0:
                    continue
                a = int(self.tokens * self.shares.get(lender, 0)) + self._stage(lender)["borrowed_tokens"]
                free = a - self._stage(lender)["tokens"]
                take = max(0, min(free, tokens - moved))
                if take:
                    self._stage(lender)["borrowed_tokens"] -= take
                    self._stage(stage)["borrowed_tokens"] += take
                    moved += take
        return moved

    def to_dict(self) -> dict:
        return {"tokens": self.tokens, "wall_s": self.wall_s, "calls": self.calls, "shares": self.shares,
                "degradable": self.degradable, "used": self.used, "started": self.started}

    @classmethod
    def from_dict(cls, d: dict) -> "Budget":
        b = cls(tokens=int(d.get("tokens", 0)), wall_s=float(d.get("wall_s", 0)), calls=int(d.get("calls", 0)),
                shares=dict(d.get("shares") or {}), degradable=list(d.get("degradable") or []))
        b.used = {k: dict(v) for k, v in (d.get("used") or {}).items()}
        b.started = float(d.get("started") or time.time())
        return b


class UsageLedger:
    """`usage.jsonl`: one line per model call (role, model, tokens, time, prompt id, ok)."""

    def __init__(self, path: Optional[Path | str]):
        self.path = Path(path) if path else None
        self.memory: list[dict] = []
        self._lock = threading.Lock()

    def add(self, rec: dict) -> None:
        rec = {"at": now_iso(), **rec}
        with self._lock:
            if self.path is None:
                self.memory.append(rec)
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def read(self) -> list[dict]:
        if self.path is None:
            return list(self.memory)
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def summary(self, prices: Optional[dict[str, dict[str, float]]] = None) -> dict:
        """prices: model -> {"input": $/1M, "cached": $/1M, "output": $/1M} (user-configured)."""
        out = {"calls": 0, "failed": 0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0, "ms": 0, "by_role": {}}
        cost = 0.0
        for r in self.read():
            out["calls"] += 1
            out["failed"] += 0 if r.get("ok", True) else 1
            for k in ("input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens", "ms"):
                out[k] += int(r.get(k) or 0)
            role = out["by_role"].setdefault(r.get("role", "?"), {"calls": 0, "output_tokens": 0})
            role["calls"] += 1
            role["output_tokens"] += int(r.get("output_tokens") or 0)
            p = (prices or {}).get(r.get("model", ""))
            if p:
                fresh = int(r.get("input_tokens") or 0) - int(r.get("cached_tokens") or 0)
                cost += (fresh * p.get("input", 0) + int(r.get("cached_tokens") or 0) * p.get("cached", p.get("input", 0))
                         + int(r.get("output_tokens") or 0) * p.get("output", 0)) / 1e6
        out["cache_hit_rate"] = round(out["cached_tokens"] / out["input_tokens"], 3) if out["input_tokens"] else None
        if prices:
            out["cost_usd"] = round(cost, 4)
        return out
