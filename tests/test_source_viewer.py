import psycopg
import pytest
from fastapi.testclient import TestClient

from corpus_assistant.main import create_app
from corpus_assistant.settings import Settings

POLICY = (
    "Согласование отпуска\n\n"
    "Заявку на отпуск подают за 14 календарных дней. "
    "Отдел кадров направляет уведомление после согласования.\n\n"
    "Уведомление остаётся в личном кабинете сотрудника."
).encode()


@pytest.fixture
def client(postgres_dsn):
    config = Settings(_env_file=None, postgres_dsn=postgres_dsn, model_provider="local")
    with TestClient(create_app(config)) as client:
        yield client


def upload(client, filename, data, previous_id=None):
    params = {} if previous_id is None else {"previous_id": previous_id}
    return client.post("/api/documents", files={"file": (filename, data)}, params=params)


def test_answer_evidence_stays_on_archived_version(client):
    original = upload(client, "отпуск.md", POLICY).json()["document"]
    answer = client.post(
        "/api/ask", json={"question": "За сколько дней подать заявку на отпуск?"}
    ).json()
    source = answer["sources"][0]
    evidence = answer["evidence"][0]
    assert evidence["number"] == source["number"]
    assert evidence["quote"] == "Заявку на отпуск подают за 14 календарных дней."

    updated = upload(client, "отпуск.md", POLICY.replace(b"14", b"10"), original["id"])
    assert updated.status_code == 201
    url = f"/api/documents/{source['document_id']}"
    view = client.get(f"{url}/sources/{source['chunk']}").json()
    assert view["passage"] == source["excerpt"]
    assert evidence["quote"] in view["passage"]
    assert "личном кабинете" in view["before"] + view["passage"] + view["after"]
    assert view["document"] == original and not view["active"]
    assert view["has_original"] and not view["reconstructed"]
    download = client.get(f"{url}/original")
    assert download.content == POLICY
    assert "filename*=UTF-8''%D0" in download.headers["Content-Disposition"]
    assert client.get(f"{url}/sources/9999").status_code == 404


def test_reupload_extends_existing_legacy_source(client, postgres_dsn):
    document = upload(client, "отпуск.md", POLICY).json()["document"]
    with psycopg.connect(postgres_dsn) as connection:
        connection.execute(
            "UPDATE documents SET original = NULL, source_text = NULL WHERE id = %s",
            (document["id"],),
        )
    url = f"/api/documents/{document['id']}"
    view = client.get(f"{url}/sources/1").json()
    assert view["reconstructed"] and not view["has_original"]
    assert client.get(f"{url}/original").status_code == 404
    repeated = upload(client, "копия.md", POLICY)
    assert repeated.status_code == 200 and repeated.json()["document"] == document
    assert client.get(f"{url}/original").content == POLICY
    assert not client.get(f"{url}/sources/1").json()["reconstructed"]


def test_long_text_view_includes_material_before_and_after_the_chunk(client):
    before = ("Сведения для приёма новых сотрудников. " * 36).encode()
    after = ("Документооборот в подразделении. " * 36).encode()
    data = before + b"\n\n" + POLICY + b"\n\n" + after
    document = upload(client, "объёмный.txt", data).json()["document"]
    url = f"/api/documents/{document['id']}/sources"
    for chunk in range(1, document["chunk_count"] + 1):
        source = client.get(f"{url}/{chunk}").json()
        assert not source["reconstructed"]
        assert source["before"] + source["passage"] + source["after"] == data.decode()
