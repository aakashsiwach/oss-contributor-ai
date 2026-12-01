from fastapi import FastAPI

from app.routes.github import router as github_router

app = FastAPI(
    title="OSS Contributor AI API",
    version="0.1.0",
    description="API for discovering and managing open-source contribution opportunities.",
)

app.include_router(github_router)


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "oss-contributor-api"}
