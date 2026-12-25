"""Read-only Android device diagnostics. No PIN bypass or destructive commands."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import Sequence


@dataclass
class CommandResult:
    command: str
    returncode: int
    stdout: str
    stderr: str


def run_readonly(args: Sequence[str], timeout: int = 12) -> CommandResult:
    """Run a fixed diagnostic command without a shell."""
    completed = subprocess.run(
        list(args), capture_output=True, text=True, timeout=timeout, shell=False
    )
    return CommandResult(
        command=" ".join(args),
        returncode=completed.returncode,
        stdout=completed.stdout.strip(),
        stderr=completed.stderr.strip(),
    )


def adb_available() -> bool:
    return shutil.which("adb") is not None


def fastboot_available() -> bool:
    return shutil.which("fastboot") is not None


def list_adb_devices() -> CommandResult:
    if not adb_available():
        return CommandResult("adb devices -l", 127, "", "adb not found on PATH")
    return run_readonly(["adb", "devices", "-l"])


def list_fastboot_devices() -> CommandResult:
    if not fastboot_available():
        return CommandResult("fastboot devices", 127, "", "fastboot not found on PATH")
    return run_readonly(["fastboot", "devices"])


def get_device_properties(serial: str) -> CommandResult:
    if not adb_available():
        return CommandResult("adb getprop", 127, "", "adb not found on PATH")
    # Read-only properties only. Never accept arbitrary commands or shell strings.
    return run_readonly(["adb", "-s", serial, "shell", "getprop"], timeout=20)


def collect_report() -> str:
    sections = ["Android Repair Assistant — read-only report"]
    for label, result in (
        ("ADB devices", list_adb_devices()),
        ("Fastboot devices", list_fastboot_devices()),
    ):
        sections.append(f"\n## {label}\nCommand: {result.command}\nExit: {result.returncode}")
        sections.append(result.stdout or result.stderr or "(no output)")
    sections.append(
        "\nSecurity note: this report does not attempt PIN removal, account bypass, "
        "data extraction, flashing, or factory reset."
    )
    return "\n".join(sections)
