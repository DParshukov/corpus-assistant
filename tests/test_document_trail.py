from fastapi.testclient import TestClient

from corpus_assistant.application.document_links import extract_links
from corpus_assistant.main import create_app
from corpus_assistant.settings import Settings
from scripts.load_examples import load_examples

QUESTION = "Как возместить личные расходы в командировке?"


def config(dsn: str) -> Settings:
    return Settings(_env_file=None, postgres_dsn=dsn, model_provider="local")


def test_trail_resumes_after_restart_and_rejects_repeated_choice(postgres_dsn):
    with TestClient(create_app(config(postgres_dsn))) as client:
        load_examples(client.app.state.services.index_document)
        response = client.post("/api/trails", json={"question": QUESTION})
        assert response.status_code == 201
        waiting = response.json()
        assert waiting["status"] == "waiting"
        assert [step["source"]["filename"] for step in waiting["steps"]] == [
            "travel-personal-expenses.md",
            "travel-expense-evidence.md",
        ]
        prompt = waiting["clarification"]
        assert {choice["label"] for choice in prompt["options"]} == {"Такси", "Гостиница", "Билеты"}
        url = "/api/trails/" + waiting["id"]

    with TestClient(create_app(config(postgres_dsn))) as client:
        assert client.get(url).json() == waiting
        params = {"prompt_id": prompt["id"], "filename": "travel-taxi.md"}
        assert (
            client.post(url + "/resume", json={**params, "filename": "fake.md"}).status_code == 422
        )
        complete = client.post(url + "/resume", json=params).json()
        assert complete["status"] == "complete"
        assert complete["clarification"] is None
        assert complete["steps"][:2] == waiting["steps"]
        last = complete["steps"][2]
        assert last["source"]["filename"] == "travel-taxi.md"
        assert last["entered_via"] == "Такси"
        assert "кассовый чек и служебное обоснование" in complete["message"]
        assert client.post(url + "/resume", json=params).status_code == 422
        assert client.get(url).json() == complete


def test_cycle_and_missing_document_stop_with_sources(postgres_dsn):
    with TestClient(create_app(config(postgres_dsn))) as client:
        examples = {
            "begin.md": "Правила выдачи ноутбуков. См. [Подробности](next.md).",
            "next.md": "Заключение инструкции. См. [Правила выдачи ноутбуков](begin.md).",
            "missing.md": "Регламент работы архива. См. [Порядок списания](absent.md).",
        }
        ids = {}
        for name, text in examples.items():
            uploaded = client.post("/api/documents", files={"file": (name, text.encode())})
            assert uploaded.status_code == 201
            ids[name] = uploaded.json()["document"]["id"]
        cycle = client.post(
            "/api/trails",
            json={"question": "Правила выдачи ноутбуков", "document_id": ids["begin.md"]},
        ).json()
        assert cycle["status"] == "stopped"
        assert "уже просмотренному" in cycle["message"]
        assert len(cycle["steps"]) == 2

        missing = client.post(
            "/api/trails",
            json={"question": "Регламент работы архива", "document_id": ids["missing.md"]},
        ).json()
        assert missing["status"] == "stopped"
        assert "absent.md" in missing["message"]
        assert len(missing["steps"]) == 1


def test_extract_links_resolves_local_names_without_fetching_urls():
    assert extract_links("См. [сайт](https://example.com/guide.md)") is None
    assert extract_links("См. [файл](../guide.md)") is None
    result = extract_links("См. [инструкция](<Личные расходы.md>)")
    assert result.links[0].filename == "Личные расходы.md"


def test_trail_stops_at_five_documents_even_without_a_cycle(postgres_dsn):
    with TestClient(create_app(config(postgres_dsn))) as client:
        for index in range(1, 7):
            text = f"Сведения о процессе. См. [Следующий раздел](step-{index + 1}.md)."
            response = client.post(
                "/api/documents", files={"file": (f"step-{index}.md", text.encode())}
            )
            assert response.status_code == 201
            if index == 1:
                first = response.json()["document"]["id"]
        result = client.post(
            "/api/trails", json={"question": "Сведения о процессе", "document_id": first}
        ).json()
        assert result["status"] == "stopped"
        assert result["message"] == "Достигнут предел в пять документов."
        assert len(result["steps"]) == 5
