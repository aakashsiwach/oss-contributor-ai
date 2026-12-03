"""Regression tests for the 2026-12-03 security audit fixes.

- Rate-limit buckets cannot be chosen by the client (X-Forwarded-For, session cookie),
  and bucket storage stays bounded.
- Admin rights are keyed on the immutable GitHub user id, never the login.
- The connected-GitHub issue-creation write leaves a durable audit record.
"""

from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import Request

from app.config import RateLimitSettings, load_auth_settings, load_rate_limit_settings
from app.models import User, UserAuditEvent
from app.rate_limit import _client_key, _evict
from app.routes import connected_github
from tests.test_auth import CSRF, FakeGitHubOAuth, build_client, github, sign_in  # noqa: F401


def _request(headers: dict[str, str], peer: str = "10.0.0.5") -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
            "client": (peer, 1234),
        }
    )


# --- Rate limiter keying ----------------------------------------------------------------


def test_forwarded_for_is_ignored_without_trusted_proxies() -> None:
    assert _client_key(_request({"X-Forwarded-For": "1.2.3.4"})) == "ip:10.0.0.5"


def test_session_cookie_does_not_select_bucket() -> None:
    a = _client_key(_request({"Cookie": "oss_session=random-1"}))
    b = _client_key(_request({"Cookie": "oss_session=random-2"}))
    assert a == b == "ip:10.0.0.5"


def test_trusted_proxy_uses_rightmost_entry_not_client_supplied_first_hop() -> None:
    # Client spoofs "6.6.6.6"; the trusted proxy appends the real address it saw.
    req = _request({"X-Forwarded-For": "6.6.6.6, 203.0.113.9"})
    assert _client_key(req, trusted_proxy_hops=1) == "ip:203.0.113.9"
    req2 = _request({"X-Forwarded-For": "6.6.6.6, 203.0.113.9, 198.51.100.2"})
    assert _client_key(req2, trusted_proxy_hops=2) == "ip:203.0.113.9"


def test_trusted_proxy_falls_back_to_peer_on_missing_or_invalid_header() -> None:
    assert _client_key(_request({}), trusted_proxy_hops=1) == "ip:10.0.0.5"
    bad = _request({"X-Forwarded-For": "not-an-ip"})
    assert _client_key(bad, trusted_proxy_hops=1) == "ip:10.0.0.5"


