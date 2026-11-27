"""Which code is running: the commit the launcher recorded (RC_BUILD_COMMIT), else the commit of the
checkout this package was imported from, else "unknown". Shown in the UI so a deployment can be told
apart from the repository copy it came from."""
from __future__ import annotations

import os
import subprocess
from functools import lru_cache
from pathlib import Path

from . import __version__


@lru_cache(maxsize=1)
def build_info() -> dict:
    commit = os.environ.get("RC_BUILD_COMMIT", "").strip()
    dirty = os.environ.get("RC_BUILD_DIRTY", "").strip() in ("1", "true", "yes")
    if not commit:
        here = Path(__file__).resolve().parent
        try:
            commit = subprocess.run(["git", "-C", str(here), "rev-parse", "--short=10", "HEAD"], capture_output=True, text=True,
                                    timeout=3, check=False).stdout.strip()
            if commit:
                dirty = bool(subprocess.run(["git", "-C", str(here), "status", "--porcelain", "--untracked-files=no"], capture_output=True,
                                            text=True, timeout=3, check=False).stdout.strip())
        except (OSError, subprocess.SubprocessError):
            commit = ""
    return {"version": __version__, "commit": commit or "unknown", "dirty": dirty}
