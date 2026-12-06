"""GitHub sign-in, sessions, CSRF and per-user saved opportunities.

GitHub's OAuth and REST endpoints are mocked; no test reaches github.com.
"""

import base64
import hashlib
import json
import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import auth as auth_core
from app.config import AuthSettings, Settings, load_auth_settings
from app.crypto import DecryptionError, EncryptionConfigError, TokenCipher
from app.main import AuthConfigError, create_app
from app.models import GitHubCredential, SavedOpportunity, User, UserSession
from app.routes.auth import get_oauth_http_client

KEY = Fernet.generate_key().decode()
FRONTEND = "http://localhost:3000"
OAUTH = "https://github.test"
API = "https://api.github.test"
CSRF = {auth_core.CSRF_HEADER: auth_core.CSRF_HEADER_VALUE}
BASE = "/api/v1/opportunities"
REPO = {
    "opportunity_type": "repository",
    "github_id": 101,
    "github_url": "https://github.com/tiangolo/fastapi",
    "title": "tiangolo/fastapi",
}


def make_settings(*, required: bool = False, configured: bool = True, **auth: Any) -> Settings:
    auth_settings = AuthSettings(
        client_id="client-id",
        client_secret="client-secret-value",
        redirect_uri="http://testserver/api/v1/auth/github/callback",
        frontend_url=FRONTEND,
        token_encryption_keys=(KEY,),
        oauth_url=OAUTH,
        cookie_secure=False,  # TestClient talks plain http
        cookie_samesite="lax",  # Keep test cookies compatible with the HTTP test host.
        auth_required=required,
    )
    if not configured:
        auth_settings = replace(auth_settings, client_id=None)
    return Settings(
        cors_origins=[FRONTEND],
        github_api_url=API,
        github_token=None,
        github_timeout_seconds=5.0,
        auth=replace(auth_settings, **auth),
    )


@dataclass
class FakeGitHubOAuth:
    users: dict[str, dict[str, Any]] = field(default_factory=dict)
    token_response: Callable[[httpx.Request], httpx.Response] | None = None
    user_response: Callable[[httpx.Request], httpx.Response] | None = None
    requests: list[httpx.Request] = field(default_factory=list)
    requested_scope: str = "read:user"
    next_login: dict[str, Any] = field(
        default_factory=lambda: {"id": 1, "login": "octocat", "avatar_url": "https://a/1.png"}
    )

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/login/oauth/access_token":
            if self.token_response:
                return self.token_response(request)
            code = parse_qs(request.content.decode())["code"][0]
            token = f"ghu_token_for_{code}"
            self.users[token] = dict(self.next_login)
            return httpx.Response(
                200,
                json={
                    "access_token": token,
                    "expires_in": 28800,
                    "refresh_token": f"ghr_refresh_for_{code}",
                    "refresh_token_expires_in": 15811200,
                    "token_type": "bearer",
                    "scope": self.requested_scope,
                },
            )
        if request.url.path == "/user":
            if self.user_response:
                return self.user_response(request)
            token = request.headers["Authorization"].removeprefix("Bearer ")
            return httpx.Response(200, json=self.users[token])
        return httpx.Response(404)

    def token_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path == "/login/oauth/access_token"]


@pytest.fixture
def github() -> FakeGitHubOAuth:
    return FakeGitHubOAuth()


@pytest.fixture
def build_client(
    session_factory: sessionmaker[Session], github: FakeGitHubOAuth
) -> Iterator[Callable[..., TestClient]]:
    def build(**settings_kwargs: Any) -> TestClient:
        application = create_app()
        application.state.settings = make_settings(**settings_kwargs)
        application.state.session_factory = session_factory
        application.dependency_overrides[get_oauth_http_client] = lambda: httpx.Client(
            transport=httpx.MockTransport(github.handle)
        )
        return TestClient(application)

    yield build


@pytest.fixture
def client(build_client: Callable[..., TestClient]) -> TestClient:
    return build_client()


@pytest.fixture
def strict_client(build_client: Callable[..., TestClient]) -> TestClient:
    return build_client(required=True)


