import itertools
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from croniter import croniter
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    field_validator,
    model_validator,
)

RepositorySort = Literal["updated", "stars", "forks", "help-wanted-issues"]
IssueSort = Literal["updated", "comments", "created"]
SortOrder = Literal["desc", "asc"]


class HealthResponse(BaseModel):
    status: str
    service: str


class ReadinessCheck(BaseModel):
    status: Literal["ok", "unconfigured", "error", "disabled", "degraded"]
    code: str | None = None
    detail: str | None = None


class ReadinessResponse(BaseModel):
    status: Literal["ready", "degraded", "not_ready"]
    service: str
    database: ReadinessCheck
    sandbox: ReadinessCheck
    auth: ReadinessCheck
    redis: ReadinessCheck
    ai_provider: ReadinessCheck
    webhooks: ReadinessCheck
    sandbox_provider: str
    sandbox_configured: bool
    free_tier_mode: bool = True


class ErrorResponse(BaseModel):
    detail: str


class RepositoryItem(BaseModel):
    id: int
    full_name: str
    description: str | None = None
    html_url: str
    language: str | None = None
    stargazers_count: int = Field(default=0, ge=0)
    open_issues_count: int = Field(default=0, ge=0)
    updated_at: str | None = None


class RepositorySearchResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=10, ge=1, le=30)
    incomplete_results: bool = False
    items: list[RepositoryItem]


class IssueItem(BaseModel):
    id: int
    number: int
    title: str
    html_url: str
    state: str
    repository_url: str
    labels: list[str]
    comments: int = Field(default=0, ge=0)
    updated_at: str | None = None


class IssueSearchResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=10, ge=1, le=30)
    incomplete_results: bool = False
    items: list[IssueItem]


# --- Saved opportunities -------------------------------------------------------------

OpportunityType = Literal["repository", "issue"]

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_CONTROL_CHARS_EXCEPT_NEWLINE_TAB = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_GITHUB_OWNER = r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))"
_GITHUB_REPO = r"(?P<repo>[A-Za-z0-9._-]{1,100})"
REPOSITORY_URL_PATTERN = re.compile(rf"^https://github\.com/{_GITHUB_OWNER}/{_GITHUB_REPO}/?$")
ISSUE_URL_PATTERN = re.compile(
    rf"^https://github\.com/{_GITHUB_OWNER}/{_GITHUB_REPO}/issues/(?P<number>[1-9][0-9]{{0,9}})$"
)
MAX_ISSUE_NUMBER = 2_147_483_647


def _single_line(value: str) -> str:
    """Replace control characters with spaces and trim."""
    return _CONTROL_CHARS.sub(" ", value).strip()


