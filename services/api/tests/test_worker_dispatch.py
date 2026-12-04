from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.routes import jobs as jobs_routes


def test_worker_tick_requires_configured_bearer_secret(api_client, monkeypatch):
    current = api_client.app.state.settings
    api_client.app.state.settings = replace(
        current,
        auth=replace(current.auth, auth_required=True),
        worker_trigger_token=None,
    )

    response = api_client.post("/api/v1/jobs/worker-tick")

    assert response.status_code == 503
    assert response.json()["detail"] == "Worker scheduler trigger is not configured."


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


def test_worker_tick_enqueues_due_discovery_and_runs_one_job(
    api_client, monkeypatch
):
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
        "scheduled_jobs_enqueued": 1,
        "job": {
            "id": "job-123",
            "type": "scheduled_discovery",
            "status": "succeeded",
            "attempts": 1,
            "error_detail": None,
            "result": {"created_task_count": 1},
        },
    }
    assert scheduled == ["scheduled-job"]
    assert len(executed) == 1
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
        "scheduled_jobs_enqueued": 0,
        "job": None,
    }
