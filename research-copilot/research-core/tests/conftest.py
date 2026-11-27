import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from research_core.workspace import Workspace  # noqa: E402


@pytest.fixture()
def ws(tmp_path):
    w = Workspace(tmp_path / "topic")
    w.init("测试课题")
    yield w
    w.close()
