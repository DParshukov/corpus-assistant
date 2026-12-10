from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from corpus_assistant.application.use_cases import GroundedAnswer
from corpus_assistant.domain.models import Citation, DraftClaim, Passage, SearchHit
from corpus_assistant.infrastructure.answer_graph import LangGraphAnswerer
from corpus_assistant.infrastructure.review import rank_candidates, rank_locally
from corpus_assistant.main import create_app
from corpus_assistant.settings import Settings


@pytest.fixture
def client(postgres_dsn):
    with TestClient(
        create_app(
            Settings(
                _env_file=None,
                postgres_dsn=postgres_dsn,
                model_provider="local",
                cohere_api_key=None,
            )
        )
    ) as client:
        yield client


def upload(client, text, previous=None):
    return client.post(
        "/api/documents",
        params={"previous_id": previous} if previous else {},
        files={"file": ("policy.md", text.encode())},
    )


def test_version_scoping_diff_graph_and_rollback(client):
    original = "Отпуск согласует руководитель. Заявку на отпуск подают за 14 дней."
    first = upload(client, original).json()["document"]["id"]
    updated = "Отпуск согласует отдел кадров. Заявку на отпуск подают за 10 дней."
    second = upload(client, updated, first).json()["document"]["id"]
    assert upload(client, "Ещё одна редакция отпуска", first).status_code == 422
    assert [doc["id"] for doc in client.get("/api/documents").json()] == [second]
    base = f"/api/documents/{second}/versions"
    assert [version["revision"] for version in client.get(base).json()] == [2, 1]
    diff = client.get(f"{base}/{first}/diff").json()
    assert "14 дней" in " ".join(diff["removed"])
    assert "10 дней" in " ".join(diff["added"])
    for mode in ("text", "vector", "hybrid", "graph"):
        query = {"question": "Кто согласует отпуск?", "mode": mode}
        answer = client.post("/api/ask", json=query).json()
        assert "отдел кадров" in answer["text"]
        assert answer["sources"][0]["revision"] == 2
        assert client.post("/api/search", json={**query, "document_id": first}).json() == []
    assert {edge["document_id"] for edge in client.get("/api/graph").json()} == {second}
    assert client.post(f"{base}/{first}/restore").is_success
    assert {edge["document_id"] for edge in client.get("/api/graph").json()} == {first}
    assert upload(client, original.replace("14", "8"), first).json()["document"]["revision"] == 3


def test_parallel_updates_cannot_replace_the_same_revision_twice(client):
    first = upload(client, "Заявку подают за 12 дней.").json()["document"]["id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda value: upload(client, f"Заявку подают за {value} дней.", first), [2, 4])
        )
    assert sorted(result.status_code for result in results) == [201, 422]
    assert len(client.get("/api/documents").json()) == 1


def test_rerank_promotes_sentence_with_all_query_terms():
    hits = [
        SearchHit("a", "a", 1, Passage("Документы для отпуска.", ""), 0.9),
        SearchHit("b", "b", 1, Passage("Отпуск согласует отдел кадров.", ""), 0.7),
    ]
    reranked = rank_candidates("Кто согласует отпуск?", hits, rank_locally)
    assert reranked[0].document_id == "b"
    assert reranked[0].initial_rank == 2


def test_self_check_rejects_number_not_in_source_and_retries_once():
    quote = "Заявку на отпуск подают за 14 дней."
    source = Citation(1, "a", "a", 1, "Текст", quote, 0.9)

    class Model:
        calls = 0

        def draft(self, question, sources):
            self.calls += 1
            return [DraftClaim("Заявку на отпуск подают за 30 дней.", 1, quote)]

    model = Model()
    graph = LangGraphAnswerer(lambda q, o: [source], GroundedAnswer(model))
    assert graph.answer("Срок заявки на отпуск?").status == "insufficient_context"
    assert model.calls == 2


def test_external_reranker_orders_candidates_without_changing_citations(monkeypatch):
    from io import BytesIO

    from pydantic import SecretStr

    from corpus_assistant.infrastructure.review import CohereReranker

    def fake_response(request, timeout):
        assert request.full_url == "https://api.cohere.com/v2/rerank"
        return BytesIO(b'{"results":[{"index":1},{"index":0}]}')

    monkeypatch.setattr("corpus_assistant.infrastructure.review.urlopen", fake_response)
    hits = [SearchHit(str(i), "doc", i, Passage("Текст", "Текст"), 0.5) for i in [1, 2]]
    result = rank_candidates("Вопрос", hits, CohereReranker(SecretStr("test"), "test-model"))
    assert [item.initial_rank for item in result] == [2, 1]
