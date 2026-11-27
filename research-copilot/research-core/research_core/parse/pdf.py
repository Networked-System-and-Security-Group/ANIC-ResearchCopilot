"""PDF → research objects.

Layout blocks with font statistics give headings, captions, running headers and
the reference section; passages keep page + character spans so every quote can
be located again; tables come from PyMuPDF's table finder with header/unit/value
normalization and a reliability flag; figures and formulas become objects with
their captions and the sentences that mention them. Scanned pages fall back to
tesseract when it is installed.
"""
from __future__ import annotations

import contextlib
import hashlib
import re
import sys
import shutil
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Optional

from ..schemas import Cell, Figure, Formula, Passage, Source, Table
from ..textutil import clean_text, normalize
from ..workspace import Workspace
from .numbers import parse_number

try:
    import pymupdf  # type: ignore
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

_CAPTION = re.compile(r"^\s*(?P<kind>fig(?:ure)?\.?|table|tab\.|图|表)\s*(?P<num>[0-9IVX]+[a-z]?)\s*[:.：]?", re.I)
_SECTION_NUM = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?|[IVX]+\.|[A-Z]\.)\s+\S")
_REF_HEAD = re.compile(r"^\s*(references|bibliography|参考文献)\s*$", re.I)
_ABSTRACT = re.compile(r"^\s*(abstract|摘要)\b", re.I)
_EQ_NUM = re.compile(r"\((\d{1,3}[a-z]?)\)\s*$")
_MATH = re.compile(r"[=∑∏∫√≤≥≈≠∈∀∃∂∇αβγδεθλμσφψωΣΠΩ^_]|\\[a-z]+")
PASSAGE_CHARS = 1100
MIN_TEXT_CHARS = 40


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def import_pdf(ws: Workspace, path: str | Path, meta: Optional[dict] = None, by: Optional[dict] = None) -> Source:
    """Copy a PDF into the workspace (deduplicated by sha256) and register its Source."""
    p = Path(path).expanduser()
    if not p.is_file():
        from ..resilience import INPUT, RCError
        raise RCError(INPUT, "PDF not found: %s" % p, field_name="pdf_path")
    sha = _sha256(p)
    for src in ws.query("source"):
        if src.external_ids.get("sha256") == sha:
            return src
    meta = dict(meta or {})
    src = Source(title=meta.get("title", p.stem), authors=meta.get("authors", []), year=meta.get("year"),
                 venue=meta.get("venue", ""), abstract=meta.get("abstract", ""),
                 external_ids={"sha256": sha, "file": p.name, **(meta.get("external_ids") or {})},
                 oa_url=meta.get("oa_url", ""), license=meta.get("license", ""))
    src = ws.put(src, by=by)
    dest = ws.path("corpus/papers/%s/source.pdf" % src.id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(p, dest)
    src.pdf_path = str(dest.relative_to(ws.root))
    return ws.put(src, by=by)


# ── layout ────────────────────────────────────────────────────────────────
def _span_bold(span: dict) -> bool:
    return bool(span.get("flags", 0) & 16) or "bold" in (span.get("font") or "").lower()


def _blocks(page) -> list[dict]:
    out = []
    d = page.get_text("dict")
    for b in d.get("blocks", []):
        if b.get("type") != 0:
            continue
        lines, sizes, bold = [], [], 0
        nchars = 0
        for ln in b.get("lines", []):
            txt = "".join(s.get("text", "") for s in ln.get("spans", []))
            if txt.strip():
                lines.append(txt)
            for s in ln.get("spans", []):
                n = len(s.get("text", "").strip())
                if n:
                    sizes.append(s.get("size", 0))
                    nchars += n
                    bold += n if _span_bold(s) else 0
        text = "\n".join(lines).strip()
        if not text:
            continue
        out.append({"bbox": list(b["bbox"]), "text": text, "size": max(sizes) if sizes else 0,
                    "bold": nchars > 0 and bold / nchars > 0.6, "lines": len(lines)})
    return out


def _classify(blocks_by_page: list[list[dict]], page_heights: list[float]) -> None:
    sizes = [b["size"] for bs in blocks_by_page for b in bs if len(b["text"]) > 40]
    body = statistics.median(sizes) if sizes else 10.0
    repeated: dict[str, int] = {}
    for bs, h in zip(blocks_by_page, page_heights):
        for b in bs:
            y0, y1 = b["bbox"][1], b["bbox"][3]
            if y1 < 0.07 * h or y0 > 0.93 * h:
                key = re.sub(r"\d+", "#", normalize(b["text"]))[:60]
                repeated[key] = repeated.get(key, 0) + 1
    in_refs = False
    for pi, (bs, h) in enumerate(zip(blocks_by_page, page_heights)):
        for b in bs:
            t, y0, y1 = b["text"], b["bbox"][1], b["bbox"][3]
            key = re.sub(r"\d+", "#", normalize(t))[:60]
            short = len(t) < 120 and b["lines"] <= 2
            if (y1 < 0.07 * h or y0 > 0.93 * h) and (repeated.get(key, 0) >= 2 or re.fullmatch(r"\s*\d+\s*", t)):
                b["kind"] = "furniture"
            elif _CAPTION.match(t):
                b["kind"] = "caption"
            elif short and _REF_HEAD.match(t):
                b["kind"] = "heading"
                in_refs = True
            elif pi == 0 and short and b["size"] >= body * 1.45:
                b["kind"] = "title"
            elif short and (b["size"] >= body * 1.12 or (b["bold"] and _SECTION_NUM.match(t))) and not t.rstrip().endswith("."):
                b["kind"] = "heading"
                in_refs = False
            elif in_refs:
                b["kind"] = "reference"
            elif _looks_formula(t):
                b["kind"] = "formula"
            else:
                b["kind"] = "body"


def _looks_formula(t: str) -> bool:
    s = t.strip()
    if len(s) > 220 or len(s) < 3:
        return False
    math = len(_MATH.findall(s))
    letters = len(re.findall(r"[A-Za-z一-鿿]{3,}", s))
    return (_EQ_NUM.search(s) is not None and math >= 1) or (math >= 3 and letters <= 3)


def _ocr_page(page, dpi: int = 200) -> str:
    exe = shutil.which("tesseract")
    if not exe:
        return ""
    pix = page.get_pixmap(dpi=dpi)
    try:
        r = subprocess.run([exe, "stdin", "stdout", "-l", "eng+chi_sim"], input=pix.tobytes("png"), capture_output=True, timeout=90)
        if r.returncode != 0:
            r = subprocess.run([exe, "stdin", "stdout"], input=pix.tobytes("png"), capture_output=True, timeout=90)
        return r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return ""


# ── tables ────────────────────────────────────────────────────────────────
def _find_tables(page, blocks: list[dict]) -> list[tuple[Any, str]]:
    """Ruled tables first; then, under each "Table N" caption, booktabs-style tables
    (horizontal rules + text columns) and finally pure text alignment."""
    found: list[tuple[Any, str]] = []
    with contextlib.redirect_stdout(sys.stderr):  # pymupdf prints hints; stdout is the MCP transport
        try:
            found = [(t, "lines") for t in page.find_tables().tables]
        except Exception:  # noqa: BLE001
            found = []
        taken = [pymupdf.Rect(t.bbox) for t, _ in found]
        ordered = sorted(blocks, key=lambda b: (b["bbox"][1], b["bbox"][0]))
        for k, b in enumerate(ordered):
            m = _CAPTION.match(b["text"]) if b.get("kind") == "caption" else None
            if not m or not m.group("kind").lower().startswith(("table", "tab", "表")):
                continue
            cap = pymupdf.Rect(b["bbox"])
            if any(r.y0 >= cap.y1 - 2 and r.y0 - cap.y1 < 60 or r.y1 <= cap.y0 + 2 and cap.y0 - r.y1 < 60 for r in taken):
                continue
            end = cap.y1 + 320
            for nb in ordered[k + 1:]:
                if nb["bbox"][1] <= cap.y1:
                    continue
                width = nb["bbox"][2] - nb["bbox"][0]
                prose = len(nb["text"]) > 60 and len(nb["text"].split()) >= 8 and width > 0.6 * page.rect.width and "|" not in nb["text"]
                if nb.get("kind") in ("heading", "caption", "title") or prose:
                    end = min(end, nb["bbox"][1] - 1)
                    break
            clip = pymupdf.Rect(page.rect.x0 + 10, cap.y1 + 1, page.rect.x1 - 10, end)
            if clip.height < 20:
                continue
            for strat, kw in (("text", {"strategy": "text"}), ("rules+text", {"vertical_strategy": "text", "horizontal_strategy": "lines"})):
                try:
                    cand = [t for t in page.find_tables(clip=clip, **kw).tables if t.row_count >= 2 and t.col_count >= 2]
                except Exception:  # noqa: BLE001
                    cand = []
                if cand:
                    found.append((max(cand, key=lambda t: t.row_count * t.col_count), strat))
                    taken.append(pymupdf.Rect(found[-1][0].bbox))
                    break
    return found


def _expand_rows(rows: list[list]) -> list[list]:
    """Split rows whose cells all hold the same number of text lines (rules-only tables)."""
    out = []
    for r in rows:
        parts = [((c or "").split("\n") if c else [""]) for c in r]
        counts = {len(p) for p, c in zip(parts, r) if (c or "").strip()}
        if len(counts) == 1 and (k := counts.pop()) > 1:
            out.extend([[p[i] if len(p) == k else "" for p in parts] for i in range(k)])
        else:
            out.append([(c or "").replace("\n", " ") for c in r])
    return out


def _rows_by_words(page, tb) -> Optional[list[list]]:
    """Cell texts from the page's words whose centres fall in each cell rectangle.

    PyMuPDF 2.x's ``Table.extract`` can split decimal points onto their own line and drop spaces in
    booktabs tables; reading words by cell rectangle is stable across versions. Returns None when the
    table has no cell rectangles (the caller then falls back to ``extract``)."""
    try:
        grid = [list(r.cells) for r in tb.rows]
    except Exception:  # noqa: BLE001
        return None
    if not grid or not any(c for r in grid for c in r):
        return None
    words = page.get_text("words", clip=pymupdf.Rect(tb.bbox))
    out: list[list] = []
    for r in grid:
        row = []
        for c in r:
            if not c:
                row.append("")
                continue
            rect = pymupdf.Rect(c)
            hit = [w for w in words if rect.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))]
            hit.sort(key=lambda w: (round(w[1]), w[0]))
            row.append(" ".join(w[4] for w in hit))
        out.append(row)
    return out


