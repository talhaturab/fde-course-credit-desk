from fastapi.testclient import TestClient

from app.main import app


def test_document_count():
    with TestClient(app) as client:
        response = client.get("/applications/APP-0001/documents")
    assert response.status_code == 200
    assert response.json()["count"] == 6


def test_document_count_for_an_unknown_application():
    with TestClient(app) as client:
        response = client.get("/applications/APP-9999/documents")
    assert response.status_code == 404
