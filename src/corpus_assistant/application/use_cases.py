import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import PurePosixPath
from uuid import uuid4

from corpus_assistant.application.forms import FormWizard
from corpus_assistant.application.ports import (
    AnswerModel,
    ConversationStore,
    DocumentComparer,
    DocumentParser,
    DocumentRepository,
    DocumentTrails,
    Embedder,
    QuestionAnswerer,
    ScreenshotAnswerer,
)
from corpus_assistant.application.ranking import fuse_rankings
from corpus_assistant.application.training import Training
from corpus_assistant.domain.errors import DocumentError, ModelUnavailable
from corpus_assistant.domain.models import (
    Answer,
    Citation,
    Document,
    DraftClaim,
    EmbeddedPassage,
    IndexedDocument,
    OriginalDocument,
    ParsedDocument,
    Passage,
    SearchHit,
    SearchOptions,
    SimilarDocument,
    SourceQuote,
    SourceView,
    UploadPreview,
)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_CHUNKS = 2000


class IndexDocument:
    def __init__(
        self,
        parser: DocumentParser,
        embedder: Embedder,
        repository: DocumentRepository,
        analyze: Callable[[str], dict],
        similarity: Callable[[list[Passage]], list[SimilarDocument]],
    ) -> None:
        self.parser = parser
        self.analyze = analyze
        self.similarity = similarity
        self.embedder = embedder
        self.repository = repository

    @staticmethod
    def _identify(filename: str, data: bytes) -> tuple[str, str]:
        filename = PurePosixPath(filename.replace("\\", "/")).name.strip()
        if not filename or len(filename) > 255 or any(ord(char) < 32 for char in filename):
            raise DocumentError("У файла должно быть корректное имя длиной до 255 символов.")
        if not data or len(data) > MAX_UPLOAD_BYTES:
            raise DocumentError("Загрузите непустой файл размером до 10 МБ.")

        suffix = PurePosixPath(filename).suffix.lower()
        digest = sha256(suffix.encode() + b"\x00" + data).hexdigest()
        return filename, digest

    def _parse(self, filename: str, data: bytes) -> ParsedDocument:
        parsed = self.parser.parse(filename, data)
        passages = parsed.passages
        if not passages:
            raise DocumentError("В документе не найден текст для индексации.")
        if len(passages) > MAX_CHUNKS:
            raise DocumentError(f"В документе больше {MAX_CHUNKS} фрагментов.")
        return parsed

    def preview(self, filename: str, data: bytes) -> UploadPreview:
        filename, digest = self._identify(filename, data)
        existing = self.repository.find_by_digest(digest)
        if existing:
            return UploadPreview(existing, [])
        return UploadPreview(None, self.similarity(self._parse(filename, data).passages))

    def execute(
        self, filename: str, data: bytes, previous_id: str | None = None
    ) -> IndexedDocument:
        filename, digest = self._identify(filename, data)
        existing = self.repository.find_by_digest(digest)
        if existing is not None:
            if previous_id and previous_id != existing.id:
                raise DocumentError("Эта редакция уже загружена. Проверьте историю версий.")
            if self.repository.needs_original(existing.id):
                parsed = self._parse(filename, data)
                self.repository.attach_original(existing.id, OriginalDocument(data, parsed.text))
            return IndexedDocument(existing, created=False)

        parsed = self._parse(filename, data)
        passages = parsed.passages
        embeddings = self.embedder.embed_documents([passage.text for passage in passages])
        if len(embeddings) != len(passages) or any(
            len(embedding) != self.embedder.dimensions or not all(map(math.isfinite, embedding))
            for embedding in embeddings
        ):
            raise ModelUnavailable("Модель вернула некорректные векторы документа.")

        document = Document(str(uuid4()), filename, len(passages), datetime.now(UTC))
        indexed_passages = [
            EmbeddedPassage(passage, embedding)
            for passage, embedding in zip(passages, embeddings, strict=True)
        ]
        profile = self.analyze("\n".join(passage.text for passage in passages))
        return self.repository.save(
            document,
            digest,
            indexed_passages,
            profile,
            previous_id,
            OriginalDocument(data, parsed.text),
        )


