"""Live OAuth/MCP/GitHub-scope acceptance probe.

This is intentionally read-only: it verifies discovery, bearer challenge, MCP
initialize/tools/list, and GitHub OAuth scopes. It never creates a PR or changes
repository state. Tokens are read from the environment and are never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

import httpx


def _json_rpc(response: httpx.Response) -> dict[str, Any]:
    """Decode either JSON or the JSON data frame used by MCP Streamable HTTP."""
    if response.status_code != 200:
        raise RuntimeError(f"MCP request returned HTTP {response.status_code}.")
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for line in response.text.splitlines():
            if line.startswith("data:"):
                try:
                    payload = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if isinstance(payload, dict):
                    return payload
        raise RuntimeError("MCP returned no JSON-RPC data frame.")
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("MCP returned an invalid JSON response.") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("MCP returned a non-object JSON response.")
    return payload


def verify_live_mcp(
    *,
    api_url: str,
    mcp_token: str | None = None,
    github_token: str | None = None,
) -> dict[str, Any]:
    base = api_url.rstrip("/")
    report: dict[str, Any] = {"checks": []}
    with httpx.Client(timeout=25.0, follow_redirects=False) as client:
        protected = client.get(f"{base}/.well-known/oauth-protected-resource/mcp")
        if protected.status_code != 200:
            raise RuntimeError(f"Protected-resource discovery returned HTTP {protected.status_code}.")
        resource = protected.json()
        if resource.get("resource") != f"{base}/mcp/":
            raise RuntimeError("Protected-resource discovery advertises an unexpected MCP resource.")
        report["checks"].append("oauth_protected_resource_discovery")

        authorization = client.get(f"{base}/.well-known/oauth-authorization-server")
        if authorization.status_code != 200:
            raise RuntimeError(f"OAuth authorization-server discovery returned HTTP {authorization.status_code}.")
        metadata = authorization.json()
        for key, suffix in (
            ("authorization_endpoint", "/oauth/authorize"),
            ("token_endpoint", "/oauth/token"),
            ("registration_endpoint", "/oauth/register"),
        ):
            if metadata.get(key) != f"{base}{suffix}":
                raise RuntimeError(f"OAuth metadata has an invalid {key}.")
        if "S256" not in metadata.get("code_challenge_methods_supported", []):
            raise RuntimeError("OAuth server does not advertise PKCE S256.")
        report["checks"].append("oauth_authorization_server_discovery")

        challenge = client.post(
            f"{base}/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        if challenge.status_code != 401 or "Bearer" not in challenge.headers.get("www-authenticate", ""):
            raise RuntimeError("Unauthenticated MCP request did not return a Bearer challenge.")
        report["checks"].append("mcp_bearer_challenge")

        if mcp_token:
            headers = {
                "Authorization": f"Bearer {mcp_token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-03-26",
            }
            initialized = _json_rpc(
                client.post(
                    f"{base}/mcp/",
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "clientInfo": {"name": "oss-live-acceptance", "version": "1.0"},
                        },
                    },
                )
            )
            if initialized.get("error"):
                raise RuntimeError("MCP initialize returned a JSON-RPC error.")
            result = initialized.get("result") or {}
            if not result.get("serverInfo", {}).get("name"):
                raise RuntimeError("MCP initialize response omitted serverInfo.")
            report["mcp_server"] = result["serverInfo"].get("name")

            listed = _json_rpc(
                client.post(
                    f"{base}/mcp/",
                    headers=headers,
                    json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
                )
            )
            if listed.get("error"):
                raise RuntimeError("MCP tools/list returned a JSON-RPC error.")
            tools = (listed.get("result") or {}).get("tools")
            if not isinstance(tools, list) or not tools:
                raise RuntimeError("MCP tools/list returned no tools.")
            names = sorted(
                item["name"] for item in tools
                if isinstance(item, dict) and isinstance(item.get("name"), str)
            )
            required = {"get_github_write_status", "get_external_executor_handoff"}
            missing = sorted(required - set(names))
            if missing:
                raise RuntimeError("MCP tool discovery is missing expected tools: " + ", ".join(missing))
            report["mcp_tool_count"] = len(names)
            report["mcp_tools"] = names
            report["checks"].append("mcp_initialize_and_tools_list")

        if github_token:
            response = client.get(
                "https://api.github.com/user",
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {github_token}",
                    "X-GitHub-Api-Version": "2022-11-28",
                    "User-Agent": "oss-contributor-ai-live-acceptance",
                },
            )
            if response.status_code != 200:
                raise RuntimeError(f"GitHub token identity check returned HTTP {response.status_code}.")
            scopes = {
                item.strip()
                for item in response.headers.get("X-OAuth-Scopes", "").split(",")
                if item.strip()
            }
            report["github_login"] = response.json().get("login")
            report["github_scopes"] = sorted(scopes)
            if not ({"public_repo", "repo"} & scopes):
                raise RuntimeError("GitHub token is valid but lacks public_repo/repo write authorization.")
            report["checks"].append("github_public_repo_scope")

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify live OAuth, MCP discovery and GitHub write scope.")
    parser.add_argument("--api-url", default=os.getenv("LIVE_API_URL", "https://oss-contributor-ai-api-docker.onrender.com"))
    parser.add_argument("--verify-mcp", action="store_true", help="Use MCP_ACCESS_TOKEN to run initialize and tools/list.")
    parser.add_argument("--verify-github-scope", action="store_true", help="Use GITHUB_OAUTH_VERIFY_TOKEN to check the live token's scopes.")
    args = parser.parse_args()
    mcp_token = os.getenv("MCP_ACCESS_TOKEN", "").strip() or None
    github_token = os.getenv("GITHUB_OAUTH_VERIFY_TOKEN", "").strip() or None
    if args.verify_mcp and not mcp_token:
        parser.error("--verify-mcp requires MCP_ACCESS_TOKEN.")
    if args.verify_github_scope and not github_token:
        parser.error("--verify-github-scope requires GITHUB_OAUTH_VERIFY_TOKEN.")
    try:
        report = verify_live_mcp(api_url=args.api_url, mcp_token=mcp_token, github_token=github_token)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        print(f"Live MCP verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