def _tables_on_page(page, page_no: int, blocks: list[dict]) -> list[Table]:
    out: list[Table] = []
    spans = []
    for b in page.get_text("dict").get("blocks", []):
        for ln in b.get("lines", []):
            for s in ln.get("spans", []):
                if s.get("text", "").strip():
                    spans.append((pymupdf.Rect(s["bbox"]), _span_bold(s)))
    for tb, strategy in _find_tables(page, blocks):
        by_words = _rows_by_words(page, tb)
        if by_words is not None and sum(1 for r in by_words for c in r if c.strip()) >= 2:
            rows = by_words
        else:
            try:
                rows = tb.extract()
            except Exception:  # noqa: BLE001
                continue
        rows = _expand_rows([r for r in rows if any((c or "").strip() for c in r)])
        if len(rows) < 2:
            continue
        keep = [j for j in range(max(len(r) for r in rows)) if any(j < len(r) and (r[j] or "").strip() for r in rows)]
        rows = [[(r[j] if j < len(r) else "") for j in keep] for r in rows]
        n_rows, n_cols = len(rows), len(keep)
        cells: list[Cell] = []
        numeric_body = total_body = 0
        for i, row in enumerate(rows):
            for jj, j in enumerate(keep):
                txt = re.sub(r"\s+", " ", row[jj] or "").strip()
                bbox: list[float] = []
                try:
                    rc = tb.rows[i].cells[j] if strategy == "lines" else None
                    bbox = list(rc) if rc else []
                except (IndexError, AttributeError):
                    bbox = []
                if not bbox and txt:
                    hits = page.search_for(txt[:40], clip=pymupdf.Rect(tb.bbox))
                    bbox = list(hits[0]) if hits else []
                val, unit = parse_number(txt)
                bold = bool(bbox) and any(bd for r, bd in spans if bd and r.intersects(pymupdf.Rect(bbox)))
                cells.append(Cell(row=i, col=jj, text=txt, value=val, unit=unit, bbox=[round(x, 1) for x in bbox], bold=bold))
                if i > 0 and jj > 0 and txt:
                    total_body += 1
                    numeric_body += val is not None
        header_rows = 1
        if n_rows > 3 and all(c.value is None for c in cells if c.row == 1 and c.col > 0 and c.text):
            header_rows = 2
        ratio = numeric_body / max(1, total_body)
        reliable = n_cols >= 2 and (ratio >= (0.2 if strategy == "lines" else 0.35)) and all(
            sum(1 for c in cells if c.row == i and c.text) >= 2 for i in range(header_rows, n_rows))
        caption = _nearest_caption(blocks, pymupdf.Rect(tb.bbox), ("table", "tab", "表"))
        out.append(Table(page=page_no, bbox=[round(x, 1) for x in tb.bbox], caption=caption, header_rows=header_rows,
                         n_rows=n_rows, n_cols=n_cols, cells=cells, reliable=reliable, strategy=strategy))
    return out


