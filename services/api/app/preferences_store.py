"""Stage 8 persistence for user preferences, exclusions, quotas, and retention."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import owned_by
from app.models import UserPreference
from app.schemas import UserPreferenceUpdate


def get_or_create_preferences(
    session: Session,
    *,
    owner_id: uuid.UUID | None = None,
) -> UserPreference:
    existing = session.scalars(
        select(UserPreference).where(owned_by(UserPreference, owner_id))
    ).first()
    if existing is not None:
        return existing

    pref = UserPreference(user_id=owner_id)
    session.add(pref)
    session.commit()
    session.refresh(pref)
    return pref


def update_preferences(
    session: Session,
    *,
    owner_id: uuid.UUID | None,
    payload: UserPreferenceUpdate,
) -> UserPreference:
    pref = get_or_create_preferences(session, owner_id=owner_id)
    pref.preferred_languages = list(
        dict.fromkeys(v.strip() for v in payload.preferred_languages if v.strip())
    )[:15]
    pref.preferred_topics = list(
        dict.fromkeys(v.strip().lower() for v in payload.preferred_topics if v.strip())
    )[:20]
    pref.excluded_repositories = list(
        dict.fromkeys(v.strip() for v in payload.excluded_repositories if "/" in v.strip())
    )[:50]
    pref.daily_task_limit = payload.daily_task_limit
    pref.default_max_tokens = payload.default_max_tokens
    pref.default_max_wall_seconds = payload.default_max_wall_seconds
    pref.schedule_enabled = payload.schedule_enabled
    pref.autonomous_workflow_enabled = payload.autonomous_workflow_enabled
    pref.schedule_cron = payload.schedule_cron
    pref.retention_days = payload.retention_days
    session.commit()
    session.refresh(pref)
    return pref