class ListDocuments:
    def __init__(self, repository: DocumentRepository, describe_changes=None) -> None:
        self.describe_changes = describe_changes
        self.repository = repository

    def history(self, document_id):
        return self.repository.history(document_id)

    def restore(self, document_id, target_id):
        return self.repository.restore(document_id, target_id)

    def difference(self, document_id, target_id):
        diff = self.repository.difference(document_id, target_id)
        if self.describe_changes:
            diff["summary"] = self.describe_changes(diff)
        return diff

    def graph(self):
        return self.repository.graph()

    def source(self, document_id: str, chunk: int) -> SourceView:
        return self.repository.source(document_id, chunk)

    def original(self, document_id: str) -> tuple[str, bytes]:
        return self.repository.original(document_id)

    def profile(self, document_id: str) -> dict:
        return self.repository.profile(document_id)

    def execute(self) -> list[Document]:
        return self.repository.list_documents()


class SearchDocuments:
    def __init__(
        self,
        embedder: Embedder,
        repository: DocumentRepository,
        limit: int,
        min_score: float,
        ranker: Callable,
    ) -> None:
        self.embedder = embedder
        self.repository = repository
        self.limit = limit
        self.min_score = min_score
        self.ranker = ranker

    def execute(
        self,
        query: str,
        options: SearchOptions = SearchOptions(),
        *,
        filter_weak_text_matches: bool = False,
    ) -> list[Citation]:
        limit = self.limit * 4 if options.rerank else self.limit
        if options.mode == "graph":
            hits = self.repository.graph_search(query, limit, options.document_id)
        elif options.mode == "vector":
            hits = self._vector_hits(query, limit, options.document_id)
        elif options.mode == "text":
            if filter_weak_text_matches:
                limit = self.limit * 4
            hits = self.repository.search_text(
                query, limit, options.document_id, filter_weak_matches=filter_weak_text_matches
            )
        else:
            candidate_limit = max(limit, self.limit * 3)
            vector_hits = self._vector_hits(query, candidate_limit, options.document_id)
            text_hits = self.repository.search_text(query, candidate_limit, options.document_id)
            hits = fuse_rankings(vector_hits, text_hits)[:limit]
        if options.rerank:
            hits = self.ranker(query, hits)
        hits = hits[: self.limit]
        return [
            Citation(
                number=number,
                document_id=hit.document_id,
                filename=hit.filename,
                chunk=hit.chunk,
                location=hit.passage.location,
                excerpt=hit.passage.text,
                score=round(hit.score, 4),
                match=hit.match,
                revision=hit.revision,
                initial_rank=hit.initial_rank,
            )
            for number, hit in enumerate(hits, start=1)
        ]

    def _vector_hits(self, query: str, limit: int, document_id: str | None) -> list[SearchHit]:
        vector = self.embedder.embed_query(query)
        if len(vector) != self.embedder.dimensions or not all(map(math.isfinite, vector)):
            raise ModelUnavailable("Модель вернула некорректный вектор запроса.")
        if not any(vector):
            return []
        return self.repository.search(vector, limit, self.min_score, document_id)


class GroundedAnswer:
    def __init__(self, model: AnswerModel) -> None:
        self.model = model

    def execute(self, question: str, sources: list[Citation], retry: bool = False) -> Answer:
        draft = getattr(self.model, "revise", self.model.draft) if retry else self.model.draft
        return self.from_claims(draft(question, sources), sources)

    @staticmethod
    def from_claims(claims: list[DraftClaim], sources: list[Citation]) -> Answer:
        sources_by_number = {source.number: source for source in sources}
        lines: list[str] = []
        used_sources: dict[int, Citation] = {}
        evidence: dict[tuple[int, str], SourceQuote] = {}
        for claim in claims:
            source = sources_by_number.get(claim.source_number)
            quote = " ".join(claim.quote.split())
            text = claim.text.strip()
            if source and len(quote) >= 12 and quote in " ".join(source.excerpt.split()) and text:
                lines.append(f"{text} [{source.number}]")
                used_sources[source.number] = source
                evidence[source.number, quote] = SourceQuote(source.number, quote)
        if not lines:
            return GroundedAnswer.insufficient()
        return Answer(
            "answered",
            "\n".join(lines),
            list(used_sources.values()),
            evidence=list(evidence.values()),
        )

    @staticmethod
    def insufficient() -> Answer:
        return Answer(
            "insufficient_context",
            "В загруженных документах недостаточно сведений для ответа.",
            [],
        )


@dataclass(frozen=True, slots=True)
class Services:
    list_documents: ListDocuments
    index_document: IndexDocument
    search_documents: SearchDocuments
    answer_question: QuestionAnswerer
    compare_documents: DocumentComparer
    workspace: ConversationStore
    recognize_screenshot: Callable[[bytes], str]
    answer_screenshot: ScreenshotAnswerer
    forms: FormWizard
    trails: DocumentTrails
    training: Training
