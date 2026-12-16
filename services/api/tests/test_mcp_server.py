from __future__ import annotations

import hashlib
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from app import github_pr_service
from app.auth import SESSION_COOKIE, create_session
from app.github_client import GitHubClient, GitHubNotFoundError
from app.main import app
from app.mcp_server import (
    _MCP_IDENTITY,
    MCPBearerAuthMiddleware,
    MCPIdentity,
    _replan_owned_task,
    _safe_diagnostic_value,
    _save_contribution_task,
)
from app.models import (
    ContributionTask,
    GitHubCredential,
    MCPAccessToken,
    RepoContext,
    User,
    UserAuditEvent,
)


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
            "scopes": [
                "tasks:read",
                "tasks:write",
                "repository:read",
                "workflow:run",
                "executor:write",
            ],
            "expires_in_days": 7,
        },
    )
    assert created.status_code == 201
    payload = created.json()
    raw_token = payload["token"]
    assert raw_token.startswith("ossmcp_")
    assert payload["scopes"] == [
        "tasks:read",
        "tasks:write",
        "repository:read",
        "workflow:run",
        "executor:write",
    ]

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


@pytest.mark.asyncio
async def test_mcp_save_contribution_task_inspects_and_pins_open_issue(
    session_factory, monkeypatch
):
    user_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=user_id,
            github_user_id=9_400_000 + uuid.uuid4().int % 500_000,
            github_login="mcp-save-task-test",
            access_status="approved",
        )
        session.add(user)
        session.commit()

    class FakeGitHub:
        async def get_issue(self, owner, repo, number):
            assert (owner, repo, number) == ("example", "project", 41)
            return {"state": "open", "title": "Fix the issue"}

    fake_github = FakeGitHub()
    monkeypatch.setattr(
        "app.mcp_server.get_user_github_client",
        lambda request, session, owner_id: fake_github,
    )

    def model_value(value):
        return SimpleNamespace(model_dump=lambda mode="json": value)

    async def fake_inspect(owner, repo, client, *, ref=None):
        assert (owner, repo, client) == ("example", "project", fake_github)
        assert ref == "main"
        return {
            "repository_full_name": "example/project",
            "github_url": "https://github.com/example/project",
            "ref_requested": "main",
            "commit_sha": "a" * 40,
            "status": "ready",
            "trust_warning": "External repository content is untrusted.",
            "osv_status": "completed",
            "detected_stack": model_value({"languages": ["Python"]}),
            "repo_map": model_value(
                {"default_branch": "main", "total_files": 1, "directories": []}
            ),
            "project_docs": [],
            "dependencies": [],
            "vulnerabilities": [],
            "analysis_findings": [],
        }

    monkeypatch.setattr("app.mcp_server.inspect_repository", fake_inspect)
    parent_app = SimpleNamespace(
        state=SimpleNamespace(
            session_factory=session_factory,
            settings=SimpleNamespace(),
            http_client=None,
        )
    )
    identity = MCPIdentity(
        user_id=user_id,
        token_id=uuid.uuid4(),
        scopes=frozenset({"tasks:write", "repository:read"}),
    )

    result = await _save_contribution_task(
        parent_app,
        identity,
        "example/project",
        41,
        "Fix parser regression",
        "Correct parsing and add a regression test.",
        ["src/parser.py", "tests/test_parser.py"],
        "main",
    )
    assert result["repository"] == "example/project"
    assert result["issue_number"] == 41
    assert result["state"] == "created"
    assert result["pinned_commit_sha"] == "a" * 40
    assert result["allowed_paths"] == ["src/parser.py", "tests/test_parser.py"]

    with session_factory() as session:
        task = session.get(ContributionTask, uuid.UUID(result["task_id"]))
        assert task is not None
        assert task.user_id == user_id
        assert task.context_id == uuid.UUID(result["context_id"])
        assert task.github_url == "https://github.com/example/project/issues/41"
        assert task.pinned_commit_sha == "a" * 40

    with pytest.raises(ValueError, match="active task already exists"):
        await _save_contribution_task(
            parent_app,
            identity,
            "example/project",
            41,
            "Duplicate task",
            "This should be rejected.",
            [],
            "main",
        )

    with session_factory() as session:
        owned_tasks = list(
            session.query(ContributionTask).filter(ContributionTask.user_id == user_id)
        )
        assert len(owned_tasks) == 1


