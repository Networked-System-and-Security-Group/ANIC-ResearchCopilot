"""Runtime settings read from the environment once per process.

Secrets (S2_API_KEY, OPENALEX_API_KEY) never appear in tool output; only
whether they are set is reported.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "0.1.0"


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _float_env(name: str, default: float) -> float:
    raw = _env(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    contact_email: str = field(default_factory=lambda: _env("RC_CONTACT_EMAIL"))
    s2_api_key: str = field(default_factory=lambda: _env("S2_API_KEY"))
    openalex_api_key: str = field(default_factory=lambda: _env("OPENALEX_API_KEY"))
    cache_dir: Path = field(default_factory=lambda: Path(
        _env("RC_PAPERS_CACHE_DIR") or Path.home() / ".cache" / "research-copilot" / "papers"))
    cache_ttl_s: float = field(default_factory=lambda: _float_env("RC_PAPERS_CACHE_TTL_S", 7 * 24 * 3600))
    # fetch_fulltext may only write below this directory (default: server cwd = agent workspace).
    write_root: Path = field(default_factory=lambda: Path(_env("RC_PAPERS_WRITE_ROOT") or os.getcwd()).resolve())
    max_pdf_bytes: int = field(default_factory=lambda: int(_float_env("RC_PAPERS_MAX_PDF_MB", 60) * 1024 * 1024))
    http_timeout_s: float = field(default_factory=lambda: _float_env("RC_PAPERS_HTTP_TIMEOUT_S", 30))
    # Test hook: serve HTTP from recorded fixtures instead of the network.
    fixture_dir: str = field(default_factory=lambda: _env("RC_PAPERS_FIXTURE_DIR"))

    @property
    def user_agent(self) -> str:
        contact = f" (mailto:{self.contact_email})" if self.contact_email else ""
        return f"ResearchCopilot-papers-mcp/{VERSION}{contact}"