def start_login(
    client: TestClient,
    github: FakeGitHubOAuth | None = None,
    *,
    write_access: bool = False,
) -> tuple[httpx.Response, dict[str, str]]:
    response = client.get(
        "/api/v1/auth/github/login",
        params={"write_access": "true"} if write_access else None,
        follow_redirects=False,
    )
    assert response.status_code == 302
    query = {k: v[0] for k, v in parse_qs(urlparse(response.headers["location"]).query).items()}
    if github is not None:
        github.requested_scope = query["scope"]
    return response, query


def sign_in(
    client: TestClient,
    github: FakeGitHubOAuth,
    *,
    user_id: int = 1,
    login: str = "octocat",
    write_access: bool = False,
) -> httpx.Response:
    github.next_login = {"id": user_id, "login": login, "avatar_url": f"https://a/{user_id}.png"}
    _, query = start_login(client, github, write_access=write_access)
    response = client.get(
        "/api/v1/auth/github/callback",
        params={"code": f"code-{user_id}-{time.monotonic_ns()}", "state": query["state"]},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == f"{FRONTEND}/dashboard"
    return response


def count(session_factory: sessionmaker[Session], model: type) -> int:
    with session_factory() as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


# --- Configuration --------------------------------------------------------------------


def test_auth_config_reports_state(build_client: Callable[..., TestClient]) -> None:
    assert build_client().get("/api/v1/auth/config").json() == {"enabled": True, "required": False}
    assert build_client(required=True).get("/api/v1/auth/config").json() == {
        "enabled": True,
        "required": True,
    }
    assert build_client(configured=False).get("/api/v1/auth/config").json() == {
        "enabled": False,
        "required": False,
    }


def test_default_session_cookie_supports_cross_origin_frontend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SESSION_COOKIE_SAMESITE", raising=False)
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)

    settings = load_auth_settings()

    assert settings.cookie_samesite == "none"
    assert settings.cookie_secure is True


def test_insecure_local_session_cookie_defaults_to_lax(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SESSION_COOKIE_SAMESITE", raising=False)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")

    assert load_auth_settings().cookie_samesite == "lax"


def test_load_auth_settings_parses_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_CLIENT_ID", " id ")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "secret")
    monkeypatch.setenv("GITHUB_OAUTH_REDIRECT_URI", "https://app/api/v1/auth/github/callback")
    monkeypatch.setenv("FRONTEND_URL", "https://app.example/")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", f"{KEY}, {KEY}")
    monkeypatch.setenv("SESSION_TTL_SECONDS", "5")
    monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "bogus")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    monkeypatch.setenv("AUTH_REQUIRED", "true")

    settings = load_auth_settings()

    assert settings.configured
    assert settings.client_id == "id"
    assert settings.frontend_url == "https://app.example"
    assert settings.token_encryption_keys == (KEY, KEY)
    assert settings.session_ttl_seconds == 300  # clamped to the minimum
    assert settings.cookie_samesite == "lax"
    assert settings.cookie_secure is False
    assert settings.auth_required is True
    assert "secret" not in repr(settings)
    assert KEY not in repr(settings)


def test_auth_required_without_configuration_fails_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    for name in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "TOKEN_ENCRYPTION_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(AuthConfigError), TestClient(create_app()):
        pass


def test_malformed_encryption_key_fails_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_CLIENT_ID", "id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "secret")
    monkeypatch.setenv("GITHUB_OAUTH_REDIRECT_URI", "https://app/cb")
    monkeypatch.setenv("FRONTEND_URL", "https://app")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", "not-a-fernet-key-value")
    with pytest.raises(EncryptionConfigError) as excinfo, TestClient(create_app()):
        pass
    assert "not-a-fernet-key-value" not in str(excinfo.value)


