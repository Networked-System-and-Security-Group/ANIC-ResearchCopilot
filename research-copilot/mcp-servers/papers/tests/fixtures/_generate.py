"""Regenerate the synthetic API fixtures used by the offline tests.

The records follow each API's documented response format but the ids/counts are synthetic.
Run: python tests/fixtures/_generate.py
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARXIV = "2205.14135"
TITLE = "FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness"
ABSTRACT_WORDS = ("Transformers are slow and memory-hungry on long sequences, since the time and memory complexity "
                  "of self-attention are quadratic in sequence length.").split()
AUTHORS = ["Tri Dao", "Daniel Y. Fu", "Stefano Ermon", "Atri Rudra", "Christopher Ré"]


def inverted(words: list[str]) -> dict[str, list[int]]:
    idx: dict[str, list[int]] = {}
    for i, w in enumerate(words):
        idx.setdefault(w, []).append(i)
    return idx


def oa_work(wid: str, title: str, year: int, doi: str | None, *, source: dict | None, landing: str | None,
            pdf: str | None, cited: int, refs: int = 0, wtype: str = "article", authors: list[str] | None = None,
            abstract: list[str] | None = None) -> dict:
    loc = {"is_oa": bool(pdf), "landing_page_url": landing, "pdf_url": pdf, "source": source}
    return {
        "id": f"https://openalex.org/{wid}",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "display_name": title, "publication_year": year, "publication_date": f"{year}-05-27",
        "ids": {"openalex": f"https://openalex.org/{wid}", **({"doi": f"https://doi.org/{doi}"} if doi else {})},
        "authorships": [{"author_position": "first" if i == 0 else "middle",
                         "author": {"id": f"https://openalex.org/A50000000{i}", "display_name": a,
                                    "orcid": "https://orcid.org/0000-0001-0000-0001" if i == 0 else None},
                         "institutions": [], "raw_author_name": a} for i, a in enumerate(authors or ["Ann Author"])],
        "primary_location": loc, "best_oa_location": loc if pdf else None,
        "open_access": {"is_oa": bool(pdf), "oa_status": "green" if pdf else "closed", "oa_url": pdf,
                        "any_repository_has_fulltext": bool(pdf)},
        "cited_by_count": cited, "referenced_works_count": refs,
        "abstract_inverted_index": inverted(abstract) if abstract else None,
        "type": wtype,
        "primary_topic": {"display_name": "Efficient Transformers", "field": {"display_name": "Computer Science"}},
    }


ARXIV_SRC = {"id": "https://openalex.org/S4306400194", "display_name": "arXiv (Cornell University)", "type": "repository"}
FLASH = oa_work("W4281485151", TITLE, 2022, f"10.48550/arxiv.{ARXIV}", source=ARXIV_SRC,
                landing=f"https://arxiv.org/abs/{ARXIV}", pdf=f"https://arxiv.org/pdf/{ARXIV}", cited=1500, refs=3,
                wtype="preprint", authors=AUTHORS, abstract=ABSTRACT_WORDS)
SURVEY = oa_work("W4200000002", "Efficient Transformers: A Survey", 2022, "10.1145/3530811",
                 source={"id": "https://openalex.org/S1", "display_name": "ACM Computing Surveys", "type": "journal"},
                 landing="https://dl.acm.org/doi/10.1145/3530811", pdf=None, cited=900,
                 authors=["Yi Tay", "Mostafa Dehghani"], abstract="A survey of efficient Transformer models .".split())
REF1 = oa_work("W2963403868", "Attention Is All You Need", 2017, None,
               source={"id": "https://openalex.org/S2", "display_name": "Neural Information Processing Systems", "type": "conference"},
               landing="https://papers.nips.cc/paper/7181", pdf=None, cited=90000, authors=["Ashish Vaswani"])
REF2 = oa_work("W3000000003", "Linformer: Self-Attention with Linear Complexity", 2020, "10.48550/arxiv.2006.04768",
               source=ARXIV_SRC, landing="https://arxiv.org/abs/2006.04768", pdf="https://arxiv.org/pdf/2006.04768",
               cited=1200, wtype="preprint", authors=["Sinong Wang"])
CITER = oa_work("W4380000004", "FlashAttention-2: Faster Attention with Better Parallelism and Work Partitioning", 2023,
                "10.48550/arxiv.2307.08691", source=ARXIV_SRC, landing="https://arxiv.org/abs/2307.08691",
                pdf="https://arxiv.org/pdf/2307.08691", cited=800, wtype="preprint", authors=["Tri Dao"])


def oa_list(results: list[dict], count: int | None = None) -> dict:
    return {"meta": {"count": count if count is not None else len(results), "db_response_time_ms": 12, "page": 1,
                     "per_page": 25}, "results": results}


def s2_paper(pid: str, title: str, year: int, *, arxiv: str | None = None, doi: str | None = None, dblp: str | None = None,
             venue: str = "", vtype: str | None = None, cited: int = 0, abstract: str | None = None, tldr: str | None = None,
             pdf: str | None = None, authors: list[str] | None = None) -> dict:
    ext = {"CorpusId": 249151871 if arxiv == ARXIV else 1000}
    if arxiv:
        ext["ArXiv"] = arxiv
    if doi:
        ext["DOI"] = doi
    if dblp:
        ext["DBLP"] = dblp
    d = {
        "paperId": pid, "corpusId": ext["CorpusId"], "externalIds": ext,
        "url": f"https://www.semanticscholar.org/paper/{pid}", "title": title, "abstract": abstract,
        "venue": venue, "publicationVenue": {"id": "v1", "name": venue, "type": vtype} if vtype else None,
        "year": year, "publicationDate": f"{year}-05-27", "referenceCount": 60, "citationCount": cited,
        "influentialCitationCount": cited // 10, "isOpenAccess": bool(pdf),
        "openAccessPdf": {"url": pdf or "", "status": "GREEN" if pdf else None},
        "fieldsOfStudy": ["Computer Science"], "publicationTypes": ["JournalArticle", "Conference"],
        "journal": {"name": venue}, "authors": [{"authorId": str(1000 + i), "name": a} for i, a in enumerate(authors or ["Ann Author"])],
    }
    if tldr:
        d["tldr"] = {"model": "tldr@v2.0.0", "text": tldr}
    return d


S2_FLASH = s2_paper("87c5b281fa43e6f27191b20a8dd694eda1126336", TITLE, 2022, arxiv=ARXIV, dblp="conf/nips/DaoFERR22",
                    venue="Neural Information Processing Systems", vtype="conference", cited=1700,
                    abstract=" ".join(ABSTRACT_WORDS) + " We argue that a missing principle is making attention algorithms IO-aware.",
                    tldr="FlashAttention is an IO-aware exact attention algorithm that uses tiling to reduce memory reads/writes.",
                    pdf=f"https://arxiv.org/pdf/{ARXIV}", authors=AUTHORS)
S2_CITER = s2_paper("aa00000000000000000000000000000000000001", CITER["display_name"], 2023, arxiv="2307.08691",
                    venue="International Conference on Learning Representations", vtype="conference", cited=800,
                    authors=["Tri Dao"])
S2_REF = s2_paper("bb00000000000000000000000000000000000002", "Attention is All you Need", 2017,
                  venue="Neural Information Processing Systems", vtype="conference", cited=90000, authors=["Ashish Vaswani"])

ATOM_ENTRY = """  <entry>
    <id>http://arxiv.org/abs/{aid}v2</id>
    <updated>2022-06-23T17:53:32Z</updated>
    <published>2022-05-27T17:53:09Z</published>
    <title>{title}</title>
    <summary>  {summary}
