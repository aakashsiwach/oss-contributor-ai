import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect

from app import models  # noqa: F401
from app.db import Base, create_db_engine
from tests.conftest import alembic_config


def test_single_migration_head() -> None:
    script = ScriptDirectory.from_config(alembic_config("sqlite://"))
    assert len(script.get_heads()) == 1


def test_upgrade_creates_schema_matching_models(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "head")
    engine = create_db_engine(database_url)
    try:
        inspector = inspect(engine)
        assert "saved_opportunities" in inspector.get_table_names()

        columns = {column["name"] for column in inspector.get_columns("saved_opportunities")}
        assert columns == {
            "id",
            "opportunity_type",
            "github_id",
            "github_url",
            "title",
            "repository_full_name",
            "issue_number",
            "description",
            "language",
            "labels",
            "state",
            "created_at",
            "updated_at",
        }
        unique_constraints = inspector.get_unique_constraints("saved_opportunities")
        assert any(
            constraint["column_names"] == ["opportunity_type", "github_id"]
            for constraint in unique_constraints
        )
        index_names = {index["name"] for index in inspector.get_indexes("saved_opportunities")}
        assert {
            "ix_saved_opportunities_created_at",
            "ix_saved_opportunities_repository_full_name",
        } <= index_names

        with engine.connect() as connection:
            context = MigrationContext.configure(connection, opts={"compare_type": True})
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()
        command.downgrade(config, "base")


def test_downgrade_removes_schema(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    engine = create_db_engine(database_url)
    try:
        assert "saved_opportunities" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_migrations_require_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    config = alembic_config("")
    with pytest.raises(RuntimeError, match="DATABASE_URL must be set"):
        command.upgrade(config, "head")
