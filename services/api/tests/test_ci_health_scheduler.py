"""Opt-in self-repository CI monitor scheduler tests."""

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.ci_health_scheduler import enqueue_due_ci_health_jobs
from app.models import BackgroundJob, User, UserPreference


def test_ci_monitor_scheduler_only_enqueues_opted_in_owners(db_session: Session) -> None:
    enabled = User(github_user_id=99101, github_login="ci-enabled", access_status="approved")
    disabled = User(github_user_id=99102, github_login="ci-disabled", access_status="approved")
    db_session.add_all([enabled, disabled])
    db_session.flush()
    now = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)
    db_session.add_all(
        [
            UserPreference(
                user_id=enabled.id,
                ci_monitor_enabled=True,
                ci_repair_enabled=False,
                ci_monitor_cron="30 17 * * *",
                updated_at=now - timedelta(days=1),
            ),
            UserPreference(
                user_id=disabled.id,
                ci_monitor_enabled=False,
                ci_monitor_cron="30 17 * * *",
                updated_at=now - timedelta(days=1),
            ),
        ]
    )
    db_session.commit()

    first = enqueue_due_ci_health_jobs(db_session, now=now)
    second = enqueue_due_ci_health_jobs(db_session, now=now)

    assert len(first) == 1
    assert second == []
    jobs = list(
        db_session.query(BackgroundJob)
        .filter_by(user_id=enabled.id, job_type="ci_health_scan")
        .all()
    )
    assert len(jobs) == 1
    assert jobs[0].status == "queued"
    assert jobs[0].payload["timezone"] == "UTC"
    assert jobs[0].idempotency_key == f"ci-health-scan:{enabled.id}:202612161730"
    assert db_session.query(BackgroundJob).filter_by(user_id=disabled.id).count() == 0


def test_ci_monitor_scheduler_respects_preference_update_time(db_session: Session) -> None:
    user = User(github_user_id=99103, github_login="ci-new-opt-in", access_status="approved")
    db_session.add(user)
    db_session.flush()
    now = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)
    db_session.add(
        UserPreference(
            user_id=user.id,
            ci_monitor_enabled=True,
            ci_monitor_cron="30 17 * * *",
            updated_at=now,
        )
    )
    db_session.commit()

    assert enqueue_due_ci_health_jobs(db_session, now=now) == []


def test_ci_monitor_cron_rejects_runs_more_frequently_than_every_six_hours() -> None:
    import pytest

    from app.schemas import UserPreferenceUpdate

    with pytest.raises(ValueError, match="at most once every six hours"):
        UserPreferenceUpdate(ci_monitor_enabled=True, ci_monitor_cron="0 * * * *")


def test_ci_monitor_cron_defaults_to_eleven_pm_ist() -> None:
    from app.schemas import UserPreferenceUpdate

    preferences = UserPreferenceUpdate()
    assert preferences.ci_monitor_enabled is False
    assert preferences.ci_repair_enabled is False
    assert preferences.ci_monitor_cron == "30 17 * * *"
