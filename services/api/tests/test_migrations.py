import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import JSON, Uuid, bindparam, inspect, text
from sqlalchemy.dialects.postgresql import JSONB

from app import models  # noqa: F401
from app.db import Base, create_db_engine
from tests.conftest import alembic_config

OPPORTUNITY_COLUMNS = {
    "id",
    "user_id",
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


def _insert_opportunity(connection, *, user_id: str | None = None, github_id: int = 1) -> str:  # type: ignore[no-untyped-def]
    opportunity_id = uuid.uuid4()
    columns = "id, opportunity_type, github_id, github_url, title, repository_full_name"
    values = ":id, 'repository', :gid, 'https://github.com/a/b', 'a/b', 'a/b'"
    params: dict[str, object] = {"id": opportunity_id, "gid": github_id}
    if user_id is not None:
        columns += ", user_id"
        values += ", :uid"
        params["uid"] = uuid.UUID(user_id)
    statement = text(f"INSERT INTO saved_opportunities ({columns}) VALUES ({values})")
    statement = statement.bindparams(bindparam("id", type_=Uuid()))
    if user_id is not None:
        statement = statement.bindparams(bindparam("uid", type_=Uuid()))
    connection.execute(statement, params)
    return str(opportunity_id)


def test_single_migration_head() -> None:
    script = ScriptDirectory.from_config(alembic_config("sqlite://"))
    assert len(script.get_heads()) == 1


def test_upgrade_creates_schema_matching_models(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "head")
    engine = create_db_engine(database_url)
    try:
        inspector = inspect(engine)
        assert {
            "saved_opportunities",
            "repo_contexts",
            "users",
            "github_credentials",
            "user_sessions",
            "contribution_tasks",
            "task_audit_events",
            "sandbox_workspaces",
            "sandbox_usage_ledger",
            "user_audit_events",
            "model_usage_events",
        } <= set(inspector.get_table_names())
        columns = {column["name"] for column in inspector.get_columns("saved_opportunities")}
        assert columns == OPPORTUNITY_COLUMNS

        context_columns = {column["name"] for column in inspector.get_columns("repo_contexts")}
        assert "user_id" in context_columns
        context_indexes = {index["name"] for index in inspector.get_indexes("repo_contexts")}
        assert "ix_repo_contexts_user_id" in context_indexes

        indexes = {index["name"]: index for index in inspector.get_indexes("saved_opportunities")}
        assert {
            "ix_saved_opportunities_created_at",
            "ix_saved_opportunities_repository_full_name",
            "uq_saved_opportunities_owner_object",
            "uq_saved_opportunities_shared_object",
        } <= set(indexes)
        assert indexes["uq_saved_opportunities_owner_object"]["unique"]
        assert indexes["uq_saved_opportunities_shared_object"]["unique"]

        with engine.connect() as connection:

            def compare_type(
                context, inspected_column, metadata_column, inspected_type, metadata_type
            ):
                # PostgreSQL reflects JSONB with a JSON wrapper; both represent
                # the same model-declared JSON().with_variant(JSONB(), "postgresql").
                if isinstance(inspected_type, (JSON, JSONB)) and isinstance(
                    metadata_type, (JSON, JSONB)
                ):
                    return False
                return None

            context = MigrationContext.configure(connection, opts={"compare_type": compare_type})
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()
        command.downgrade(config, "base")


def test_upgrade_from_0001_preserves_existing_opportunities(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "0001")
    engine = create_db_engine(database_url)
    try:
        with engine.begin() as connection:
            existing_id = _insert_opportunity(connection)

        command.upgrade(config, "head")

        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT id, user_id, title FROM saved_opportunities").columns(
                    id=Uuid(), user_id=Uuid()
                )
            ).one()
        assert str(row.id) == existing_id
        assert row.user_id is None
        assert row.title == "a/b"
    finally:
        engine.dispose()
        command.downgrade(config, "base")


