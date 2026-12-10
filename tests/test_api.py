from io import BytesIO

import pytest
from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from corpus_assistant.application.use_cases import MAX_UPLOAD_BYTES
from corpus_assistant.main import create_app
from corpus_assistant.settings import Settings

POLICY = "Заявку на отпуск нужно подать минимум за 14 календарных дней.".encode()


@pytest.fixture
def settings(postgres_dsn):
    return Settings(_env_file=None, postgres_dsn=postgres_dsn, model_provider="local")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def test_upload_search_answer_and_restart(client, settings):
    assert client.get("/api/health").json() == {
        "status": "ok",
        "provider": "local",
        "storage": "postgres",
    }
    assert client.get("/api/documents").json() == []
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200

    first = client.post("/api/documents", files={"file": ("отпуск.md", POLICY)})
    assert first.status_code == 201
    saved = first.json()["document"]
    again = client.post("/api/documents", files={"file": ("переименован.md", POLICY)})
    assert again.status_code == 200
    assert again.json() == {"document": saved, "created": False}

    query = {"question": "За сколько дней подать заявку на отпуск?"}
    search = client.post("/api/search", json=query).json()
    assert search[0]["document_id"] == saved["id"]
    answer = client.post("/api/ask", json=query).json()
    assert answer["status"] == "answered"
    assert "14 календарных дней" in answer["text"]
    assert answer["text"].endswith("[1]")
    assert answer["sources"] == search

    with TestClient(create_app(settings)) as restarted:
        assert restarted.get("/api/documents").json() == [saved]
        assert restarted.post("/api/ask", json=query).json() == answer


@pytest.mark.parametrize(
    "filename, payload, expected_status",
    [
        ("unsupported.exe", b"sample", 422),
        ("empty.md", b"", 422),
        ("binary.txt", b"\xff\xfe\xff", 422),
        ("broken.pdf", b"not a PDF", 422),
        ("broken.docx", b"not a ZIP", 422),
        ("large.txt", b"x" * (MAX_UPLOAD_BYTES + 1), 413),
    ],
)
def test_bad_files_leave_index_unchanged(client, filename, payload, expected_status):
    response = client.post("/api/documents", files={"file": (filename, payload)})
    assert response.status_code == expected_status
    assert client.get("/api/documents").json() == []


def test_missing_context_and_invalid_question(client):
    url = "/api/ask"
    assert client.post(url, json={"question": "       "}).status_code == 422
    response = client.post(url, json={"question": "Что требуется для VPN?"})
    assert response.json()["status"] == "insufficient_context"
    assert response.json()["sources"] == []
    client.post("/api/documents", files={"file": ("policy.txt", POLICY)})
    response = client.post(url, json={"question": "Где растёт лаванда?"})
    assert response.json()["status"] == "insufficient_context"


def test_docx_preserves_heading_and_table(client):
    document = Document()
    document.add_heading("Подключение", level=1)
    document.add_paragraph("Доступ к VPN предоставляется по заявке.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Категория"
    table.cell(0, 1).text = "Удалённый доступ"
    payload = BytesIO()
    document.save(payload)
    upload = client.post("/api/documents", files={"file": ("vpn.docx", payload.getvalue())})
    assert upload.status_code == 201
    hits = client.post("/api/search", json={"question": "Категория VPN"}).json()
    assert hits[0]["location"] == "Подключение"
    assert "Категория | Удалённый доступ" in hits[0]["excerpt"]


def test_pdf_preserves_page_number(client):
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    page = writer.add_blank_page(200, 200)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 10 100 Td (Archive retention period is 30 days.) Tj ET")
    page.replace_contents(content)
    payload = BytesIO()
    writer.write(payload)

    upload = client.post("/api/documents", files={"file": ("archive.pdf", payload.getvalue())})
    assert upload.status_code == 201
    hits = client.post("/api/search", json={"question": "Archive retention period"}).json()
    assert hits[0]["location"] == "Страница 2"
    assert "30 days" in hits[0]["excerpt"]
    hit = hits[0]
    view = client.get(f"/api/documents/{hit['document_id']}/sources/{hit['chunk']}").json()
    assert view["location"] == "Страница 2"
    assert view["passage"] == hit["excerpt"]
    assert view["has_original"] and not view["reconstructed"]


@pytest.mark.parametrize("mode", ["vector", "text", "hybrid"])
def test_document_filter_applies_to_search_and_answer(client, mode):
    first = client.post(
        "/api/documents",
        files={"file": ("team-a.md", "Срок реакции на инцидент P1 составляет 15 минут.".encode())},
    ).json()["document"]
    second = client.post(
        "/api/documents",
        files={"file": ("team-b.md", "Срок реакции на инцидент P1 составляет 40 минут.".encode())},
    ).json()["document"]

    question = {"question": "Какой срок реакции на инцидент P1?", "mode": mode}
    hits = client.post("/api/search", json=question).json()
    assert {hit["document_id"] for hit in hits} == {first["id"], second["id"]}
    assert {hit["match"] for hit in hits} == {mode}
    scoped = {**question, "document_id": second["id"]}
    scoped_hits = client.post("/api/search", json=scoped).json()
    assert [hit["document_id"] for hit in scoped_hits] == [second["id"]]
    result = client.post("/api/ask", json=scoped).json()
    assert result["status"] == "answered"
    assert "40 минут" in result["text"]
    assert "15 минут" not in result["text"]
    assert result["sources"] == scoped_hits


def test_compare_uses_independent_sources_and_handles_missing_evidence(client):
    def upload(name, text):
        result = client.post("/api/documents", files={"file": (name, text.encode())})
        return result.json()["document"]["id"]

    first = upload("main.txt", "Бронь переговорной нужно отменить за 2 часа до встречи.")
    second = upload("branch.txt", "Бронь переговорной нужно отменить за 4 часа до встречи.")
    other = upload("other.txt", "Новым сотрудникам выдают ноутбуки.")
    payload = {
        "question": "За сколько часов отменить бронь переговорной?",
        "left_id": first,
        "right_id": second,
    }
    result = client.post("/api/compare", json=payload).json()
    assert result["status"] == "complete"
    assert "2 часа" in result["summary"] and "4 часа" in result["summary"]
    assert result["left"]["sources"][0]["document_id"] == first
    assert result["right"]["sources"][0]["document_id"] == second
    partial = client.post("/api/compare", json={**payload, "right_id": other}).json()
    assert partial["status"] == "partial"
    assert partial["right"]["sources"] == []
    assert partial["left"] == result["left"]
    empty = client.post("/api/compare", json={**payload, "question": "Где растёт лаванда?"})
    assert empty.json()["status"] == "insufficient_context"
    assert client.post("/api/compare", json={**payload, "right_id": first}).status_code == 422


def test_text_search_drops_weak_results_when_regulation_matches_the_question(client):
    from scripts.load_examples import load_examples

    load_examples(client.app.state.services.index_document)
    for rerank in (False, True):
        for question, filename in [
            ("За сколько дней подать заявку на отпуск?", "otpusk.md"),
            ("P1", "support.md"),
        ]:
            response = client.post(
                "/api/search", json={"question": question, "mode": "text", "rerank": rerank}
            )
            assert response.status_code == 200
            assert [hit["filename"] for hit in response.json()] == [filename]
