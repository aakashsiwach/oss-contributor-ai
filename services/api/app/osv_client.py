"""Zero-execution dependency vulnerability lookup via the public OSV.dev API."""

import logging
from typing import Any

import httpx

from app.schemas import DependencyItem, DependencyVulnerability

logger = logging.getLogger(__name__)

OSV_BATCH_URL = "https://api.osv.dev/v1/querybatch"
OSV_TIMEOUT_SECONDS = 8.0
MAX_OSV_QUERIES = 40
SCANNER_CAVEAT = (
    "Advisory match from parsed manifest version; reachability and exploitability "
    "are unconfirmed until verified in an isolated sandbox."
)


def _build_osv_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(connect=3.0, read=OSV_TIMEOUT_SECONDS, write=3.0, pool=3.0),
        follow_redirects=False,
    )


def _extract_severity(vuln: dict[str, Any]) -> str:
    db_specific = vuln.get("database_specific")
    if isinstance(db_specific, dict) and isinstance(db_specific.get("severity"), str):
        return str(db_specific["severity"]).upper()
    severities = vuln.get("severity")
    if isinstance(severities, list) and severities:
        first = severities[0]
        if isinstance(first, dict) and isinstance(first.get("type"), str):
            return f"{first['type']}: {first.get('score', 'listed')}"
    return "UNKNOWN"


def _extract_fixed_versions(vuln: dict[str, Any]) -> list[str]:
    fixed: list[str] = []
    affected = vuln.get("affected")
    if not isinstance(affected, list):
        return fixed
    for item in affected:
        if not isinstance(item, dict):
            continue
        ranges = item.get("ranges")
        if not isinstance(ranges, list):
            continue
        for rng in ranges:
            if not isinstance(rng, dict):
                continue
            events = rng.get("events")
            if not isinstance(events, list):
                continue
            for event in events:
                if isinstance(event, dict) and isinstance(event.get("fixed"), str):
                    version = event["fixed"]
                    if version not in fixed:
                        fixed.append(version)
    return fixed[:5]


def _extract_reference_url(vuln: dict[str, Any], osv_id: str) -> str:
    refs = vuln.get("references")
    if isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, dict) and isinstance(ref.get("url"), str):
                url = ref["url"]
                if url.startswith("https://"):
                    return url
    return f"https://osv.dev/vulnerability/{osv_id}"


async def query_osv_vulnerabilities(
    dependencies: list[DependencyItem],
    *,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[str, list[DependencyVulnerability]]:
    """Query OSV.dev batch API for pinned dependencies without executing repository code."""
    pinned_deps = [dep for dep in dependencies if dep.pinned and dep.version][:MAX_OSV_QUERIES]
    if not pinned_deps:
        return "skipped_no_pinned", []

    queries = [
        {
            "version": dep.version,
            "package": {"name": dep.name, "ecosystem": dep.ecosystem},
        }
        for dep in pinned_deps
    ]

    try:
        if http_client is not None:
            response = await http_client.post(OSV_BATCH_URL, json={"queries": queries})
        else:
            async with _build_osv_client() as client:
                response = await client.post(OSV_BATCH_URL, json={"queries": queries})
    except (httpx.TimeoutException, httpx.RequestError) as exc:
        logger.warning("OSV.dev lookup failed: %s", type(exc).__name__)
        return "unavailable", []

    if response.is_error:
        logger.warning("OSV.dev returned status %d", response.status_code)
        return "unavailable", []

    try:
        payload = response.json()
    except ValueError:
        return "unavailable", []

    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return "unavailable", []

    findings: list[DependencyVulnerability] = []
    seen_keys: set[tuple[str, str, str]] = set()
    for dep, result in zip(pinned_deps, results, strict=False):
        if not isinstance(result, dict):
            continue
        vulns = result.get("vulns")
        if not isinstance(vulns, list):
            continue
        for vuln in vulns:
            if not isinstance(vuln, dict):
                continue
            osv_id = vuln.get("id")
            if not isinstance(osv_id, str) or not osv_id:
                continue
            key = (dep.name, dep.version or "", osv_id)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            summary = vuln.get("summary") or vuln.get("details") or "Known OSV advisory."
            findings.append(
                DependencyVulnerability(
                    package=dep.name,
                    version=dep.version or "",
                    ecosystem=dep.ecosystem,
                    osv_id=osv_id,
                    summary=str(summary).strip()[:280],
                    severity=_extract_severity(vuln),
                    fixed_versions=_extract_fixed_versions(vuln),
                    reference_url=_extract_reference_url(vuln, osv_id),
                    caveat=SCANNER_CAVEAT,
                )
            )

    return "checked", findings
