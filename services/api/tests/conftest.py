import os
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app import github_client, osv_client
from app.config import load_settings
from app.db import create_db_engine, create_session_factory
from app.main import app as shared_app
from app.main import create_app

API_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def clear_github_local_rate_limit_cooldowns() -> Iterator[None]:
    """Keep module-level GitHub cooldown state isolated between tests."""
    with github_client._LOCAL_RATE_LIMIT_LOCK:
        github_client._LOCAL_RATE_LIMIT_UNTIL.clear()
    yield
    with github_client._LOCAL_RATE_LIMIT_LOCK:
        github_client._LOCAL_RATE_LIMIT_UNTIL.clear()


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


class FakeOSV:
    """Stands in for api.osv.dev so tests never make outbound network calls."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.handler: Callable[[httpx.Request], httpx.Response] = lambda request: httpx.Response(
            200, json={"results": []}
        )

    def _dispatch(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


@pytest.fixture(autouse=True)
def fake_osv(monkeypatch: pytest.MonkeyPatch) -> FakeOSV:
    fake = FakeOSV()
    transport = httpx.MockTransport(fake._dispatch)
    monkeypatch.setattr(
        osv_client,
        "_build_osv_client",
        lambda: httpx.AsyncClient(transport=transport),
    )
    return fake


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# --- Database fixtures ----------------------------------------------------------------


def alembic_config(database_url: str) -> Config:
    config = Config(str(API_ROOT / "alembic.ini"))
    config.attributes["database_url"] = database_url
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture
def database_url(tmp_path: Path) -> str:
    """A fresh SQLite file per test, or PostgreSQL when TEST_DATABASE_URL is set.

    PostgreSQL runs are isolated by migrating up before and down after each test, so
    TEST_DATABASE_URL must point at a disposable database.
    """
    return os.getenv("TEST_DATABASE_URL") or f"sqlite:///{(tmp_path / 'test.db').as_posix()}"


@pytest.fixture
def db_engine(database_url: str) -> Iterator[Engine]:
    config = alembic_config(database_url)
    command.upgrade(config, "head")
    engine = create_db_engine(database_url)
    try:
        yield engine
    finally:
        # Empty every table first: migrations refuse to downgrade over user-owned data.
        from app import models  # noqa: F401  (registers tables)
        from app.db import Base

        with engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(table.delete())
        engine.dispose()
        command.downgrade(config, "base")


@pytest.fixture
def session_factory(db_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(db_engine)


@pytest.fixture
def db_session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture
def api_client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    """Test client whose saved-opportunity endpoints use the migrated test database."""
    # Build a fresh app per test. The MCP Streamable HTTP session manager has a
    # single lifespan and must not be re-entered after a previous TestClient shutdown.
    application = create_app()
    # Existing integration tests install dependency overrides on app.main.app.
    # Share that mapping while keeping each TestClient's lifespan isolated.
    application.dependency_overrides = shared_app.dependency_overrides
    # Legacy tests and route helpers still mutate app.main.app.state directly.
    # Point that shared app at this test app's state so settings, DB handles,
    # token cipher and mocked transports are the same objects for the request.
    application.state = shared_app.state = application.state
    application.state.session_factory = session_factory
    # Integration tests opt into AI execution but must not inherit a developer's
    # AUTH_REQUIRED environment setting: auth-specific tests enable it explicitly.
    loaded_settings = load_settings()
    test_settings = replace(
        loaded_settings,
        execution_mode="AI_MODE",
        auth=replace(loaded_settings.auth, auth_required=False),
    )
    application.state.settings = test_settings
    yield TestClient(application)
