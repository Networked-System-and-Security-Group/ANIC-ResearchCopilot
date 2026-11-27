from __future__ import annotations

import json
from pathlib import Path

import pytest

from papers_mcp.service import PapersService

pytestmark = pytest.mark.asyncio


async def test_search_all_sources_merges(service: PapersService) -> None:
    res = await service.search("flash attention", limit=5)
    assert set(res["per_source"]) == {"openalex", "arxiv", "semantic_scholar", "dblp"}
    assert all("error" not in v for v in res["per_source"].values()), res["per_source"]
    flash = [r for r in res["results"] if r["title"].startswith("FlashAttention: Fast")]
    assert len(flash) == 1, [r["title"] for r in res["results"]]
    f = flash[0]
    assert set(f["sources"]) == {"openalex", "arxiv", "semantic_scholar", "dblp"}
    assert f["id"] == "arxiv:2205.14135"
    assert f["venue_type"] == "conference" and f["dblp_key"] == "conf/nips/DaoFERR22"
    assert f["abstract"].endswith("…") or len(f["abstract"]) <= 501
    # arXiv query was converted to fielded AND syntax
    calls = " ".join(service.transport.calls)  # type: ignore[attr-defined]
    assert "search_query=%28all%3Aflash+AND+all%3Aattention%29" in calls


async def test_search_filters(service: PapersService) -> None:
    res = await service.search("attention", sources=["dblp"], venues=["SOSP"], year_from=2023)
    assert [r["title"] for r in res["results"]] == [
        "Efficient Memory Management for Large Language Model Serving with PagedAttention"]
    assert res["results"][0]["authors"][1]["name"] == "Ion Stoica"  # DBLP disambiguation suffix removed
    res = await service.search("flash attention", sources=["dblp"], exclude_preprints=True)
    assert all(r.get("venue_type") != "preprint" for r in res["results"])


async def test_search_source_error_is_reported(service: PapersService, monkeypatch) -> None:
    async def boom(*a, **k):
        from papers_mcp.http import SourceError
        raise SourceError("semantic_scholar", "HTTP 429 (rate limited; set S2_API_KEY or retry later)", 429)
    monkeypatch.setattr(service.s2, "search", boom)
    res = await service.search("flash attention", sources=["openalex", "semantic_scholar"])
    assert "429" in res["per_source"]["semantic_scholar"]["error"]
    assert res["per_source"]["openalex"]["returned"] == 2


async def test_unknown_source_rejected(service: PapersService) -> None:
    with pytest.raises(ValueError):
        await service.search("x", sources=["google"])


async def test_get_paper_merges_all_sources(service: PapersService) -> None:
    res = await service.get_paper("https://arxiv.org/abs/2205.14135v2")
    assert res["found"] is True
    assert set(res["sources"]) == {"openalex", "arxiv", "semantic_scholar", "dblp"}, res["errors"]
    assert res["tldr"].startswith("FlashAttention is an IO-aware")
    assert res["venue"] == "Neural Information Processing Systems"
    assert res["openalex_id"] == "W4281485151" and res["dblp_key"] == "conf/nips/DaoFERR22"
    assert res["comment"] == "NeurIPS 2022 camera-ready"
    assert res["errors"] == {}
    tri = res["authors"][0]
    assert tri["name"] == "Tri Dao" and {"openalex", "semantic_scholar", "dblp", "orcid"} <= set(tri["ids"])


async def test_get_paper_by_title(service: PapersService) -> None:
    res = await service.get_paper("FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness",
                                  sources=["openalex", "semantic_scholar"])
    assert res["found"] and res["title_match_score"] >= 0.99


async def test_get_paper_not_found(service: PapersService) -> None:
    res = await service.get_paper("10.9999/does-not-exist", sources=["openalex"])
    assert res["found"] is False and "not found" in res["errors"]["openalex"]


async def test_get_papers_batch(service: PapersService) -> None:
    res = await service.get_papers(["arxiv:2205.14135", "dblp:conf/nips/DaoFERR22"], sources=["arxiv", "dblp", "semantic_scholar"])
    assert res["count"] == 2 and res["found"] == 2