</summary>
{authors}
    <arxiv:doi xmlns:arxiv="http://arxiv.org/schemas/atom">{doi}</arxiv:doi>
    <arxiv:comment xmlns:arxiv="http://arxiv.org/schemas/atom">{comment}</arxiv:comment>
    <link href="http://arxiv.org/abs/{aid}v2" rel="alternate" type="text/html"/>
    <link title="pdf" href="http://arxiv.org/pdf/{aid}v2" rel="related" type="application/pdf"/>
    <arxiv:primary_category xmlns:arxiv="http://arxiv.org/schemas/atom" term="cs.LG" scheme="http://arxiv.org/schemas/atom"/>
    <category term="cs.LG" scheme="http://arxiv.org/schemas/atom"/>
    <category term="cs.AI" scheme="http://arxiv.org/schemas/atom"/>
  </entry>"""


def atom(entries: list[dict], total: int) -> str:
    body = "\n".join(ATOM_ENTRY.format(
        aid=e["aid"], title=e["title"], summary=e["summary"], doi=e.get("doi", ""), comment=e.get("comment", ""),
        authors="\n".join(f"    <author>\n      <name>{a}</name>\n    </author>" for a in e["authors"])) for e in entries)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <link href="http://arxiv.org/api/query" rel="self" type="application/atom+xml"/>
  <title type="html">ArXiv Query</title>
  <id>http://arxiv.org/api/x</id>
  <updated>2026-10-10T00:00:00-04:00</updated>
  <opensearch:totalResults xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">{total}</opensearch:totalResults>
  <opensearch:startIndex xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">0</opensearch:startIndex>
  <opensearch:itemsPerPage xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">10</opensearch:itemsPerPage>
{body}
</feed>
"""


