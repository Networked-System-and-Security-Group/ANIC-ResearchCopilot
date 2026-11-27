"""Build the synthetic sample corpus (three tiny papers with booktabs tables) used by the sample datasets:

    python make_corpus.py            # writes corpus/*.pdf next to this file

The papers are synthetic and only exercise the harness; they are not evaluation data."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "research-core" / "tests"))

from pdfgen import HTML, HTML_B, ROWS_B, make_paper  # noqa: E402

HTML_C = HTML.replace("FastAttn: An Efficient Attention Kernel", "NovaAttn: Attention Revisited").replace(
    "We present FastAttn, an IO-aware attention kernel that reaches 78.4% top-1 accuracy on ImageNet while running 3.2x faster than the baseline.",
    "We present NovaAttn and re-run FastAttn under our training recipe.").replace("FastAttn tiles", "NovaAttn reorders").replace(
    "FastAttn improves accuracy by 4.3 points over Linformer under the same training budget.", "NovaAttn trades speed for accuracy.")
ROWS_C = [("Method", "Acc (%)", "Speed"), ("FastAttn", "77.0", "3.0x"), ("Linformer", "74.1", "1.0x"), ("NovaAttn (ours)", "79.0", "2.5x")]


def build(out: Path = HERE / "corpus") -> dict[str, str]:
    out.mkdir(parents=True, exist_ok=True)
    return {
        "fastattn": make_paper(out / "fastattn.pdf"),
        "turboattn": make_paper(out / "turboattn.pdf", html=HTML_B, rows=ROWS_B),
        "novaattn": make_paper(out / "novaattn.pdf", html=HTML_C, rows=ROWS_C),
    }


if __name__ == "__main__":
    for k, v in build().items():
        print(k, v)