@pytest.mark.asyncio
async def test_mcp_save_task_requires_both_task_and_repository_scopes(session_factory):
    identity = MCPIdentity(
        user_id=uuid.uuid4(),
        token_id=uuid.uuid4(),
        scopes=frozenset({"tasks:write"}),
    )
    parent_app = SimpleNamespace(state=SimpleNamespace(session_factory=session_factory))
    with pytest.raises(PermissionError, match="repository:read"):
        await _save_contribution_task(parent_app, identity, "example/project", 1, "Title")


@pytest.mark.asyncio
async def test_mcp_repository_fork_creates_personal_fork_and_audits_success(session_factory):
    user_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=user_id,
            github_user_id=9_700_000 + uuid.uuid4().int % 100_000,
            github_login="fork-owner",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        session.add(
            GitHubCredential(
                user_id=user.id,
                access_token_encrypted="encrypted-token",
                scopes="read:user public_repo",
            )
        )
        session.commit()

        class FakeGitHub:
            async def get_authenticated_user(self):
                return {"id": user.github_user_id, "login": "fork-owner"}

            async def get_repository(self, owner, repo):
                if owner == "upstream":
                    return {"full_name": "upstream/project", "private": False, "disabled": False}
                raise GitHubNotFoundError()

            async def create_fork(self, owner, repo):
                assert (owner, repo) == ("upstream", "project")
                return {
                    "full_name": "fork-owner/project",
                    "html_url": "https://github.com/fork-owner/project",
                }

        result = await github_pr_service.create_repository_fork(
            session,
            owner_id=user_id,
            repository_full_name="upstream/project",
            client=FakeGitHub(),
        )

        assert result == {
            "repository": "upstream/project",
            "fork": "fork-owner/project",
            "url": "https://github.com/fork-owner/project",
            "created": True,
            "status": "created",
        }
        audit = session.query(UserAuditEvent).filter_by(user_id=user_id).one()
        assert audit.action == "repository_fork"
        assert audit.outcome == "success"
        assert audit.target == "upstream/project"
        assert audit.details["created"] is True


@pytest.mark.asyncio
async def test_mcp_repository_fork_is_idempotent_for_existing_fork(session_factory):
    user_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=user_id,
            github_user_id=9_800_000 + uuid.uuid4().int % 100_000,
            github_login="fork-owner",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        session.add(
            GitHubCredential(
                user_id=user.id,
                access_token_encrypted="encrypted-token",
                scopes="public_repo",
            )
        )
        session.commit()

        class FakeGitHub:
            async def get_authenticated_user(self):
                return {"id": user.github_user_id, "login": "fork-owner"}

            async def get_repository(self, owner, repo):
                if owner == "upstream":
                    return {"full_name": "upstream/project", "private": False}
                return {
                    "full_name": "fork-owner/project",
                    "html_url": "https://github.com/fork-owner/project",
                    "fork": True,
                    "parent": {"full_name": "upstream/project"},
                }

            async def create_fork(self, owner, repo):
                raise AssertionError("An existing fork must not be created again.")

        result = await github_pr_service.create_repository_fork(
            session,
            owner_id=user_id,
            repository_full_name="upstream/project",
            client=FakeGitHub(),
        )
        assert result["created"] is False
        assert result["status"] == "already_exists"
        assert result["fork"] == "fork-owner/project"


@pytest.mark.asyncio
async def test_mcp_repository_fork_requires_public_repo_scope(session_factory):
    user_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=user_id,
            github_user_id=9_900_000 + uuid.uuid4().int % 90_000,
            github_login="read-only-user",
            access_status="approved",
        )
        session.add(user)
        session.commit()

        class FakeGitHub:
            async def get_repository(self, owner, repo):
                raise AssertionError("GitHub must not be called without write authorization.")

        with pytest.raises(github_pr_service.GitHubWriteAuthError):
            await github_pr_service.create_repository_fork(
                session,
                owner_id=user_id,
                repository_full_name="upstream/project",
                client=FakeGitHub(),
            )


