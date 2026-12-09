from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import user_github_client
from app.github_client import GitHubClient
from app.github_pr_service import GitHubWriteAuthError, resolve_user_write_token
from app.models import User
from app.routes.github import get_github_client


class FakeSession:
    def __init__(self, users: dict[uuid.UUID, User]) -> None:
        self.users = users

    def get(self, model, user_id):
        return self.users.get(user_id)


def make_request() -> SimpleNamespace:
    settings = SimpleNamespace(
        github_api_url="https://api.github.com",
        github_timeout_seconds=12.0,
        auth=SimpleNamespace(configured=True),
    )
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=settings,
                http_client=None,
            )
        )
    )


def test_github_client_uses_each_callers_own_oauth_token(monkeypatch: pytest.MonkeyPatch) -> None:
    alice_id, admin_id = uuid.uuid4(), uuid.uuid4()
    alice = User(id=alice_id, github_user_id=101, github_login="alice", is_admin=False)
    admin = User(id=admin_id, github_user_id=202, github_login="aakashsiwach", is_admin=True)
    session = FakeSession({alice_id: alice, admin_id: admin})
    tokens = {alice_id: "alice-oauth-token", admin_id: "admin-oauth-token"}

    monkeypatch.setattr(
        user_github_client,
        "_access_token",
        lambda request, user, db: tokens[user.id],
    )

    alice_client = user_github_client.get_user_github_client(make_request(), session, alice_id)
    admin_client = user_github_client.get_user_github_client(make_request(), session, admin_id)

    assert alice_client._token == "alice-oauth-token"
    assert admin_client._token == "admin-oauth-token"
    assert alice_client._token != admin_client._token


def test_get_file_sha_does_not_decode_existing_binary_content(monkeypatch: pytest.MonkeyPatch) -> None:
    client = GitHubClient()

    async def fake_get_json(path: str, params: dict[str, str]) -> dict[str, str]:
        assert path.endswith("/contents/assets/bird/duck.png")
        assert params == {"ref": "feature"}
        # GitHub may omit content for binary/large files; metadata SHA is sufficient.
        return {"type": "file", "sha": "blob-sha", "encoding": "none"}

    monkeypatch.setattr(client, "_get_json", fake_get_json)
    assert (
        asyncio.run(
            client.get_file_sha("owner", "repo", "assets/bird/duck.png", ref="feature")
        )
        == "blob-sha"
    )


def test_missing_user_never_falls_back_to_a_server_token() -> None:
    with pytest.raises(HTTPException) as exc:
        user_github_client.get_user_github_client(make_request(), FakeSession({}), uuid.uuid4())

    assert exc.value.status_code == 401


def test_anonymous_owner_cannot_create_a_github_client() -> None:
    with pytest.raises(HTTPException) as exc:
        user_github_client.get_user_github_client(make_request(), FakeSession({}), None)

    assert exc.value.status_code == 401


def test_public_discovery_client_never_uses_global_github_token() -> None:
    client = get_github_client(make_request())

    assert client._token == ""


def test_write_token_resolution_never_falls_back_to_global_pat() -> None:
    settings = SimpleNamespace(github_token="server-wide-personal-access-token")

    with pytest.raises(GitHubWriteAuthError):
        resolve_user_write_token(
            FakeSession({}),
            owner_id=None,
            settings=settings,
            cipher=None,
        )


def test_generic_github_client_does_not_inherit_global_pat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.github_client.load_settings",
        lambda: SimpleNamespace(
            github_api_url="https://api.github.com",
            github_token="server-wide-personal-access-token",
            github_timeout_seconds=10.0,
        ),
    )

    assert GitHubClient()._token is None
