import re
from dataclasses import asdict, replace
from datetime import UTC, datetime
from math import isfinite

import psycopg
from pgvector.sqlalchemy import VECTOR
from pydantic import TypeAdapter
from sqlalchemy import (
    Computed,
    DateTime,
    ForeignKey,
    LargeBinary,
    Text,
    UniqueConstraint,
    case,
    create_engine,
    func,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, undefer
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateTable

from corpus_assistant.application.source_context import neighbor_context, original_context
from corpus_assistant.application.versions import changes
from corpus_assistant.domain.errors import DocumentError, RecordNotFound
from corpus_assistant.domain.models import (
    Citation,
    Document,
    DocumentText,
    EmbeddedPassage,
    IndexedDocument,
    OriginalDocument,
    Passage,
    SearchHit,
    SearchMode,
    SourceView,
)
from corpus_assistant.infrastructure.document_analysis import analysis_chain
from corpus_assistant.infrastructure.knowledge import extract_edges, graph_scores
from corpus_assistant.infrastructure.review import filter_weak_text_hits


class Base(DeclarativeBase):
    pass


class DocumentRow(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("space", "digest"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    space: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text)
    series: Mapped[str] = mapped_column(Text)
    revision: Mapped[int]
    active: Mapped[bool]
    activated: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    edges: Mapped[list | None] = mapped_column(JSONB)
    analysis: Mapped[dict | None] = mapped_column(JSONB)
    original: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    source_text: Mapped[dict | None] = mapped_column(JSONB, deferred=True)
    chunk_count: Mapped[int]
    indexed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ChunkRow(Base):
    __tablename__ = "chunks"

    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    location: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(VECTOR())
    search_terms = mapped_column(
        TSVECTOR, Computed("to_tsvector('russian', content)", persisted=True)
    )


document_adapter = TypeAdapter(Document)
source_adapter = TypeAdapter(DocumentText)


class PostgresDocumentRepository:
    def __init__(self, dsn: str, space: str) -> None:
        self.engine = create_engine(
            "postgresql+psycopg://",
            creator=lambda: psycopg.connect(dsn, connect_timeout=5),
            poolclass=NullPool,
        )
        self.space = space

    def initialize(self) -> None:
        with self.engine.begin() as connection:
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(761283406223147650)")
            connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
            for table in Base.metadata.sorted_tables:
                connection.execute(CreateTable(table, if_not_exists=True))
            connection.exec_driver_sql("""
                ALTER TABLE documents
                    ADD COLUMN IF NOT EXISTS series text,
                    ADD COLUMN IF NOT EXISTS revision integer NOT NULL DEFAULT 1,
                    ADD COLUMN IF NOT EXISTS active boolean NOT NULL DEFAULT true,
                    ADD COLUMN IF NOT EXISTS activated timestamptz,
                    ADD COLUMN IF NOT EXISTS edges jsonb,
                    ADD COLUMN IF NOT EXISTS original bytea,
                    ADD COLUMN IF NOT EXISTS source_text jsonb
            """)
            connection.exec_driver_sql("""
                UPDATE documents SET series = id, activated = indexed_at WHERE series IS NULL
            """)
            connection.exec_driver_sql("""
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_revision
                ON documents(space, series) WHERE active
            """)
            connection.exec_driver_sql("""
                CREATE UNIQUE INDEX IF NOT EXISTS unique_revision
                ON documents(space, series, revision)
            """)
            connection.exec_driver_sql(
                "ALTER TABLE documents ADD COLUMN IF NOT EXISTS analysis jsonb"
            )
            connection.exec_driver_sql("""
                ALTER TABLE chunks ADD COLUMN IF NOT EXISTS search_terms tsvector
                    GENERATED ALWAYS AS (to_tsvector('russian', content)) STORED
            """)
            connection.exec_driver_sql("""
                CREATE INDEX IF NOT EXISTS chunks_search_terms_idx
                ON chunks USING GIN (search_terms)
            """)

    @staticmethod
    def _document(row: DocumentRow) -> Document:
        return document_adapter.validate_python(
            {
                "id": row.id,
                "filename": row.filename,
                "chunk_count": row.chunk_count,
                "indexed_at": row.indexed_at,
                "revision": row.revision,
            }
        )

    def _by_digest(self, digest: str):
        return select(DocumentRow).filter_by(space=self.space, digest=digest)

    def find_by_digest(self, digest: str) -> Document | None:
        with Session(self.engine) as session:
            row = session.scalar(self._by_digest(digest))
            return self._document(row) if row is not None else None

    def save(
        self,
        document: Document,
        digest: str,
        passages: list[EmbeddedPassage],
        profile: dict | None = None,
        previous_id: str | None = None,
        original: OriginalDocument | None = None,
    ) -> IndexedDocument:
        edges = extract_edges(
            (item.passage.text for item in passages), (profile or {}).get("facts", [])
        )
        with Session(self.engine) as session, session.begin():
            series = document.id
            if previous_id:
                current = self._current(session, previous_id, lock=True)
                series = current.series
                last = session.scalar(
                    select(func.max(DocumentRow.revision)).filter_by(
                        space=self.space, series=series
                    )
                )
                document = replace(document, revision=last + 1)
                current.active = False
                session.flush()
            statement = (
                insert(DocumentRow)
                .values(
                    **document_adapter.dump_python(document),
                    space=self.space,
                    digest=digest,
                    analysis=profile,
                    active=True,
                    series=series,
                    activated=document.indexed_at,
                    edges=edges,
                    original=original.data if original else None,
                    source_text=asdict(original.text) if original else None,
                )
                .on_conflict_do_nothing(index_elements=["space", "digest"])
                .returning(DocumentRow.id)
            )
            if session.scalar(statement) is None:
                if previous_id:
                    raise DocumentError("Эта редакция уже загружена.")
                existing = session.scalars(self._by_digest(digest)).one()
                return IndexedDocument(self._document(existing), created=False)
            session.execute(
                insert(ChunkRow),
                [
                    {
                        "document_id": document.id,
                        "ordinal": ordinal,
                        "location": item.passage.location,
                        "content": item.passage.text,
                        "embedding": item.embedding,
                    }
                    for ordinal, item in enumerate(passages, start=1)
                ],
            )
        return IndexedDocument(document, created=True)

    def list_documents(self) -> list[Document]:
        statement = (
            select(DocumentRow)
            .filter_by(space=self.space, active=True)
            .order_by(DocumentRow.indexed_at.desc(), DocumentRow.id)
        )
        with Session(self.engine) as session:
            return [self._document(row) for row in session.scalars(statement)]

    def resolve_link(self, filename: str) -> list[Document]:
        with Session(self.engine) as session:
            rows = session.scalars(
                select(DocumentRow)
                .filter_by(space=self.space, active=True)
                .where(func.lower(DocumentRow.filename) == filename.lower())
                .limit(2)
            )
            return [self._document(row) for row in rows]

    def trail_start(self, document_id: str) -> list[Citation]:
        with Session(self.engine) as session:
            row = session.execute(
                select(
                    DocumentRow.filename,
                    DocumentRow.revision,
                    ChunkRow.ordinal,
                    ChunkRow.location,
                    ChunkRow.content,
                )
                .join(ChunkRow, ChunkRow.document_id == DocumentRow.id)
                .where(
                    DocumentRow.id == document_id,
                    DocumentRow.space == self.space,
                    DocumentRow.active,
                )
                .order_by(ChunkRow.ordinal)
                .limit(1)
            ).first()
            if row is None:
                return []
            return [
                Citation(
                    1,
                    document_id,
                    row.filename,
                    row.ordinal,
                    row.location,
                    row.content,
                    0.0,
                    match="text",
                    revision=row.revision,
                )
            ]

    def _hits(
        self,
        score,
        limit: int,
        document_id: str | None,
        match: SearchMode,
        *,
        condition=None,
        min_score: float = 0,
    ) -> list[SearchHit]:
        statement = (
            select(
                DocumentRow.id,
                DocumentRow.filename,
                DocumentRow.revision,
                ChunkRow.ordinal,
                ChunkRow.location,
                ChunkRow.content,
                score.label("score"),
            )
            .join(ChunkRow, ChunkRow.document_id == DocumentRow.id)
            .where(DocumentRow.space == self.space, DocumentRow.active)
            .order_by(score.desc().nulls_last(), DocumentRow.id, ChunkRow.ordinal)
            .limit(limit)
        )
        if document_id is not None:
            statement = statement.where(DocumentRow.id == document_id)
        if condition is not None:
            statement = statement.where(condition)
        with Session(self.engine) as session:
            return [
                SearchHit(
                    row.id,
                    row.filename,
                    row.ordinal,
                    Passage(row.content, row.location),
                    min(1.0, row.score),
                    match,
                    row.revision,
                )
                for row in session.execute(statement)
                if row.score is not None and isfinite(row.score) and row.score >= min_score
            ]

    def search(
        self, embedding: list[float], limit: int, min_score: float, document_id: str | None = None
    ) -> list[SearchHit]:
        score = case(
            (
                func.vector_norm(ChunkRow.embedding) > 0,
                1 - ChunkRow.embedding.cosine_distance(embedding),
            )
        )
        return self._hits(score, limit, document_id, "vector", min_score=min_score)

    def search_text(
        self,
        query: str,
        limit: int,
        document_id: str | None = None,
        *,
        filter_weak_matches: bool = False,
    ) -> list[SearchHit]:
        words = list(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold())))[:32]
        if not words:
            return []
        terms = func.to_tsquery("russian", " | ".join(words))
        score = func.ts_rank_cd(ChunkRow.search_terms, terms, 32)
        hits = self._hits(
            score, limit, document_id, "text", condition=ChunkRow.search_terms.bool_op("@@")(terms)
        )
        return filter_weak_text_hits(query, hits) if filter_weak_matches else hits

    def needs_original(self, document_id: str) -> bool:
        with Session(self.engine) as session:
            return (
                session.scalar(
                    select(DocumentRow.original.is_(None)).where(
                        DocumentRow.id == document_id, DocumentRow.space == self.space
                    )
                )
                is True
            )

    def attach_original(self, document_id: str, original: OriginalDocument) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(
                update(DocumentRow)
                .where(
                    DocumentRow.id == document_id,
                    DocumentRow.space == self.space,
                    DocumentRow.original.is_(None),
                )
                .values(original=original.data, source_text=asdict(original.text))
            )

    def original(self, document_id: str) -> tuple[str, bytes]:
        with Session(self.engine) as session:
            row = session.execute(
                select(DocumentRow.filename, DocumentRow.original).where(
                    DocumentRow.id == document_id, DocumentRow.space == self.space
                )
            ).one_or_none()
            if row is None or row.original is None:
                raise RecordNotFound("Исходный файл этой редакции не сохранён.")
            return row.filename, row.original

    def source(self, document_id: str, chunk: int) -> SourceView:
        with Session(self.engine) as session:
            row = session.execute(
                select(
                    DocumentRow,
                    ChunkRow.location,
                    ChunkRow.content,
                    DocumentRow.original.is_not(None).label("has_original"),
                )
                .join(ChunkRow, ChunkRow.document_id == DocumentRow.id)
                .options(undefer(DocumentRow.source_text))
                .where(
                    DocumentRow.id == document_id,
                    DocumentRow.space == self.space,
                    ChunkRow.ordinal == chunk,
                )
            ).one_or_none()
            if row is None:
                raise RecordNotFound("Фрагмент документа не найден.")
            document, location, passage, has_original = row
            context = None
            if document.source_text is not None:
                context = original_context(
                    source_adapter.validate_python(document.source_text), chunk, passage
                )
            reconstructed = context is None
            if reconstructed:
                nearby = dict(
                    session.execute(
                        select(ChunkRow.ordinal, ChunkRow.content).where(
                            ChunkRow.document_id == document_id,
                            ChunkRow.location == location,
                            ChunkRow.ordinal.in_((chunk - 1, chunk + 1)),
                        )
                    )
                    .tuples()
                    .all()
                )
                context = neighbor_context(
                    nearby.get(chunk - 1, ""), passage, nearby.get(chunk + 1, "")
                )
            before, after = context
            return SourceView(
                self._document(document),
                document.active,
                location,
                chunk,
                before,
                passage,
                after,
                has_original,
                reconstructed,
            )

    def profile(self, document_id: str) -> dict:
        with Session(self.engine) as session, session.begin():
            row = session.scalar(select(DocumentRow).filter_by(id=document_id, space=self.space))
            if row is None:
                raise RecordNotFound("Документ не найден.")
            if row.analysis is None:
                texts = session.scalars(
                    select(ChunkRow.content)
                    .filter_by(document_id=document_id)
                    .order_by(ChunkRow.ordinal)
                )
                row.analysis = analysis_chain.invoke("\n".join(texts))
            return row.analysis

    def _current(self, session, document_id, lock=False):
        statement = select(DocumentRow).filter_by(space=self.space, id=document_id)
        row = session.scalar(statement.with_for_update() if lock else statement)
        if row is None:
            raise RecordNotFound("Документ не найден.")
        if not row.active:
            raise DocumentError("Редакция уже сменилась. Обновите список документов.")
        return row

    def _target(self, session, current, target_id):
        row = session.scalar(
            select(DocumentRow).filter_by(space=self.space, series=current.series, id=target_id)
        )
        if row is None:
            raise RecordNotFound("Редакция документа не найдена.")
        return row

    def history(self, document_id):
        with Session(self.engine) as session:
            current = self._current(session, document_id)
            rows = session.scalars(
                select(DocumentRow)
                .filter_by(space=self.space, series=current.series)
                .order_by(DocumentRow.revision.desc())
            )
            return [
                {
                    "id": row.id,
                    "filename": row.filename,
                    "revision": row.revision,
                    "active": row.active,
                    "indexed_at": row.indexed_at,
                    "activated": row.activated,
                }
                for row in rows
            ]

    def restore(self, document_id, target_id):
        with Session(self.engine) as session, session.begin():
            current = self._current(session, document_id, lock=True)
            target = self._target(session, current, target_id)
            if target.id != current.id:
                current.active = False
                session.flush()
                target.active = True
                target.activated = datetime.now(UTC)
            return self._document(target)

    def difference(self, document_id, target_id):
        with Session(self.engine) as session:
            current = self._current(session, document_id)
            target = self._target(session, current, target_id)

            def content(row):
                return "\n".join(
                    session.scalars(
                        select(ChunkRow.content)
                        .filter_by(document_id=row.id)
                        .order_by(ChunkRow.ordinal)
                    )
                )

            return changes(content(target), content(current))

    def graph(self, document_id=None):
        with Session(self.engine) as session, session.begin():
            statement = select(DocumentRow).filter_by(space=self.space, active=True)
            if document_id:
                statement = statement.filter_by(id=document_id)
            result = []
            for row in session.scalars(statement.order_by(DocumentRow.filename, DocumentRow.id)):
                if row.edges is None:
                    texts = session.scalars(
                        select(ChunkRow.content)
                        .filter_by(document_id=row.id)
                        .order_by(ChunkRow.ordinal)
                    )
                    row.edges = extract_edges(texts)
                result.extend(
                    {
                        **edge,
                        "filename": row.filename,
                        "document_id": row.id,
                        "revision": row.revision,
                    }
                    for edge in row.edges
                )
            return result

    def graph_search(self, query, limit, document_id=None):
        scores = graph_scores(query, self.graph(document_id))
        if not scores:
            return []
        best = scores.most_common(limit)
        with Session(self.engine) as session:
            rows = session.execute(
                select(DocumentRow, ChunkRow)
                .join(ChunkRow)
                .where(
                    DocumentRow.space == self.space,
                    DocumentRow.active,
                    tuple_(ChunkRow.document_id, ChunkRow.ordinal).in_([key for key, _ in best]),
                )
            )
            hits = {
                (doc.id, chunk.ordinal): SearchHit(
                    doc.id,
                    doc.filename,
                    chunk.ordinal,
                    Passage(chunk.content, chunk.location),
                    scores[doc.id, chunk.ordinal] / best[0][1],
                    "graph",
                    doc.revision,
                )
                for doc, chunk in rows
            }
            return [hits[key] for key, _ in best if key in hits]
