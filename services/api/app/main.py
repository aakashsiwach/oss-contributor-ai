from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import load_settings
from app.github_client import build_timeout
from app.routes.github import router as github_router
from app.schemas import HealthResponse


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    async with httpx.AsyncClient(
        timeout=build_timeout(settings.github_timeout_seconds),
        follow_redirects=False,
    ) as client:
        app.state.http_client = client
        yield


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
        allow_methods=["GET"],
        allow_headers=["*"],
        expose_headers=["Retry-After"],
    )

    application.include_router(github_router)

    @application.get("/health", tags=["health"], response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok", service="oss-contributor-api")

    return application


app = create_app()