AX_FLASH = {"aid": ARXIV, "title": "FlashAttention: Fast and Memory-Efficient Exact Attention\n  with IO-Awareness",
            "summary": " ".join(ABSTRACT_WORDS), "authors": AUTHORS, "comment": "NeurIPS 2022 camera-ready"}
AX_RING = {"aid": "2310.01889", "title": "Ring Attention with Blockwise Transformers for Near-Infinite Context",
           "summary": "We present Ring Attention, which distributes long sequences across devices.",
           "authors": ["Hao Liu", "Matei Zaharia", "Pieter Abbeel"]}

DBLP_SEARCH = {"result": {"query": "flashattention*", "status": {"@code": "200", "text": "OK"},
                          "hits": {"@total": "3", "@computed": "3", "@sent": "3", "@first": "0", "hit": [
    {"@score": "9", "@id": "1", "info": {
        "authors": {"author": [{"@pid": "220/3289", "text": "Tri Dao"}, {"@pid": "1/1", "text": "Daniel Y. Fu"},
                               {"@pid": "2/2", "text": "Stefano Ermon"}, {"@pid": "3/3", "text": "Atri Rudra"},
                               {"@pid": "4/4", "text": "Christopher Ré"}]},
        "title": TITLE + ".", "venue": "NeurIPS", "year": "2022", "type": "Conference and Workshop Papers",
        "access": "open", "key": "conf/nips/DaoFERR22", "ee": "http://papers.nips.cc/paper_files/paper/2022/hash/x-Abstract-Conference.html",
        "url": "https://dblp.org/rec/conf/nips/DaoFERR22"}},
    {"@score": "8", "@id": "2", "info": {
        "authors": {"author": {"@pid": "220/3289", "text": "Tri Dao"}},
        "title": "FlashAttention-2: Faster Attention with Better Parallelism and Work Partitioning.", "venue": "CoRR",
        "year": "2023", "type": "Informal and Other Publications", "access": "open", "key": "journals/corr/abs-2307-08691",
        "ee": "https://doi.org/10.48550/arXiv.2307.08691", "url": "https://dblp.org/rec/journals/corr/abs-2307-08691"}},
    {"@score": "7", "@id": "3", "info": {
        "authors": {"author": [{"@pid": "5/5", "text": "Woosuk Kwon"}, {"@pid": "6/6", "text": "Ion Stoica 0001"}]},
        "title": "Efficient Memory Management for Large Language Model Serving with PagedAttention.", "venue": "SOSP",
        "year": "2023", "type": "Conference and Workshop Papers", "access": "closed", "key": "conf/sosp/KwonLZ0ZY0ZS23",
        "doi": "10.1145/3600006.3613165", "ee": "https://doi.org/10.1145/3600006.3613165",
        "url": "https://dblp.org/rec/conf/sosp/KwonLZ0ZY0ZS23"}},
]}}}

DBLP_REC = """<?xml version="1.0" encoding="US-ASCII"?>
<dblp>
<inproceedings key="conf/nips/DaoFERR22" mdate="2023-08-28">
<author pid="220/3289">Tri Dao</author>
<author pid="1/1">Daniel Y. Fu</author>
<author pid="2/2">Stefano Ermon</author>
<author pid="3/3">Atri Rudra</author>
<author pid="4/4">Christopher R&#233;</author>
<title>FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness.</title>
<year>2022</year>
<booktitle>NeurIPS</booktitle>
<ee type="oa">http://papers.nips.cc/paper_files/paper/2022/hash/x-Abstract-Conference.html</ee>
<crossref>conf/nips/2022</crossref>
<url>db/conf/nips/neurips2022.html#DaoFERR22</url>
</inproceedings>
</dblp>
"""

DBLP_AUTHORS = {"result": {"hits": {"@total": "1", "hit": [{"info": {
    "author": "Tri Dao", "url": "https://dblp.org/pid/220/3289",
    "aliases": {"alias": "Tri Dao 0001"},
    "notes": {"note": {"@type": "affiliation", "text": "Princeton University, NJ, USA"}}}}]}}}

