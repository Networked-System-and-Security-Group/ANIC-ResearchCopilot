from __future__ import annotations

import pytest

from papers_mcp.ids import parse_paper_id
from papers_mcp.models import Author, Paper, dedupe
from papers_mcp.sources.openalex import abstract_from_inverted_index


@pytest.mark.parametrize("raw,kind,value", [
    ("10.1145/3600006.3613165", "doi", "10.1145/3600006.3613165"),
    ("https://doi.org/10.1145/3600006.3613165", "doi", "10.1145/3600006.3613165"),
    ("doi:10.1145/ABC", "doi", "10.1145/abc"),
    ("10.48550/arXiv.2205.14135", "arxiv", "2205.14135"),
    ("2205.14135v2", "arxiv", "2205.14135"),
    ("arXiv:2205.14135", "arxiv", "2205.14135"),
    ("https://arxiv.org/abs/2205.14135v3", "arxiv", "2205.14135"),
    ("https://arxiv.org/pdf/2205.14135.pdf", "arxiv", "2205.14135"),
    ("cs/0112017", "arxiv", "cs/0112017"),
    ("W4281485151", "openalex", "W4281485151"),
    ("https://openalex.org/W4281485151", "openalex", "W4281485151"),
    ("openalex:w123", "openalex", "W123"),
    ("87c5b281fa43e6f27191b20a8dd694eda1126336", "s2", "87c5b281fa43e6f27191b20a8dd694eda1126336"),
    ("https://www.semanticscholar.org/paper/FlashAttention-x/87c5b281fa43e6f27191b20a8dd694eda1126336", "s2",
     "87c5b281fa43e6f27191b20a8dd694eda1126336"),
    ("CorpusId:249151871", "s2_corpus", "249151871"),
    ("conf/nips/DaoFERR22", "dblp", "conf/nips/DaoFERR22"),
    ("https://dblp.org/rec/conf/nips/DaoFERR22.html", "dblp", "conf/nips/DaoFERR22"),
    ("dblp:conf/sosp/KwonLZ0ZY0ZS23", "dblp", "conf/sosp/KwonLZ0ZY0ZS23"),
    ("FlashAttention: Fast and Memory-Efficient Exact Attention", "title",
     "FlashAttention: Fast and Memory-Efficient Exact Attention"),
])
def test_parse_paper_id(raw: str, kind: str, value: str) -> None:
    pid = parse_paper_id(raw)
    assert (pid.kind, pid.value) == (kind, value)


def test_parse_empty() -> None:
    with pytest.raises(ValueError):
        parse_paper_id("  ")


def test_inverted_index() -> None:
    assert abstract_from_inverted_index({"b": [1], "a": [0, 2]}) == "a b a"
    assert abstract_from_inverted_index(None) is None


def test_dedupe_merges_across_ids_and_titles() -> None:
    title = "FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness"
    a = Paper(title=title, arxiv_id="2205.14135v2", venue="arXiv", venue_type="preprint", sources=["arxiv"],
              authors=[Author("Tri Dao")], abstract="short")
    b = Paper(title=title.upper(), doi="10.48550/ARXIV.2205.14135", s2_id="x" * 40, citation_count=10,
              venue="NeurIPS", venue_type="conference", sources=["semantic_scholar"],
              authors=[Author("Tri Dao", {"semantic_scholar": "1"}), Author("Daniel Y. Fu")], abstract="a longer abstract")
    c = Paper(title=title + ".", dblp_key="conf/nips/DaoFERR22", sources=["dblp"])
    other = Paper(title="Something else entirely about attention kernels", sources=["dblp"])
    merged = dedupe([a, b, c, other])
    assert len(merged) == 2
    m = merged[0]
    assert m.sources == ["arxiv", "semantic_scholar", "dblp"]
    assert m.venue == "NeurIPS" and m.venue_type == "conference"
    assert m.abstract == "a longer abstract" and m.citation_count == 10
    assert len(m.authors) == 2 and m.authors[0].ids == {"semantic_scholar": "1"}
    assert m.id == "arxiv:2205.14135"  # arXiv DOIs are not preferred as the canonical id


def test_to_dict_truncation() -> None:
    p = Paper(title="t", abstract="x" * 50, authors=[Author(f"A{i}") for i in range(20)], doi="10.1/x")
    d = p.to_dict(abstract_chars=10, max_authors=3)
    assert d["id"] == "doi:10.1/x"
    assert d["abstract"].endswith("…") and len(d["authors"]) == 4
    assert "ids" not in d["authors"][0]
