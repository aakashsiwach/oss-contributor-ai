from __future__ import annotations

import hashlib
import json
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from app.auth import SESSION_COOKIE, create_session
from app.github_client import GitHubClient
from app.main import app
from app.mcp_server import (
    _MCP_IDENTITY,
    MCPBearerAuthMiddleware,
    MCPIdentity,
    _create_owned_task,
    _replan_owned_task,
    _safe_diagnostic_value,
    _start_owned_pipeline,
)
from app.models import BackgroundJob, ContributionTask, MCPAccessToken, RepoContext, User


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


def test_create_owned_task_uses_pinned_context_and_enforces_context_owner(
    api_client: TestClient, session_factory
):
    user_id, _ = _signed_in_user(session_factory)
    other_user_id, _ = _signed_in_user(session_factory)
    with api_client as client:
        client.app.state.session_factory = session_factory
        with session_factory() as session:
            owned_context = RepoContext(
                user_id=user_id,
                repository_full_name="example/project",
                commit_sha="a" * 40,
                repo_map={"default_branch": "main", "files": []},
                detected_stack={"language": "Python"},
                source_files=[],
                status="ready",
                trust_warning="Repository content is untrusted.",
            )
            foreign_context = RepoContext(
                user_id=other_user_id,
                repository_full_name="example/project",
                commit_sha="b" * 40,
                repo_map={"default_branch": "main", "files": []},
                detected_stack={"language": "Python"},
                source_files=[],
                status="ready",
                trust_warning="Repository content is untrusted.",
            )
            session.add_all([owned_context, foreign_context])
            session.commit()
            owned_context_id = str(owned_context.id)
            foreign_context_id = str(foreign_context.id)

        identity = MCPIdentity(
            user_id=user_id,
            token_id=uuid.uuid4(),
            scopes=frozenset({"tasks:write"}),
        )
        created = _create_owned_task(
            client.app,
            identity,
            context_id=owned_context_id,
            issue_url="https://github.com/example/project/issues/7",
            title="Improve schema validation",
            task_description="Improve the error message for invalid schema values.",
            allowed_paths=["src/schema.py", "tests/test_schema.py"],
        )
        assert created["task_id"]
        assert created["repository"] == "example/project"
        assert created["issue_number"] == 7
        assert created["pinned_commit_sha"] == "a" * 40
        assert created["next_action"] == "dispatch_task"

        rejected = _create_owned_task(
            client.app,
            identity,
            context_id=foreign_context_id,
            issue_url="https://github.com/example/project/issues/8",
            title="Foreign context should not be usable",
        )
        assert rejected["error"] == "context_not_found"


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
            "scopes": ["tasks:read", "tasks:write", "repository:read", "workflow:run"],
            "expires_in_days": 7,
        },
    )
    assert created.status_code == 201
    payload = created.json()
    raw_token = payload["token"]
    assert raw_token.startswith("ossmcp_")
    assert payload["scopes"] == ["tasks:read", "tasks:write", "repository:read", "workflow:run"]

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
async def test_mcp_replan_task_persists_explicit_scope_and_returns_plan(
    session_factory, monkeypatch
):
    user_id = uuid.uuid4()
    pinned_sha = "c" * 40
    with session_factory() as session:
        user = User(
            id=user_id,
            github_user_id=9_000_000 + uuid.uuid4().int % 900_000,
            github_login="mcp-replan-test",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        context = RepoContext(
            user_id=user.id,
            repository_full_name="example/project",
            github_url="https://github.com/example/project",
            commit_sha=pinned_sha,
            status="ready",
            trust_warning="Repository content is untrusted.",
            osv_status="completed",
            detected_stack={"languages": ["Python"], "test_commands": ["pytest"]},
            repo_map={
                "default_branch": "main",
                "total_files": 1,
                "directories": [],
                "entrypoints": [],
                "manifests": [],
            },
            project_docs=[],
            dependencies=[],
            vulnerabilities=[],
            analysis_findings=[],
        )
        session.add(context)
        session.flush()
        task = ContributionTask(
            user_id=user.id,
            context_id=context.id,
            repository_full_name="example/project",
            issue_number=23,
            github_url="https://github.com/example/project/issues/23",
            pinned_commit_sha=pinned_sha,
            title="Fix scoped re-planning",
            task_description="Recover a task whose prior plan had no files.",
            state="failed",
            scope_controls={"pinned_commit_sha": pinned_sha, "allowed_paths": []},
            execution_plan={"files_likely_to_change": []},
        )
        session.add(task)
        session.commit()
        task_id = str(task.id)

    parent_app = SimpleNamespace(
        state=SimpleNamespace(
            session_factory=session_factory,
            settings=SimpleNamespace(execution_mode="FREE_MODE"),
        )
    )
    fake_github = object()
    monkeypatch.setattr(
        "app.mcp_server.get_user_github_client",
        lambda request, session, owner_id: fake_github,
    )

    async def fake_plan(task_id, session, owner, client, request, payload):
        assert client is fake_github
        assert payload.allowed_paths == ["src/parser.py", "tests/test_parser.py"]
        stored = session.get(ContributionTask, task_id)
        stored.scope_controls = {
            **stored.scope_controls,
            "allowed_paths": payload.allowed_paths,
        }
        stored.execution_plan = {
            "recommended_action": "proceed",
            "files_likely_to_change": ["src/parser.py"],
            "planner_provider": "deterministic-evidence",
        }
        stored.state = "awaiting_execution"
        session.commit()
        return SimpleNamespace(
            state="awaiting_execution",
            error_detail=None,
            scope_controls=SimpleNamespace(allowed_paths=payload.allowed_paths),
            execution_plan=SimpleNamespace(
                recommended_action="proceed",
                files_likely_to_change=["src/parser.py"],
                planner_provider="deterministic-evidence",
            ),
        )

    monkeypatch.setattr("app.routes.tasks.plan_task", fake_plan)
    identity = MCPIdentity(
        user_id=user_id,
        token_id=uuid.uuid4(),
        scopes=frozenset({"workflow:run"}),
    )
    result = await _replan_owned_task(
        parent_app,
        identity,
        task_id,
        ["src/parser.py", "tests/test_parser.py"],
    )

    assert result["state"] == "awaiting_execution"
    assert result["next_action"] == "start_pipeline"
    assert result["allowed_paths"] == ["src/parser.py", "tests/test_parser.py"]
    assert result["files_likely_to_change"] == ["src/parser.py"]
    with session_factory() as session:
        saved = session.get(ContributionTask, uuid.UUID(task_id))
        assert saved is not None
        assert saved.scope_controls["allowed_paths"] == ["src/parser.py", "tests/test_parser.py"]
        assert saved.execution_plan["files_likely_to_change"] == ["src/parser.py"]


@pytest.mark.asyncio
async def test_mcp_replan_task_rejects_empty_or_unsafe_paths(session_factory):
    identity = MCPIdentity(
        user_id=uuid.uuid4(),
        token_id=uuid.uuid4(),
        scopes=frozenset({"workflow:run"}),
    )
    parent_app = SimpleNamespace(state=SimpleNamespace(session_factory=session_factory))
    with pytest.raises(ValueError, match="between one and 25"):
        await _replan_owned_task(parent_app, identity, str(uuid.uuid4()), [])
    with pytest.raises(ValueError, match="unique, safe"):
        await _replan_owned_task(parent_app, identity, str(uuid.uuid4()), ["../secrets.txt"])


def test_mcp_dispatch_task_persists_versioned_handoff_and_is_idempotent(
    session_factory, monkeypatch
):
    user_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=user_id,
            github_user_id=9_500_000 + uuid.uuid4().int % 400_000,
            github_login="mcp-dispatch-test",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        task = ContributionTask(
            user_id=user.id,
            repository_full_name="example/project",
            issue_number=42,
            github_url="https://github.com/example/project/issues/42",
            pinned_commit_sha="d" * 40,
            title="Implement a bounded handoff",
            task_description="Dispatch the task through the existing workflow engine.",
            state="created",
            scope_controls={"allowed_paths": ["src/example.py", "tests/test_example.py"]},
            budget={"max_tokens": 12000, "max_wall_seconds": 300, "max_retries": 2},
        )
        session.add(task)
        session.commit()
        task_id = str(task.id)

    parent_app = SimpleNamespace(
        state=SimpleNamespace(
            session_factory=session_factory,
            settings=SimpleNamespace(execution_mode="AI_MODE"),
        )
    )
    monkeypatch.setattr("app.mcp_server.select_agent_for_stage", lambda *args, **kwargs: None)
    identity = MCPIdentity(
        user_id=user_id,
        token_id=uuid.uuid4(),
        scopes=frozenset({"workflow:run"}),
    )

    first = _start_owned_pipeline(
        parent_app,
        identity,
        task_id,
        contract_version="1",
        handoff_id="mcp-dispatch-0001",
    )
    replay = _start_owned_pipeline(
        parent_app,
        identity,
        task_id,
        contract_version="1",
        handoff_id="mcp-dispatch-0001",
    )

    assert first["created"] is True
    assert replay["created"] is False
    assert replay["workflow_id"] == first["workflow_id"]
    assert first["contract_version"] == "1"
    assert first["handoff"]["handoff_id"] == "mcp-dispatch-0001"
    assert first["handoff"]["executor"] == "platform_discovery"
    assert first["handoff"]["task_contract"]["owner_user_id"] == str(user_id)
    assert first["handoff"]["task_contract"]["repository"]["base_commit_sha"] == "d" * 40
    assert first["handoff"]["allowed_paths"] == ["src/example.py", "tests/test_example.py"]
    assert first["handoff"]["task_contract"]["submission"]["draft_only"] is True
    assert first["handoff"]["task_contract"]["submission"]["auto_merge"] is False

    with session_factory() as session:
        jobs = list(session.query(BackgroundJob).filter_by(job_type="contribution_workflow").all())
        assert len(jobs) == 1
        assert jobs[0].payload["handoff"]["handoff_id"] == "mcp-dispatch-0001"

    with pytest.raises(ValueError, match="different handoff"):
        _start_owned_pipeline(
            parent_app,
            identity,
            task_id,
            contract_version="1",
            handoff_id="mcp-dispatch-0002",
        )


def test_mcp_dispatch_task_rejects_unsupported_contract_and_unsafe_id(session_factory, monkeypatch):
    user_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=user_id,
            github_user_id=9_600_000 + uuid.uuid4().int % 300_000,
            github_login="mcp-dispatch-invalid",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        task = ContributionTask(
            user_id=user.id,
            repository_full_name="example/project",
            issue_number=43,
            github_url="https://github.com/example/project/issues/43",
            pinned_commit_sha="e" * 40,
            title="Reject invalid handoff",
            task_description="Validate the handoff version and idempotency key.",
            state="created",
        )
        session.add(task)
        session.commit()
        task_id = str(task.id)
    parent_app = SimpleNamespace(
        state=SimpleNamespace(
            session_factory=session_factory,
            settings=SimpleNamespace(execution_mode="AI_MODE"),
        )
    )
    monkeypatch.setattr("app.mcp_server.select_agent_for_stage", lambda *args, **kwargs: None)
    identity = MCPIdentity(
        user_id=user_id,
        token_id=uuid.uuid4(),
        scopes=frozenset({"workflow:run"}),
    )
    with pytest.raises(ValueError, match="Unsupported handoff contract"):
        _start_owned_pipeline(parent_app, identity, task_id, contract_version="99")
    with pytest.raises(ValueError, match="safe identifier"):
        _start_owned_pipeline(parent_app, identity, task_id, handoff_id="../bad")

    foreign_identity = MCPIdentity(
        user_id=uuid.uuid4(),
        token_id=uuid.uuid4(),
        scopes=frozenset({"workflow:run"}),
    )
    with pytest.raises(ValueError, match="not found in this user's workspace"):
        _start_owned_pipeline(parent_app, foreign_identity, task_id)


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


def test_mcp_diagnostic_sanitizer_keeps_metadata_and_drops_sensitive_payloads():
    value = _safe_diagnostic_value(
        {
            "status": "failed",
            "attempt": 2,
            "patch_sha256": "a" * 64,
            "diff_text": "secret patch body",
            "prompt": "private model prompt",
            "authorization": "Bearer very-secret",
            "nested": {
                "provider": "openrouter",
                "content_base64": "binary bytes",
                "latency_ms": 1200,
            },
        }
    )
    assert value == {
        "status": "failed",
        "attempt": 2,
        "patch_sha256": "a" * 64,
        "nested": {"provider": "openrouter", "latency_ms": 1200},
    }


@pytest.mark.asyncio
async def test_github_client_posts_issue_discussion_comment(monkeypatch):
    client = GitHubClient(token="test-token")
    calls = []

    async def fake_request_json(method, path, *, params=None, json_body=None):
        calls.append((method, path, json_body))
        return {
            "id": 123,
            "html_url": "https://github.com/example/project/issues/7#issuecomment-123",
        }

    monkeypatch.setattr(client, "_request_json", fake_request_json)
    result = await client.create_issue_comment(
        "example", "project", 7, body="A focused contribution update."
    )

    assert result["id"] == 123
    assert calls == [
        (
            "POST",
            "/repos/example/project/issues/7/comments",
            {"body": "A focused contribution update."},
        )
    ]


def test_mcp_tools_list_exposes_debug_task_as_read_only(api_client, session_factory):
    """The live MCP discovery contract must advertise the diagnostics tool."""
    user_id, cookie = _signed_in_user(session_factory)
    with api_client as client:
        # Lifespan startup installs the app's default DB factory; restore the
        # migrated per-test database used by this integration test.
        client.app.state.session_factory = session_factory
        with session_factory() as session:
            context = RepoContext(
                user_id=user_id,
                repository_full_name="example/project",
                commit_sha="a" * 40,
                repo_map={"default_branch": "main", "files": []},
                detected_stack={"language": "Python"},
                source_files=[],
                status="ready",
                trust_warning="Repository content is untrusted.",
            )
            session.add(context)
            session.commit()
            context_id = str(context.id)
        created = client.post(
            "/api/v1/mcp/tokens",
            cookies={SESSION_COOKIE: cookie},
            headers={"X-Requested-With": "oss-contributor-ai"},
            json={
                "name": "MCP tool discovery",
                "scopes": ["tasks:read", "tasks:write", "tasks:approve", "github:write"],
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        token = created.json()["token"]
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        }
        initialized = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {
                        "name": "mcp-tool-discovery-test",
                        "version": "1.0.0",
                    },
                },
            },
        )
        assert initialized.status_code == 200, initialized.text
        protocol_version = initialized.json()["result"]["protocolVersion"]
        discovered = client.post(
            "/mcp/",
            headers={**headers, "MCP-Protocol-Version": protocol_version},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/list",
                "params": {},
            },
        )
        assert discovered.status_code == 200, discovered.text
        tools = {tool["name"]: tool for tool in discovered.json()["result"]["tools"]}
        create_task = tools["create_task"]
        assert create_task["annotations"]["readOnlyHint"] is False
        assert {"context_id", "issue_url", "title"}.issubset(create_task["inputSchema"]["required"])

        debug_tool = tools["debug_task"]
        assert debug_tool["annotations"]["readOnlyHint"] is True
        assert "task_id" in debug_tool["inputSchema"]["properties"]
        assert "task_id" in debug_tool["inputSchema"]["required"]

        dispatch = tools["dispatch_task"]
        assert dispatch["annotations"]["readOnlyHint"] is False
        assert "task_id" in dispatch["inputSchema"]["required"]
        assert "contract_version" in dispatch["inputSchema"]["properties"]
        assert "handoff_id" in dispatch["inputSchema"]["properties"]

        write_status = tools["get_github_write_status"]
        comment = tools["add_task_discussion_comment"]
        approve = tools["approve_task_patch"]
        submit = tools["submit_approved_task_pr"]
        assert write_status["annotations"]["readOnlyHint"] is True
        task_response = client.post(
            "/mcp/",
            headers={**headers, "MCP-Protocol-Version": protocol_version},
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "create_task",
                    "arguments": {
                        "context_id": context_id,
                        "issue_url": "https://github.com/example/project/issues/7",
                        "title": "Improve schema validation",
                        "task_description": "Make invalid schema errors actionable.",
                        "allowed_paths": ["src/schema.py", "tests/test_schema.py"],
                    },
                },
            },
        )
        assert task_response.status_code == 200, task_response.text
        call_result = task_response.json()["result"]
        assert call_result.get("isError") is not True
        if isinstance(call_result.get("structuredContent"), dict):
            task_result = call_result["structuredContent"]
        else:
            task_result = json.loads(call_result["content"][0]["text"])
        assert task_result["repository"] == "example/project"
        assert task_result["issue_number"] == 7
        with session_factory() as session:
            created_task = session.get(ContributionTask, uuid.UUID(task_result["task_id"]))
            assert created_task is not None
            assert created_task.user_id == user_id
            assert created_task.pinned_commit_sha == "a" * 40
        assert comment["annotations"]["readOnlyHint"] is False
        assert {"task_id", "body"}.issubset(comment["inputSchema"]["required"])
        assert "pull_request_number" in comment["inputSchema"]["properties"]
        assert approve["annotations"]["readOnlyHint"] is False
        assert submit["annotations"]["readOnlyHint"] is False
        assert "patch_sha256" in approve["inputSchema"]["properties"]
        assert "task_id" in submit["inputSchema"]["required"]
