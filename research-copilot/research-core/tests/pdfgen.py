"""Builds small synthetic papers for parser tests."""
from __future__ import annotations

import pymupdf

HTML = """
<h1 style="font-size:22px">FastAttn: An Efficient Attention Kernel</h1>
<p><b>Abstract</b> We present FastAttn, an IO-aware attention kernel that reaches 78.4% top-1 accuracy on ImageNet while running 3.2x faster than the baseline.</p>
<h2 style="font-size:15px">1 Introduction</h2>
<p>Attention is slow on long sequences. As shown in Figure 1, FastAttn tiles the computation. Our loss is defined in Eq. (1).</p>
<p style="text-align:center">L = - &#8721; y log p + &#955; ||w||^2 (1)</p>
<p>Prior work such as Linformer reports 74.1% accuracy on ImageNet [3]. We compare against it in Table 1.</p>
<p>IMAGE_PLACEHOLDER</p>
<p>Figure 1: Overview of the FastAttn tiling scheme.</p>
<h2 style="font-size:15px">2 Experiments</h2>
<p>Table 1: Results on ImageNet (top-1 accuracy).</p>
<p style="height:110px">TABLE_SPACE</p>
<p>FastAttn improves accuracy by 4.3 points over Linformer under the same training budget.</p>
<h2 style="font-size:15px">References</h2>
<p>[3] S. Wang et al. Linformer: Self-attention with linear complexity. 2020.</p>
"""


def make_paper(path, html: str = HTML, with_image: bool = True, rows=None) -> str:
    story_html = html.replace("<p>IMAGE_PLACEHOLDER</p>", "")
    story = pymupdf.Story(html=story_html)
    writer = pymupdf.DocumentWriter(str(path))
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (50, 60, -50, -60)
    more = True
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    _booktabs(path, rows or ROWS)
    if with_image:
        doc = pymupdf.open(str(path))
        page = doc[0]
        # put a small raster image right above the "Figure 1" caption
        cap = page.search_for("Figure 1: Overview")
        if cap:
            r = cap[0]
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
            pix.clear_with(200)
            img_rect = pymupdf.Rect(r.x0, r.y0 - 32, r.x0 + 80, r.y0 - 2)
            page.insert_image(img_rect, pixmap=pix)
        doc.saveIncr()
        doc.close()
    return str(path)


ROWS = [("Method", "Acc (%)", "Speed"), ("Linformer", "74.1", "1.0x"), ("Performer", "75.3±0.2", "1.4x"), ("FastAttn (ours)", "78.4", "3.2x")]


def _booktabs(path, rows) -> None:
    """Draw a booktabs-style table (three horizontal rules, no vertical lines) in TABLE_SPACE."""
    doc = pymupdf.open(str(path))
    for page in doc:
        hit = page.search_for("TABLE_SPACE")
        if not hit:
            continue
        r = hit[0]
        page.add_redact_annot(r)
        page.apply_redactions()
        x0, y = r.x0, r.y0 + 4
        cols = [x0, x0 + 150, x0 + 250]
        page.draw_line((x0, y), (x0 + 330, y), width=1.0)
        for i, row in enumerate(rows):
            yy = y + 18 + i * 20
            for j, txt in enumerate(row):
                bold = '(ours)' in row[0] and j in (0, 1)
                page.insert_text((cols[j], yy), txt, fontsize=10, fontname="hebo" if bold else "helv")
            if i == 0:
                page.draw_line((x0, yy + 5), (x0 + 330, yy + 5), width=0.6)
        page.draw_line((x0, y + 18 + (len(rows) - 1) * 20 + 6), (x0 + 330, y + 18 + (len(rows) - 1) * 20 + 6), width=1.0)
    doc.saveIncr()
    doc.close()


HTML_B = HTML.replace("FastAttn: An Efficient Attention Kernel", "TurboAttn: Faster Exact Attention").replace(
    "We present FastAttn, an IO-aware attention kernel that reaches 78.4% top-1 accuracy on ImageNet while running 3.2x faster than the baseline.",
    "We present TurboAttn, which improves on FastAttn with warp-level scheduling.").replace("FastAttn tiles", "TurboAttn schedules").replace(
    "FastAttn improves accuracy by 4.3 points over Linformer under the same training budget.", "TurboAttn improves accuracy over FastAttn under the same training budget.")
ROWS_B = [("Method", "Acc (%)", "Speed"), ("FastAttn", "78.4", "3.2x"), ("TurboAttn (ours)", "80.2", "4.1x")]
