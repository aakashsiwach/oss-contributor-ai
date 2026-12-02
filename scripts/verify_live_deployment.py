"""Post-deploy live environment verification helper for OSS Contributor AI.

Non-destructive readiness & smoke check across:
1. Vercel Frontend (HTTP 200 + /vercel-sandbox/health routing check)
2. Render Backend API (/health, /ready database/auth/sandbox/free_tier_mode checks)
3. Auth boundary (confirms unauthenticated protected endpoint returns 401 when AUTH_REQUIRED=true)
4. Optional gated Vercel Sandbox microVM dry run (--verify-sandbox with SANDBOX_RUNNER_TOKEN env var)

Never prints credentials or secrets to stdout.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from typing import Any

import httpx


def verify_endpoints(
    *,
    api_url: str,
    web_url: str,
    runner_token: str | None = None,
    verify_sandbox: bool = False,
    require_auth_enforced: bool = True,
) -> dict[str, Any]:
    api_base = api_url.rstrip("/")
    web_base = web_url.rstrip("/")
    report: dict[str, Any] = {"api_url": api_base, "web_url": web_base, "checks": []}

    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        web_res = client.get(f"{web_base}/")
        if web_res.status_code != 200:
            raise RuntimeError(f"Frontend {web_base}/ returned HTTP {web_res.status_code}.")
        report["checks"].append({"name": "frontend_home", "status": "ok", "http": 200})

        health_res = client.get(f"{api_base}/health")
        if health_res.status_code != 200:
            raise RuntimeError(f"Backend {api_base}/health returned {health_res.status_code}.")
        report["checks"].append({"name": "api_health", "status": "ok", "http": 200})

        ready_res = client.get(f"{api_base}/ready")
        if ready_res.status_code != 200:
            raise RuntimeError(
                f"Backend {api_base}/ready returned {ready_res.status_code}: {ready_res.text[:200]}"
            )
        ready_json = ready_res.json()
        report["ready"] = ready_json
        if ready_json.get("database", {}).get("status") != "ok":
            raise RuntimeError("API /ready reports database is not ok.")
        if not ready_json.get("sandbox_configured"):
            raise RuntimeError("API /ready reports SANDBOX_RUNNER_URL is not configured.")
        report["checks"].append({"name": "api_ready", "status": ready_json.get("status")})

        opp_res = client.get(f"{api_base}/api/v1/opportunities")
        if require_auth_enforced and opp_res.status_code != 401:
            raise RuntimeError(
                f"Expected HTTP 401 from {api_base}/api/v1/opportunities when AUTH_REQUIRED=true, got {opp_res.status_code}."
            )
        report["checks"].append({"name": "auth_enforcement", "http": opp_res.status_code})

        if runner_token:
            headers = {"Authorization": f"Bearer {runner_token}"}
            sbx_health = client.get(f"{web_base}/vercel-sandbox/health", headers=headers)
            if sbx_health.status_code != 200 or not sbx_health.json().get("credentials_configured"):
                raise RuntimeError(
                    f"Vercel Sandbox /vercel-sandbox/health failed ({sbx_health.status_code})."
                )
            report["checks"].append({"name": "vercel_sandbox_health", "status": "ok"})

            if verify_sandbox:
                name = f"oss-smoke-{uuid.uuid4().hex[:10]}"
                created = client.post(
                    f"{web_base}/vercel-sandbox/sandboxes",
                    headers=headers,
                    json={
                        "name": name,
                        "networkMode": "deny-all",
                        "timeoutMs": 60_000,
                        "vcpus": 1,
                        "command": {"cmd": "echo", "args": ["oss-sandbox-smoke-ok"]},
                    },
                )
                if created.status_code not in {200, 201}:
                    raise RuntimeError(f"Sandbox create failed ({created.status_code}).")
                sbx_name = created.json()["sandboxName"]
                stopped = client.post(
                    f"{web_base}/vercel-sandbox/sandboxes/{sbx_name}/stop",
                    headers=headers,
                    json={},
                )
                if stopped.status_code != 200 or not stopped.json().get("cleanupVerified"):
                    raise RuntimeError(f"Sandbox stop failed ({stopped.status_code}).")
                report["checks"].append(
                    {"name": "vercel_sandbox_live_smoke", "sandbox_name": sbx_name, "cleanup": True}
                )

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify live OSS Contributor AI deployment.")
    parser.add_argument(
        "--api-url",
        default=os.getenv("LIVE_API_URL", "https://oss-contributor-ai-api-docker.onrender.com"),
    )
    parser.add_argument(
        "--web-url",
        default=os.getenv("LIVE_WEB_URL", "https://oss-contributor-ai.vercel.app"),
    )
    parser.add_argument(
        "--verify-sandbox",
        action="store_true",
        help="Run a single ephemeral deny-all Vercel Sandbox microVM smoke check (requires SANDBOX_RUNNER_TOKEN).",
    )
    parser.add_argument(
        "--allow-unauthenticated",
        action="store_true",
        help="Do not fail if /api/v1/opportunities does not return 401 (not recommended for prod).",
    )
    args = parser.parse_args()
    runner_token = os.getenv("SANDBOX_RUNNER_TOKEN", "").strip() or None
    if args.verify_sandbox and not runner_token:
        print("Error: --verify-sandbox requires SANDBOX_RUNNER_TOKEN env var.", file=sys.stderr)
        return 2

    try:
        result = verify_endpoints(
            api_url=args.api_url,
            web_url=args.web_url,
            runner_token=runner_token,
            verify_sandbox=args.verify_sandbox,
            require_auth_enforced=not args.allow_unauthenticated,
        )
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 1

    print(f"Verification succeeded: {len(result['checks'])} check(s) passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
