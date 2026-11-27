"""rc-eval: the ResearchCopilot evaluation harness (design v0.2 §7).

Every number it reports comes from a run that can be exported and re-run: each run gets an id, records
its configuration, models, corpus hash and code version, and stores per-case records with their cost
(tokens, calls, time). Single cases are never used to infer overall quality."""

__version__ = "0.1.0"

import importlib.util as _ilu
import sys as _sys
from pathlib import Path as _Path

if _ilu.find_spec("research_core") is None:  # run from a checkout: use the sibling research-core
    _sys.path.insert(0, str(_Path(__file__).resolve().parents[2] / "research-core"))
