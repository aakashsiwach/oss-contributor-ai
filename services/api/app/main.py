import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.config import load_settings
from app.db import create_db_engine, create_session_factory
from app.github_client import build_timeout
from app.routes.contexts import router as contexts_router
from app.routes.github import router as github_router
from app.routes.opportunities import router as opportunities_router
from app.schemas import HealthResponse

logger = logging.getLogger(__name__)

DATABASE_UNAVAILABLE_DETAIL = "Database is temporarily unavailable. Please try again."


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    engine = create_db_engine(settings.database_url) if settings.database_url else None
    if engine is None:
        logger.warning("DATABASE_URL is not set; saved-opportunity endpoints will return 503.")
    app.state.session_factory = create_session_factory(engine) if engine is not None else None
    try:
        async with httpx.AsyncClient(
            timeout=build_timeout(settings.github_timeout_seconds),
            follow_redirects=False,
        ) as client:
            app.state.http_client = client
            yield
    finally:
        if engine is not None:
            engine.dispose()


async def database_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # Log only the exception type: driver messages can contain hostnames or SQL.
    logger.error(
        "Database error on %s %s: %s", request.method, request.url.path, type(exc).__name__
    )
    return JSONResponse(status_code=503, content={"detail": DATABASE_UNAVAILABLE_DETAIL})


def create_app() -> FastAPI:
    settings = load_settings()
    application = FastAPI(
        title="OSS Contributor AI API",
        version="0.1.0",
        description="API for discovering and managing open-source contribution opportunities.",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["*"],
        expose_headers=["Retry-After", "Location"],
    )
    application.add_exception_handler(SQLAlchemyError, database_error_handler)

    application.include_router(github_router)
    application.include_router(opportunities_router)
    application.include_router(contexts_router)

    @application.get("/health", tags=["health"], response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok", service="oss-contributor-api")

    return application


app = create_app()