def test_mcp_tools_list_exposes_debug_task_as_read_only(api_client, session_factory):
    """The live MCP discovery contract must advertise the diagnostics tool."""
    _, cookie = _signed_in_user(session_factory)
    with api_client as client:
        # Lifespan startup installs the app's default DB factory; restore the
        # migrated per-test database used by this integration test.
        client.app.state.session_factory = session_factory
        created = client.post(
            "/api/v1/mcp/tokens",
            cookies={SESSION_COOKIE: cookie},
            headers={"X-Requested-With": "oss-contributor-ai"},
            json={
                "name": "MCP tool discovery",
                "scopes": [
                    "tasks:read",
                    "tasks:write",
                    "repository:read",
                    "workflow:control",
                    "tasks:approve",
                    "github:write",
                    "ci:read",
                    "executor:write",
                ],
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
        create_task_tool = tools["create_contribution_task"]
        assert create_task_tool["annotations"]["readOnlyHint"] is False
        assert {"repository_full_name", "issue_number", "title"}.issubset(
            create_task_tool["inputSchema"]["required"]
        )
        assert "tasks:write" in created.json()["scopes"]
        list_tool = tools["list_my_tasks"]
        assert list_tool["annotations"]["readOnlyHint"] is True
        assert {"page", "repository_full_name"}.issubset(list_tool["inputSchema"]["properties"])
        debug_tool = tools["debug_task"]
        assert debug_tool["annotations"]["readOnlyHint"] is True
        assert "task_id" in debug_tool["inputSchema"]["properties"]
        assert "task_id" in debug_tool["inputSchema"]["required"]
        ci_monitor = tools["get_ci_monitor_status"]
        assert ci_monitor["annotations"]["readOnlyHint"] is True
        trigger_ci_scan = tools["trigger_ci_health_scan"]
        assert trigger_ci_scan["annotations"]["readOnlyHint"] is False
        assert trigger_ci_scan["inputSchema"].get("properties", {}) == {}

        cancel = tools["cancel_pipeline"]
        assert cancel["annotations"]["readOnlyHint"] is False
        assert "task_id" in cancel["inputSchema"]["required"]

        fork = tools["fork_repository"]
        assert fork["annotations"]["readOnlyHint"] is False
        assert "repository_full_name" in fork["inputSchema"]["required"]

        write_status = tools["get_github_write_status"]
        comment = tools["add_task_discussion_comment"]
        approve = tools["approve_task_patch"]
        submit = tools["submit_approved_task_pr"]
        assert write_status["annotations"]["readOnlyHint"] is True
        assert comment["annotations"]["readOnlyHint"] is False
        assert {"task_id", "body"}.issubset(comment["inputSchema"]["required"])
        assert "pull_request_number" in comment["inputSchema"]["properties"]
        assert approve["annotations"]["readOnlyHint"] is False
        assert submit["annotations"]["readOnlyHint"] is False
        assert "patch_sha256" in approve["inputSchema"]["properties"]
        assert "task_id" in submit["inputSchema"]["required"]

        get_handoff = tools["get_external_executor_handoff"]
        request_fallback = tools["request_external_executor_fallback"]
        claim_handoff = tools["claim_external_executor_handoff"]
        complete_handoff = tools["complete_external_executor_handoff"]
        fail_handoff = tools["fail_external_executor_handoff"]
        assert get_handoff["annotations"]["readOnlyHint"] is True
        assert request_fallback["annotations"]["readOnlyHint"] is False
        assert claim_handoff["annotations"]["readOnlyHint"] is False
        assert complete_handoff["annotations"]["readOnlyHint"] is False
        assert fail_handoff["annotations"]["readOnlyHint"] is False
        assert {"task_id", "handoff_id", "patch_diff"}.issubset(
            complete_handoff["inputSchema"]["required"]
        )



def test_mcp_executor_write_scope_is_enforced_over_streamable_http(
    api_client, session_factory
):
    """A read-only token cannot invoke an executor write tool over the real MCP transport."""
    _, cookie = _signed_in_user(session_factory)
    with api_client as client:
        client.app.state.session_factory = session_factory
        created = client.post(
            "/api/v1/mcp/tokens",
            cookies={SESSION_COOKIE: cookie},
            headers={"X-Requested-With": "oss-contributor-ai"},
            json={
                "name": "MCP read-only scope regression",
                "scopes": ["tasks:read", "repository:read", "ci:read"],
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201, created.text
        headers = {
            "Authorization": f"Bearer {created.json()['token']}",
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
                    "clientInfo": {"name": "scope-enforcement-test", "version": "1.0"},
                },
            },
        )
        assert initialized.status_code == 200, initialized.text
        protocol_version = initialized.json()["result"]["protocolVersion"]
        denied = client.post(
            "/mcp/",
            headers={**headers, "MCP-Protocol-Version": protocol_version},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "request_external_executor_fallback",
                    "arguments": {"task_id": "00000000-0000-0000-0000-000000000000"},
                },
            },
        )
        assert denied.status_code == 200, denied.text
        result = denied.json()["result"]
        assert result["isError"] is True
        error_text = " ".join(
            item.get("text", "") for item in result.get("content", [])
            if isinstance(item, dict)
        )
        assert "executor:write" in error_text
