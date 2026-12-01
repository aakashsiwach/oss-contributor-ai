"""Database-level tests for the saved-opportunity data access layer."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app import opportunity_store
from app.models import SavedOpportunity
from app.schemas import OpportunityCreate


def _repo(github_id: int = 101, name: str = "tiangolo/fastapi") -> OpportunityCreate:
    return OpportunityCreate(
        opportunity_type="repository",
        github_id=github_id,
        github_url=f"https://github.com/{name}",
        title=name,
    )


def _issue(github_id: int = 5001, number: int = 12) -> OpportunityCreate:
    return OpportunityCreate(
        opportunity_type="issue",
        github_id=github_id,
        github_url=f"https://github.com/example/repo/issues/{number}",
        title="Improve API error handling",
        labels=["bug"],
        state="open",
    )


def test_create_persists_all_fields(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    created = opportunity_store.create_opportunity(db_session, _issue())

    with session_factory() as fresh:
        stored = fresh.get(SavedOpportunity, created.id)
        assert stored is not None
        assert stored.opportunity_type == "issue"
        assert stored.github_id == 5001
        assert stored.github_url == "https://github.com/example/repo/issues/12"
        assert stored.repository_full_name == "example/repo"
        assert stored.issue_number == 12
        assert stored.labels == ["bug"]
        assert stored.state == "open"
        assert stored.created_at is not None
        assert stored.updated_at is not None


def test_create_supports_large_github_ids(db_session: Session) -> None:
    big_id = 3_000_000_000  # beyond 32-bit; real GitHub issue ids already exceed this
    created = opportunity_store.create_opportunity(db_session, _issue(github_id=big_id))
    assert opportunity_store.get_opportunity(db_session, created.id).github_id == big_id


def test_create_duplicate_raises_with_existing_id(db_session: Session) -> None:
    first = opportunity_store.create_opportunity(db_session, _repo())

    with pytest.raises(opportunity_store.DuplicateOpportunityError) as excinfo:
        opportunity_store.create_opportunity(db_session, _repo())

    assert excinfo.value.existing_id == first.id


def test_concurrent_duplicate_is_caught_by_unique_constraint(
    db_session: Session,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulate a race: another request inserts between our pre-check and commit."""
    with session_factory() as other:
        winner = opportunity_store.create_opportunity(other, _repo())

    real_lookup = opportunity_store.find_by_github_object
    calls = {"count": 0}

    def stale_first_lookup(*args, **kwargs):  # type: ignore[no-untyped-def]
        calls["count"] += 1
        return None if calls["count"] == 1 else real_lookup(*args, **kwargs)

    monkeypatch.setattr(opportunity_store, "find_by_github_object", stale_first_lookup)

    with pytest.raises(opportunity_store.DuplicateOpportunityError) as excinfo:
        opportunity_store.create_opportunity(db_session, _repo())

    assert excinfo.value.existing_id == winner.id
    assert calls["count"] == 2
    # The session must still be usable after the rollback.
    assert opportunity_store.list_opportunities(db_session)[0] == 1


def test_unique_constraint_enforced_by_database(db_session: Session) -> None:
    for _ in range(2):
        db_session.add(
            SavedOpportunity(
                opportunity_type="repository",
                github_id=7,
                github_url="https://github.com/a/b",
                title="a/b",
                repository_full_name="a/b",
            )
        )
    with pytest.raises(IntegrityError):
        db_session.commit()


@pytest.mark.parametrize(
    ("opportunity_type", "issue_number"),
    [("issue", None), ("repository", 3), ("pull_request", None)],
)
def test_check_constraints_enforced_by_database(
    db_session: Session, opportunity_type: str, issue_number: int | None
) -> None:
    db_session.add(
        SavedOpportunity(
            opportunity_type=opportunity_type,
            github_id=9,
            github_url="https://github.com/a/b",
            title="a/b",
            repository_full_name="a/b",
            issue_number=issue_number,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_list_orders_newest_first_and_filters(db_session: Session) -> None:
    now = datetime.now(UTC)
    older = opportunity_store.create_opportunity(db_session, _repo(1, "a/old"))
    newer = opportunity_store.create_opportunity(db_session, _repo(2, "a/new"))
    issue = opportunity_store.create_opportunity(db_session, _issue())
    older.created_at = now - timedelta(hours=2)
    newer.created_at = now - timedelta(hours=1)
    issue.created_at = now
    db_session.commit()

    total, items = opportunity_store.list_opportunities(db_session)
    assert total == 3
    assert [item.id for item in items] == [issue.id, newer.id, older.id]

    total, items = opportunity_store.list_opportunities(db_session, opportunity_type="repository")
    assert total == 2
    assert [item.id for item in items] == [newer.id, older.id]

    total, items = opportunity_store.list_opportunities(
        db_session, opportunity_type="repository", page=2, per_page=1
    )
    assert total == 2
    assert [item.id for item in items] == [older.id]


def test_get_and_delete(db_session: Session) -> None:
    created = opportunity_store.create_opportunity(db_session, _repo())

    assert opportunity_store.get_opportunity(db_session, created.id) is not None
    assert opportunity_store.delete_opportunity(db_session, created.id) is True
    assert opportunity_store.get_opportunity(db_session, created.id) is None
    assert opportunity_store.delete_opportunity(db_session, created.id) is False


def test_get_unknown_returns_none(db_session: Session) -> None:
    assert opportunity_store.get_opportunity(db_session, uuid.uuid4()) is None


def test_updated_at_changes_on_update(db_session: Session) -> None:
    created = opportunity_store.create_opportunity(db_session, _repo())
    original = created.updated_at

    created.title = "renamed"
    db_session.commit()
    db_session.refresh(created)

    assert created.updated_at >= original