def test_0019_resets_inherited_autonomous_submission_policy(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "0018")
    engine = create_db_engine(database_url)
    ids = [
        bindparam("id", type_=Uuid()),
        bindparam("uid", type_=Uuid()),
    ]
    user_id = uuid.uuid4()
    insert_profile = text(
        "INSERT INTO user_agent_profiles (id, user_id, role, allowed_tools) "
        "VALUES (:id, :uid, :role, '[]')"
    ).bindparams(*ids)
    policies = text("SELECT role, autonomy_policy FROM user_agent_profiles")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (id, github_user_id, github_login) VALUES (:id, 1, 'a')"
                ).bindparams(ids[0]),
                {"id": user_id},
            )
            connection.execute(
                insert_profile, {"id": uuid.uuid4(), "uid": user_id, "role": "coding"}
            )
            assert {row.role: row.autonomy_policy for row in connection.execute(policies)} == {
                "coding": "autonomous_pr_submission"
            }

        command.upgrade(config, "head")

        with engine.begin() as connection:
            connection.execute(
                insert_profile, {"id": uuid.uuid4(), "uid": user_id, "role": "testing"}
            )
            assert {row.role: row.autonomy_policy for row in connection.execute(policies)} == {
                "coding": "review_before_submit",
                "testing": "review_before_submit",
            }
            connection.execute(text("DELETE FROM user_agent_profiles"))
            connection.execute(text("DELETE FROM users"))
    finally:
        engine.dispose()
        command.downgrade(config, "base")


def test_0020_makes_unfinished_workflows_wait_for_review(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "0019")
    engine = create_db_engine(database_url)
    statuses = ["queued", "running", "paused", "failed", "cancelled", "completed"]
    try:
        with engine.begin() as connection:
            for status in statuses:
                task_id = uuid.uuid4()
                connection.execute(
                    text(
                        "INSERT INTO contribution_tasks (id, github_url, repository_full_name, "
                        "pinned_commit_sha, title, task_description, scope_controls, budget) "
                        "VALUES (:id, 'https://github.com/a/b', 'a/b', 'c', 't', 'd', '{}', '{}')"
                    ).bindparams(bindparam("id", type_=Uuid())),
                    {"id": task_id},
                )
                connection.execute(
                    text(
                        "INSERT INTO contribution_workflows "
                        "(id, task_id, status, autonomy_policy, correlation_id) "
                        "VALUES (:id, :task, :status, 'autonomous_pr_submission', :correlation)"
                    ).bindparams(bindparam("id", type_=Uuid()), bindparam("task", type_=Uuid())),
                    {
                        "id": uuid.uuid4(),
                        "task": task_id,
                        "status": status,
                        "correlation": status,
                    },
                )

        command.upgrade(config, "head")

        with engine.begin() as connection:
            rows = connection.execute(
                text("SELECT status, autonomy_policy FROM contribution_workflows")
            )
            # A finished workflow keeps the policy it really ran under.
            assert {row.status: row.autonomy_policy for row in rows} == {
                **dict.fromkeys(statuses, "review_before_submit"),
                "completed": "autonomous_pr_submission",
            }
            connection.execute(text("DELETE FROM contribution_workflows"))
            connection.execute(text("DELETE FROM contribution_tasks"))
    finally:
        engine.dispose()
        command.downgrade(config, "base")


def test_downgrade_refuses_to_drop_user_owned_data(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "head")
    engine = create_db_engine(database_url)
    user_id = str(uuid.uuid4())
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (id, github_user_id, github_login) VALUES (:id, 1, 'octo')"
                ).bindparams(bindparam("id", type_=Uuid())),
                {"id": uuid.UUID(user_id)},
            )
            _insert_opportunity(connection, user_id=user_id)

        with pytest.raises(RuntimeError, match="Refusing to downgrade"):
            command.downgrade(config, "0002")

        with engine.begin() as connection:
            connection.execute(text("DELETE FROM saved_opportunities"))
            connection.execute(text("DELETE FROM users"))
    finally:
        engine.dispose()
        command.downgrade(config, "base")


def test_downgrade_to_0002_keeps_shared_opportunities(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "head")
    engine = create_db_engine(database_url)
    try:
        with engine.begin() as connection:
            _insert_opportunity(connection)

        command.downgrade(config, "0002")

        inspector = inspect(engine)
        assert "users" not in inspector.get_table_names()
        assert "repo_contexts" in inspector.get_table_names()
        assert "user_id" not in {c["name"] for c in inspector.get_columns("saved_opportunities")}
        assert "user_id" not in {c["name"] for c in inspector.get_columns("repo_contexts")}
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT COUNT(*) FROM saved_opportunities")).scalar() == 1
            )
    finally:
        engine.dispose()
        command.downgrade(config, "base")


def test_downgrade_removes_schema(database_url: str) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    engine = create_db_engine(database_url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert not {"saved_opportunities", "users", "user_sessions"} & tables
    finally:
        engine.dispose()


def test_migrations_require_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    config = alembic_config("")
    with pytest.raises(RuntimeError, match="DATABASE_URL must be set"):
        command.upgrade(config, "head")
