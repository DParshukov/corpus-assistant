from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy.exc import IntegrityError

from corpus_assistant.domain.models import Document, EmbeddedPassage, Passage
from corpus_assistant.infrastructure.postgres_repository import PostgresDocumentRepository


@pytest.fixture
def repository(postgres_dsn):
    adapter = PostgresDocumentRepository(postgres_dsn, "test-model")
    adapter.initialize()
    return adapter


def new_document(filename, size=1):
    return Document(str(uuid4()), filename, size, datetime.now(UTC))


def test_similarity_is_ranked_and_thresholded(repository):
    best = new_document("best.md")
    partial = new_document("partial.md")
    zero = new_document("zero.md")
    repository.save(best, "best", [EmbeddedPassage(Passage("a", "Текст"), [1.0, 0.0])])
    repository.save(partial, "partial", [EmbeddedPassage(Passage("b", "Текст"), [1.0, 1.0])])
    repository.save(zero, "zero", [EmbeddedPassage(Passage("z", "Текст"), [0.0, 0.0])])

    result = repository.search([1.0, 0.0], limit=5, min_score=0.1)
    assert [hit.document_id for hit in result] == [best.id, partial.id]
    assert result[0].score == pytest.approx(1.0)
    assert result[1].score == pytest.approx(0.707107)
    assert len(repository.search([1.0, 0.0], limit=5, min_score=0.8)) == 1
    assert len(repository.search([1.0, 0.0], limit=1, min_score=0.1)) == 1


def test_duplicate_writers_converge(repository):
    first = new_document("first.md")
    second = replace(first, id=str(uuid4()), filename="second.md")
    passage = [EmbeddedPassage(Passage("Общий текст", "Текст"), [1.0, 0.0])]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda doc: repository.save(doc, "same", passage), [first, second]))
    assert sum(result.created for result in results) == 1
    assert results[0].document == results[1].document
    assert repository.find_by_digest("same") == results[0].document
    assert repository.list_documents() == [results[0].document]
    assert len(repository.search([1.0, 0.0], limit=5, min_score=0.1)) == 1


def test_partially_failed_write_rolls_back_header_and_fragments(repository):
    document = new_document("file.md", size=2)
    valid = EmbeddedPassage(Passage("first", "Текст"), [1.0, 0.0])
    invalid = EmbeddedPassage(Passage("second", None), [1.0, 0.0])
    with pytest.raises(IntegrityError, match="location"):
        repository.save(document, "digest", [valid, invalid])

    assert repository.find_by_digest("digest") is None
    assert repository.search([1.0, 0.0], limit=5, min_score=0.1) == []


def test_embedding_models_keep_separate_vector_spaces(repository, postgres_dsn):
    other = PostgresDocumentRepository(postgres_dsn, "other-model")
    passage = Passage("Текст", "Текст")
    first = new_document("example.md")
    second = new_document("example.md")
    repository.save(first, "same", [EmbeddedPassage(passage, [1.0, 0.0])])
    other.save(second, "same", [EmbeddedPassage(passage, [1.0, 0.0, 0.0])])

    assert repository.find_by_digest("same") == first
    assert other.find_by_digest("same") == second
    assert repository.search([1.0, 0.0], 5, 0.1)[0].document_id == first.id
    assert other.search([1.0, 0.0, 0.0], 5, 0.1)[0].document_id == second.id


def test_full_text_index_is_created_for_existing_documents(repository, postgres_dsn):
    p1 = new_document("p1.md")
    p10 = new_document("p10.md")
    repository.save(p1, "p1", [EmbeddedPassage(Passage("Инцидент P1", "Текст"), [1.0, 0.0])])
    repository.save(p10, "p10", [EmbeddedPassage(Passage("Инцидент P10", "Текст"), [1.0, 0.0])])
    with psycopg.connect(postgres_dsn) as connection:
        connection.execute("ALTER TABLE chunks DROP COLUMN search_terms")
    repository.initialize()
    repository.initialize()

    hits = repository.search_text("P1", 5)
    assert [(hit.document_id, hit.match) for hit in hits] == [(p1.id, "text")]
