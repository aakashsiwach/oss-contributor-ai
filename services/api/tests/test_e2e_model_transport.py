import asyncio
import json

import httpx

from app.e2e_model_transport import create_e2e_model_transport


def test_e2e_model_transport_serves_catalog_and_structured_plan() -> None:
    async def run() -> None:
        async with httpx.AsyncClient(
            transport=create_e2e_model_transport(),
            base_url="https://openrouter.ai/api/v1",
        ) as client:
            catalog = await client.get("/models")
            assert catalog.status_code == 200
            assert catalog.json()["data"][0]["id"] == "e2e/mock-model"

            completion = await client.post(
                "/chat/completions",
                json={
                    "messages": [
                        {"role": "system", "content": "Return JSON."},
                        {"role": "user", "content": json.dumps({"repository": "example/demo"})},
                    ]
                },
            )
            assert completion.status_code == 200
            plan = json.loads(completion.json()["choices"][0]["message"]["content"])
            assert plan["recommended_action"] == "proceed"
            assert plan["files_likely_to_change"] == ["src/index.ts"]

            agent_test = await client.post(
                "/chat/completions",
                json={
                    "messages": [
                        {"role": "system", "content": "Return JSON."},
                        {"role": "user", "content": json.dumps({"test_request": "safe test"})},
                    ]
                },
            )
            result = json.loads(agent_test.json()["choices"][0]["message"]["content"])
            assert result["status"] == "ok"
            assert result["summary"] == "Connectivity verified"

            coding = await client.post(
                "/chat/completions",
                json={
                    "messages": [
                        {
                            "role": "system",
                            "content": "Generate strictly scoped unified diffs.",
                        },
                        {"role": "user", "content": json.dumps({"task": "empty query"})},
                    ]
                },
            )
            patch = json.loads(coding.json()["choices"][0]["message"]["content"])
            assert "diff_text" in patch
            assert "if (!q) return" in patch["diff_text"]

    asyncio.run(run())
