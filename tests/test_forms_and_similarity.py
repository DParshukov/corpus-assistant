from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient

from corpus_assistant.main import create_app
from corpus_assistant.settings import Settings

GUIDE = (Path(__file__).resolve().parents[1] / "examples" / "it-access.md").read_bytes()


@pytest.fixture
def client(postgres_dsn):
    config = Settings(_env_file=None, postgres_dsn=postgres_dsn, model_provider="local")
    with TestClient(create_app(config)) as client:
        yield client


def upload(client, name, data, previous_id=None):
    params = {"previous_id": previous_id} if previous_id else {}
    return client.post("/api/documents", files={"file": (name, data)}, params=params).json()


def test_preview_detects_duplicates_and_versions_without_writing(client):
    first = upload(client, "vpn.md", GUIDE)["document"]
    upload(client, "unrelated.md", "Сотруднику оформляют ежегодный отпуск.".encode())
    exact = client.post("/api/documents/preview", files={"file": ("vpn-copy.md", GUIDE)}).json()
    assert exact["duplicate"] == first
    changed = GUIDE.replace("двух рабочих дней".encode(), "трёх рабочих дней".encode())
    preview = client.post("/api/documents/preview", files={"file": ("vpn-new.md", changed)}).json()
    assert preview["duplicate"] is None
    (match,) = preview["similar"]
    assert match["document_id"] == first["id"]
    assert "трёх рабочих дней" in match["uploaded_excerpt"]
    assert "двух рабочих дней" in match["matched_excerpt"]
    assert len(client.get("/api/documents").json()) == 2

    updated = upload(client, "vpn-new.md", changed, previous_id=match["document_id"])["document"]
    newest = changed.replace("трёх рабочих дней".encode(), "четырёх рабочих дней".encode())
    preview = client.post("/api/documents/preview", files={"file": ("vpn-next.md", newest)}).json()
    assert [item["document_id"] for item in preview["similar"]] == [updated["id"]]


def test_vpn_hint_uses_current_version_and_export_checks_required_fields(client):
    first = upload(client, "vpn.md", GUIDE)["document"]
    form = client.get("/api/forms/vpn").json()
    assert form["defaults"] == {"category": "Удалённый доступ"}
    assert form["hints"][0]["document_id"] == first["id"]
    changed = GUIDE.replace("Удалённый доступ".encode(), "Сетевые сервисы".encode())
    second = upload(client, "vpn-v2.md", changed, previous_id=first["id"])["document"]
    form = client.get("/api/forms/vpn").json()
    assert form["defaults"] == {"category": "Сетевые сервисы"}
    assert form["hints"][0]["document_id"] == second["id"]

    values = {"employee": "Иван Петров", "department": "Поддержка", **form["defaults"]}
    path = "/api/forms/vpn/download"
    assert client.post(path, json={"values": values}).status_code == 422
    values["reason"] = "Доступ к внутреннему порталу"
    response = client.post(path, json={"values": values})
    assert response.status_code == 200
    assert 'filename="vpn-request.docx"' in response.headers["Content-Disposition"]
    paragraphs = [line.text for line in Document(BytesIO(response.content)).paragraphs]
    assert paragraphs[0] == "Заявка на доступ к VPN"
    assert "Категория в сервисе поддержки\nСетевые сервисы" in paragraphs


def test_guest_application_checks_date_and_time(client):
    values = {
        "guest": "Анна Смирнова",
        "host": "Иван Петров",
        "visit_date": "2027-02-31",
        "visit_time": "14:30",
    }
    path = "/api/forms/guest/download"
    assert client.post(path, json={"values": values}).status_code == 422
    values["visit_date"] = "2027-02-10"
    response = client.post(path, json={"values": values})
    assert response.status_code == 200
    paragraphs = [line.text for line in Document(BytesIO(response.content)).paragraphs]
    assert "Дата визита\n10.02.2027" in paragraphs
    assert "Время визита\n14:30" in paragraphs
