from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

type SearchMode = Literal["hybrid", "vector", "text", "graph"]


@dataclass(frozen=True, slots=True)
class SearchOptions:
    mode: SearchMode = "hybrid"
    document_id: str | None = None
    rerank: bool = True


@dataclass(frozen=True, slots=True)
class Document:
    id: str
    filename: str
    chunk_count: int
    indexed_at: datetime
    revision: int = 1


@dataclass(frozen=True, slots=True)
class Passage:
    text: str
    location: str


@dataclass(frozen=True, slots=True)
class DocumentText:
    sections: list[Passage]
    anchors: list[tuple[int, int]]


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    passages: list[Passage]
    text: DocumentText


@dataclass(frozen=True, slots=True)
class OriginalDocument:
    data: bytes
    text: DocumentText


@dataclass(frozen=True, slots=True)
class SourceView:
    document: Document
    active: bool
    location: str
    chunk: int
    before: str
    passage: str
    after: str
    has_original: bool
    reconstructed: bool


@dataclass(frozen=True, slots=True)
class EmbeddedPassage:
    passage: Passage
    embedding: list[float]


@dataclass(frozen=True, slots=True)
class SearchHit:
    document_id: str
    filename: str
    chunk: int
    passage: Passage
    score: float
    match: SearchMode = "vector"
    revision: int = 1
    initial_rank: int | None = None


@dataclass(frozen=True, slots=True)
class IndexedDocument:
    document: Document
    created: bool


@dataclass(frozen=True, slots=True)
class Citation:
    number: int
    document_id: str
    filename: str
    chunk: int
    location: str
    excerpt: str
    score: float
    match: SearchMode = "vector"
    revision: int = 1
    initial_rank: int | None = None


@dataclass(frozen=True, slots=True)
class DraftClaim:
    text: str
    source_number: int
    quote: str


@dataclass(frozen=True, slots=True)
class SourceQuote:
    number: int
    quote: str


@dataclass(frozen=True, slots=True)
class Answer:
    status: Literal["answered", "insufficient_context"]
    text: str
    sources: list[Citation]
    checked_sources: int = 0
    relevant_sources: int = 0
    attempts: int = 0
    evidence: list[SourceQuote] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Comparison:
    left: Answer
    right: Answer
    status: Literal["complete", "partial", "insufficient_context"]
    summary: str


@dataclass(frozen=True, slots=True)
class SimilarDocument:
    document_id: str
    filename: str
    revision: int
    score: float
    uploaded_excerpt: str
    matched_excerpt: str


@dataclass(frozen=True, slots=True)
class UploadPreview:
    duplicate: Document | None
    similar: list[SimilarDocument]


@dataclass(frozen=True, slots=True)
class DocumentLink:
    label: str
    filename: str


@dataclass(frozen=True, slots=True)
class TrailPrompt:
    id: str
    question: str
    options: list[DocumentLink]


@dataclass(frozen=True, slots=True)
class TrailStep:
    source: Citation
    quote: str
    entered_via: str


@dataclass(frozen=True, slots=True)
class TrailView:
    id: str
    question: str
    status: Literal["waiting", "complete", "stopped"]
    steps: list[TrailStep]
    message: str
    clarification: TrailPrompt | None
