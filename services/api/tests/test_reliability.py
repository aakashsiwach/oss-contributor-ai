"""Reliability tests: concurrency, transactions, error mapping and request limits."""

import threading
import uuid
from collections import Counter
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import (
    DBAPIError,
    IntegrityError,
    InterfaceError,
    OperationalError,
    ProgrammingError,
)
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session, sessionmaker

from app import opportunity_store
from app.errors import (
    DATABASE_UNAVAILABLE_DETAIL,
    DEFAULT_MAX_BODY_BYTES,
    INTERNAL_ERROR_DETAIL,
    PAYLOAD_TOO_LARGE_DETAIL,
    is_transient_database_error,
)
from app.main import create_app
from app.models import SavedOpportunity

BASE = "/api/v1/opportunities"
PAYLOAD: dict[str, Any] = {
    "opportunity_type": "repository",
    "github_id": 101,
    "github_url": "https://github.com/tiangolo/fastapi",
    "title": "tiangolo/fastapi",
}
CONCURRENCY = 8


def _row_count(session_factory: sessionmaker[Session]) -> int:
    with session_factory() as session:
        return int(session.scalar(select(func.count()).select_from(SavedOpportunity)) or 0)


def _run_concurrently(action) -> list[int]:  # type: ignore[no-untyped-def]
    """Start every call at the same moment and collect the HTTP status codes."""
    barrier = threading.Barrier(CONCURRENCY)
    statuses: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        status = action()
        with lock:
            statuses.append(status)

    threads = [threading.Thread(target=worker) for _ in range(CONCURRENCY)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert len(statuses) == CONCURRENCY
    return statuses


# --- Concurrency ----------------------------------------------------------------------


def test_concurrent_saves_of_same_object_create_exactly_one_record(
    api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    statuses = _run_concurrently(lambda: api_client.post(BASE, json=PAYLOAD).status_code)

    assert Counter(statuses) == {201: 1, 409: CONCURRENCY - 1}
    assert _row_count(session_factory) == 1


def test_concurrent_deletes_of_same_record_report_one_success(
    api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    opportunity_id = api_client.post(BASE, json=PAYLOAD).json()["id"]

    statuses = _run_concurrently(lambda: api_client.delete(f"{BASE}/{opportunity_id}").status_code)

    assert Counter(statuses) == {204: 1, 404: CONCURRENCY - 1}
    assert _row_count(session_factory) == 0


def test_repeated_delete_is_204_then_404(api_client: TestClient) -> None:
    opportunity_id = api_client.post(BASE, json=PAYLOAD).json()["id"]

    assert api_client.delete(f"{BASE}/{opportunity_id}").status_code == 204
    second = api_client.delete(f"{BASE}/{opportunity_id}")
    assert second.status_code == 404
    assert second.json() == {"detail": "Saved opportunity not found."}


# --- Transactions ---------------------------------------------------------------------


def test_failed_commit_leaves_no_partial_record(
    api_client: TestClient,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_commit(self: Session) -> None:
        self.flush()  # the INSERT reaches the database inside the open transaction...
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    monkeypatch.setattr(Session, "commit", failing_commit)
    response = api_client.post(BASE, json=PAYLOAD)
    monkeypatch.undo()

    assert response.status_code == 503
    assert response.json() == {"detail": DATABASE_UNAVAILABLE_DETAIL}
    # ...and is rolled back when the request's session closes.
    assert _row_count(session_factory) == 0
    assert api_client.post(BASE, json=PAYLOAD).status_code == 201


def test_failed_delete_commit_keeps_record(
    api_client: TestClient,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opportunity_id = api_client.post(BASE, json=PAYLOAD).json()["id"]

    def failing_commit(self: Session) -> None:
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    monkeypatch.setattr(Session, "commit", failing_commit)
    response = api_client.delete(f"{BASE}/{opportunity_id}")
    monkeypatch.undo()

    assert response.status_code == 503
    assert _row_count(session_factory) == 1
    assert api_client.get(f"{BASE}/{opportunity_id}").status_code == 200


def test_records_persist_across_sessions_and_app_instances(
    api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    saved = api_client.post(BASE, json=PAYLOAD).json()

    with session_factory() as fresh:
        stored = fresh.get(SavedOpportunity, uuid.UUID(saved["id"]))
        assert stored is not None
        assert stored.title == "tiangolo/fastapi"

    other_app = create_app()
    other_app.state.session_factory = session_factory
    assert TestClient(other_app).get(f"{BASE}/{saved['id']}").json() == saved


# --- Error mapping --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "transient"),
    [
        (OperationalError("SELECT 1", {}, Exception("server closed the connection")), True),
        (InterfaceError("SELECT 1", {}, Exception("connection already closed")), True),
        (PoolTimeoutError("QueuePool limit reached"), True),
        (
            DBAPIError("SELECT 1", {}, Exception("terminated"), connection_invalidated=True),
            True,
        ),
        (ProgrammingError("SELECT 1", {}, Exception("relation does not exist")), False),
        (IntegrityError("INSERT", {}, Exception("check constraint")), False),
    ],
)
def test_transient_database_error_classification(error: Exception, transient: bool) -> None:
    assert is_transient_database_error(error) is transient


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (
            OperationalError("SELECT", {}, Exception("could not connect to host db.internal")),
            503,
            DATABASE_UNAVAILABLE_DETAIL,
        ),
        (PoolTimeoutError("QueuePool limit reached"), 503, DATABASE_UNAVAILABLE_DETAIL),
        (
            ProgrammingError("SELECT", {}, Exception("relation secret_table does not exist")),
            500,
            INTERNAL_ERROR_DETAIL,
        ),
    ],
)
@pytest.mark.parametrize(
    ("method", "path", "store_function"),
    [
        ("get", BASE, "list_opportunities"),
        ("get", f"{BASE}/{uuid.uuid4()}", "get_opportunity"),
        ("delete", f"{BASE}/{uuid.uuid4()}", "delete_opportunity"),
        ("post", BASE, "create_opportunity"),
    ],
)
def test_database_errors_map_to_status_without_leaking(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    status: int,
    detail: str,
    method: str,
    path: str,
    store_function: str,
) -> None:
    def failing(*args: Any, **kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(opportunity_store, store_function, failing)
    kwargs = {"json": PAYLOAD} if method == "post" else {}
    response = getattr(api_client, method)(path, **kwargs)

    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert "db.internal" not in caplog.text
    assert "secret_table" not in caplog.text
    assert type(error).__name__ in caplog.text


def test_unexpected_error_returns_json_500_with_cors(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(opportunity_store, "list_opportunities", broken)
    application = create_app()
    application.state.session_factory = session_factory
    client = TestClient(application, raise_server_exceptions=False)

    response = client.get(BASE, headers={"Origin": "http://localhost:3000"})

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"detail": INTERNAL_ERROR_DETAIL}
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


# --- Request limits -------------------------------------------------------------------


def test_oversized_body_is_rejected_with_413_before_parsing(
    api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    payload = {**PAYLOAD, "labels": ["x" * 90] * 1000}  # ~95 KB

    response = api_client.post(BASE, json=payload, headers={"Origin": "http://localhost:3000"})

    assert response.status_code == 413
    assert response.json() == {"detail": PAYLOAD_TOO_LARGE_DETAIL}
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert _row_count(session_factory) == 0


def test_oversized_streamed_body_without_content_length_is_rejected(
    api_client: TestClient,
) -> None:
    chunk = b"x" * 16 * 1024

    def body():  # type: ignore[no-untyped-def]
        for _ in range(8):
            yield chunk

    response = api_client.post(BASE, content=body(), headers={"Content-Type": "application/json"})

    assert response.status_code == 413
    assert response.json() == {"detail": PAYLOAD_TOO_LARGE_DETAIL}


def test_body_at_limit_is_parsed_normally(api_client: TestClient) -> None:
    filler = "y" * (DEFAULT_MAX_BODY_BYTES - 400)
    response = api_client.post(BASE, json={**PAYLOAD, "description": filler})

    # Accepted by the size limit; rejected by field validation (description <= 2000).
    assert response.status_code == 422


def test_validation_error_for_large_list_stays_bounded(api_client: TestClient) -> None:
    response = api_client.post(BASE, json={**PAYLOAD, "labels": ["x"] * 2000})

    assert response.status_code == 422
    assert len(response.content) < DEFAULT_MAX_BODY_BYTES
