import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import opportunity_store
from app.auth import OpportunityOwner, get_opportunity_owner
from app.db import get_db_session
from app.schemas import (
    ErrorResponse,
    OpportunityConflictResponse,
    OpportunityCreate,
    OpportunityListResponse,
    OpportunityResponse,
    OpportunityType,
)

router = APIRouter(prefix="/api/v1/opportunities", tags=["opportunities"])

NOT_FOUND_DETAIL = "Saved opportunity not found."
DUPLICATE_DETAIL = "This GitHub object is already saved."

DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]

COMMON_RESPONSES = {
    401: {"model": ErrorResponse, "description": "Sign-in required (AUTH_REQUIRED=true)"},
    403: {"model": ErrorResponse, "description": "CSRF check failed (AUTH_REQUIRED=true)"},
    503: {"model": ErrorResponse, "description": "Database not configured or unavailable"},
}


def _location(request: Request, opportunity_id: uuid.UUID) -> str:
    # Relative reference (RFC 9110 §10.2.2): stays correct behind TLS-terminating proxies.
    return request.url_for("get_opportunity", opportunity_id=str(opportunity_id)).path


@router.get("", response_model=OpportunityListResponse, responses=COMMON_RESPONSES)
def list_opportunities(
    session: DbSession,
    owner: Owner,
    opportunity_type: Annotated[
        OpportunityType | None,
        Query(alias="type", description="Only return repositories or only issues."),
    ] = None,
    page: Annotated[int, Query(ge=1, le=1000, description="Page number.")] = 1,
    per_page: Annotated[int, Query(ge=1, le=100, description="Results per page (1-100).")] = 20,
) -> OpportunityListResponse:
    total, items = opportunity_store.list_opportunities(
        session,
        owner_id=owner.user_id,
        opportunity_type=opportunity_type,
        page=page,
        per_page=per_page,
    )
    return OpportunityListResponse(
        total_count=total,
        page=page,
        per_page=per_page,
        items=[OpportunityResponse.model_validate(item) for item in items],
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=OpportunityResponse,
    responses={
        409: {"model": OpportunityConflictResponse, "description": "Already saved"},
        **COMMON_RESPONSES,
    },
)
def create_opportunity(
    payload: OpportunityCreate,
    session: DbSession,
    owner: Owner,
    request: Request,
    response: Response,
) -> OpportunityResponse | JSONResponse:
    try:
        opportunity = opportunity_store.create_opportunity(session, payload, owner_id=owner.user_id)
    except opportunity_store.DuplicateOpportunityError as exc:
        conflict = OpportunityConflictResponse(
            detail=DUPLICATE_DETAIL,
            existing_id=exc.existing_id,
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content=conflict.model_dump(mode="json"),
            headers={"Location": _location(request, exc.existing_id)},
        )
    response.headers["Location"] = _location(request, opportunity.id)
    return OpportunityResponse.model_validate(opportunity)


@router.get(
    "/{opportunity_id}",
    name="get_opportunity",
    response_model=OpportunityResponse,
    responses={404: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def get_opportunity(
    opportunity_id: uuid.UUID, session: DbSession, owner: Owner
) -> OpportunityResponse:
    opportunity = opportunity_store.get_opportunity(session, opportunity_id, owner_id=owner.user_id)
    if opportunity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_DETAIL)
    return OpportunityResponse.model_validate(opportunity)


@router.delete(
    "/{opportunity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={404: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def delete_opportunity(opportunity_id: uuid.UUID, session: DbSession, owner: Owner) -> Response:
    if not opportunity_store.delete_opportunity(session, opportunity_id, owner_id=owner.user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_DETAIL)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
