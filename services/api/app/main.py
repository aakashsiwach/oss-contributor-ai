from fastapi import FastAPI

app = FastAPI(
    title="OSS Contributor AI API",
    version="0.1.0",
    description="API for discovering and managing open-source contribution opportunities.",
)


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "oss-contributor-api"}
