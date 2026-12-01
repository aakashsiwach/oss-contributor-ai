import pytest
from alembic import command
from fastapi.testclient import TestClient

from app.config import load_settings
from app.db import DatabaseConfigError, create_db_engine, normalize_database_url
from app.main import create_app
from tests.conftest import alembic_config


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgres://user:pw@host/db?sslmode=require",
            "postgresql+psycopg://user:pw@host/db?sslmode=require",
        ),
        ("postgresql://user:pw@host/db", "postgresql+psycopg://user:pw@host/db"),
        ("postgresql+psycopg://user:pw@host/db", "postgresql+psycopg://user:pw@host/db"),
        ("  sqlite:///local.db  ", "sqlite:///local.db"),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["mysql://user:hunter2@host/db", "postgresql+asyncpg://user:hunter2@host/db", "nonsense"],
)
def test_unsupported_database_url_is_rejected_without_leaking(raw: str) -> None:
    with pytest.raises(DatabaseConfigError) as excinfo:
        normalize_database_url(raw)
    assert "hunter2" not in str(excinfo.value)


def test_postgres_engine_uses_psycopg_with_pool_health_checks() -> None:
    engine = create_db_engine("postgresql://user:pw@localhost:5432/db")
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "psycopg"
        assert engine.pool._pre_ping is True  # type: ignore[attr-defined]
    finally:
        engine.dispose()


def test_settings_read_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "  postgresql://u:p@h/db  ")
    assert load_settings().database_url == "postgresql://u:p@h/db"

    monkeypatch.setenv("DATABASE_URL", "   ")
    assert load_settings().database_url is None

    monkeypatch.delenv("DATABASE_URL")
    assert load_settings().database_url is None


def test_lifespan_wires_database_from_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    url = f"sqlite:///{(tmp_path / 'app.db').as_posix()}"
    command.upgrade(alembic_config(url), "head")
    monkeypatch.setenv("DATABASE_URL", url)

    with TestClient(create_app()) as client:
        created = client.post(
            "/api/v1/opportunities",
            json={
                "opportunity_type": "repository",
                "github_id": 1,
                "github_url": "https://github.com/a/b",
                "title": "a/b",
            },
        )
        assert created.status_code == 201
        assert client.get("/api/v1/opportunities").json()["total_count"] == 1


def test_lifespan_without_database_keeps_discovery_working(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with TestClient(create_app()) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/opportunities").status_code == 503


def test_lifespan_fails_fast_on_invalid_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "mysql://user:pw@host/db")

    with pytest.raises(DatabaseConfigError), TestClient(create_app()):
        pass
