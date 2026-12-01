from fastapi.testclient import TestClient

from app.main import app
from app import routes


client = TestClient(app)


def test_repository_search_rejects_short_query():
    response = client.get("/api/v1/github/repositories?q=x")
    assert response.status_code == 422


def test_issue_search_rejects_invalid_page_size():
    response = client.get("/api/v1/github/issues?q=good%20first%20issue&per_page=100")
    assert response.status_code == 422