def test_token_cipher_supports_key_rotation() -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    ciphertext = TokenCipher((old,)).encrypt("ghu_secret")

    rotated = TokenCipher((new, old))
    assert rotated.decrypt(ciphertext) == "ghu_secret"
    with pytest.raises(DecryptionError):
        TokenCipher((new,)).decrypt(ciphertext)
    with pytest.raises(DecryptionError):
        rotated.decrypt(ciphertext[:-4] + "AAAA")


# --- Login ----------------------------------------------------------------------------


def test_login_redirects_to_github_with_state_and_pkce(client: TestClient) -> None:
    response, query = start_login(client)

    location = urlparse(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == (
        f"{OAUTH}/login/oauth/authorize"
    )
    assert query["client_id"] == "client-id"
    assert query["redirect_uri"] == "http://testserver/api/v1/auth/github/callback"
    assert query["code_challenge_method"] == "S256"
    assert query["scope"] == "read:user"
    assert len(query["state"]) >= 40
    assert response.headers["cache-control"] == "no-store"

    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{auth_core.OAUTH_COOKIE}=")
    assert "HttpOnly" in cookie
    assert "Path=/api/v1/auth/github" in cookie
    assert "SameSite=lax" in cookie
    assert "Max-Age=600" in cookie

    raw_cookie = client.cookies[auth_core.OAUTH_COOKIE].strip('"')
    pending = json.loads(TokenCipher((KEY,)).decrypt(raw_cookie))
    assert pending["s"] == query["state"]
    expected_challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(pending["v"].encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    assert query["code_challenge"] == expected_challenge


def test_login_can_request_public_repo_only_for_write_access(
    client: TestClient,
    github: FakeGitHubOAuth,
) -> None:
    _, query = start_login(client, github, write_access=True)
    assert query["scope"] == "read:user public_repo"

    sign_in(client, github, user_id=77, login="writer", write_access=True)
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 200
    assert response.json()["github_write_authorized"] is True


def test_login_when_not_configured_returns_503(build_client: Callable[..., TestClient]) -> None:
    response = build_client(configured=False).get(
        "/api/v1/auth/github/login", follow_redirects=False
    )
    assert response.status_code == 503
    assert response.json() == {"detail": "GitHub sign-in is not configured on this server."}


# --- Callback -------------------------------------------------------------------------


def test_successful_sign_in_creates_user_session_and_encrypted_tokens(
    client: TestClient,
    github: FakeGitHubOAuth,
    session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    response = sign_in(client, github)

    session_cookie = response.cookies[auth_core.SESSION_COOKIE]
    set_cookies = response.headers.get_list("set-cookie")
    session_header = next(c for c in set_cookies if c.startswith(f"{auth_core.SESSION_COOKIE}="))
    assert "HttpOnly" in session_header
    assert "SameSite=lax" in session_header
    assert "Path=/" in session_header
    assert any(c.startswith(f"{auth_core.OAUTH_COOKIE}=") and "Max-Age=0" in c for c in set_cookies)

    exchange = github.token_requests()[-1]
    form = {k: v[0] for k, v in parse_qs(exchange.content.decode()).items()}
    assert form["client_secret"] == "client-secret-value"
    assert form["redirect_uri"] == "http://testserver/api/v1/auth/github/callback"
    assert len(form["code_verifier"]) >= 43

    with session_factory() as session:
        user = session.scalars(select(User)).one()
        assert (user.github_user_id, user.github_login) == (1, "octocat")
        credential = session.get(GitHubCredential, user.id)
        assert credential is not None
        assert "ghu_token_for_" not in credential.access_token_encrypted
        cipher = TokenCipher((KEY,))
        assert cipher.decrypt(credential.access_token_encrypted).startswith("ghu_token_for_")
        assert cipher.decrypt(credential.refresh_token_encrypted or "").startswith("ghr_")
        assert credential.access_token_expires_at is not None
        stored = session.scalars(select(UserSession)).one()
        assert stored.token_hash == auth_core.hash_token(session_cookie)
        assert stored.token_hash != session_cookie

    assert "ghu_token_for_" not in caplog.text
    assert "ghr_refresh_for_" not in caplog.text
    assert "client-secret-value" not in caplog.text
    assert session_cookie not in caplog.text


def test_me_returns_signed_in_user(client: TestClient, github: FakeGitHubOAuth) -> None:
    sign_in(client, github, user_id=42, login="hubot")

    response = client.get("/api/v1/auth/me")

    assert response.status_code == 200
    body = response.json()
    assert body["github_login"] == "hubot"
    assert body["avatar_url"] == "https://a/42.png"
    assert set(body) == {
        "id",
        "github_login",
        "avatar_url",
        "access_status",
        "is_admin",
        "github_write_authorized",
    }
    assert body["github_write_authorized"] is False
    assert response.headers["cache-control"] == "no-store"


def test_me_without_session_returns_401(client: TestClient) -> None:
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required."}


def test_session_without_cookie_is_200_with_null_user(client: TestClient) -> None:
    response = client.get("/api/v1/auth/session")
    assert response.status_code == 200
    assert response.json() == {"authenticated": False, "user": None}
    assert response.headers["cache-control"] == "no-store"


def test_session_returns_signed_in_user(client: TestClient, github: FakeGitHubOAuth) -> None:
    sign_in(client, github, user_id=43, login="monalisa")
    body = client.get("/api/v1/auth/session").json()
    assert body["authenticated"] is True
    assert body["user"]["github_login"] == "monalisa"
    assert body["user"] == client.get("/api/v1/auth/me").json()


def test_session_is_reachable_when_auth_is_required(strict_client: TestClient) -> None:
    response = strict_client.get("/api/v1/auth/session")
    assert response.status_code == 200
    assert response.json()["authenticated"] is False


@pytest.mark.parametrize("cookie", ["forged-token", "x" * 500, ""])
def test_unknown_or_malformed_session_cookie_is_rejected(client: TestClient, cookie: str) -> None:
    client.cookies.set(auth_core.SESSION_COOKIE, cookie)
    assert client.get("/api/v1/auth/me").status_code == 401


def test_callback_with_wrong_state_is_rejected(
    client: TestClient, github: FakeGitHubOAuth, session_factory: sessionmaker[Session]
) -> None:
    start_login(client)

    response = client.get(
        "/api/v1/auth/github/callback",
        params={"code": "c", "state": "attacker-state"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["location"] == f"{FRONTEND}/?auth_error=invalid_state"
    assert github.token_requests() == []
    assert count(session_factory, User) == 0
    assert auth_core.SESSION_COOKIE not in response.cookies


def test_callback_without_login_cookie_is_rejected(
    client: TestClient, github: FakeGitHubOAuth
) -> None:
    response = client.get(
        "/api/v1/auth/github/callback",
        params={"code": "c", "state": "s"},
        follow_redirects=False,
    )
    assert response.headers["location"] == f"{FRONTEND}/?auth_error=invalid_state"
    assert github.token_requests() == []


def test_callback_with_expired_login_cookie_is_rejected(
    client: TestClient, github: FakeGitHubOAuth, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, query = start_login(client)
    later = time.time() + auth_core.OAUTH_STATE_TTL_SECONDS + 5
    monkeypatch.setattr("app.crypto.time.time", lambda: later)

    response = client.get(
        "/api/v1/auth/github/callback",
        params={"code": "c", "state": query["state"]},
        follow_redirects=False,
    )
    assert response.headers["location"] == f"{FRONTEND}/?auth_error=invalid_state"
    assert github.token_requests() == []


def test_callback_with_tampered_login_cookie_is_rejected(
    client: TestClient, github: FakeGitHubOAuth
) -> None:
    _, query = start_login(client)
    forged = TokenCipher((Fernet.generate_key().decode(),)).encrypt(
        json.dumps({"s": query["state"], "v": "attacker"})
    )
    # Overwrite the real cookie on its own domain/path. httpx2 (Starlette's TestClient
    # backend once installed) keeps a domain-less cookie as a separate entry and would
    # still send the genuine one first, so the forged value must replace it exactly.
    [real] = [c for c in client.cookies.jar if c.name == auth_core.OAUTH_COOKIE]
    client.cookies.set(auth_core.OAUTH_COOKIE, forged, domain=real.domain, path=real.path)
    assert [c.value for c in client.cookies.jar if c.name == auth_core.OAUTH_COOKIE] == [forged]

    response = client.get(
        "/api/v1/auth/github/callback",
        params={"code": "c", "state": query["state"]},
        follow_redirects=False,
    )
    assert response.headers["location"] == f"{FRONTEND}/?auth_error=invalid_state"


@pytest.mark.parametrize(
    ("error", "expected"),
    [("access_denied", "access_denied"), ("redirect_uri_mismatch", "authorization_failed")],
)
def test_callback_reports_github_errors(
    client: TestClient, github: FakeGitHubOAuth, error: str, expected: str
) -> None:
    _, query = start_login(client)
    response = client.get(
        "/api/v1/auth/github/callback",
        params={"error": error, "state": query["state"]},
        follow_redirects=False,
    )
    assert response.headers["location"] == f"{FRONTEND}/?auth_error={expected}"
    assert github.token_requests() == []


@pytest.mark.parametrize(
    ("token_response", "user_response", "expected"),
    [
        (
            lambda r: httpx.Response(200, json={"error": "bad_verification_code"}),
            None,
            "exchange_failed",
        ),
        (lambda r: httpx.Response(500, text="oops"), None, "exchange_failed"),
        (lambda r: httpx.Response(200, json={"token_type": "bearer"}), None, "exchange_failed"),
        (
            lambda r: (_ for _ in ()).throw(httpx.ConnectError("down", request=r)),
            None,
            "github_unavailable",
        ),
        (
            None,
            lambda r: httpx.Response(401, json={"message": "Bad credentials"}),
            "identity_failed",
        ),
        (None, lambda r: httpx.Response(200, json={"login": "no-id"}), "identity_failed"),
    ],
)
def test_callback_upstream_failures_redirect_with_error_and_store_nothing(
    client: TestClient,
    github: FakeGitHubOAuth,
    session_factory: sessionmaker[Session],
    token_response: Any,
    user_response: Any,
    expected: str,
) -> None:
    github.token_response = token_response
    github.user_response = user_response
    _, query = start_login(client)

    response = client.get(
        "/api/v1/auth/github/callback",
        params={"code": "c", "state": query["state"]},
        follow_redirects=False,
    )

    assert response.headers["location"] == f"{FRONTEND}/?auth_error={expected}"
    assert count(session_factory, User) == 0
    assert count(session_factory, UserSession) == 0


def test_repeat_sign_in_updates_profile_and_rotates_session(
    client: TestClient, github: FakeGitHubOAuth, session_factory: sessionmaker[Session]
) -> None:
    first = sign_in(client, github, user_id=7, login="old-name").cookies[auth_core.SESSION_COOKIE]
    second = sign_in(client, github, user_id=7, login="new-name").cookies[auth_core.SESSION_COOKIE]

    assert first != second
    with session_factory() as session:
        user = session.scalars(select(User)).one()
        assert user.github_login == "new-name"
        hashes = set(session.scalars(select(UserSession.token_hash)))
    assert hashes == {auth_core.hash_token(second)}  # the fixated/old session is revoked


# --- Sessions and logout --------------------------------------------------------------


def test_expired_session_is_rejected_and_removed(
    client: TestClient, github: FakeGitHubOAuth, session_factory: sessionmaker[Session]
) -> None:
    sign_in(client, github)
    with session_factory() as session:
        row = session.scalars(select(UserSession)).one()
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()

    assert client.get("/api/v1/auth/me").status_code == 401
    assert count(session_factory, UserSession) == 0


def test_purge_expired_sessions(
    build_client: Callable[..., TestClient],
    github: FakeGitHubOAuth,
    session_factory: sessionmaker[Session],
) -> None:
    sign_in(build_client(), github, user_id=1)
    sign_in(build_client(), github, user_id=2)
    with session_factory() as session:
        rows = list(session.scalars(select(UserSession)))
        rows[0].expires_at = datetime.now(UTC) - timedelta(days=1)
        session.commit()
        assert auth_core.purge_expired_sessions(session) == 1
    assert count(session_factory, UserSession) == 1


def test_logout_requires_csrf_header_then_revokes_session(
    client: TestClient, github: FakeGitHubOAuth, session_factory: sessionmaker[Session]
) -> None:
    sign_in(client, github)

    blocked = client.post("/api/v1/auth/logout")
    assert blocked.status_code == 403
    assert client.get("/api/v1/auth/me").status_code == 200

    response = client.post("/api/v1/auth/logout", headers=CSRF)
    assert response.status_code == 204
    assert any(
        c.startswith(f"{auth_core.SESSION_COOKIE}=") and "Max-Age=0" in c
        for c in response.headers.get_list("set-cookie")
    )
    assert count(session_factory, UserSession) == 0
    assert client.get("/api/v1/auth/me").status_code == 401


def test_logout_without_session_is_idempotent(client: TestClient) -> None:
    assert client.post("/api/v1/auth/logout").status_code == 204


def test_secure_cookie_attributes_in_production_settings(
    build_client: Callable[..., TestClient], github: FakeGitHubOAuth
) -> None:
    secure_client = build_client(cookie_secure=True)
    response, _ = start_login(secure_client)
    assert "Secure" in response.headers["set-cookie"]


# --- Per-user saved opportunities (AUTH_REQUIRED=true) ---------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", BASE, None),
        ("post", BASE, REPO),
        ("get", f"{BASE}/00000000-0000-0000-0000-000000000000", None),
        ("delete", f"{BASE}/00000000-0000-0000-0000-000000000000", None),
    ],
)
def test_opportunities_require_sign_in_when_enforced(
    strict_client: TestClient, method: str, path: str, body: dict[str, Any] | None
) -> None:
    kwargs: dict[str, Any] = {"headers": CSRF}
    if body is not None:
        kwargs["json"] = body
    response = getattr(strict_client, method)(path, **kwargs)
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required."}


def test_users_only_see_and_modify_their_own_opportunities(
    build_client: Callable[..., TestClient], github: FakeGitHubOAuth
) -> None:
    alice, bob = build_client(required=True), build_client(required=True)
    sign_in(alice, github, user_id=1, login="alice")
    sign_in(bob, github, user_id=2, login="bob")

    alice_item = alice.post(BASE, json=REPO, headers=CSRF)
    assert alice_item.status_code == 201
    alice_id = alice_item.json()["id"]

    assert bob.get(BASE).json()["total_count"] == 0
    assert bob.get(f"{BASE}/{alice_id}").status_code == 404
    assert bob.delete(f"{BASE}/{alice_id}", headers=CSRF).status_code == 404
    assert alice.get(f"{BASE}/{alice_id}").status_code == 200

    # Each user may save the same GitHub object once.
    assert bob.post(BASE, json=REPO, headers=CSRF).status_code == 201
    duplicate = alice.post(BASE, json=REPO, headers=CSRF)
    assert duplicate.status_code == 409
    assert duplicate.json()["existing_id"] == alice_id

    assert alice.get(BASE).json()["total_count"] == 1
    assert bob.get(BASE).json()["total_count"] == 1
    assert alice.delete(f"{BASE}/{alice_id}", headers=CSRF).status_code == 204
    assert bob.get(BASE).json()["total_count"] == 1


def test_shared_legacy_records_are_hidden_once_sign_in_is_required(
    build_client: Callable[..., TestClient],
    github: FakeGitHubOAuth,
    session_factory: sessionmaker[Session],
) -> None:
    legacy = build_client(required=False)
    assert legacy.post(BASE, json=REPO).status_code == 201

    strict = build_client(required=True)
    sign_in(strict, github)
    assert strict.get(BASE).json()["total_count"] == 0
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(SavedOpportunity)) == 1


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 403),
        ({auth_core.CSRF_HEADER: "wrong"}, 403),
        ({**CSRF, "Origin": "https://evil.example"}, 403),
        ({**CSRF, "Origin": FRONTEND}, 201),
        (CSRF, 201),
    ],
)
def test_state_changing_requests_require_csrf_protection(
    strict_client: TestClient, github: FakeGitHubOAuth, headers: dict[str, str], status: int
) -> None:
    sign_in(strict_client, github)
    response = strict_client.post(BASE, json=REPO, headers=headers)
    assert response.status_code == status


