"""Multimodal academic parsing (design v0.2 §4.3): blocks, passages, tables with
cells, figures with captions and mentions, formulas, OCR fallback and a parse
quality report. Entry points: `import_pdf` and `parse_paper`."""

from .pdf import import_pdf, parse_paper  # noqa: F401
