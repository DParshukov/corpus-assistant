from fastapi.testclient import TestClient

from corpus_assistant.application.training import score_attempt
from corpus_assistant.main import create_app
from corpus_assistant.settings import Settings
from scripts.load_examples import load_examples
from scripts.load_training_examples import load_training_examples


def config(dsn: str) -> Settings:
    return Settings(_env_file=None, postgres_dsn=dsn, model_provider="local")


def seed(client) -> None:
    services = client.app.state.services
    load_examples(services.index_document)
    load_training_examples(services)
    load_training_examples(services)
    assert len(client.get("/api/training/cases").json()) == 6


def start(client, mode, count=2) -> dict:
    response = client.post("/api/training/runs", json={"mode": mode, "count": count})
    assert response.status_code == 201
    return response.json()


def respond(client, view, action, answer=""):
    return client.post(
        "/api/training/runs/" + view["id"] + "/resume",
        json={"prompt_id": view["prompt_id"], "action": action, "answer": answer},
    )


def test_practice_restarts_and_selects_another_case_on_the_same_topic(postgres_dsn):
    with TestClient(create_app(config(postgres_dsn))) as client:
        seed(client)
        run = start(client, "practice")
        assert run["current"]["title"] == "Срок подачи"
        review = respond(client, run, "answer", "3 дня").json()
        assert review["status"] == "review"
        assert review["can_retry"]
        assert review["review"]["attempts"] == [{"answer": "3 дня", "correct": False}]
        assert review["review"]["case"]["source"]["filename"] == "otpusk.md"

    with TestClient(create_app(config(postgres_dsn))) as client:
        assert client.get("/api/training/runs/" + run["id"]).json() == review
        assert respond(client, run, "answer", "14").status_code == 422
        retry = respond(client, review, "retry").json()
        correct = respond(client, retry, "answer", "14.").json()
        assert not correct["can_retry"]
        assert len(correct["review"]["attempts"]) == 2
        second = respond(client, correct, "next").json()
        assert second["current"]["title"] == "Согласование отпуска"
        correct = respond(
            client, second, "answer", "Отдел кадров и непосредственный руководитель"
        ).json()
        done = respond(client, correct, "next").json()
        assert done["status"] == "complete"
        assert done["first_try"] == 1 and done["correct"] == 2


def test_exam_hides_results_until_all_questions_are_answered(postgres_dsn):
    with TestClient(create_app(config(postgres_dsn))) as client:
        seed(client)
        first = start(client, "exam")
        second = respond(client, first, "answer", "3").json()
        assert second["status"] == "answer"
        assert second["current"]["title"] == "Категория заявки на VPN"
        assert second["review"] is None and second["results"] == []
        assert second["first_try"] is None and second["correct"] is None
        assert respond(client, second, "retry").status_code == 422
        result = respond(client, second, "answer", "удаленный доступ").json()
        assert result["status"] == "complete"
        assert result["correct"] == 1 and len(result["results"]) == 2


def test_revised_source_requires_review_and_existing_run_has_its_snapshot(postgres_dsn):
    with TestClient(create_app(config(postgres_dsn))) as client:
        policy = "Заявку на отпуск подают за 14 дней."
        first = client.post("/api/documents", files={"file": ("policy.md", policy.encode())}).json()
        case = {
            "title": "Срок подачи",
            "topic": "Кадры",
            "question": "За сколько дней подать заявку?",
            "answers": ["14"],
            "explanation": policy,
            "document_id": first["document"]["id"],
            "chunk": 1,
            "quote": policy,
        }
        assert (
            client.post(
                "/api/training/cases", json={**case, "quote": "Такой цитаты нет."}
            ).status_code
            == 422
        )
        saved = client.post("/api/training/cases", json=case).json()
        run = start(client, "exam", 1)
        new_policy = policy.replace("14", "10")
        revised = client.post(
            "/api/documents",
            params={"previous_id": case["document_id"]},
            files={"file": ("policy.md", new_policy.encode())},
        ).json()
        assert not client.get("/api/training/cases").json()[0]["active"]
        assert client.post("/api/training/runs", json={"mode": "exam"}).status_code == 422
        reviewed = client.put(
            "/api/training/cases/" + saved["id"],
            json={
                **case,
                "answers": ["10"],
                "document_id": revised["document"]["id"],
                "explanation": new_policy,
                "quote": new_policy,
            },
        ).json()
        assert reviewed["active"] and reviewed["source"]["revision"] == 2
        previous = respond(client, run, "answer", "14").json()
        assert previous["correct"] == 1
        assert previous["results"][0]["case"]["source"]["revision"] == 1


def test_answer_check_preserves_meaningful_words():
    assert score_attempt("Удалённый доступ!", ["удаленный доступ"]).correct
    assert not score_attempt("VPN не обязателен", ["VPN обязателен"]).correct
