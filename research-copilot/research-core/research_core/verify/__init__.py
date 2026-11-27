"""Evidence contract and program verification (design v0.2 §4.4).

Seven checks, cheapest first; a check that fails stops the more expensive ones:
1 evidence exists → 2 quote located → 3 numbers present → 4 subject consistent →
5 entailment (model) → 6 strength calibrated → 7 comparisons comparable.
"""

from .contract import SentenceClaim, parse_marked_text, verify_sentences  # noqa: F401
from .render import render_markdown  # noqa: F401
