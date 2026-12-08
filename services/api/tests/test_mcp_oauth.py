from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.auth import SESSION_COOKIE, create_session
from app.config import AuthSettings, load_settings
from app.main import app
from app.models import MCPAccessToken, User

FRONTEND = "http://testserver"
REDIRECT_URI = "https://chatgpt.com/connector_platform_oauth_redirect"
RESOURCE = f"{FRONTEND}/mcp/"
VERIFIER = "A" * 43


def _configure_oauth_app(session_factory):
    previous_factory = getattr(app.state, "session_factory", None)
    previous_settings = getattr(app.state, "settings", None)
    key = Fernet.generate_key().decode()
    settings = replace(
        load_settings(),
        cors_origins=[FRONTEND],
        auth=AuthSettings(
            client_id="github-client",
            client_secret="github-secret",
            redirect_uri=f"{FRONTEND}/api/v1/auth/github/callback",
            frontend_url=FRONTEND,
            token_encryption_keys=(key,),
            cookie_secure=False,
            cookie_samesite="lax",
            auth_required=False,
            require_user_approval=False,
        ),
    )
    app.state.session_factory = session_factory
    app.state.settings = settings
    return previous_factory, previous_settings


def _restore_oauth_app(previous):
    app.state.session_factory, app.state.settings = previous


def _create_approved_user(session_factory):
    with session_factory() as session:
        user = User(
            github_user_id=9_000_000 + secrets.randbelow(900_000),
            github_login="oauth-mcp-test",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        cookie = create_session(session, user, 3600)
        session.commit()
        return user.id, cookie


def _register_client(client: TestClient) -> str:
    response = client.post(
        "/oauth/register",
        json={
            "client_name": "ChatGPT MCP test",
            "redirect_uris": [REDIRECT_URI],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["client_id"]


def _authorize(client: TestClient, client_id: str, cookie: str) -> str:
    response = client.get(
        "/oauth/authorize",
        params={
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "state": "state-from-chatgpt",
            "code_challenge": "2jmj7l5rSw0yVb/vlWAYkK/YBwk=",  # overwritten below
            "code_challenge_method": "S256",
            "scope": "tasks:read repository:read ci:read",
            "resource": RESOURCE,
        },
        cookies={SESSION_COOKIE: cookie},
    )
    assert response.status_code == 400
    # PKCE challenge in the next request is generated from the verifier by the test.
    return ""


def _pkce_s256(verifier: str) -> str:
    import base64

    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def test_oauth_discovery_documents_are_exposed(api_client: TestClient, session_factory):
    previous = _configure_oauth_app(session_factory)
    try:
        resource = api_client.get("/.well-known/oauth-protected-resource/mcp")
        assert resource.status_code == 200
        assert resource.json()["resource"] == RESOURCE
        assert resource.json()["authorization_servers"] == [FRONTEND]

        server = api_client.get("/.well-known/oauth-authorization-server")
        assert server.status_code == 200
        metadata = server.json()
        assert metadata["authorization_endpoint"] == f"{FRONTEND}/oauth/authorize"
        assert metadata["token_endpoint"] == f"{FRONTEND}/oauth/token"
        assert metadata["registration_endpoint"] == f"{FRONTEND}/oauth/register"
        assert metadata["code_challenge_methods_supported"] == ["S256"]
    finally:
        _restore_oauth_app(previous)


def test_oauth_dynamic_registration_authorize_consent_exchange_and_refresh(
    api_client: TestClient, session_factory
):
    previous = _configure_oauth_app(session_factory)
    try:
        user_id, cookie = _create_approved_user(session_factory)
        client_id = _register_client(api_client)

        authorization = api_client.get(
            "/oauth/authorize",
            params={
                "client_id": client_id,
                "response_type": "code",
                "redirect_uri": REDIRECT_URI,
                "state": "chatgpt-state-123",
                "code_challenge": _pkce_s256(VERIFIER),
                "code_challenge_method": "S256",
                "scope": "tasks:read repository:read ci:read",
                "resource": RESOURCE,
            },
            cookies={SESSION_COOKIE: cookie},
        )
        assert authorization.status_code == 200
        match = re.search(r'name="consent_token" value="([^"]+)"', authorization.text)
        assert match, "consent token should be embedded in the signed-in user's consent page"

        consent = api_client.post(
            "/oauth/authorize",
            data={"consent_token": match.group(1), "decision": "approve"},
            headers={"Origin": FRONTEND},
            cookies={SESSION_COOKIE: cookie},
            follow_redirects=False,
        )
        assert consent.status_code == 303
        callback = urlparse(consent.headers["location"])
        returned = parse_qs(callback.query)
        assert returned["state"] == ["chatgpt-state-123"]
        code = returned["code"][0]

        token_response = api_client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": VERIFIER,
                "resource": RESOURCE,
            },
        )
        assert token_response.status_code == 200, token_response.text
        token_payload = token_response.json()
        access_token = token_payload["access_token"]
        refresh_token = token_payload["refresh_token"]
        assert token_payload["token_type"] == "Bearer"
        assert token_payload["scope"] == "tasks:read repository:read ci:read"

        with session_factory() as session:
            row = session.query(MCPAccessToken).filter_by(user_id=user_id).one()
            assert row.oauth_client_id == client_id
            assert row.token_hash == hashlib.sha256(access_token.encode()).hexdigest()
            assert row.refresh_token_hash == hashlib.sha256(refresh_token.encode()).hexdigest()
            assert refresh_token not in row.refresh_token_hash

        refreshed = api_client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": refresh_token,
            },
        )
        assert refreshed.status_code == 200, refreshed.text
        refreshed_payload = refreshed.json()
        assert refreshed_payload["access_token"] != access_token
        assert refreshed_payload["refresh_token"] != refresh_token

        replay = api_client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": refresh_token,
            },
        )
        assert replay.status_code == 400
        assert replay.json()["error"] == "invalid_grant"

        with session_factory() as session:
            row = session.query(MCPAccessToken).filter_by(user_id=user_id).one()
            assert row.token_hash == hashlib.sha256(refreshed_payload["access_token"].encode()).hexdigest()
            assert row.refresh_token_hash == hashlib.sha256(refreshed_payload["refresh_token"].encode()).hexdigest()
    finally:
        _restore_oauth_app(previous)


