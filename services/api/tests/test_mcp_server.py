from __future__ import annotations

import hashlib
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from app.auth import SESSION_COOKIE, create_session
from app.main import app
from app.mcp_server import _MCP_IDENTITY, MCPBearerAuthMiddleware
from app.models import MCPAccessToken, User


def _signed_in_user(session_factory):
    with session_factory() as session:
        user = User(
            github_user_id=7_000_000 + uuid.uuid4().int % 900_000,
            github_login="mcp-test",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        cookie = create_session(session, user, 3600)
        session.commit()
        return user.id, cookie


def test_mcp_mount_rejects_requests_without_a_bearer_token(api_client: TestClient):
    response = api_client.post(
        "/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer resource_metadata=")


def test_mcp_token_is_hashed_scoped_listed_and_revocable(api_client: TestClient, session_factory):
    user_id, cookie = _signed_in_user(session_factory)
    created = api_client.post(
        "/api/v1/mcp/tokens",
        cookies={SESSION_COOKIE: cookie},
        headers={"X-Requested-With": "oss-contributor-ai"},
        json={
            "name": "IDE debugging",
            "scopes": ["tasks:read", "repository:read", "workflow:run"],
            "expires_in_days": 7,
        },
    )
    assert created.status_code == 201
    payload = created.json()
    raw_token = payload["token"]
    assert raw_token.startswith("ossmcp_")
    assert payload["scopes"] == ["tasks:read", "repository:read", "workflow:run"]

    with session_factory() as session:
        row = session.get(MCPAccessToken, uuid.UUID(payload["id"]))
        assert row is not None
        assert row.user_id == user_id
        assert row.token_hash == hashlib.sha256(raw_token.encode()).hexdigest()
        assert raw_token not in row.token_hash

    listed = api_client.get("/api/v1/mcp/tokens", cookies={SESSION_COOKIE: cookie})
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1
    assert "token" not in listed.json()["items"][0]

    revoked = api_client.delete(
        f"/api/v1/mcp/tokens/{payload['id']}",
        cookies={SESSION_COOKIE: cookie},
        headers={"X-Requested-With": "oss-contributor-ai"},
    )
    assert revoked.status_code == 204
    with session_factory() as session:
        row = session.get(MCPAccessToken, uuid.UUID(payload["id"]))
        assert row is not None and row.revoked_at is not None


def test_mcp_token_creation_requires_csrf_and_approved_account(
    api_client: TestClient, session_factory
):
    _, cookie = _signed_in_user(session_factory)
    missing_csrf = api_client.post(
        "/api/v1/mcp/tokens",
        cookies={SESSION_COOKIE: cookie},
        json={"name": "bad", "scopes": ["tasks:read"]},
    )
    assert missing_csrf.status_code == 403

    with session_factory() as session:
        user = User(github_user_id=8_000_001, github_login="pending-mcp", access_status="pending")
        session.add(user)
        session.flush()
        pending_cookie = create_session(session, user, 3600)
        session.commit()
    pending = api_client.post(
        "/api/v1/mcp/tokens",
        cookies={SESSION_COOKIE: pending_cookie},
        headers={"X-Requested-With": "oss-contributor-ai"},
        json={"name": "pending", "scopes": ["tasks:read"]},
    )
    assert pending.status_code == 403


@pytest.mark.asyncio
async def test_mcp_bearer_middleware_scopes_identity_and_rejects_bad_tokens(
    api_client: TestClient, session_factory
):
    user_id, cookie = _signed_in_user(session_factory)
    created = api_client.post(
        "/api/v1/mcp/tokens",
        cookies={SESSION_COOKIE: cookie},
        headers={"X-Requested-With": "oss-contributor-ai"},
        json={"name": "read", "scopes": ["tasks:read"]},
    )
    token = created.json()["token"]
    observed = []

    async def endpoint(scope, receive, send):
        identity = _MCP_IDENTITY.get()
        observed.append(identity)
        response = JSONResponse(
            {"user_id": str(identity.user_id), "scopes": sorted(identity.scopes)}
        )
        await response(scope, receive, send)

    middleware = MCPBearerAuthMiddleware(endpoint, app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=middleware),
        base_url="http://testserver",
    ) as client:
        unauthorized = await client.get("/")
        assert unauthorized.status_code == 401
        authorized = await client.get("/", headers={"Authorization": f"Bearer {token}"})
        assert authorized.status_code == 200
        assert authorized.json() == {"user_id": str(user_id), "scopes": ["tasks:read"]}
    assert observed == [observed[0]]
    assert observed[0].user_id == user_id
    assert _MCP_IDENTITY.get() is None
