import logging

import pytest
from fastapi.testclient import TestClient

import src.main
from src.main import app
from src.rag.chunker import chunk_text
from src.rag.store import Hit
from tests.rag.fakes import FakeEmbedder

# Without a `with` block the lifespan does not run, so no retriever is set up.
client = TestClient(app)


class StubRetriever:
    """Returns canned hits, or raises, and records the messages it was asked about."""

    def __init__(self, hits: list[Hit] | None = None, error: Exception | None = None) -> None:
        self.hits = hits or []
        self.error = error
        self.messages: list[str] = []

    def search(self, message: str) -> list[Hit]:
        self.messages.append(message)
        if self.error:
            raise self.error
        return self.hits


@pytest.fixture
def use_retriever():
    def install(retriever):
        app.state.retriever = retriever
        return retriever

    yield install
    app.state.retriever = None


def error_records(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno == logging.ERROR]


def test_chat_without_retriever_returns_reply_and_no_sources():
    response = client.post("/api/chat", json={"message": "hello"})

    assert response.status_code == 200
    assert response.json() == {"reply": "Received: hello", "sources": []}


def test_chat_returns_sources_from_retriever(use_retriever):
    retriever = use_retriever(StubRetriever([
        Hit("Refund Policy (2025)", "all/refund-policy-2025.pdf", 0, 0.21, "Refunds are available within 30 days."),
        Hit("Refund SOP (2025)", "support/refund-sop-2025.docx", 3, 0.25, "Step 3: check the plan length."),
    ]))

    response = client.post("/api/chat", json={"message": "Can a customer get a refund on day 45?"})

    assert response.status_code == 200
    assert response.json() == {
        "reply": "Received: Can a customer get a refund on day 45?",
        "sources": [
            {"title": "Refund Policy (2025)", "s3_key": "all/refund-policy-2025.pdf", "chunk_index": 0,
             "distance": 0.21, "snippet": "Refunds are available within 30 days."},
            {"title": "Refund SOP (2025)", "s3_key": "support/refund-sop-2025.docx", "chunk_index": 3,
             "distance": 0.25, "snippet": "Step 3: check the plan length."},
        ],
    }
    assert retriever.messages == ["Can a customer get a refund on day 45?"]


def test_chat_survives_retriever_error(use_retriever, caplog):
    use_retriever(StubRetriever(error=RuntimeError("database is down")))

    with caplog.at_level(logging.ERROR):
        response = client.post("/api/chat", json={"message": "hello"})

    assert response.status_code == 200
    assert response.json() == {"reply": "Received: hello", "sources": []}
    errors = error_records(caplog)
    assert len(errors) == 1
    assert errors[0].exc_info is not None  # logged with its stack trace


def test_snippet_is_truncated_to_200_chars(use_retriever):
    long_text = "a" * 150 + "b" * 100
    use_retriever(StubRetriever([
        Hit("Long", "long.md", 0, 0.1, long_text),
        Hit("Short", "short.md", 0, 0.2, "short"),
    ]))

    sources = client.post("/api/chat", json={"message": "hello"}).json()["sources"]

    assert sources[0]["snippet"] == long_text[:200]
    assert sources[1]["snippet"] == "short"


def test_snippet_of_a_later_chunk_skips_the_overlap(use_retriever):
    chunks = chunk_text(" ".join(f"w{i}" for i in range(400)))  # chunk 1 repeats w250-w299, then adds w300-w399
    use_retriever(StubRetriever([Hit("Doc", "doc.md", 1, 0.1, chunks[1].content)]))

    snippet = client.post("/api/chat", json={"message": "hello"}).json()["sources"][0]["snippet"]

    assert snippet.startswith("w300 ")


def test_chat_rejects_missing_message():
    response = client.post("/api/chat", json={})

    assert response.status_code == 422


def test_chat_rejects_empty_message():
    response = client.post("/api/chat", json={"message": ""})

    assert response.status_code == 422


def model_must_not_load(*args, **kwargs):
    raise AssertionError("the embedding model was loaded")


def test_app_starts_without_a_database_and_skips_the_model(monkeypatch, caplog):
    # The CI smoke test and validate.sh start the container with no DATABASE_URL.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(src.main, "FastEmbedEmbedder", model_must_not_load)

    with caplog.at_level(logging.WARNING), TestClient(app) as started:
        assert app.state.retriever is None
        assert started.get("/api/health").json() == {"status": "ok"}
        response = started.post("/api/chat", json={"message": "hello"})

    assert response.json() == {"reply": "Received: hello", "sources": []}
    assert error_records(caplog) == []
    assert any("DATABASE_URL" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


def test_chat_degrades_when_the_database_is_unreachable(monkeypatch, caplog):
    # Nothing listens on port 1: startup must not wait for the database, and chat
    # must answer without sources instead of failing.
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/nothing?connect_timeout=1")
    monkeypatch.setattr(src.main, "FastEmbedEmbedder", lambda *args, **kwargs: FakeEmbedder())

    with caplog.at_level(logging.ERROR), TestClient(app) as started:
        assert started.get("/api/health").json() == {"status": "ok"}
        response = started.post("/api/chat", json={"message": "hello"})

    assert response.status_code == 200
    assert response.json() == {"reply": "Received: hello", "sources": []}
    assert len(error_records(caplog)) == 1
    assert app.state.retriever is None  # cleared on shutdown