def _nearest_caption(blocks: list[dict], rect, kinds: tuple[str, ...]) -> str:
    best, best_d = "", 1e9
    for b in blocks:
        if b.get("kind") != "caption":
            continue
        m = _CAPTION.match(b["text"])
        if not m or not m.group("kind").lower().startswith(kinds):
            continue
        r = pymupdf.Rect(b["bbox"])
        d = min(abs(r.y1 - rect.y0), abs(r.y0 - rect.y1))
        if d < best_d and d < 120:
            best, best_d = b["text"].replace("\n", " "), d
    return best


# ── main ──────────────────────────────────────────────────────────────────
PARSER_VERSION = "pdf@2"


def parse_paper(ws: Workspace, pid: str, pdf_path: Optional[str] = None, *, ocr: bool = True, max_pages: int = 80,
                render_images: bool = True, formula_recognizer: Optional[Callable[[bytes], str]] = None, by: Optional[dict] = None,
                force: bool = False) -> dict:
    """Parse one paper's PDF into passages, tables, figures and formulas; returns the parse report.

    B6: a PDF already parsed in this workspace with the same content (sha256), parser version and options
    is not parsed again (the stored report comes back with `reused: true`), so repeated runs and repeated
    imports do not re-parse; `force=True` (rc_parse) parses anyway."""
    src = ws.get(pid)
    if src is None or src.type != "source":
        from ..resilience import INPUT, RCError
        raise RCError(INPUT, "unknown paper id %s" % pid, field_name="pid", example="P-0001")
    path = Path(pdf_path) if pdf_path else (ws.root / src.pdf_path if src.pdf_path else None)
    if path is None or not path.exists():
        from ..resilience import RESOURCE, RCError
        raise RCError(RESOURCE, "no PDF for %s; import one or keep it abstract-only" % pid, source="parse")
    pdir = ws.path("corpus/papers/%s" % pid)
    sha = _sha256(path)
    options = {"ocr": ocr, "max_pages": max_pages, "render_images": render_images, "formulas": bool(formula_recognizer)}
    t0 = time.monotonic()
    old = ws.read_json("corpus/papers/%s/parse_report.json" % pid, None)
    if (not force and isinstance(old, dict) and old.get("pdf_sha256") == sha and old.get("parser") == PARSER_VERSION
            and old.get("options") == options and ws.query("passage", pid=pid, limit=1)):
        from ..efficiency import log_event
        log_event(ws, "parse", pid=pid, reused=True, saved_ms=old.get("ms"))
        return {**old, "reused": True}
    report: dict[str, Any] = {"pid": pid, "pages": 0, "ocr_pages": [], "tables": 0, "reliable_tables": 0, "figures": 0,
                              "formulas": 0, "formulas_latex": 0, "passages": 0, "failures": [],
                              "pdf_sha256": sha, "parser": PARSER_VERSION, "options": options}
    with pymupdf.open(str(path)) as doc:
        n = min(doc.page_count, max_pages)
        report["pages"] = n
        heights = [doc[i].rect.height for i in range(n)]
        blocks_by_page = []
        for i in range(n):
            page = doc[i]
            bs = _blocks(page)
            if sum(len(b["text"]) for b in bs) < MIN_TEXT_CHARS and ocr and page.get_images():
                txt = _ocr_page(page)
                if len(txt.strip()) > MIN_TEXT_CHARS:
                    bs = [{"bbox": list(page.rect), "text": txt.strip(), "size": 10.0, "bold": False, "lines": txt.count("\n") + 1}]
                    report["ocr_pages"].append(i + 1)
                else:
                    report["failures"].append({"page": i + 1, "reason": "no text layer and OCR unavailable or empty"})
            blocks_by_page.append(bs)
        _classify(blocks_by_page, heights)

        page_texts: list[str] = []
        passages: list[Passage] = []
        figures: list[Figure] = []
        formulas: list[Formula] = []
        tables: list[Table] = []
        section = ""
        title = next((b["text"].replace("\n", " ") for b in blocks_by_page[0] if b.get("kind") == "title"), "") if blocks_by_page else ""
        abstract = ""
        ref_blocks: list[str] = []
        for i, bs in enumerate(blocks_by_page):
            page = doc[i]
            text_parts: list[str] = []
            offset = 0
            buf, buf_start = [], 0

            def flush() -> None:
                nonlocal buf, buf_start
                if buf:
                    t = "\n".join(buf).strip()
                    if t:
                        passages.append(Passage(page=i + 1, section=section, span=[buf_start, buf_start + len(t)], text=t,
                                                sha=hashlib.sha1(t.encode("utf-8")).hexdigest()[:12]))
                    buf = []

            for b in bs:
                kind = b.get("kind", "body")
                if kind == "furniture":
                    continue
                t = b["text"]
                start = offset
                text_parts.append(t)
                offset += len(t) + 1
                if kind in ("heading", "title"):
                    flush()
                    section = t.replace("\n", " ")[:120]
                    continue
                if kind == "caption":
                    m = _CAPTION.match(t)
                    if m and not m.group("kind").lower().startswith(("table", "tab", "表")):
                        figures.append(Figure(page=i + 1, bbox=b["bbox"], label=_label(m), caption=t.replace("\n", " ")))
                    continue
                if kind == "formula":
                    m = _EQ_NUM.search(t)
                    formulas.append(Formula(page=i + 1, bbox=[round(x, 1) for x in b["bbox"]], number=m.group(1) if m else "", raw_text=t))
                    # formulas stay in the passage text too so quotes around them still locate
                if kind == "reference":
                    ref_blocks.append(t)
                    continue
                if not buf:
                    buf_start = start
                if not abstract and _ABSTRACT.match(t):
                    abstract = _ABSTRACT.sub("", t, count=1).strip(" :：.\n")
                buf.append(t)
                if sum(len(x) for x in buf) >= PASSAGE_CHARS:
                    flush()
            flush()
            page_texts.append("\n".join(text_parts))
            try:
                tables.extend(_tables_on_page(page, i + 1, bs))
            except Exception as exc:  # noqa: BLE001
                report["failures"].append({"page": i + 1, "reason": "table finder: %s" % exc})
            # figure image boxes on this page: attach the nearest image above each caption
            if render_images:
                for f in [f for f in figures if f.page == i + 1 and not f.image_path]:
                    rect = _image_rect_for_caption(page, f.bbox)
                    if rect is not None:
                        f.bbox = [round(x, 1) for x in rect]
            for eq in [e for e in formulas if e.page == i + 1 and not e.image_path]:
                if render_images or formula_recognizer:
                    try:
                        png = page.get_pixmap(clip=pymupdf.Rect(eq.bbox), dpi=200).tobytes("png")
                        if formula_recognizer:
                            eq.latex = formula_recognizer(png) or ""
                    except Exception as exc:  # noqa: BLE001
                        report["failures"].append({"page": i + 1, "reason": "formula render: %s" % exc})

    # mentions: sentences that refer to figures / formulas
    full = "\n".join(page_texts)
    for f in figures:
        num = re.sub(r"\D", "", f.label) or f.label
        pat = re.compile(r"[^.。\n]*(?:fig(?:ure)?\.?\s*%s\b|图\s*%s)[^.。\n]*[.。]?" % (re.escape(num), re.escape(num)), re.I)
        f.mentions = [m.group(0).strip() for m in pat.finditer(full) if not _CAPTION.match(m.group(0).strip())][:5]
    for e in formulas:
        if e.number:
            pat = re.compile(r"[^.。\n]*(?:eq(?:uation)?\.?\s*\(?%s\)?|式\s*\(?%s\)?)[^.。\n]*[.。]?" % (re.escape(e.number), re.escape(e.number)), re.I)
            e.mentions = [m.group(0).strip() for m in pat.finditer(full)][:5]

    by = by or {"stage": "parse"}
    ws.write_jsonl("corpus/papers/%s/pages.jsonl" % pid, [{"page": k + 1, "text": t} for k, t in enumerate(page_texts)])
    from ..citations import split_references
    ws.write_jsonl("corpus/papers/%s/references.jsonl" % pid, split_references(ref_blocks))
    ws.write_text("corpus/papers/%s/fulltext.md" % pid, "\n\n".join("<!-- page %d -->\n%s" % (k + 1, clean_text(t)) for k, t in enumerate(page_texts)))
    stored_p = ws.replace_paper_objects(pid, "passage", passages, by=by)
    stored_t = ws.replace_paper_objects(pid, "table", tables, by=by)
    stored_f = ws.replace_paper_objects(pid, "figure", figures, by=by)
    stored_e = ws.replace_paper_objects(pid, "formula", formulas, by=by)
    if render_images:
        _render_assets(ws, pid, path, stored_f, stored_e)
    report.update(passages=len(stored_p), tables=len(stored_t), reliable_tables=sum(1 for t in stored_t if t.reliable),
                  figures=len(stored_f), formulas=len(stored_e), formulas_latex=sum(1 for e in stored_e if e.latex))
    report["quality"] = _quality(report)
    report["ms"] = int((time.monotonic() - t0) * 1000)
    ws.write_json("corpus/papers/%s/parse_report.json" % pid, report)
    from ..efficiency import log_event
    log_event(ws, "parse", pid=pid, reused=False, ms=report["ms"], forced=force)
    src = ws.get(pid)
    changed = False
    if title and (not src.title or src.title == Path(src.external_ids.get("file", "")).stem):
        src.title, changed = title, True
    if abstract and not src.abstract:
        src.abstract, changed = abstract[:3000], True
    if src.access != "fulltext" and stored_p:
        src.access, changed = "fulltext", True
    if changed:
        ws.put(src, by=by)
    return report


