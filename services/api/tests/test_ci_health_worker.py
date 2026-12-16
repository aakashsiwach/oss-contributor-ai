"""Worker dispatch regression coverage for self-repository CI monitoring."""

from types import SimpleNamespace

import pytest

from app import worker
from app.models import BackgroundJob, User


@pytest.mark.asyncio
async def test_ci_health_scan_job_uses_owner_github_client_and_completes(
    db_session, monkeypatch
) -> None:
    user = User(github_user_id=99201, github_login="ci-worker", access_status="approved")
    db_session.add(user)
    db_session.flush()
    job = BackgroundJob(
        user_id=user.id,
        job_type="ci_health_scan",
        status="running",
        payload={"scheduled_for": "2026-12-16T17:30:00+00:00"},
    )
    db_session.add(job)
    db_session.commit()

    client = object()
    seen: list[object] = []

    async def connect(_settings):
        return None

    def build_client(_request, _session, owner_id):
        assert owner_id == user.id
        return client

    async def scan(_session, _job, *, settings, github_client):
        seen.append(github_client)
        assert settings.execution_mode == "AI_MODE"
        return {"status": "completed", "repositories_scanned": 1}

    monkeypatch.setattr(worker, "_connect_job_redis", connect)
    monkeypatch.setattr(worker, "get_user_github_client", build_client)
    monkeypatch.setattr(worker, "TokenCipher", lambda _keys: object())
    monkeypatch.setattr(worker, "_run_ci_health_scan", scan)

    settings = SimpleNamespace(
        redis_url=None,
        auth=SimpleNamespace(token_encryption_keys=("test-key",)),
        execution_mode="AI_MODE",
    )
    completed = await worker.execute_claimed_job(
        db_session, job, settings=settings, github_client=None
    )

    assert seen == [client]
    assert completed.status == "succeeded"
    assert completed.result == {"status": "completed", "repositories_scanned": 1}
