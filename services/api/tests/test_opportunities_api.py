import uuid
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.db import DATABASE_NOT_CONFIGURED_DETAIL, create_db_engine, create_session_factory
from app.errors import DATABASE_UNAVAILABLE_DETAIL
from app.main import app

BASE = "/api/v1/opportunities"

REPO_PAYLOAD: dict[str, Any] = {
    "opportunity_type": "repository",
    "github_id": 101,
    "github_url": "https://github.com/tiangolo/fastapi",
    "title": "tiangolo/fastapi",
    "description": "FastAPI framework",
    "language": "Python",
}

ISSUE_PAYLOAD: dict[str, Any] = {
    "opportunity_type": "issue",
    "github_id": 5001,
    "github_url": "https://github.com/example/repo/issues/12",
    "title": "Improve API error handling",
    "labels": ["good first issue", "help wanted"],
    "state": "open",
}


def _save(api_client: TestClient, payload: dict[str, Any]) -> dict[str, Any]:
    response = api_client.post(BASE, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None
    return parsed


# --- Create ---------------------------------------------------------------------------


def test_save_repository_returns_201_with_record_and_location(api_client: TestClient) -> None:
    response = api_client.post(BASE, json=REPO_PAYLOAD)

    assert response.status_code == 201
    body = response.json()
    uuid.UUID(body["id"])
    assert body["opportunity_type"] == "repository"
    assert body["github_id"] == 101
    assert body["github_url"] == "https://github.com/tiangolo/fastapi"
    assert body["title"] == "tiangolo/fastapi"
    assert body["repository_full_name"] == "tiangolo/fastapi"
    assert body["issue_number"] is None
    assert body["description"] == "FastAPI framework"
    assert body["language"] == "Python"
    assert body["labels"] == []
    assert body["state"] is None
    _parse_timestamp(body["created_at"])
    _parse_timestamp(body["updated_at"])
    assert response.headers["Location"] == f"{BASE}/{body['id']}"


def test_save_issue_derives_repository_and_issue_number(api_client: TestClient) -> None:
    body = _save(api_client, ISSUE_PAYLOAD)

    assert body["opportunity_type"] == "issue"
    assert body["repository_full_name"] == "example/repo"
    assert body["issue_number"] == 12
    assert body["labels"] == ["good first issue", "help wanted"]
    assert body["state"] == "open"


def test_save_canonicalizes_url_and_sanitizes_text(api_client: TestClient) -> None:
    body = _save(
        api_client,
        {
            **REPO_PAYLOAD,
            "github_url": "https://github.com/tiangolo/fastapi/",
            "title": "  tiangolo/\x00fastapi\n ",
            "description": "  line one\nline two\x07  ",
            "language": "   ",
        },
    )

    assert body["github_url"] == "https://github.com/tiangolo/fastapi"
    assert body["title"] == "tiangolo/ fastapi"
    assert body["description"] == "line one\nline two"
    assert body["language"] is None


def test_save_deduplicates_labels(api_client: TestClient) -> None:
    body = _save(api_client, {**ISSUE_PAYLOAD, "labels": ["bug", " bug ", "help wanted"]})
    assert body["labels"] == ["bug", "help wanted"]


# --- Duplicates -----------------------------------------------------------------------


def test_duplicate_save_returns_409_with_existing_id(api_client: TestClient) -> None:
    first = _save(api_client, REPO_PAYLOAD)

    response = api_client.post(BASE, json={**REPO_PAYLOAD, "title": "renamed"})

    assert response.status_code == 409
    assert response.json() == {
        "detail": "This GitHub object is already saved.",
        "existing_id": first["id"],
    }
    assert response.headers["Location"] == f"{BASE}/{first['id']}"
    listing = api_client.get(BASE).json()
    assert listing["total_count"] == 1
    assert listing["items"][0]["title"] == "tiangolo/fastapi"


def test_same_github_id_for_different_types_is_not_a_duplicate(api_client: TestClient) -> None:
    _save(api_client, REPO_PAYLOAD)
    _save(api_client, {**ISSUE_PAYLOAD, "github_id": REPO_PAYLOAD["github_id"]})

    assert api_client.get(BASE).json()["total_count"] == 2


def test_can_save_again_after_delete(api_client: TestClient) -> None:
    first = _save(api_client, REPO_PAYLOAD)
    assert api_client.delete(f"{BASE}/{first['id']}").status_code == 204

    second = _save(api_client, REPO_PAYLOAD)
    assert second["id"] != first["id"]


# --- List -----------------------------------------------------------------------------


def test_list_empty(api_client: TestClient) -> None:
    response = api_client.get(BASE)

    assert response.status_code == 200
    assert response.json() == {"total_count": 0, "page": 1, "per_page": 20, "items": []}


def test_list_returns_newest_first_and_filters_by_type(api_client: TestClient) -> None:
    repo = _save(api_client, REPO_PAYLOAD)
    issue = _save(api_client, ISSUE_PAYLOAD)

    everything = api_client.get(BASE).json()
    assert [item["id"] for item in everything["items"]] == [issue["id"], repo["id"]]

    issues_only = api_client.get(BASE, params={"type": "issue"}).json()
    assert issues_only["total_count"] == 1
    assert [item["id"] for item in issues_only["items"]] == [issue["id"]]

    repos_only = api_client.get(BASE, params={"type": "repository"}).json()
    assert [item["id"] for item in repos_only["items"]] == [repo["id"]]


def test_list_paginates(api_client: TestClient) -> None:
    saved_ids = [
        _save(
            api_client,
            {
                **REPO_PAYLOAD,
                "github_id": 1000 + index,
                "github_url": f"https://github.com/example/repo-{index}",
                "title": f"example/repo-{index}",
            },
        )["id"]
        for index in range(5)
    ]

    page_one = api_client.get(BASE, params={"per_page": 2, "page": 1}).json()
    page_three = api_client.get(BASE, params={"per_page": 2, "page": 3}).json()
    beyond = api_client.get(BASE, params={"per_page": 2, "page": 4}).json()

    assert page_one["total_count"] == 5
    assert page_one["per_page"] == 2
    assert len(page_one["items"]) == 2
    assert len(page_three["items"]) == 1
    assert beyond["items"] == []
    returned = [item["id"] for item in page_one["items"]] + [
        item["id"] for item in page_three["items"]
    ]
    assert set(returned) <= set(saved_ids)


@pytest.mark.parametrize(
    "params",
    [
        {"type": "pull_request"},
        {"page": 0},
        {"page": 1001},
        {"per_page": 0},
        {"per_page": 101},
    ],
)
def test_list_rejects_invalid_parameters(api_client: TestClient, params: dict[str, Any]) -> None:
    assert api_client.get(BASE, params=params).status_code == 422


# --- Retrieve / delete ----------------------------------------------------------------


def test_get_by_id(api_client: TestClient) -> None:
    saved = _save(api_client, ISSUE_PAYLOAD)

    response = api_client.get(f"{BASE}/{saved['id']}")

    assert response.status_code == 200
    assert response.json() == saved


def test_get_missing_returns_404(api_client: TestClient) -> None:
    response = api_client.get(f"{BASE}/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Saved opportunity not found."}


@pytest.mark.parametrize("method", ["get", "delete"])
def test_malformed_id_returns_422(api_client: TestClient, method: str) -> None:
    response = getattr(api_client, method)(f"{BASE}/not-a-uuid")
    assert response.status_code == 422


def test_delete_removes_record(api_client: TestClient) -> None:
    saved = _save(api_client, REPO_PAYLOAD)

    response = api_client.delete(f"{BASE}/{saved['id']}")

    assert response.status_code == 204
    assert response.content == b""
    assert api_client.get(f"{BASE}/{saved['id']}").status_code == 404
    assert api_client.get(BASE).json()["total_count"] == 0


def test_delete_missing_returns_404(api_client: TestClient) -> None:
    response = api_client.delete(f"{BASE}/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Saved opportunity not found."}


# --- Validation -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"opportunity_type": "pull_request"}, id="unknown-type"),
        pytest.param({"github_id": 0}, id="zero-id"),
        pytest.param({"github_id": -1}, id="negative-id"),
        pytest.param({"github_id": "abc"}, id="non-numeric-id"),
        pytest.param({"github_url": "http://github.com/tiangolo/fastapi"}, id="http"),
        pytest.param({"github_url": "https://gitlab.com/tiangolo/fastapi"}, id="other-host"),
        pytest.param({"github_url": "https://github.com.evil.io/a/b"}, id="lookalike-host"),
        pytest.param({"github_url": "https://github.com/tiangolo"}, id="owner-only"),
        pytest.param({"github_url": "https://github.com/a/b?x=1"}, id="query-string"),
        pytest.param({"github_url": "https://github.com/a/.."}, id="dot-dot-repo"),
        pytest.param({"github_url": "https://github.com/a/b/issues/1"}, id="issue-url-for-repo"),
        pytest.param({"title": ""}, id="empty-title"),
        pytest.param({"title": "   \n\t "}, id="blank-title"),
        pytest.param({"title": "x" * 501}, id="long-title"),
        pytest.param({"description": "x" * 2001}, id="long-description"),
        pytest.param({"labels": ["x"] * 51}, id="too-many-labels"),
        pytest.param({"labels": [""]}, id="empty-label"),
        pytest.param({"state": "open"}, id="state-on-repository"),
        pytest.param({"unexpected": True}, id="unknown-field"),
    ],
)
def test_save_repository_rejects_invalid_payload(
    api_client: TestClient, overrides: dict[str, Any]
) -> None:
    response = api_client.post(BASE, json={**REPO_PAYLOAD, **overrides})

    assert response.status_code == 422, response.text
    assert api_client.get(BASE).json()["total_count"] == 0


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"github_url": "https://github.com/example/repo"}, id="repo-url"),
        pytest.param({"github_url": "https://github.com/example/repo/pull/12"}, id="pull-url"),
        pytest.param({"github_url": "https://github.com/example/repo/issues/0"}, id="issue-zero"),
        pytest.param(
            {"github_url": "https://github.com/example/repo/issues/99999999999"},
            id="issue-number-overflow",
        ),
        pytest.param({"state": "merged"}, id="unknown-state"),
    ],
)
def test_save_issue_rejects_invalid_payload(
    api_client: TestClient, overrides: dict[str, Any]
) -> None:
    response = api_client.post(BASE, json={**ISSUE_PAYLOAD, **overrides})
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("missing", ["opportunity_type", "github_id", "github_url", "title"])
def test_save_requires_core_fields(api_client: TestClient, missing: str) -> None:
    payload = {key: value for key, value in REPO_PAYLOAD.items() if key != missing}
    assert api_client.post(BASE, json=payload).status_code == 422