async def test_references_and_citations(service: PapersService) -> None:
    refs = await service.references("arxiv:2205.14135", "openalex", limit=10)
    assert refs["total"] == 3
    assert [r["title"] for r in refs["results"]] == ["Attention Is All You Need",
                                                     "Linformer: Self-Attention with Linear Complexity"]
    s2refs = await service.references("2205.14135", "semantic_scholar")
    assert s2refs["results"][0]["citation_contexts"] == ["we build on the Transformer [52]"]
    cites = await service.citations("W4281485151", "openalex", limit=5)
    assert cites["total"] == 1500 and cites["next_offset"] == 5
    s2c = await service.citations("arxiv:2205.14135", "semantic_scholar", year_from=2023)
    assert s2c["results"][0]["is_influential"] is True


async def test_related(service: PapersService) -> None:
    s2 = await service.related("arxiv:2205.14135", "semantic_scholar")
    assert s2["results"][0]["title"].startswith("FlashAttention-2")
    oa = await service.related("arxiv:2205.14135", "openalex")
    assert [r["title"] for r in oa["results"]] == ["Linformer: Self-Attention with Linear Complexity",
                                                   "Efficient Transformers: A Survey"]


async def test_authors(service: PapersService) -> None:
    res = await service.search_authors("Tri Dao")
    assert res["errors"] is None
    assert res["results"]["openalex"][0]["h_index"] == 20
    assert res["results"]["semantic_scholar"][0]["id"] == "24593911"
    assert res["results"]["dblp"][0]["id"] == "220/3289"
    dblp = await service.author_papers("220/3289", "dblp")
    assert dblp["total"] == 2 and dblp["results"][0]["venue_type"] == "preprint"
    assert dblp["results"][0]["arxiv_id"] == "2307.08691"
    oa = await service.author_papers("A5000000000", "openalex", sort="citations")
    assert oa["total"] == 40
    s2 = await service.author_papers("24593911", "semantic_scholar")
    assert s2["count"] == 2


async def test_fetch_fulltext(service: PapersService, settings) -> None:
    res = await service.fetch_fulltext("arxiv:2205.14135", out_dir="topic/corpus/papers")
    assert res["status"] == "ok", res
    out = Path(res["dir"])
    assert out == settings.write_root / "topic" / "corpus" / "papers" / "arxiv_2205.14135"
    text = (out / "fulltext.md").read_text()
    assert "IO-aware exact attention" in text and "<!-- page 1 -->" in text
    meta = json.loads((out / "meta.json").read_text())
    assert meta["fulltext"]["status"] == "ok" and meta["tldr"]
    assert (out / "paper.pdf").read_bytes().startswith(b"%PDF")
    assert "1 Introduction" in res["headings"]


async def test_fetch_fulltext_rejects_escape(service: PapersService) -> None:
    with pytest.raises(ValueError):
        await service.fetch_fulltext("arxiv:2205.14135", out_dir="../../etc")


async def test_fetch_fulltext_abstract_only(service: PapersService, monkeypatch) -> None:
    from papers_mcp.models import Paper

    async def fake(raw_id, sources=None):
        return Paper(title="Closed paper", doi="10.1145/3530811", abstract="An abstract.", url="https://dl.acm.org/x"), {"errors": {}}
    monkeypatch.setattr(service, "get_paper_obj", fake)
    res = await service.fetch_fulltext("10.1145/3530811", out_dir="papers")
    assert res["status"] == "abstract_only" and res["abstract"] == "An abstract."
    assert json.loads((Path(res["dir"]) / "meta.json").read_text())["fulltext"]["status"] == "abstract_only"


async def test_describe_sources(service: PapersService) -> None:
    d = service.describe_sources()
    assert set(d["sources"]) == {"openalex", "arxiv", "semantic_scholar", "dblp"}
    assert d["config"]["semantic_scholar_api_key"].startswith("not set")
