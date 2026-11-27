"""Small on-disk cache for successful API responses (metadata only, not PDFs)."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path


class DiskCache:
    def __init__(self, root: Path, ttl_s: float) -> None:
        self.root = root
        self.ttl_s = ttl_s
        self.enabled = ttl_s > 0
        if self.enabled:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
            except OSError:
                self.enabled = False

    def _path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode()).hexdigest()
        return self.root / digest[:2] / f"{digest}.json"

    def get(self, key: str) -> str | None:
        if not self.enabled:
            return None
        path = self._path(key)
        try:
            entry = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            return None
        if time.time() - entry.get("t", 0) > self.ttl_s:
            return None
        return entry.get("body")

    def put(self, key: str, body: str) -> None:
        if not self.enabled:
            return
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"t": time.time(), "body": body}), "utf-8")
            tmp.replace(path)
        except OSError:
            pass  # cache is best-effort