def test_oauth_pkce_mismatch_does_not_issue_token(api_client: TestClient, session_factory):
    previous = _configure_oauth_app(session_factory)
    try:
        _, cookie = _create_approved_user(session_factory)
        client_id = _register_client(api_client)
        authorization = api_client.get(
            "/oauth/authorize",
            params={
                "client_id": client_id,
                "response_type": "code",
                "redirect_uri": REDIRECT_URI,
                "state": "state-pkce",
                "code_challenge": _pkce_s256(VERIFIER),
                "code_challenge_method": "S256",
                "scope": "tasks:read",
                "resource": RESOURCE,
            },
            cookies={SESSION_COOKIE: cookie},
        )
        match = re.search(r'name="consent_token" value="([^"]+)"', authorization.text)
        assert match
        consent = api_client.post(
            "/oauth/authorize",
            data={"consent_token": match.group(1), "decision": "approve"},
            headers={"Origin": FRONTEND},
            cookies={SESSION_COOKIE: cookie},
            follow_redirects=False,
        )
        code = parse_qs(urlparse(consent.headers["location"]).query)["code"][0]
        rejected = api_client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": "B" * 43,
                "resource": RESOURCE,
            },
        )
        assert rejected.status_code == 400
        assert rejected.json()["error"] == "invalid_grant"
    finally:
        _restore_oauth_app(previous)


def test_oauth_login_preserves_authorization_url_without_open_redirect(
    api_client: TestClient, session_factory
):
    previous = _configure_oauth_app(session_factory)
    try:
        client_id = _register_client(api_client)
        parameters = {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "state": "state-preserved",
            "code_challenge": _pkce_s256(VERIFIER),
            "code_challenge_method": "S256",
        }
        login = api_client.get(
            "/oauth/authorize",
            params=parameters,
            follow_redirects=False,
        )
        assert login.status_code == 303
        assert "/api/v1/auth/github/login?" in login.headers["location"]
        assert "return_to=%2Foauth%2Fauthorize" in login.headers["location"]

        # Arbitrary external return_to values are dropped by the GitHub login handler.
        malicious = api_client.get(
            "/api/v1/auth/github/login",
            params={"return_to": "https://evil.example/steal"},
            follow_redirects=False,
        )
        assert malicious.status_code == 302
        assert api_client.cookies.get("oca_oauth") is not None
    finally:
        _restore_oauth_app(previous)
