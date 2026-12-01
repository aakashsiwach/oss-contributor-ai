from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from app import github_client
from app.main import app


class FakeGitHub:
    """Stands in for api.github.com. Tests set ``handler`` to control responses."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.handler: Callable[[httpx.Request], httpx.Response] = lambda request: httpx.Response(
            200, json={"total_count": 0, "incomplete_results": False, "items": []}
        )

    def _dispatch(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    @property
    def last_request(self) -> httpx.Request:
        assert self.requests, "expected a request to GitHub"
        return self.requests[-1]


@pytest.fixture(autouse=True)
def fake_github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    """Every test gets a mocked GitHub; no test can reach the real API."""
    fake = FakeGitHub()
    transport = httpx.MockTransport(fake._dispatch)
    monkeypatch.setattr(
        github_client,
        "_build_client",
        lambda: httpx.AsyncClient(base_url=github_client.GITHUB_API, transport=transport),
    )
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    return fake


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)
