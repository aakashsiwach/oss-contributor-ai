"""Deterministic model-provider transport for the isolated browser E2E runner.

This transport is installed only when E2E_MOCK_MODEL_PROVIDER=true is explicitly set.
It never becomes a production provider fallback and never intercepts real user traffic.
"""

import json

import httpx

_DIFF = """--- a/src/index.ts\n+++ b/src/index.ts\n@@ -1,2 +1,3 @@\n export function parse(q: string) {\n+  if (!q) return \"\";\n   return q.trim();\n }\n"""

_PLAN = {
    "problem_statement": "Handle empty query strings safely.",
    "confirmed_facts": ["The issue concerns empty query strings in src/index.ts."],
    "assumptions": [],
    "insufficient_context": False,
    "recommended_action": "proceed",
    "expected_behavior": "An empty query returns an empty string without throwing.",
    "acceptance_criteria": ["Empty input returns an empty string.", "Non-empty input is trimmed."],
    "proposed_approach": ["Add a bounded empty-input guard before trimming."],
    "files_likely_to_change": ["src/index.ts"],
    "files_must_not_change": [],
    "tests_to_add_or_modify": ["src/index.test.ts"],
    "validation_commands": ["npm test"],
    "risks": [],
    "estimated_complexity": "small",
    "required_permissions": [],
    "budget": {
        "max_tokens": 60000,
        "max_wall_seconds": 600,
        "max_retries": 2,
        "max_cost_usd": 2.0,
        "used_tokens": 0,
        "used_seconds": 0,
        "used_cost_usd": 0.0,
    },
    "planner_provider": "openrouter",
}


def create_e2e_model_transport() -> httpx.MockTransport:
    """Return deterministic OpenAI-compatible catalog/completion responses."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "e2e/mock-model", "name": "E2E Mock Model"}]},
            )
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content)
            user_payload = json.loads(body["messages"][1]["content"])
            system_prompt = str(body["messages"][0]["content"])
            output = (
                {
                    "status": "ok",
                    "role": user_payload.get("agent_role", "E2E Agent"),
                    "summary": "Connectivity verified",
                }
                if "test_request" in user_payload
                else (
                    {"diff_text": _DIFF, "summary": "Guard empty query input."}
                    if "strictly scoped unified diffs" in system_prompt
                    else _PLAN
                )
            )
            content = json.dumps(output, separators=(",", ":"))
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"role": "assistant", "content": content}}],
                    "usage": {
                        "prompt_tokens": 20,
                        "completion_tokens": 50,
                        "total_tokens": 70,
                        "cost": 0.01,
                    },
                },
            )
        return httpx.Response(404, json={"error": "unhandled_e2e_model_request"})

    return httpx.MockTransport(handle)
