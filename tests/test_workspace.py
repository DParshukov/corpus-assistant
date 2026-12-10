import psycopg
from fastapi.testclient import TestClient

from corpus_assistant.main import create_app
from corpus_assistant.settings import Settings
from scripts.load_examples import load_examples


def test_agent_chat_and_analytics_survive_restart(postgres_dsn):
    settings = Settings(_env_file=None, postgres_dsn=postgres_dsn, model_provider="local")
    with TestClient(create_app(settings)) as client:
        load_examples(client.app.state.services.index_document)
        chat = client.post("/api/chats").json()["id"]
        url = f"/api/chats/{chat}"
        turn = client.post(
            url + "/messages",
            json={
                "question": "Я новый сотрудник. Как мне получить ноутбук, "
                "подключиться к VPN и оформить отпуск?"
            },
        ).json()
        assert len(turn["steps"]) == 3
        assert {s["filename"] for s in turn["result"]["sources"]} == {
            "otpusk.md",
            "onboarding.md",
            "it-access.md",
        }, turn
        assert any(step["query"] != step["used_query"] for step in turn["steps"])
        assert "14 календарных" in turn["result"]["text"]
        link = "/api/turns/" + turn["id"] + "/feedback"
        assert client.put(link, json={"rating": False}).is_success
        assert client.put(link, json={"rating": True, "comment": "Точно"}).is_success
        source = next(s for s in turn["result"]["sources"] if s["filename"] == "otpusk.md")
        profile = client.get("/api/documents/" + source["document_id"] + "/analysis").json()
        assert "14 календарных дней" in profile["deadlines"]
        assert profile["questions"] and profile["keywords"] and profile["summary"]
    with TestClient(create_app(settings)) as client:
        follow = client.post(url + "/messages", json={"question": "А кто его согласует?"}).json()
        assert "отдел кадров" in follow["result"]["text"], follow
        for _ in range(3):
            client.post(
                url + "/messages", json={"question": "Где растёт лаванда?", "mode": "text"}
            ).raise_for_status()
        history = client.get(url).json()
        assert len(history["messages"]) == 5 and history["summary"]
        assert history["messages"][0]["comment"] == "Точно"
        stats = client.get("/api/analytics").json()
        assert stats["total"] == 5 and stats["positive_percent"] == 100
        assert stats["rated"] == 1 and stats["modes"]["text"]["count"] == 3
        assert stats["missing"] and stats["popular"]
        assert client.delete(url).status_code == 204
        assert client.get(url).status_code == 404
        assert client.get("/api/analytics").json()["total"] == 0
        with psycopg.connect(postgres_dsn) as conn:
            assert (
                conn.execute(
                    "SELECT count(*) FROM checkpoints WHERE thread_id=%s", (chat,)
                ).fetchone()[0]
                == 0
            )