def test_reads_do_not_require_csrf_header(
    strict_client: TestClient, github: FakeGitHubOAuth
) -> None:
    sign_in(strict_client, github)
    assert strict_client.get(BASE).status_code == 200


def test_legacy_mode_is_unchanged_when_not_enforced(client: TestClient) -> None:
    assert client.post(BASE, json=REPO).status_code == 201
    assert client.get(BASE).json()["total_count"] == 1


def test_frontend_url_is_added_to_cors_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    application = create_app()
    application.state.settings = replace(
        make_settings(),
        cors_origins=["http://localhost:3000"],
    )
    with TestClient(application) as client:
        response = client.options(
            BASE,
            headers={
                "Origin": FRONTEND,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "content-type",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == FRONTEND
    assert response.headers["access-control-allow-credentials"] == "true"


def test_cors_allows_credentials_for_listed_origins(client: TestClient) -> None:
    response = client.options(
        BASE,
        headers={
            "Origin": FRONTEND,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-requested-with",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-credentials"] == "true"
    assert response.headers["access-control-allow-origin"] == FRONTEND


def test_cors_preflight_reaches_cors_middleware_before_portal_auth(
    strict_client: TestClient,
) -> None:
    # Browsers omit cookies from preflight requests. CORS must validate and answer
    # the preflight before the portal's session guard sees the actual PUT request.
    preflight = strict_client.options(
        "/api/v1/ai/providers/openrouter",
        headers={
            "Origin": FRONTEND,
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "content-type,x-requested-with",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == FRONTEND
    assert preflight.headers["access-control-allow-credentials"] == "true"
    assert "PUT" in preflight.headers["access-control-allow-methods"]

    # The preflight exception must not weaken authentication on the real request.
    unauthenticated = strict_client.put(
        "/api/v1/ai/providers/openrouter",
        json={"provider": "openrouter", "api_key": "not-used"},
        headers={**CSRF, "Origin": FRONTEND},
    )
    assert unauthenticated.status_code == 401


def test_cors_never_allows_credentials_with_wildcard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "*")
    response = TestClient(create_app()).options(
        BASE,
        headers={"Origin": "https://anything.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-credentials" not in response.headers


def test_samesite_none_without_secure_fails_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "none")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    with pytest.raises(AuthConfigError, match="SAMESITE=none"), TestClient(create_app()):
        pass


def test_frontend_redirect_with_root_frontend_url_never_emits_protocol_relative_path(
    build_client: Callable[..., TestClient],
) -> None:
    client = build_client(frontend_url="/")
    _, query = start_login(client)
    res = client.get(
        "/api/v1/auth/github/callback",
        params={"error": "access_denied", "state": query["state"]},
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert res.headers["location"] == "/?auth_error=access_denied"

    trailing = build_client(frontend_url="http://localhost:3000/")
    _, tquery = start_login(trailing)
    tres = trailing.get(
        "/api/v1/auth/github/callback",
        params={"error": "access_denied", "state": tquery["state"]},
        follow_redirects=False,
    )
    assert tres.status_code == 302
    assert tres.headers["location"] == "http://localhost:3000/?auth_error=access_denied"


def test_new_account_waits_for_owner_approval(
    build_client: Callable[..., TestClient], github: FakeGitHubOAuth
) -> None:
    client = build_client(required=True, require_user_approval=True)
    sign_in(client, github, user_id=902, login="awaiting-owner")
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["access_status"] == "pending"
    assert me.json()["is_admin"] is False
    blocked = client.get("/api/v1/github/connected/account")
    assert blocked.status_code == 403
    assert "approval" in blocked.json()["detail"].lower()
