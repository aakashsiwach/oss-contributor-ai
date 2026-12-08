"""Declarative, extensible registry for stage-specialist agents.

Add a definition here to make a compatible specialist selectable by the orchestrator.
An agent uses an existing executor contract; this registry does not grant new tools.
"""

AgentRole = str

AGENT_REGISTRY: tuple[dict[str, object], ...] = (
    {
        "role": "research",
        "name": "Research",
        "description": "Collects source-backed context and technical references.",
        "supported_tools": ["github.read", "issue.search", "repository.inspect"],
        "stage": "Understand",
        "executor": "context_analysis",
    },
    {
        "role": "issue_qualification",
        "name": "Issue Qualification",
        "description": "Checks issue freshness, scope, maintainers and competing work.",
        "supported_tools": ["github.read", "issue.search"],
        "stage": "Qualify",
        "executor": "issue_qualification",
    },
    {
        "role": "repository_analysis",
        "name": "Repository Analysis & Security",
        "description": "Inspects repository structure, dependencies and security leads.",
        "supported_tools": ["repository.inspect", "repository.read", "security.scan"],
        "stage": "Understand",
        "executor": "repository_analysis",
    },
    {
        "role": "planning",
        "name": "Planning",
        "description": "Builds a bounded implementation plan and validation strategy.",
        "supported_tools": ["repository.read", "issue.read"],
        "stage": "Plan",
        "executor": "structured_planner",
        "default_instructions": (
            "Create a concise, evidence-backed implementation plan. Respect the approved "
            "file scope and repository validation commands; do not invent repository facts."
        ),
    },
    {
        "role": "coding",
        "name": "Coding",
        "description": "Proposes scoped patches for execution in an isolated sandbox.",
        "supported_tools": ["repository.read", "sandbox.write"],
        "stage": "Develop",
        "executor": "coding_patch",
        "default_instructions": (
            "Implement the smallest safe patch within the approved paths. Preserve protected "
            "files, avoid unrelated changes, and use the required validation checks."
        ),
    },
    {
        "role": "testing",
        "name": "Testing",
        "description": "Selects safe checks and interprets isolated test results.",
        "supported_tools": ["repository.read", "sandbox.test"],
        "stage": "Test",
        "executor": "sandbox_validation",
    },
    {
        "role": "code_review",
        "name": "Code Review",
        "description": "Reviews diffs for correctness, maintainability and security.",
        "supported_tools": ["repository.read", "diff.read", "security.scan"],
        "stage": "Test",
        "executor": "diff_review",
    },
)


def agent_definitions_for_stage(stage: str, executor: str) -> list[dict[str, object]]:
    """Return registry entries compatible with one existing stage executor."""
    return [
        item for item in AGENT_REGISTRY if item["stage"] == stage and item["executor"] == executor
    ]


def get_agent_definition(role: str) -> dict[str, object] | None:
    """Resolve a stable role identifier without accepting arbitrary user-defined tools."""
    return next((item for item in AGENT_REGISTRY if item["role"] == role), None)