def _multi_line(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = _CONTROL_CHARS_EXCEPT_NEWLINE_TAB.sub("", value).strip()
    return cleaned or None


def _optional_single_line(value: str | None) -> str | None:
    if value is None:
        return None
    return _single_line(value) or None


Label = Annotated[str, AfterValidator(_single_line), Field(min_length=1, max_length=100)]


class ParsedGitHubUrl(BaseModel):
    canonical_url: str
    repository_full_name: str
    issue_number: int | None = None


def parse_opportunity_url(opportunity_type: OpportunityType, url: str) -> ParsedGitHubUrl:
    """Validate that ``url`` is a github.com URL of the given type and extract its parts."""
    pattern = ISSUE_URL_PATTERN if opportunity_type == "issue" else REPOSITORY_URL_PATTERN
    match = pattern.match(url)
    if match is None:
        expected = (
            "https://github.com/{owner}/{repo}/issues/{number}"
            if opportunity_type == "issue"
            else "https://github.com/{owner}/{repo}"
        )
        raise ValueError(f"github_url must have the form {expected} for a {opportunity_type}.")

    owner, repo = match.group("owner"), match.group("repo")
    if repo in {".", ".."}:
        raise ValueError("github_url contains an invalid repository name.")
    full_name = f"{owner}/{repo}"

    if opportunity_type == "issue":
        number = int(match.group("number"))
        if number > MAX_ISSUE_NUMBER:
            raise ValueError("github_url contains an out-of-range issue number.")
        return ParsedGitHubUrl(
            canonical_url=f"https://github.com/{full_name}/issues/{number}",
            repository_full_name=full_name,
            issue_number=number,
        )
    return ParsedGitHubUrl(
        canonical_url=f"https://github.com/{full_name}",
        repository_full_name=full_name,
    )


class OpportunityCreate(BaseModel):
    """Request body for saving a discovered repository or issue."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    opportunity_type: OpportunityType
    github_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    github_url: str = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=2000)
    language: str | None = Field(default=None, max_length=100)
    labels: list[Label] = Field(default_factory=list, max_length=50)
    state: Literal["open", "closed"] | None = None

    _parsed_url: ParsedGitHubUrl = PrivateAttr()

    @field_validator("title", mode="after")
    @classmethod
    def _clean_title(cls, value: str) -> str:
        cleaned = _single_line(value)
        if not cleaned:
            raise ValueError("title must contain visible characters.")
        return cleaned

    @field_validator("description", mode="after")
    @classmethod
    def _clean_description(cls, value: str | None) -> str | None:
        return _multi_line(value)

    @field_validator("language", mode="after")
    @classmethod
    def _clean_language(cls, value: str | None) -> str | None:
        return _optional_single_line(value)

    @field_validator("labels", mode="after")
    @classmethod
    def _dedupe_labels(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _validate_url_and_type(self) -> "OpportunityCreate":
        self._parsed_url = parse_opportunity_url(self.opportunity_type, self.github_url)
        if self.opportunity_type == "repository" and self.state is not None:
            raise ValueError("state applies only to issues.")
        return self

    @property
    def parsed_url(self) -> ParsedGitHubUrl:
        return self._parsed_url


class OpportunityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    opportunity_type: OpportunityType
    github_id: int
    github_url: str
    title: str
    repository_full_name: str
    issue_number: int | None = None
    description: str | None = None
    language: str | None = None
    labels: list[str] = Field(default_factory=list)
    state: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", mode="after")
    @classmethod
    def _assume_utc(cls, value: datetime) -> datetime:
        # SQLite drops tzinfo; every timestamp we store is UTC.
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class OpportunityListResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=20, ge=1, le=100)
    items: list[OpportunityResponse]


class OpportunityConflictResponse(BaseModel):
    detail: str
    existing_id: uuid.UUID


# --- Opportunity Qualification (P1-1) -----------------------------------------------

ReadinessTier = Literal["ready", "caution", "avoid"]
SignalStatus = Literal["pass", "warn", "fail"]


class QualificationSignal(BaseModel):
    id: str
    label: str
    status: SignalStatus
    detail: str


class CompetingPullRequest(BaseModel):
    number: int
    title: str
    html_url: str


class QualificationResponse(BaseModel):
    github_url: str
    target_type: OpportunityType
    repository_full_name: str
    issue_number: int | None = None
    readiness_tier: ReadinessTier
    score: int = Field(ge=0, le=100)
    signals: list[QualificationSignal] = Field(default_factory=list)
    competing_prs: list[CompetingPullRequest] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    checked_at: datetime


# --- Repository Inspection & Context Bundles (Stage 2 & Stage 3 OSV) ----------------

_SAFE_REF_PATTERN = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")


class ContextCreate(BaseModel):
    """Request body for inspecting a repository at a pinned commit without executing code."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    github_url: str = Field(min_length=1, max_length=500)
    opportunity_id: uuid.UUID | None = None
    ref: str | None = Field(default=None, min_length=1, max_length=120)

    _repository_full_name: str = PrivateAttr()
    _canonical_repo_url: str = PrivateAttr()

    @field_validator("ref", mode="after")
    @classmethod
    def _validate_ref(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if (
            not _SAFE_REF_PATTERN.match(value)
            or ".." in value
            or value.startswith(("-", "/"))
            or value.endswith("/")
        ):
            raise ValueError("ref contains invalid git reference characters.")
        return value

    @model_validator(mode="after")
    def _validate_github_url(self) -> "ContextCreate":
        if ISSUE_URL_PATTERN.match(self.github_url):
            parsed = parse_opportunity_url("issue", self.github_url)
        else:
            parsed = parse_opportunity_url("repository", self.github_url)
        self._repository_full_name = parsed.repository_full_name
        self._canonical_repo_url = f"https://github.com/{parsed.repository_full_name}"
        return self

    @property
    def repository_full_name(self) -> str:
        return self._repository_full_name

    @property
    def canonical_repo_url(self) -> str:
        return self._canonical_repo_url


class DetectedStack(BaseModel):
    languages: list[str] = Field(default_factory=list)
    frameworks: list[str] = Field(default_factory=list)
    package_managers: list[str] = Field(default_factory=list)
    test_commands: list[str] = Field(default_factory=list)
    lint_commands: list[str] = Field(default_factory=list)
    ci_workflows: list[str] = Field(default_factory=list)


class RepoMapDirectory(BaseModel):
    path: str
    file_count: int = Field(ge=0)
    sample_files: list[str] = Field(default_factory=list)


class RepoMap(BaseModel):
    default_branch: str
    # 0 means a legacy/sampled context; 1 is the bounded recursive path inventory.
    path_index_version: int = Field(default=0, ge=0)
    total_files: int = Field(ge=0)
    truncated: bool = False
    directories: list[RepoMapDirectory] = Field(default_factory=list)
    entrypoints: list[str] = Field(default_factory=list)
    manifests: list[str] = Field(default_factory=list)
    # Bounded recursive indexes from the pinned Git tree. These are paths only;
    # source contents are fetched separately after the execution scope is approved.
    source_files: list[str] = Field(default_factory=list, max_length=600)
    test_files: list[str] = Field(default_factory=list, max_length=300)
    asset_files: list[str] = Field(default_factory=list, max_length=300)
    docs_paths: list[str] = Field(default_factory=list, max_length=200)


class UntrustedDocument(BaseModel):
    name: str
    path: str
    sha256: str
    size_bytes: int = Field(ge=0)
    truncated: bool = False
    content: str
    untrusted: bool = True


class DependencyItem(BaseModel):
    name: str
    version: str | None = None
    ecosystem: str
    manifest_path: str
    pinned: bool = False


class DependencyVulnerability(BaseModel):
    package: str
    version: str
    ecosystem: str
    osv_id: str
    summary: str
    severity: str
    fixed_versions: list[str] = Field(default_factory=list)
    reference_url: str | None = None
    caveat: str


class RepoContextResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    opportunity_id: uuid.UUID | None = None
    repository_full_name: str
    github_url: str
    ref_requested: str | None = None
    commit_sha: str
    status: str
    trust_warning: str
    osv_status: str
    detected_stack: DetectedStack
    repo_map: RepoMap
    project_docs: list[UntrustedDocument] = Field(default_factory=list)
    dependencies: list[DependencyItem] = Field(default_factory=list)
    vulnerabilities: list[DependencyVulnerability] = Field(default_factory=list)
    analysis_findings: list["AnalysisFinding"] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", mode="after")
    @classmethod
    def _assume_utc(cls, value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class RepoContextListResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=20, ge=1, le=100)
    items: list[RepoContextResponse]


# --- Authentication -------------------------------------------------------------------


class AuthConfigResponse(BaseModel):
    enabled: bool
    required: bool


class UserResponse(BaseModel):
    id: uuid.UUID
    github_login: str
    avatar_url: str | None = None
    access_status: Literal["pending", "approved", "rejected"] = "approved"
    is_admin: bool = False
    github_write_authorized: bool = False


class SessionResponse(BaseModel):
    """Session introspection that is 200 whether or not the caller is signed in."""

    authenticated: bool
    user: UserResponse | None = None


# --- Stage 4: AI Task Lifecycle & Bounded Planning ----------------------------------

TaskState = Literal[
    "created",
    "qualifying",
    "context_building",
    "analyzing",
    "planning",
    "awaiting_execution",
    "executing",
    "validating",
    "awaiting_review",
    "approved",
    "rejected",
    "revision_requested",
    "completed",
    "failed",
    "cancelled",
    "expired",
]
RecommendedPlanAction = Literal["proceed", "request_more_context", "reject"]
EstimatedComplexity = Literal["trivial", "small", "medium", "large"]


class ExecutionBudget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_tokens: int = Field(default=60_000, ge=1_000, le=500_000)
    max_wall_seconds: int = Field(default=600, ge=30, le=3600)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_cost_usd: float = Field(default=2.0, ge=0.0, le=50.0)
    used_tokens: int = Field(default=0, ge=0)
    used_seconds: int = Field(default=0, ge=0)
    used_cost_usd: float = Field(default=0.0, ge=0.0)


class TaskScopeControls(BaseModel):
    single_issue_only: bool = True
    pinned_commit_sha: str
    allowed_paths: list[str] = Field(default_factory=list)
    prohibited_actions: list[str] = Field(
        default_factory=lambda: [
            "host_shell_execution",
            "host_docker_socket",
            "github_write_without_approval",
            "secret_access",
            "auto_merge",
        ]
    )
    competing_pr_checked: bool = False
    required_validation_checks: list[str] = Field(default_factory=list)


class StructuredTaskPlan(BaseModel):
    problem_statement: str = Field(min_length=1, max_length=2000)
    confirmed_facts: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    insufficient_context: bool = False
    recommended_action: RecommendedPlanAction = "proceed"
    expected_behavior: str = Field(min_length=1, max_length=1500)
    acceptance_criteria: list[str] = Field(default_factory=list)
    proposed_approach: list[str] = Field(default_factory=list)
    files_likely_to_change: list[str] = Field(default_factory=list)
    files_must_not_change: list[str] = Field(default_factory=list)
    tests_to_add_or_modify: list[str] = Field(default_factory=list)
    validation_commands: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    estimated_complexity: EstimatedComplexity = "small"
    required_permissions: list[str] = Field(default_factory=list)
    budget: ExecutionBudget
    planner_provider: str = "deterministic-evidence"


class TaskCreate(BaseModel):
    """Create a bounded contribution task from a pinned RepoContext."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    context_id: uuid.UUID
    opportunity_id: uuid.UUID | None = None
    github_url: str | None = Field(default=None, max_length=500)
    title: str = Field(min_length=1, max_length=500)
    task_description: str = Field(default="", max_length=8000)
    allowed_paths: list[str] = Field(default_factory=list, max_length=25)
    budget: ExecutionBudget | None = None

    @field_validator("title", mode="after")
    @classmethod
    def _clean_title(cls, value: str) -> str:
        cleaned = _single_line(value)
        if not cleaned:
            raise ValueError("title must contain visible characters.")
        return cleaned

    @field_validator("task_description", mode="after")
    @classmethod
    def _clean_description(cls, value: str) -> str:
        return _multi_line(value) or ""


class TaskPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    provider: str | None = Field(default=None, max_length=64)
    allowed_paths: list[str] | None = Field(default=None, max_length=25)


class TaskExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    agent: str | None = Field(default=None, max_length=64)
    repair_context: str | None = Field(default=None, max_length=6000)
    # Set only by the trusted workflow worker. PrivateAttr keeps this recovery
    # checkpoint out of the public request/response schema.
    _resume_checkpoint: dict[str, Any] | None = PrivateAttr(default=None)


class PatchArtifactMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=300)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    media_type: Literal[
        "image/png", "image/gif", "image/jpeg", "image/webp", "image/bmp", "image/x-icon"
    ]
    size_bytes: int = Field(ge=1, le=1_048_576)


class PatchMetadata(BaseModel):
    diff_text: str = ""
    patch_sha256: str
    changed_files: list[str] = Field(default_factory=list)
    added_lines: int = Field(default=0, ge=0)
    deleted_lines: int = Field(default=0, ge=0)
    artifacts: list[PatchArtifactMetadata] = Field(default_factory=list, max_length=12)


class ValidationCheckResult(BaseModel):
    command: str
    category: str = "test"
    status: Literal["passed", "failed", "skipped", "error"]
    exit_code: int | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_ms: int = Field(default=0, ge=0)
    passed_count: int = Field(default=0, ge=0)
    failed_count: int = Field(default=0, ge=0)
    skipped_count: int = Field(default=0, ge=0)
    tool_version: str | None = None
    output_excerpt: str = ""


class SecretFinding(BaseModel):
    pattern_name: str
    file_path: str
    line_number: int = Field(ge=1)
    detail: str


class SandboxResourceUsage(BaseModel):
    cpu_ms: int = Field(default=0, ge=0)
    peak_memory_mb: int = Field(default=0, ge=0)
    disk_mb: int = Field(default=0, ge=0)
    wall_seconds: int = Field(default=0, ge=0)


class ValidationReport(BaseModel):
    overall_status: Literal["passed", "failed", "incomplete"]
    patch_sha256: str
    checks: list[ValidationCheckResult] = Field(default_factory=list)
    secret_findings: list[SecretFinding] = Field(default_factory=list)
    scope_findings: list[str] = Field(default_factory=list)
    quality_warnings: list[str] = Field(default_factory=list)
    blocking_issues: list[str] = Field(default_factory=list)
    workspace_id: uuid.UUID | None = None
    cleanup_verified: bool = False
    resource_usage: SandboxResourceUsage = Field(default_factory=SandboxResourceUsage)
    validated_at: datetime


class SandboxWorkspaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_id: uuid.UUID
    repository_full_name: str
    pinned_commit_sha: str
    runtime_profile: str
    status: str
    cleanup_status: str
    limits: dict = Field(default_factory=dict)
    resource_usage: dict = Field(default_factory=dict)
    exit_code: int | None = None
    logs_excerpt: str | None = None
    started_at: datetime | None = None
    destroyed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class SandboxWorkspaceListResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=20, ge=1, le=100)
    items: list[SandboxWorkspaceResponse]


class SandboxQuotaResponse(BaseModel):
    period_month: str
    provider: str
    configured: bool
    free_tier_mode: bool = True
    used_cpu_ms: int = Field(default=0, ge=0)
    monthly_cpu_limit_ms: int = Field(ge=1)
    remaining_cpu_ms: int = Field(default=0, ge=0)
    total_runs_this_month: int = Field(default=0, ge=0)
    monthly_run_limit: int = Field(ge=1)
    user_runs_this_month: int = Field(default=0, ge=0)
    per_user_monthly_run_limit: int = Field(ge=1)
    active_sandboxes: int = Field(default=0, ge=0)
    max_concurrent_sandboxes: int = Field(ge=1)
    soft_warning: bool = False
    circuit_breaker_tripped: bool = False
    circuit_breaker_reason: str | None = None
    accounting_note: str


class TaskAuditEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_id: uuid.UUID
    event_type: str
    from_state: str | None = None
    to_state: str | None = None
    actor: str
    # GitHub login for ``user:<uuid>`` actors that resolve to the task owner; None for
    # system/worker actors. Lets the UI show "@login" instead of an internal UUID.
    actor_login: str | None = None
    details: dict = Field(default_factory=dict)
    created_at: datetime

    @field_validator("created_at", mode="after")
    @classmethod
    def _assume_utc(cls, value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    opportunity_id: uuid.UUID | None = None
    context_id: uuid.UUID | None = None
    repository_full_name: str
    issue_number: int | None = None
    github_url: str
    pinned_commit_sha: str
    title: str
    task_description: str
    state: TaskState
    execution_plan: StructuredTaskPlan | None = None
    scope_controls: TaskScopeControls
    agent_provider: str | None = None
    agent_model: str | None = None
    run_id: str | None = None
    budget: ExecutionBudget
    retry_count: int
    patch_metadata: PatchMetadata | None = None
    validation_results: ValidationReport | None = None
    error_detail: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", "started_at", "ended_at", mode="after")
    @classmethod
    def _assume_utc_opt(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class AnalysisFinding(BaseModel):
    rule_id: str
    category: Literal["ci_security", "container_security", "supply_chain", "untrusted_content"]
    severity: Literal["low", "medium", "high"]
    confidence: Literal["low", "medium", "high"]
    file_path: str
    line_number: int = Field(default=1, ge=1)
    evidence: str
    remediation: str
    confirmed: bool = False
    caveat: str


class TaskApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    patch_sha256: str = Field(min_length=64, max_length=64)
    comment: str = Field(default="", max_length=2000)
    waive_validation: bool = False
    waiver_reason: str | None = Field(default=None, max_length=1000)


class TaskDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    comment: str = Field(min_length=1, max_length=2000)


class TaskApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_id: uuid.UUID
    decision: Literal["approved", "rejected", "revision_requested"]
    patch_sha256: str | None = None
    validation_waived: bool = False
    waiver_reason: str | None = None
    comment: str = ""
    actor: str
    created_at: datetime

    @field_validator("created_at", mode="after")
    @classmethod
    def _assume_utc(cls, value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class CreatePullRequestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=3, max_length=200)
    body: str = Field(default="", max_length=8000)
    branch_name: str | None = Field(default=None, min_length=3, max_length=120)
    base_branch: str | None = Field(default=None, min_length=1, max_length=120)


class PullRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_id: uuid.UUID
    approval_id: uuid.UUID
    repository_full_name: str
    fork_full_name: str
    branch_name: str
    pr_number: int
    pr_url: str
    title: str
    body: str
    patch_sha256: str
    draft: bool
    pr_state: Literal["open", "closed", "merged"]
    ci_status: Literal["pending", "success", "failure", "unknown"]
    maintainer_outcome: Literal["pending", "changes_requested", "approved", "merged", "closed"]
    last_synced_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", "last_synced_at", mode="after")
    @classmethod
    def _assume_utc_opt(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class PullRequestListResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=20, ge=1, le=100)
    items: list[PullRequestResponse]


class UserPreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    preferred_languages: list[str] = Field(default_factory=list, max_length=15)
    preferred_topics: list[str] = Field(default_factory=list, max_length=20)
    excluded_repositories: list[str] = Field(default_factory=list, max_length=50)
    daily_task_limit: int = Field(default=5, ge=1, le=100)
    default_max_tokens: int = Field(default=40_000, ge=1_000, le=500_000)
    default_max_wall_seconds: int = Field(default=600, ge=30, le=3600)
    schedule_enabled: bool = True
    autonomous_workflow_enabled: bool = True
    schedule_cron: str = Field(default="0 9 * * *", min_length=5, max_length=64)
    ci_monitor_enabled: bool = False
    ci_repair_enabled: bool = False
    ci_monitor_cron: str = Field(default="30 17 * * *", min_length=5, max_length=64)
    retention_days: int = Field(default=90, ge=7, le=365)

    @field_validator("ci_monitor_cron", mode="after")
    @classmethod
    def _validate_ci_monitor_cron(cls, value: str) -> str:
        if len(value.split()) != 5 or not croniter.is_valid(value):
            raise ValueError(
                "CI monitor schedule must be a valid five-field cron expression (UTC)."
            )
        iterator = croniter(value, datetime(2026, 1, 1, tzinfo=UTC))
        occurrences = [iterator.get_next(datetime) for _ in range(8)]
        if any(
            (later - earlier) < timedelta(hours=6)
            for earlier, later in itertools.pairwise(occurrences)
        ):
            raise ValueError("CI monitoring can run at most once every six hours.")
        return value

    @field_validator("schedule_cron", mode="after")
    @classmethod
    def _validate_schedule_cron(cls, value: str) -> str:
        if len(value.split()) != 5 or not croniter.is_valid(value):
            raise ValueError("Schedule must be a valid five-field cron expression (UTC).")
        iterator = croniter(value, datetime(2026, 1, 1, tzinfo=UTC))
        occurrences = [iterator.get_next(datetime) for _ in range(8)]
        if any(
            (later - earlier) < timedelta(hours=6)
            for earlier, later in itertools.pairwise(occurrences)
        ):
            raise ValueError("Autonomous discovery can run at most once every six hours.")
        return value


class UserPreferenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    preferred_languages: list[str] = Field(default_factory=list)
    preferred_topics: list[str] = Field(default_factory=list)
    excluded_repositories: list[str] = Field(default_factory=list)
    daily_task_limit: int
    default_max_tokens: int
    default_max_wall_seconds: int
    schedule_enabled: bool
    autonomous_workflow_enabled: bool
    schedule_cron: str
    ci_monitor_enabled: bool
    ci_repair_enabled: bool
    ci_monitor_cron: str
    retention_days: int
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", mode="after")
    @classmethod
    def _assume_utc_dates(cls, value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class DiscoveryQueueRequest(BaseModel):
    """Queue a bounded scan that can create at most two contribution workflows."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(default="good first issue", min_length=2, max_length=120)
    language: str | None = Field(
        default=None,
        min_length=1,
        max_length=40,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9+#. -]{0,49}$",
    )
    repository: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$",
    )
    label: Literal["good first issue", "help wanted", "bug"] | None = None
    limit: int = Field(default=8, ge=1, le=10)
    max_tasks: int = Field(default=1, ge=1, le=2)
    selected_issue_urls: list[str] = Field(default_factory=list, max_length=2)

    @field_validator("query", mode="after")
    @classmethod
    def _validate_query(cls, value: str) -> str:
        if len(value.strip()) < 2 or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError(
                "Query must contain at least two visible characters and no control characters."
            )
        return value.strip()

    @field_validator("selected_issue_urls", mode="after")
    @classmethod
    def _validate_selected_issue_urls(cls, values: list[str]) -> list[str]:
        canonical = [parse_opportunity_url("issue", value).canonical_url for value in values]
        return list(dict.fromkeys(canonical))


class BackgroundJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    job_type: Literal["scheduled_discovery", "pr_status_sync", "retention_cleanup"]
    idempotency_key: str | None = Field(default=None, min_length=3, max_length=160)
    payload: dict[str, Any] = Field(default_factory=dict)


class BackgroundJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_type: str
    idempotency_key: str | None = None
    status: Literal["queued", "running", "succeeded", "failed", "cancelled", "dead_letter"]
    payload: dict = Field(default_factory=dict)
    result: dict | None = None
    error_detail: str | None = None
    attempts: int
    max_attempts: int
    cancel_requested: bool
    run_after: datetime
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None

    @field_validator("run_after", "created_at", "updated_at", "completed_at", mode="after")
    @classmethod
    def _assume_utc_job(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class BackgroundJobListResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=20, ge=1, le=100)
    items: list[BackgroundJobResponse]


class MetricsSummaryResponse(BaseModel):
    total_tasks: int
    completed_tasks: int
    failed_tasks: int
    validation_passed_tasks: int
    total_pull_requests: int
    merged_pull_requests: int
    closed_pull_requests: int
    total_tokens_used: int
    total_wall_seconds: int
    total_cost_usd: float


class TaskDetailResponse(TaskResponse):
    audit_events: list[TaskAuditEventResponse] = Field(default_factory=list)
    approvals: list[TaskApprovalResponse] = Field(default_factory=list)
    pull_request: PullRequestResponse | None = None


class TaskListResponse(BaseModel):
    total_count: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=20, ge=1, le=100)
    items: list[TaskResponse]


# --- Durable contribution orchestration ---------------------------------------------
class WorkflowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_id: uuid.UUID
    status: Literal["queued", "running", "paused", "completed", "failed", "cancelled"]
    current_stage: str
    autonomy_policy: Literal["review_before_submit", "autonomous_pr_submission"]
    policy_version: int
    correlation_id: str
    retry_count: int
    max_retries: int
    last_error: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowStageRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    stage_name: str
    stage_version: int
    attempt: int
    status: Literal["queued", "running", "succeeded", "failed", "skipped", "cancelled"]
    input_data: dict = Field(default_factory=dict)
    output_data: dict | None = None
    evidence: dict = Field(default_factory=dict)
    error_detail: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowDetailResponse(WorkflowResponse):
    stage_runs: list[WorkflowStageRunResponse] = Field(default_factory=list)