DBLP_PERSON = """<?xml version="1.0" encoding="US-ASCII"?>
<dblpperson name="Tri Dao" pid="220/3289" n="2">
<person key="homepages/220/3289" mdate="2024-01-01"><author pid="220/3289">Tri Dao</author></person>
<r><article key="journals/corr/abs-2307-08691" mdate="2023-07-20" publtype="informal">
<author pid="220/3289">Tri Dao</author>
<title>FlashAttention-2: Faster Attention with Better Parallelism and Work Partitioning.</title>
<journal>CoRR</journal><volume>abs/2307.08691</volume><year>2023</year>
<ee type="oa">https://doi.org/10.48550/arXiv.2307.08691</ee>
</article></r>
<r><inproceedings key="conf/nips/DaoFERR22" mdate="2023-08-28">
<author pid="220/3289">Tri Dao</author><author pid="1/1">Daniel Y. Fu</author>
<title>FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness.</title>
<year>2022</year><booktitle>NeurIPS</booktitle>
</inproceedings></r>
</dblpperson>
"""


def minimal_pdf(lines: list[str]) -> bytes:
    """A tiny valid one-page PDF with Helvetica text (enough for pypdf extraction)."""
    content = "BT /F1 12 Tf 72 720 Td 14 TL " + " ".join(f"({ln}) Tj T*" for ln in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def main() -> None:
    files: dict[str, object] = {
        "openalex_search.json": oa_list([FLASH, SURVEY], count=2),
        "openalex_work_flash.json": FLASH,
        "openalex_work_flash_refs.json": {"id": FLASH["id"], "referenced_works": [REF1["id"], REF2["id"], "https://openalex.org/W999"]},
        "openalex_work_flash_related.json": {"id": FLASH["id"], "related_works": [REF2["id"], SURVEY["id"]]},
        "openalex_work_flash_id.json": {"id": FLASH["id"]},
        "openalex_batch_refs.json": oa_list([REF2, REF1]),  # deliberately out of order
        "openalex_batch_related.json": oa_list([SURVEY, REF2]),
        "openalex_citations.json": oa_list([CITER], count=1500),
        "openalex_authors.json": {"meta": {"count": 1}, "results": [{
            "id": "https://openalex.org/A5000000000", "display_name": "Tri Dao", "orcid": "https://orcid.org/0000-0001-0000-0001",
            "works_count": 40, "cited_by_count": 9000, "summary_stats": {"h_index": 20},
            "last_known_institutions": [{"display_name": "Princeton University"}]}]},
        "openalex_author_works.json": oa_list([CITER, FLASH], count=40),
        "s2_search.json": {"total": 2, "offset": 0, "next": 2, "data": [
            {k: v for k, v in S2_FLASH.items() if k != "tldr"}, {k: v for k, v in S2_CITER.items() if k != "tldr"}]},
        "s2_paper_flash.json": S2_FLASH,
        "s2_references.json": {"offset": 0, "next": None, "data": [
            {"contexts": ["we build on the Transformer [52]"], "intents": ["background"], "isInfluential": True, "citedPaper": S2_REF}]},
        "s2_citations.json": {"offset": 0, "next": 1, "data": [
            {"contexts": ["FlashAttention [9] reduces memory traffic"], "intents": ["methodology"], "isInfluential": True,
             "citingPaper": S2_CITER}]},
        "s2_recommendations.json": {"recommendedPapers": [S2_CITER]},
        "s2_batch.json": [S2_FLASH, None],
        "s2_author_search.json": {"total": 1, "offset": 0, "data": [{
            "authorId": "24593911", "name": "Tri Dao", "affiliations": ["Princeton University"], "paperCount": 45,
            "citationCount": 12000, "hIndex": 22, "url": "https://www.semanticscholar.org/author/24593911",
            "externalIds": {"DBLP": ["Tri Dao"]}}]},
        "s2_author_papers.json": {"offset": 0, "next": None, "data": [S2_FLASH, S2_CITER]},
        "dblp_search.json": DBLP_SEARCH,
        "dblp_authors.json": DBLP_AUTHORS,
    }
    for name, data in files.items():
        (HERE / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    (HERE / "arxiv_search.xml").write_text(atom([AX_FLASH, AX_RING], total=2), "utf-8")
    (HERE / "arxiv_flash.xml").write_text(atom([AX_FLASH], total=1), "utf-8")
    (HERE / "arxiv_empty.xml").write_text(atom([], total=0), "utf-8")
    (HERE / "dblp_rec_flash.xml").write_text(DBLP_REC, "utf-8")
    (HERE / "dblp_person.xml").write_text(DBLP_PERSON, "utf-8")
    (HERE / "flash.pdf").write_bytes(minimal_pdf([
        "FlashAttention: Fast and Memory-Efficient Exact Attention",
        "Abstract",
        "Transformers are slow and memory-hungry on long sequences.",
        "1 Introduction",
        "We propose an IO-aware exact attention algorithm using tiling.",
        "2 Background",
    ]))
    print("fixtures written to", HERE)


if __name__ == "__main__":
    main()
