from pathlib import Path
from shutil import which

import pytest
from fastapi.testclient import TestClient

from corpus_assistant.main import STATIC_DIR, create_app
from corpus_assistant.settings import Settings

GUIDE = Path(__file__).resolve().parents[1] / "examples" / "it-access.md"
QUESTION = "Что выбрать в поле «Категория»?"
SCREEN_TEXT = "Сервис поддержки\nЗаявка на VPN\nКатегория"


@pytest.fixture
def client(postgres_dsn):
    settings = Settings(
        _env_file=None, postgres_dsn=postgres_dsn, model_provider="local", cohere_api_key="test-key"
    )
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/documents", files={"file": (GUIDE.name, GUIDE.read_bytes())})
        assert response.status_code == 201
        yield client


def test_screenshot_question_uses_local_index_and_returns_citation(client, monkeypatch):
    def unexpected_http(*args, **kwargs):
        pytest.fail("Screenshot search must stay local")

    monkeypatch.setattr("corpus_assistant.infrastructure.review.urlopen", unexpected_http)
    result = client.post("/api/screenshots/ask", json={"question": QUESTION, "text": SCREEN_TEXT})
    assert result.status_code == 200
    answer = result.json()
    assert "Удалённый доступ" in answer["text"]
    assert answer["sources"][0]["filename"] == "it-access.md"
    empty = client.post(
        "/api/screenshots/ask", json={"question": "Где растёт лаванда?", "text": SCREEN_TEXT}
    )
    assert empty.json()["status"] == "insufficient_context"
    assert empty.json()["sources"] == []


def test_invalid_screenshot_is_rejected(client):
    result = client.post(
        "/api/screenshots/recognize", files={"file": ("bad.png", b"not an image", "image/png")}
    )
    assert result.status_code == 422


@pytest.mark.skipif(which("tesseract") is None, reason="Tesseract is installed in Docker")
def test_example_screenshot_is_recognized_and_answered(client):
    image = (STATIC_DIR / "example-vpn.png").read_bytes()
    response = client.post(
        "/api/screenshots/recognize", files={"file": ("example.png", image, "image/png")}
    )
    if response.status_code == 503 and "языковые пакеты" in response.json()["detail"]:
        pytest.skip("Install the Russian and English Tesseract language packs")
    assert response.status_code == 200
    text = response.json()["text"]
    assert "VPN" in text
    assert "Категория" in text
    result = client.post("/api/screenshots/ask", json={"question": QUESTION, "text": text})
    assert "Удалённый доступ" in result.json()["text"]