def test_save_rejects_non_json_body(api_client: TestClient) -> None:
    response = api_client.post(
        BASE,
        content="not json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


# --- Availability ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", BASE, None),
        ("post", BASE, REPO_PAYLOAD),
        ("get", f"{BASE}/{uuid.uuid4()}", None),
        ("delete", f"{BASE}/{uuid.uuid4()}", None),
    ],
)
def test_endpoints_return_503_when_database_not_configured(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    previous = getattr(app.state, "session_factory", None)
    app.state.session_factory = None
    try:
        client = TestClient(app)
        kwargs = {"json": body} if body is not None else {}
        response = getattr(client, method)(path, **kwargs)
    finally:
        app.state.session_factory = previous

    assert response.status_code == 503
    assert response.json() == {"detail": DATABASE_NOT_CONFIGURED_DETAIL}


def test_database_failure_returns_generic_503(tmp_path, caplog) -> None:  # type: ignore[no-untyped-def]
    # An un-migrated database makes every query fail with an OperationalError.
    secret_path = (tmp_path / "secret-name.db").as_posix()
    engine = create_db_engine(f"sqlite:///{secret_path}")
    factory: sessionmaker[Session] = create_session_factory(engine)
    previous = getattr(app.state, "session_factory", None)
    app.state.session_factory = factory
    try:
        response = TestClient(app).get(BASE)
    finally:
        app.state.session_factory = previous
        engine.dispose()

    assert response.status_code == 503
    assert response.json() == {"detail": DATABASE_UNAVAILABLE_DETAIL}
    assert "secret-name" not in caplog.text
    assert "OperationalError" in caplog.text


def test_cors_preflight_allows_post_and_delete_from_frontend(client: TestClient) -> None:
    for method in ("POST", "DELETE"):
        response = client.options(
            BASE,
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert response.status_code == 200
        assert method in response.headers["access-control-allow-methods"]
