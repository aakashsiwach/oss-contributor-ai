from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.routes import jobs as jobs_routes


def test_worker_tick_requires_authenticated_scheduler_identity(api_client):
    current = api_client.app.state.settings
    api_client.app.state.settings = replace(
        current,
        auth=replace(current.auth, auth_required=True),
        worker_trigger_token=None,
    )

    response = api_client.post("/api/v1/jobs/worker-tick")

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid worker scheduler credentials."


def test_worker_tick_accepts_repository_bound_github_actions_oidc_without_static_secret(
    api_client, monkeypatch
):
    current = api_client.app.state.settings
    api_client.app.state.settings = replace(current, worker_trigger_token=None)
    api_client.app.state.http_client = object()
    verified: list[str] = []

    async def verify(token, *, http_client):  # type: ignore[no-untyped-def]
        assert http_client is api_client.app.state.http_client
        verified.append(token)

    monkeypatch.setattr(jobs_routes, "verify_github_actions_oidc_token", verify)
    monkeypatch.setattr(jobs_routes, "enqueue_due_discovery_jobs", lambda session: [])
    monkeypatch.setattr(jobs_routes, "enqueue_due_pr_status_sync_jobs", lambda session: [])
    monkeypatch.setattr(
        jobs_routes.workflow_orchestrator,
        "recover_stalled_workflows",
        lambda session: [],
    )

    async def run_once(**kwargs):  # type: ignore[no-untyped-def]
        return None

    monkeypatch.setattr(jobs_routes.worker, "run_worker_once", run_once)
    response = api_client.post(
        "/api/v1/jobs/worker-tick",
        headers={"Authorization": "Bearer header.payload.signature"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "idle"
    assert verified == ["header.payload.signature"]


def test_worker_tick_rejects_untrusted_github_actions_oidc(api_client, monkeypatch):
    from app.github_actions_oidc import GitHubActionsOIDCError

    current = api_client.app.state.settings
    api_client.app.state.settings = replace(current, worker_trigger_token=None)
    api_client.app.state.http_client = object()

    async def reject(_token, *, http_client):  # type: ignore[no-untyped-def]
        raise GitHubActionsOIDCError("untrusted")

    monkeypatch.setattr(jobs_routes, "verify_github_actions_oidc_token", reject)
    response = api_client.post(
        "/api/v1/jobs/worker-tick",
        headers={"Authorization": "Bearer header.payload.signature"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid worker scheduler credentials."


@pytest.mark.parametrize(
    "authorization",
    [None, "Bearer wrong", "Basic worker-secret"],
)
def test_worker_tick_rejects_invalid_bearer_secret(api_client, authorization):
    current = api_client.app.state.settings
    api_client.app.state.settings = replace(
        current,
        auth=replace(current.auth, auth_required=True),
        worker_trigger_token="worker-secret",
    )
    headers = {"Authorization": authorization} if authorization else {}

    response = api_client.post("/api/v1/jobs/worker-tick", headers=headers)

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid worker scheduler credentials."


def test_worker_tick_drains_bounded_batch_of_jobs(api_client, monkeypatch):
    current = api_client.app.state.settings
    api_client.app.state.settings = replace(
        current,
        auth=replace(current.auth, auth_required=True),
        worker_trigger_token="worker-secret",
    )
    scheduled: list[str] = []
    executed: list[dict[str, object]] = []

    def enqueue_due(session):
        scheduled.append("scheduled-job")
        return ["scheduled-job"]

    async def run_once(**kwargs):
        executed.append(kwargs)
        if len(executed) > 1:
            return None
        return SimpleNamespace(
            id="job-123",
            job_type="scheduled_discovery",
            status="succeeded",
            attempts=1,
            error_detail=None,
            result={"created_task_count": 1},
        )

    monkeypatch.setattr(jobs_routes, "enqueue_due_discovery_jobs", enqueue_due)
    monkeypatch.setattr(jobs_routes.worker, "run_worker_once", run_once)

    response = api_client.post(
        "/api/v1/jobs/worker-tick",
        headers={"Authorization": "Bearer worker-secret"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "succeeded",
        "processed_count": 1,
        "batch_limit": 5,
        "scheduled_jobs_enqueued": 1,
        "tracking_jobs_enqueued": 0,
        "ci_health_jobs_enqueued": 0,
        "recovered_workflows": 0,
        "jobs": [
            {
                "id": "job-123",
                "type": "scheduled_discovery",
                "status": "succeeded",
                "attempts": 1,
            }
        ],
        "job": {
            "id": "job-123",
            "type": "scheduled_discovery",
            "status": "succeeded",
            "attempts": 1,
        },
    }
    assert scheduled == ["scheduled-job"]
    assert len(executed) == 2  # One job, then one empty-queue check.
    assert executed[0]["settings"] is api_client.app.state.settings
    assert executed[0]["github_client"] is None


def test_worker_tick_returns_idle_when_queue_is_empty(api_client, monkeypatch):
    current = api_client.app.state.settings
    api_client.app.state.settings = replace(
        current,
        worker_trigger_token="worker-secret",
    )
    monkeypatch.setattr(jobs_routes, "enqueue_due_discovery_jobs", lambda session: [])

    async def run_once(**kwargs):
        return None

    monkeypatch.setattr(jobs_routes.worker, "run_worker_once", run_once)

    response = api_client.post(
        "/api/v1/jobs/worker-tick",
        headers={"Authorization": "Bearer worker-secret"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "idle",
        "processed_count": 0,
        "batch_limit": 5,
        "scheduled_jobs_enqueued": 0,
        "tracking_jobs_enqueued": 0,
        "ci_health_jobs_enqueued": 0,
        "recovered_workflows": 0,
        "jobs": [],
        "job": None,
    }


def test_worker_tick_runs_stalled_workflow_supervisor(api_client, monkeypatch):
    api_client.app.state.settings = replace(
        api_client.app.state.settings, worker_trigger_token="worker-secret"
    )
    monkeypatch.setattr(jobs_routes, "enqueue_due_discovery_jobs", lambda session: [])
    monkeypatch.setattr(
        jobs_routes.workflow_orchestrator,
        "recover_stalled_workflows",
        lambda session: [{"workflow_id": "w", "stage": "Plan", "action": "redispatched"}],
    )

    async def run_once(**kwargs):
        return None

    monkeypatch.setattr(jobs_routes.worker, "run_worker_once", run_once)

    response = api_client.post(
        "/api/v1/jobs/worker-tick", headers={"Authorization": "Bearer worker-secret"}
    )

    assert response.status_code == 200
    assert response.json()["recovered_workflows"] == 1


def test_worker_tick_still_drains_queue_when_supervisor_fails(api_client, monkeypatch):
    api_client.app.state.settings = replace(
        api_client.app.state.settings, worker_trigger_token="worker-secret"
    )
    monkeypatch.setattr(jobs_routes, "enqueue_due_discovery_jobs", lambda session: [])

    def broken_supervisor(session):
        raise RuntimeError("database blip")

    monkeypatch.setattr(
        jobs_routes.workflow_orchestrator, "recover_stalled_workflows", broken_supervisor
    )
    drained: list[bool] = []

    async def run_once(**kwargs):
        drained.append(True)

    monkeypatch.setattr(jobs_routes.worker, "run_worker_once", run_once)

    response = api_client.post(
        "/api/v1/jobs/worker-tick", headers={"Authorization": "Bearer worker-secret"}
    )

    assert response.status_code == 200
    assert response.json()["recovered_workflows"] == 0
    assert drained == [True]


async def test_background_github_jobs_share_the_redis_cooldown(db_session, monkeypatch):
    from types import SimpleNamespace

    from app import worker
    from app.models import BackgroundJob, User

    class FakeRedis:
        async def aclose(self) -> None:
            return None

    redis = FakeRedis()
    states = []

    async def connect(_settings):
        return redis

    async def sync(_session, _job, *, github_client):
        return {"synced": True}

    def build_client(request, _session, _user_id):
        states.append(request.app.state)
        return object()

    monkeypatch.setattr(worker, "_connect_job_redis", connect)
    monkeypatch.setattr(worker, "_run_pr_status_sync", sync)
    monkeypatch.setattr(worker, "get_user_github_client", build_client)
    monkeypatch.setattr(worker, "TokenCipher", lambda _keys: object())
    user = User(github_user_id=771, github_login="redis-worker")
    db_session.add(user)
    db_session.flush()
    job = BackgroundJob(user_id=user.id, job_type="pr_status_sync", status="running", payload={})
    db_session.add(job)
    db_session.commit()

    settings = SimpleNamespace(auth=SimpleNamespace(token_encryption_keys=("key",)))
    await worker.execute_claimed_job(db_session, job, settings=settings, github_client=None)

    assert states[0].redis_client is redis
    assert states[0].redis_available is True
