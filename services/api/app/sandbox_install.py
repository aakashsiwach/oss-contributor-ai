"""Choose how to install a repository's dependencies inside a disposable sandbox.

Only fixed command templates are returned. Repository files decide which template applies,
never what it runs, and only the tools used by the planned checks are considered.
"""

import json
import shlex
import tomllib
from typing import Any

_REQUIREMENTS = (
    "requirements.txt",
    "requirements-dev.txt",
    "requirements_dev.txt",
    "requirements-test.txt",
    "dev-requirements.txt",
)
# Root files only: checks run from the repository root.
DEPENDENCY_FILES = (
    "package.json",
    "package-lock.json",
    "npm-shrinkwrap.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "pyproject.toml",
    "setup.py",
    *_REQUIREMENTS,
    "Cargo.toml",
    "Cargo.lock",
    "go.mod",
)

_NODE_TOOLS = frozenset({"node", "npm", "npx", "pnpm", "yarn"})
_PYTHON = frozenset({"python", "python3"})
_PYTHON_MODULES = frozenset({"black", "flake8", "mypy", "pytest", "ruff"})
_TEST_EXTRAS = ("dev", "test", "tests", "testing")

# Dependency lifecycle scripts stay off, so a package cannot run code just by being installed.
_NPM_FLAGS = ["--ignore-scripts", "--no-audit", "--no-fund"]


class DependencyInstallError(Exception):
    """Dependencies could not be installed, so the patch was never tested."""

    def __init__(self, message: str, run_out: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.run_out = run_out or {}


def python_module_command(parts: list[str]) -> list[str]:
    """Run Python tools as modules, because pip's script folder may not be on PATH."""
    if parts[0] in _PYTHON_MODULES:
        return ["python3", "-m", *parts]
    if parts[0] == "python":
        return ["python3", *parts[1:]]
    return parts


def _node_install(files: dict[str, str]) -> list[str] | None:
    if "package.json" not in files:
        return None
    if "package-lock.json" in files or "npm-shrinkwrap.json" in files:
        return ["npm", "ci", *_NPM_FLAGS]
    if "pnpm-lock.yaml" in files:
        return ["npx", "--yes", "pnpm@10", "install", "--frozen-lockfile", "--ignore-scripts"]
    if "yarn.lock" in files:
        if "__metadata:" in files["yarn.lock"]:
            raise DependencyInstallError(
                "This repository uses Yarn 2 or later, which the sandbox cannot install yet."
            )
        return ["npx", "--yes", "yarn@1.22.22", "install", "--frozen-lockfile", "--ignore-scripts"]
    try:
        manifest = json.loads(files["package.json"])
    except ValueError:
        manifest = None  # Long files arrive truncated; let npm read the real one.
    if isinstance(manifest, dict) and not any(
        manifest.get(key) for key in ("dependencies", "devDependencies", "workspaces")
    ):
        return None
    return ["npm", "install", "--no-package-lock", *_NPM_FLAGS]


def _python_install(files: dict[str, str], tools: set[str]) -> list[str] | None:
    args: list[str] = []
    for name in _REQUIREMENTS:
        if name in files:
            args += ["-r", name]

    try:
        project = tomllib.loads(files.get("pyproject.toml", ""))
    except tomllib.TOMLDecodeError:
        project = {}
    metadata = project.get("project")
    if "setup.py" in files or "build-system" in project or isinstance(metadata, dict):
        extras = metadata.get("optional-dependencies") if isinstance(metadata, dict) else None
        wanted = [name for name in _TEST_EXTRAS if isinstance(extras, dict) and name in extras]
        args += ["-e", f".[{','.join(wanted)}]" if wanted else "."]
    groups = project.get("dependency-groups")
    for name in _TEST_EXTRAS:
        if isinstance(groups, dict) and name in groups:
            args += ["--group", name]

    args += sorted(tools & _PYTHON_MODULES)
    if not args:
        return None
    return [
        "python3",
        "-m",
        "pip",
        "install",
        "--user",
        "--break-system-packages",
        "--no-input",
        "--disable-pip-version-check",
        *args,
    ]


def needs_install(commands: list[str]) -> bool:
    return bool(_tools(commands) & (_NODE_TOOLS | _PYTHON | _PYTHON_MODULES | {"cargo", "go"}))


def _tools(commands: list[str]) -> set[str]:
    return {parts[0] for command in commands if (parts := shlex.split(command))}


def plan_install(commands: list[str], files: dict[str, str]) -> list[list[str]]:
    """Return the install commands the checks need, given the root dependency files."""
    tools = _tools(commands)
    planned: list[list[str] | None] = []
    if tools & _NODE_TOOLS:
        planned.append(_node_install(files))
    if tools & (_PYTHON | _PYTHON_MODULES):
        planned.append(_python_install(files, tools))
    if "cargo" in tools and "Cargo.toml" in files:
        planned.append(["cargo", "fetch", *(["--locked"] if "Cargo.lock" in files else [])])
    if "go" in tools and "go.mod" in files:
        planned.append(["go", "mod", "download"])
    return [command for command in planned if command is not None]


def changed_dependency_files(paths: list[str]) -> list[str]:
    return sorted(path for path in paths if path.rsplit("/", 1)[-1] in DEPENDENCY_FILES)
