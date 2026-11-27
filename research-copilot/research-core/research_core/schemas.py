"""Research Object Model (design v0.2 §4.1.2).

Every object is typed, carries provenance (`created_by`) and a revision counter,
and may link to other objects (`links`). Objects are stored as JSON lines in the
topic workspace; the SQLite index is a rebuildable cache (principle P7).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Provenance(BaseModel):
    model_config = ConfigDict(extra="allow")
    mode: str = ""
    run: str = ""
    stage: str = ""
    step: str = ""
    model: str = ""
    prompt_id: str = ""


class Link(BaseModel):
    rel: str
    dst: str


class RObject(BaseModel):
    """Base of every research object."""
    model_config = ConfigDict(extra="allow")
    id: str = ""
    type: str = ""
    rev: int = 1
    created_by: Provenance = Field(default_factory=Provenance)
    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)
    links: list[Link] = Field(default_factory=list)

    def text_for_index(self) -> str:
        return ""


class Source(RObject):
    type: str = "source"
    external_ids: dict[str, str] = Field(default_factory=dict)   # doi / arxiv / s2 / openalex / dblp
    title: str = ""
    authors: list[str] = Field(default_factory=list)
    year: Optional[int] = None
    venue: str = ""
    abstract: str = ""
    oa_url: str = ""
    license: str = ""
    access: Literal["fulltext", "abstract_only", "unknown"] = "unknown"
    versions: list[dict[str, Any]] = Field(default_factory=list)
    pdf_path: str = ""

    def text_for_index(self) -> str:
        return "\n".join([self.title, " ".join(self.authors), self.venue, self.abstract])


class Passage(RObject):
    type: str = "passage"
    pid: str = ""
    page: int = 0
    section: str = ""
    span: list[int] = Field(default_factory=list)   # [start, end] char offsets in the page text
    text: str = ""
    sha: str = ""

    def text_for_index(self) -> str:
        return "\n".join([self.section, self.text])


class Cell(BaseModel):
    row: int
    col: int
    text: str = ""
    value: Optional[float] = None
    unit: str = ""
    bbox: list[float] = Field(default_factory=list)
    bold: bool = False


class Table(RObject):
    type: str = "table"
    pid: str = ""
    page: int = 0
    bbox: list[float] = Field(default_factory=list)
    caption: str = ""
    header_rows: int = 1
    n_rows: int = 0
    n_cols: int = 0
    cells: list[Cell] = Field(default_factory=list)
    reliable: bool = True

    def grid(self) -> list[list[str]]:
        g = [["" for _ in range(self.n_cols)] for _ in range(self.n_rows)]
        for c in self.cells:
            if c.row < self.n_rows and c.col < self.n_cols:
                g[c.row][c.col] = c.text
        return g

    def row_header(self, row: int) -> str:
        return next((c.text for c in self.cells if c.row == row and c.col == 0), "")

    def col_header(self, col: int) -> list[str]:
        return [c.text for c in self.cells if c.col == col and c.row < self.header_rows and c.text]

    def text_for_index(self) -> str:
        lines = [self.caption]
        heads = [" / ".join(self.col_header(j)) for j in range(self.n_cols)]
        for r, row in enumerate(self.grid()):
            if r < self.header_rows:
                continue
            lines.append("; ".join("%s: %s" % (heads[j] or j, v) for j, v in enumerate(row) if v))
        return "\n".join(lines)


class Figure(RObject):
    type: str = "figure"
    pid: str = ""
    page: int = 0
    bbox: list[float] = Field(default_factory=list)
    label: str = ""          # e.g. "Figure 3"
    caption: str = ""
    mentions: list[str] = Field(default_factory=list)
    image_path: str = ""
    model_description: str = ""   # optional, model-generated: never used as evidence

    def text_for_index(self) -> str:
        return "\n".join([self.label, self.caption] + self.mentions)


class Formula(RObject):
    type: str = "formula"
    pid: str = ""
    page: int = 0
    bbox: list[float] = Field(default_factory=list)
    number: str = ""
    raw_text: str = ""
    latex: str = ""
    mentions: list[str] = Field(default_factory=list)
    image_path: str = ""

    def text_for_index(self) -> str:
        return "\n".join([self.number, self.raw_text, self.latex] + self.mentions)


class Entity(RObject):
    type: str = "entity"
    kind: Literal["method", "dataset", "metric", "task", "other"] = "other"
    canonical: str = ""
    aliases: list[str] = Field(default_factory=list)
    occurrences: list[str] = Field(default_factory=list)  # object ids

    def text_for_index(self) -> str:
        return "\n".join([self.canonical] + self.aliases)


class NumberRef(BaseModel):
    model_config = ConfigDict(extra="allow")
    value: float
    raw: str = ""
    unit: str = ""
    metric: str = ""      # EN-*
    dataset: str = ""     # EN-*
    split: str = ""
    method: str = ""      # EN-*
    setting: dict[str, str] = Field(default_factory=dict)


class Anchor(BaseModel):
    model_config = ConfigDict(extra="allow")
    kind: Literal["text_span", "table_cell", "figure", "formula"] = "text_span"
    page: int = 0
    passage: str = ""
    span: list[int] = Field(default_factory=list)
    table: str = ""
    row: int = -1
    col: int = -1
    figure: str = ""
    formula: str = ""
    bbox: list[float] = Field(default_factory=list)


SUBJECTS = ("this_paper", "baseline", "cited_work", "background", "unknown")
VERIFY_STATUS = ("verified", "partial", "unsupported", "model_knowledge", "unverifiable", "pending")


class VerifyResult(BaseModel):
    model_config = ConfigDict(extra="allow")
    exists: bool = True
    locate: str = ""        # exact / fuzzy:<score> / overlap / miss
    numbers: str = ""       # ok / missing:[..]
    subject: str = ""       # ok / mismatch / unknown
    entail: str = ""        # supported / partial / unsupported / skipped
    status: str = "pending"
    notes: list[str] = Field(default_factory=list)


class Evidence(RObject):
    type: str = "evidence"
    pid: str = ""
    anchor: Anchor = Field(default_factory=Anchor)
    quote: str = ""
    row_header: str = ""
    col_header: list[str] = Field(default_factory=list)
    numbers: list[NumberRef] = Field(default_factory=list)
    subject: str = "unknown"
    category: str = "result"     # result / method / setting / conclusion / limitation / definition
    verify: VerifyResult = Field(default_factory=VerifyResult)
    # D2: what experiments did to this evidence: [{experiment, change (FB-…), effect strengthens|weakens|overturns, kind, claim, at}]
    feedback: list[dict[str, Any]] = Field(default_factory=list)

    def text_for_index(self) -> str:
        return "\n".join([self.quote, self.row_header, " ".join(self.col_header)])


class Card(RObject):
    type: str = "card"
    pid: str = ""
    fields: dict[str, Any] = Field(default_factory=dict)       # name -> {text, evidence:[EV-..], missing: "not_reported"|"not_covered"}
    # B6: what the card was extracted from (parse of the PDF or the abstract, and the cell budget); a later
    # extraction from the same input reuses the card and its evidence instead of calling the model again
    fingerprint: str = ""

    def text_for_index(self) -> str:
        return "\n".join(str(v.get("text", "")) if isinstance(v, dict) else str(v) for v in self.fields.values())


class Requirement(RObject):
    type: str = "requirement"
    kind: Literal["hard", "soft", "focus", "exclude"] = "soft"
    text: str = ""
    user_quote: str = ""
    priority: int = 2
    # "paper": a single paper can be judged against it (used by screening and the report checks);
    # "report": it is about the review itself — structure, format, process, emphasis of the writing —
    # and is checked only on the outline, the draft and the final conformity table;
    # "": not decided yet — R3 decides it before screening (model, else a lexical rule) and records it.
    applies_to: Literal["", "paper", "report"] = ""

    def text_for_index(self) -> str:
        return self.text


STRENGTHS = ("establish", "show", "suggest", "conjecture")


class Claim(RObject):
    type: str = "claim"
    text: str = ""
    strength: str = "show"
    evidence: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    origin: str = ""          # section / answer / idea / experiment
    verify: VerifyResult = Field(default_factory=VerifyResult)
    # D2: an experiment's conclusion (origin "experiment"): its experiment, hypothesis and check key
    experiment: str = ""
    hypothesis: str = ""
    feedback_key: str = ""
    # D2: what experiments did to this (literature) claim, as on Evidence.feedback
    feedback: list[dict[str, Any]] = Field(default_factory=list)

    def text_for_index(self) -> str:
        return self.text


class Hop(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    subq: str
    depends_on: list[str] = Field(default_factory=list)
    expects: str = "evidence_set"      # entity / number / claim / entity_set / evidence_set
    op: str = ""                        # "" | compare
    bridge_out: dict[str, Any] = Field(default_factory=dict)
    evidence: list[str] = Field(default_factory=list)
    answer: str = ""
    status: str = "pending"             # pending / verified / partial / broken / skipped
    repair: list[str] = Field(default_factory=list)
    comparable: Optional[bool] = None


class ReasoningChain(RObject):
    type: str = "chain"
    question: str = ""
    hops: list[Hop] = Field(default_factory=list)
    conclusion: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, int] = Field(default_factory=dict)

    def text_for_index(self) -> str:
        return "\n".join([self.question] + [h.subq for h in self.hops])


class Conflict(RObject):
    type: str = "conflict"
    pair: list[str] = Field(default_factory=list)
    kind: Literal["numeric", "claim"] = "numeric"
    key: dict[str, str] = Field(default_factory=dict)
    values: list[Any] = Field(default_factory=list)
    cause: str = "unexplained"   # setting_diff / version_diff / subject_misplaced / measurement_diff / unexplained
    resolution: str = "parallel_report"
    status: str = "open"


class Gap(RObject):
    type: str = "gap"
    # untested_setting / unresolved_conflict / recurring_limitation / uncombined_complements / scale_gap / uncompared_methods
    kind: str = "untested_setting"
    description: str = ""
    evidence: list[str] = Field(default_factory=list)
    confidence: float = 0.5
    relations: list[str] = Field(default_factory=list)   # RL-… the gap was computed from (relation graph gaps)
    origin: str = ""          # "" (matrix / conflicts / limitations) or "relations"

    def text_for_index(self) -> str:
        return self.description


#: Relation types between papers (overall plan §3.5.2); "related" when the citing sentence does not settle it.
REL_KINDS = ("improves", "compares", "extends", "refutes", "combines", "related")
#: Edge name of each relation type in the object graph.
REL_EDGE = {"improves": "improves", "compares": "compares_with", "extends": "extends", "refutes": "refutes", "combines": "combines",
            "related": "related_to"}


class Relation(RObject):
    """A typed relation from a citing paper (`src`) to a cited paper (`dst`), supported by the citing
    sentence located in the citing paper's text (`quote`, `evidence`), with the condition under which it
    holds. `status` is "verified" when the sentence was located by the program."""
    type: str = "relation"
    src: str = ""
    dst: str = ""
    kind: str = "related"
    condition: str = ""
    quote: str = ""
    evidence: list[str] = Field(default_factory=list)
    status: str = "pending"
    by: str = ""              # model / rule
    note: str = ""

    def text_for_index(self) -> str:
        return "\n".join([self.kind, self.condition, self.quote])


class Idea(RObject):
    type: str = "idea"
    title: str = ""
    plan: dict[str, Any] = Field(default_factory=dict)
    source_gaps: list[str] = Field(default_factory=list)
    status: str = "draft"     # draft/reviewed/selected/testing/supported/refuted/insufficient/killed
    kill_reason: str = ""

    def text_for_index(self) -> str:
        return "\n".join([self.title, str(self.plan.get("insight", ""))])


class Hypothesis(RObject):
    type: str = "hypothesis"
    statement: str = ""
    prediction: str = ""
    falsify: str = ""
    eval_unit: str = ""
    rivals: list[str] = Field(default_factory=list)
    status: str = "untested"   # untested / supported / refuted / insufficient
    idea: str = ""


class ExperimentSpec(RObject):
    type: str = "experiment"
    question: str = ""
    hypotheses: list[str] = Field(default_factory=list)
    datasets: list[dict[str, Any]] = Field(default_factory=list)
    baselines: list[dict[str, Any]] = Field(default_factory=list)
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    fairness: str = ""
    eval_unit: str = ""
    seeds: list[int] = Field(default_factory=list)
    compute_tier: str = "A"
    # C9: evaluation code apart from src/, locked by hash: {path, sha, locked_at, locked_stage, decision}
    evaluation: dict[str, Any] = Field(default_factory=dict)
    # C9: tuning budget per compared method: [{method, trials, space, config_source}]
    tuning: list[dict[str, Any]] = Field(default_factory=list)
    # C9: the researcher's decision accepting unequal budgets: {decision, reason, at}
    tuning_exception: dict[str, Any] = Field(default_factory=dict)
    # C8: reproduction target: {level: cell|table|paper, targets: [{evidence, metric, split, config, tolerance, relative}]}
    reproduction: dict[str, Any] = Field(default_factory=dict)
    # C10: ablations: [{component, claim, full: {config}, ablated: {config}, metric, split}]
    ablations: list[dict[str, Any]] = Field(default_factory=list)
    success_criteria: dict[str, str] = Field(default_factory=dict)
    stop_rules: dict[str, Any] = Field(default_factory=dict)
    status: str = "draft"


class Run(RObject):
    type: str = "run"
    experiment: str = ""
    code_sha: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    env: dict[str, Any] = Field(default_factory=dict)
    seed: Optional[int] = None
    cmd: str = ""
    status: str = "queued"    # queued / running / done / failed / stopped
    started_at: str = ""
    ended_at: str = ""
    exit_code: Optional[int] = None


class Metric(RObject):
    type: str = "metric"
    run: str = ""
    experiment: str = ""
    name: str = ""
    value: float = 0.0
    split: str = ""
    seed: Optional[int] = None
    unit: str = ""
    source: dict[str, Any] = Field(default_factory=dict)   # {file, line} or {file, pointer}


class QuestionCard(RObject):
    """Research question card (overall plan §3.5.1): what the mentor conversation converges on; handed to
    Deep Research as its brief. `nearest` lists the closest known works and how this question differs
    (each with a paper / evidence id or an external id); `history` keeps what changed in each version."""
    type: str = "qcard"
    object: str = ""
    question: str = ""
    scope: str = ""
    criteria: str = ""
    nearest: list[dict[str, Any]] = Field(default_factory=list)
    open_points: list[str] = Field(default_factory=list)
    status: str = "draft"      # draft / confirmed
    history: list[dict[str, Any]] = Field(default_factory=list)

    def text_for_index(self) -> str:
        return "\n".join([self.question, self.object, self.scope])


class Handoff(RObject):
    """A handoff between modes by object id. `trust` holds, per referenced object, its trust state at
    handoff time (verification status, strength, whether it may serve as a basis downstream; D1)."""
    type: str = "handoff"
    from_mode: str = ""
    to_mode: str = ""
    refs: list[str] = Field(default_factory=list)
    brief: str = ""
    session: str = ""
    trust: list[dict[str, Any]] = Field(default_factory=list)
    trust_summary: dict[str, Any] = Field(default_factory=dict)


MODELS: dict[str, type[RObject]] = {
    "source": Source, "passage": Passage, "table": Table, "figure": Figure, "formula": Formula,
    "entity": Entity, "evidence": Evidence, "card": Card, "requirement": Requirement, "claim": Claim,
    "chain": ReasoningChain, "conflict": Conflict, "gap": Gap, "idea": Idea, "hypothesis": Hypothesis,
    "experiment": ExperimentSpec, "run": Run, "metric": Metric, "handoff": Handoff, "qcard": QuestionCard,
    "relation": Relation,
}

PREFIX: dict[str, str] = {
    "source": "P", "passage": "PS", "table": "T", "figure": "F", "formula": "EQ", "entity": "EN",
    "evidence": "EV", "card": "C", "requirement": "RQ", "claim": "CL", "chain": "CHN", "conflict": "CF",
    "gap": "G", "idea": "I", "hypothesis": "H", "experiment": "X", "run": "RUN", "metric": "M", "handoff": "HO", "qcard": "Q",
    "relation": "RL",
}
TYPE_OF_PREFIX = {v: k for k, v in PREFIX.items()}


def type_of_id(oid: str) -> str:
    head = oid.split("-", 1)[0]
    return TYPE_OF_PREFIX.get(head, "")


def model_for(type_name: str) -> type[RObject]:
    return MODELS.get(type_name, RObject)
