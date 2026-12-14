from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app)


def test_chat_echoes_message():
    response = client.post("/api/chat", json={"message": "hello"})

    assert response.status_code == 200
    assert response.json() == {"reply": "Received: hello"}


def test_chat_rejects_missing_message():
    response = client.post("/api/chat", json={})

    assert response.status_code == 422


def test_chat_rejects_empty_message():
    response = client.post("/api/chat", json={"message": ""})

    assert response.status_code == 422
