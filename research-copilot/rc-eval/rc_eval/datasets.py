"""Dataset formats of the evaluation sets (design v0.2 §7.2). Each set is a JSONL file, one case per line;
paths inside a case are relative to the file. `load(set_id, path)` validates every line and reports the
line number of a bad case."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field, ValidationError


class Paper(BaseModel):
    """A corpus paper: a local PDF (relative path) or an external id (doi:/arxiv:/…; needs network)."""
    pdf: str = ""
    id: str = ""
    title: str = ""


class Locator(BaseModel):
    """Where a gold fact sits: a paper (index into the case corpus) and a quote or a table cell."""
    paper: int = 0
    page: int = 0
    quote: str = ""
    table_caption: str = ""      # substring of the table caption
    row: str = ""                # row header substring
    col: str = ""                # column header substring


class Hop(BaseModel):
    subq: str
    answer: str = ""
    evidence: list[Locator] = Field(default_factory=list)


class E1Case(BaseModel):
    """Multi-hop QA: a question whose answer chains facts across papers."""
    id: str
    corpus: list[Paper]
    question: str
    answer: str
    answer_type: Literal["text", "number", "set"] = "text"
    tolerance: float = 0.0
    answer_set: list[str] = Field(default_factory=list)
    hops: list[Hop] = Field(default_factory=list)
    answerable: bool = True     # false: the corpus cannot answer it; a correct system says so (a marked broken link)


class GoldCell(BaseModel):
    row: str
    col: str
    text: str


class GoldTable(BaseModel):
    page: int = 0
    caption: str = ""
    cells: list[GoldCell] = Field(default_factory=list)


class E2Case(BaseModel):
    """Parsing quality of one paper: table cells, formulas, figure captions."""
    id: str
    paper: Paper
    tables: list[GoldTable] = Field(default_factory=list)
    formulas: list[str] = Field(default_factory=list)
    captions: list[str] = Field(default_factory=list)


class E3Case(BaseModel):
    """Citation verification: does the cited source text support the sentence?"""
    id: str
    corpus: list[Paper]
    sentence: str
    cites: list[Locator]
    label: Literal["supported", "partial", "unsupported"]
    note: str = ""


class ConflictSide(BaseModel):
    paper: int
    table_caption: str = ""
    row: str = ""
    col: str = ""
    quote: str = ""


class E4Case(BaseModel):
    """Conflicts: two reported results and whether they conflict (and why) or are incomparable."""
    id: str
    corpus: list[Paper]
    a: ConflictSide
    b: ConflictSide
    label: Literal["conflict", "consistent", "incomparable"]
    cause: str = ""             # setting_diff / version_diff / subject_misplaced / measurement_diff / unexplained


class E5Case(BaseModel):
    """Retrieval and requirement coverage on one topic; gold = references of an existing survey."""
    id: str
    topic: str
    discipline: str = ""
    brief: str = ""
    requirements: list[dict[str, Any]] = Field(default_factory=list)
    query_plan: dict[str, Any] = Field(default_factory=dict)
    gold_titles: list[str]
    probes: list[str] = Field(default_factory=list)


class Fault(BaseModel):
    target: Literal["llm", "papers", "pdf"]
    kind: Literal["429", "500", "timeout", "garbage", "corrupt"]
    every: int = 2              # inject on every n-th call (1 = always)
    limit: int = 3              # at most this many injections


class E6Case(BaseModel):
    """Fault injection: a small task run while faults are injected."""
    id: str
    task: Literal["reason", "screen", "parse", "answer"]
    corpus: list[Paper] = Field(default_factory=list)
    question: str = ""
    faults: list[Fault]


DIMS = ("attribution", "condition", "strength", "scope")


class E8Case(BaseModel):
    """Four trust dimensions (overall plan §3.3, §6): a sentence citing source locations, and the dimensions in
    which it is wrong (`errors`, empty = correct). attribution: someone else's result written as this paper's;
    condition: numbers from different settings compared; strength: wording beyond the evidence; scope: a claim
    beyond what was searched or read (“首创”, model knowledge passed off as a finding, a sentence with no source)."""
    id: str
    corpus: list[Paper]
    sentence: str
    cites: list[Locator] = Field(default_factory=list)
    errors: list[Literal["attribution", "condition", "strength", "scope"]] = Field(default_factory=list)
    note: str = ""


class GoldBranch(BaseModel):
    name: str
    papers: list[str]                       # paper titles (matched by title similarity)


class GoldRelation(BaseModel):
    citing: str                             # title of the citing paper
    cited: str                              # title of the cited paper
    kind: Literal["improves", "compares", "extends", "refutes", "combines"]


class E9Case(BaseModel):
    """Deep Research against a human survey of the same topic: the survey's branches (with member papers), its
    core papers, and annotated relations between papers. `workspace` is a Deep Research workspace (relative to
    the JSONL file) already produced for `topic`."""
    id: str
    topic: str
    workspace: str
    survey: dict[str, Any] = Field(default_factory=dict)     # {title, ref} of the human survey
    branches: list[GoldBranch] = Field(default_factory=list)
    core: list[str] = Field(default_factory=list)
    relations: list[GoldRelation] = Field(default_factory=list)


class CardFields(BaseModel):
    object: str = ""
    question: str = ""
    scope: str = ""
    criteria: str = ""
    nearest: list[dict[str, Any]] = Field(default_factory=list)


class E10Case(BaseModel):
    """Research question card completeness before and after the mentor conversation: `before` is the researcher's
    opening description put into card fields by the annotator; `after` is the card the conversation produced, or
    taken from `workspace` (the latest card) when given."""
    id: str
    before: CardFields
    after: Optional[CardFields] = None
    workspace: str = ""


CASES: dict[str, type[BaseModel]] = {"E1": E1Case, "E2": E2Case, "E3": E3Case, "E4": E4Case, "E5": E5Case, "E6": E6Case,
                                     "E8": E8Case, "E9": E9Case, "E10": E10Case}


class DatasetError(ValueError):
    pass


def load(set_id: str, path: Union[str, Path]) -> list[Any]:
    model = CASES.get(set_id)
    if model is None:
        raise DatasetError("unknown set %s (one of %s)" % (set_id, ", ".join(CASES)))
    p = Path(path)
    out = []
    ids: set[str] = set()
    for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        try:
            case = model.model_validate(json.loads(line))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise DatasetError("%s:%d: %s" % (p, i, str(exc).splitlines()[0])) from exc
        if case.id in ids:
            raise DatasetError("%s:%d: duplicate case id %s" % (p, i, case.id))
        ids.add(case.id)
        out.append(case)
    return out


def resolve_path(base: Union[str, Path], rel: str) -> str:
    """Absolute path of a case-relative path (a workspace)."""
    return rel if Path(rel).is_absolute() else str((Path(base).parent / rel).resolve())


def resolve(base: Union[str, Path], paper: Paper) -> Paper:
    """Absolute PDF path for a case-relative one."""
    if paper.pdf and not Path(paper.pdf).is_absolute():
        return paper.model_copy(update={"pdf": str((Path(base).parent / paper.pdf).resolve())})
    return paper


def corpus_key(papers: list[Paper]) -> str:
    import hashlib
    h = hashlib.sha256()
    for p in papers:
        if p.pdf and Path(p.pdf).exists():
            h.update(hashlib.sha256(Path(p.pdf).read_bytes()).digest())
        else:
            h.update((p.id or p.title).encode())
    return h.hexdigest()[:16]
