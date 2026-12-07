"""Dependency installation before sandbox checks."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SandboxUsageLedger
from app.sandbox_install import (
    DEPENDENCY_FILES,
    DependencyInstallError,
    needs_install,
    plan_install,
    python_module_command,
)
from app.validation_engine import evaluate_patch_quality
from tests.test_coding_source_context import (  # noqa: F401
    MISNUMBERED_DIFF,
    _Model,
    _Sandbox,
    _set_token_budget,
    vercel_run,
)

NPM_CI = "npm ci --ignore-scripts --no-audit --no-fund"
APPLY = "git apply .oss-contributor-patch.diff"
LOCKED = {"package.json": '{"devDependencies": {"vitest": "1"}}', "package-lock.json": "{}"}
PIP = "python3 -m pip install --user --break-system-packages --no-input --disable-pip-version-check"


@pytest.mark.parametrize(
    ("commands", "files", "expected"),
    [
        (["npm test"], LOCKED, [NPM_CI]),
        (["npm test", "npm run lint"], LOCKED, [NPM_CI]),
        (
            ["npm test"],
            {"package.json": "{}", "pnpm-lock.yaml": ""},
            ["npx --yes pnpm@10 install --frozen-lockfile --ignore-scripts"],
        ),
        (
            ["yarn test"],
            {"package.json": "{}", "yarn.lock": "# yarn lockfile v1"},
            ["npx --yes yarn@1.22.22 install --frozen-lockfile --ignore-scripts"],
        ),
        (
            ["npm test"],
            {"package.json": '{"dependencies": {"a": "1"}}'},
            ["npm install --no-package-lock --ignore-scripts --no-audit --no-fund"],
        ),
        (
            ["npm test"],
            {"package.json": '{"dependencies": {"a"\n...[truncated'},
            ["npm install --no-package-lock --ignore-scripts --no-audit --no-fund"],
        ),
        (["npm test"], {"package.json": '{"scripts": {"test": "node --test"}}'}, []),
        (["npm test"], {}, []),
        (["pytest -q"], {}, [f"{PIP} pytest"]),
        (["python -m unittest"], {}, []),
        (
            ["pytest"],
            {"requirements.txt": "", "requirements-dev.txt": ""},
            [f"{PIP} -r requirements.txt -r requirements-dev.txt pytest"],
        ),
        (
            ["pytest", "ruff check ."],
            {
                "pyproject.toml": '[project]\nname="x"\n[project.optional-dependencies]\n'
                'dev=[]\ndocs=[]\n"$(evil)"=[]\n[dependency-groups]\ntest=[]\n'
            },
            [f"{PIP} -e .[dev] --group test pytest ruff"],
        ),
        (["pytest"], {"pyproject.toml": "[tool.ruff]"}, [f"{PIP} pytest"]),
        (["cargo test"], {"Cargo.toml": "", "Cargo.lock": ""}, ["cargo fetch --locked"]),
        (["go test ./..."], {"go.mod": ""}, ["go mod download"]),
        (["make test"], LOCKED, []),
    ],
)
def test_install_commands_follow_the_checks_and_root_files(
    commands: list[str], files: dict[str, str], expected: list[str]
) -> None:
    assert [" ".join(parts) for parts in plan_install(commands, files)] == expected


def test_unsupported_yarn_version_is_reported() -> None:
    with pytest.raises(DependencyInstallError, match="Yarn 2"):
        plan_install(["yarn test"], {"package.json": "{}", "yarn.lock": "__metadata:\n"})


def test_python_tools_run_as_modules() -> None:
    assert python_module_command(["pytest", "-q"]) == ["python3", "-m", "pytest", "-q"]
    assert python_module_command(["python", "x.py"]) == ["python3", "x.py"]
    assert python_module_command(["npm", "test"]) == ["npm", "test"]
    assert not needs_install([APPLY])
    assert len(DEPENDENCY_FILES) == len(set(DEPENDENCY_FILES))


def _executed(api_client: TestClient, db_session: Session, run, sandbox: _Sandbox) -> str:  # type: ignore[no-untyped-def]
    task_id = run(_Model(MISNUMBERED_DIFF), sandbox)
    _set_token_budget(db_session, task_id, 60_000)
    assert api_client.post(f"/api/v1/tasks/{task_id}/execute", json={}).status_code == 200
    assert "registries" not in sandbox.networks
    sandbox.commands.clear()
    sandbox.networks.clear()
    return task_id


def test_network_opens_only_for_the_install_before_the_patch(
    api_client: TestClient,
    db_session: Session,
    vercel_run,  # noqa: F811
) -> None:  # type: ignore[no-untyped-def]
    sandbox = _Sandbox(files=LOCKED)
    task_id = _executed(api_client, db_session, vercel_run, sandbox)

    response = api_client.post(f"/api/v1/tasks/{task_id}/validate")

    assert response.status_code == 200, response.json()
    assert sandbox.commands[:2] == [NPM_CI, APPLY]
    assert sandbox.networks[0] == "registries"
    assert set(sandbox.networks[1:]) == {"deny-all"}
    # An install is not evidence that the patch works.
    checks = response.json()["validation_results"]["checks"]
    assert checks and NPM_CI not in [check["command"] for check in checks]


def test_failed_install_keeps_the_patch_and_is_not_a_test_failure(
    api_client: TestClient,
    db_session: Session,
    vercel_run,  # noqa: F811
) -> None:  # type: ignore[no-untyped-def]
    sandbox = _Sandbox(failing=NPM_CI, files=LOCKED)
    task_id = _executed(api_client, db_session, vercel_run, sandbox)

    response = api_client.post(f"/api/v1/tasks/{task_id}/validate")

    # 4xx: the workflow neither retries it nor pays a model to repair the patch.
    assert response.status_code == 422
    assert "was not tested" in response.json()["detail"]
    assert sandbox.commands == [NPM_CI]
    task = api_client.get(f"/api/v1/tasks/{task_id}").json()
    assert task["state"] == "validating"
    assert task["patch_metadata"]["diff_text"]
    workspaces = api_client.get("/api/v1/sandbox/workspaces", params={"task_id": task_id})
    log = workspaces.json()["items"][0]["logs_excerpt"]
    assert "cause [REDACTED:github_token]" in log
    assert 700 in [row.active_cpu_ms for row in db_session.scalars(select(SandboxUsageLedger))]


def test_patch_that_changes_dependencies_is_flagged() -> None:
    diff = '--- a/package.json\n+++ b/package.json\n@@ -1 +1 @@\n-{}\n+{"a": 1}\n'
    _, warnings, _ = evaluate_patch_quality(
        diff_text=diff, allowed_paths=["package.json"], protected_paths=[]
    )
    assert any("package.json" in warning and "original commit" in warning for warning in warnings)
