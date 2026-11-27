from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papers_mcp.config import Settings  # noqa: E402
from papers_mcp.fixtures import FixtureTransport  # noqa: E402
from papers_mcp.service import PapersService  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(contact_email="", s2_api_key="", openalex_api_key="", cache_dir=tmp_path / "cache",
                    cache_ttl_s=0, write_root=tmp_path / "workspace", fixture_dir=str(FIXTURES))


@pytest.fixture
async def service(settings: Settings):
    (settings.write_root).mkdir(parents=True, exist_ok=True)
    transport = FixtureTransport(FIXTURES)
    svc = PapersService(settings, transport)
    svc.transport = transport  # type: ignore[attr-defined]
    yield svc
    await svc.aclose()