def test_spoofed_forwarded_for_cannot_bypass_limit(
    build_client: Callable[..., TestClient],  # noqa: F811
) -> None:
    client = build_client()
    settings = client.app.state.settings  # type: ignore[attr-defined]
    client.app.state.settings = replace(  # type: ignore[attr-defined]
        settings,
        rate_limit=RateLimitSettings(read_per_minute=2, write_per_minute=2, heavy_per_minute=2),
    )
    statuses = []
    for i in range(4):
        client.cookies.set("oss_session", f"forged-{i}")
        statuses.append(
            client.get("/api/v1/auth/me", headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code
        )
    assert statuses[2:] == [429, 429]


def test_bucket_storage_is_bounded_and_evicts_least_recently_used() -> None:
    windows: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
    now = 1000.0
    for i in range(5):
        windows[(f"ip:{i}", "read")] = deque([now])
    _evict(windows, window_start=now - 60.0, max_keys=5)
    assert len(windows) == 4
    assert ("ip:0", "read") not in windows


def test_idle_buckets_are_dropped_first() -> None:
    windows: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
    windows[("ip:idle-1", "read")] = deque([10.0])
    windows[("ip:idle-2", "read")] = deque()
    windows[("ip:active", "read")] = deque([1000.0])
    _evict(windows, window_start=940.0, max_keys=3)
    assert list(windows) == [("ip:active", "read")]


def test_rate_limit_proxy_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RATE_LIMIT_TRUSTED_PROXY_HOPS", raising=False)
    assert load_rate_limit_settings().trusted_proxy_hops == 0
    monkeypatch.setenv("RATE_LIMIT_TRUSTED_PROXY_HOPS", "1")
    assert load_rate_limit_settings().trusted_proxy_hops == 1


# --- Admin identity ---------------------------------------------------------------------


def test_admin_ids_parsed_from_env_and_no_hardcoded_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ADMIN_GITHUB_USER_IDS", raising=False)
    assert load_auth_settings().admin_github_user_ids == frozenset()
    monkeypatch.setenv("ADMIN_GITHUB_USER_IDS", " 42, abc, -1, 7 ,")
    assert load_auth_settings().admin_github_user_ids == frozenset({42, 7})


def test_admin_granted_by_user_id(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
) -> None:
    client = build_client(
        required=True, require_user_approval=True, admin_github_user_ids=frozenset({4242})
    )
    sign_in(client, github, user_id=4242, login="renamed-owner")
    me = client.get("/api/v1/auth/me").json()
    assert me["is_admin"] is True
    assert me["access_status"] == "approved"


def test_reregistered_login_does_not_inherit_admin(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
) -> None:
    # The owner's old login is claimed by a different GitHub account (different id).
    client = build_client(
        required=True, require_user_approval=True, admin_github_user_ids=frozenset({4242})
    )
    sign_in(client, github, user_id=9999, login="aakashsiwach")
    me = client.get("/api/v1/auth/me").json()
    assert me["is_admin"] is False
    assert me["access_status"] == "pending"


def test_new_user_defaults_to_pending() -> None:
    column = User.__table__.c.access_status
    assert column.default.arg == "pending"
    assert column.server_default.arg == "pending"


# --- Issue-creation audit ---------------------------------------------------------------


def _signed_in(build: Callable[..., TestClient], gh: FakeGitHubOAuth) -> TestClient:
    client = build()
    sign_in(client, gh, user_id=77, login="writer")
    return client


def _audit_rows(session_factory: sessionmaker[Session]) -> list[UserAuditEvent]:
    with session_factory() as session:
        return list(session.scalars(select(UserAuditEvent)))


def test_issue_creation_is_audited_on_success(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _signed_in(build_client, github)
    seen: dict[str, Any] = {}

    def fake_request(request, token, method, path, *, params=None, body=None):  # type: ignore[no-untyped-def]
        # The audit row must already be durable when the external write happens.
        seen["rows_before_write"] = [r.outcome for r in _audit_rows(session_factory)]
        return {
            "number": 12,
            "title": body["title"],
            "html_url": "https://gh/i/12",
            "state": "open",
        }

    monkeypatch.setattr(connected_github, "_github_request", fake_request)
    res = client.post(
        "/api/v1/github/connected/repositories/acme/widgets/issues",
        json={"title": "Bug", "body": "secret-ish body text"},
        headers=CSRF,
    )
    assert res.status_code == 201
    assert seen["rows_before_write"] == ["requested"]
    [row] = _audit_rows(session_factory)
    assert row.action == "github.issue.create"
    assert row.outcome == "succeeded"
    assert row.target == "/repos/acme/widgets"
    assert row.details["issue_number"] == 12
    assert "secret-ish" not in str(row.details)


def test_issue_creation_failure_is_audited(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _signed_in(build_client, github)

    def denied(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise HTTPException(status_code=403, detail="GitHub denied this action.")

    monkeypatch.setattr(connected_github, "_github_request", denied)
    res = client.post(
        "/api/v1/github/connected/repositories/acme/widgets/issues",
        json={"title": "Bug"},
        headers=CSRF,
    )
    assert res.status_code == 403
    [row] = _audit_rows(session_factory)
    assert row.outcome == "failed"
    assert row.details["status_code"] == 403


# --- Portal access middleware must not block the event loop ------------------------------


def test_portal_access_lookup_runs_off_the_event_loop(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
    session_factory: sessionmaker[Session],
) -> None:
    import asyncio

    client = build_client(required=True, require_user_approval=True)
    sign_in(client, github, user_id=5150, login="pending-person")
    calls: list[bool] = []

    def tracking_factory() -> Session:
        try:
            asyncio.get_running_loop()
            calls.append(True)  # called on the event-loop thread: blocking
        except RuntimeError:
            calls.append(False)  # worker thread: fine
        return session_factory()

    client.app.state.session_factory = tracking_factory  # type: ignore[attr-defined]
    res = client.get("/api/v1/opportunities")
    assert res.status_code == 403
    assert "approval" in res.json()["detail"].lower()
    # First call is the middleware's portal check; it must not run on the loop.
    assert calls and calls[0] is False

    client.cookies.clear()
    assert client.get("/api/v1/opportunities").status_code == 401
