"""Routes for Stage 8 user preferences, quotas, scheduling, and retention."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import preferences_store
from app.auth import OpportunityOwner, auth_common_responses, get_opportunity_owner
from app.db import get_db_session
from app.schemas import ErrorResponse, UserPreferenceResponse, UserPreferenceUpdate

router = APIRouter(prefix="/api/v1/preferences", tags=["preferences"])

DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]
COMMON_RESPONSES = auth_common_responses(ErrorResponse)


@router.get("", response_model=UserPreferenceResponse, responses=COMMON_RESPONSES)
def get_preferences(session: DbSession, owner: Owner) -> UserPreferenceResponse:
    pref = preferences_store.get_or_create_preferences(session, owner_id=owner.user_id)
    return UserPreferenceResponse.model_validate(pref)


@router.put("", response_model=UserPreferenceResponse, responses=COMMON_RESPONSES)
def put_preferences(
    payload: UserPreferenceUpdate,
    session: DbSession,
    owner: Owner,
) -> UserPreferenceResponse:
    pref = preferences_store.update_preferences(session, owner_id=owner.user_id, payload=payload)
    return UserPreferenceResponse.model_validate(pref)