def _label(m: re.Match) -> str:
    k = m.group("kind").lower()
    name = "Figure" if k.startswith("fig") else ("图" if k == "图" else "Table")
    return "%s %s" % (name, m.group("num"))


def _image_rect_for_caption(page, cap_bbox: list[float]):
    cap = pymupdf.Rect(cap_bbox)
    best, best_d = None, 1e9
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"])
        d = cap.y0 - r.y1
        if -5 <= d < best_d and d < 200:
            best, best_d = r, d
    return best


def _render_assets(ws: Workspace, pid: str, path: Path, figures: list[Figure], formulas: list[Formula]) -> None:
    if not figures and not formulas:
        return
    out_dir = ws.path("corpus/papers/%s/assets" % pid)
    out_dir.mkdir(parents=True, exist_ok=True)
    changed: list = []
    with pymupdf.open(str(path)) as doc:
        for obj in list(figures) + list(formulas):
            if not obj.bbox:
                continue
            try:
                pix = doc[obj.page - 1].get_pixmap(clip=pymupdf.Rect(obj.bbox), dpi=150)
                rel = "corpus/papers/%s/assets/%s.png" % (pid, obj.id)
                pix.save(str(ws.path(rel)))
                obj.image_path = rel
                changed.append(obj)
            except Exception:  # noqa: BLE001
                continue
    for type_name, objs in (("figure", figures), ("formula", formulas)):
        if objs:
            ws.replace_paper_objects(pid, type_name, objs)


def _quality(r: dict) -> dict:
    return {
        "reliable_table_ratio": round(r["reliable_tables"] / r["tables"], 2) if r["tables"] else None,
        "formula_latex_ratio": round(r["formulas_latex"] / r["formulas"], 2) if r["formulas"] else None,
        "ocr_pages": len(r["ocr_pages"]),
        "failures": len(r["failures"]),
        "allowed_strength": "show" if r["passages"] else "suggest",
    }
