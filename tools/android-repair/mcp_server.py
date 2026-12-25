"""Local stdio MCP server exposing safe, read-only Android diagnostics.

Run on the same Windows PC as the USB device. This intentionally exposes no
PIN bypass, factory reset, flashing, arbitrary shell, or account-removal tools.
"""
from __future__ import annotations

from device_diagnostics import collect_report, list_adb_devices, list_fastboot_devices

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as exc:
    raise SystemExit('Install MCP support with: pip install "mcp[cli]"') from exc

mcp = FastMCP("android-repair-assistant")


@mcp.tool()
def adb_device_list() -> str:
    """List Android devices visible to ADB; read-only."""
    result = list_adb_devices()
    return result.stdout or result.stderr or "ADB returned no output."


@mcp.tool()
def fastboot_device_list() -> str:
    """List devices visible to Fastboot; read-only."""
    result = list_fastboot_devices()
    return result.stdout or result.stderr or "Fastboot returned no output."


@mcp.tool()
def device_diagnostic_report() -> str:
    """Collect a bounded, read-only report to help diagnose device connection/recovery state."""
    return collect_report()


if __name__ == "__main__":
    mcp.run(transport="stdio")
