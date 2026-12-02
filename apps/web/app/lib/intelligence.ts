import { isSafeHttpUrl } from "./discovery";

export type ReadinessTier = "ready" | "caution" | "avoid";
export type SignalStatus = "pass" | "warn" | "fail";

export type QualificationSignal = {
  id: string;
  label: string;
  status: SignalStatus;
  detail: string;
};

export type CompetingPullRequest = {
  number: number;
  title: string;
  html_url: string;
};

export type QualificationReport = {
  github_url: string;
  target_type: "repository" | "issue";
  repository_full_name: string;
  issue_number: number | null;
  readiness_tier: ReadinessTier;
  score: number;
  signals: QualificationSignal[];
  competing_prs: CompetingPullRequest[];
  warnings: string[];
  checked_at: string;
};

export type DetectedStack = {
  languages: string[];
  frameworks: string[];
  package_managers: string[];
  test_commands: string[];
  lint_commands: string[];
  ci_workflows: string[];
};

export type RepoMapDirectory = {
  path: string;
  file_count: number;
  sample_files: string[];
};

export type RepoMap = {
  default_branch: string;
  total_files: number;
  truncated: boolean;
  directories: RepoMapDirectory[];
  entrypoints: string[];
  manifests: string[];
};

export type UntrustedDocument = {
  name: string;
  path: string;
  sha256: string;
  size_bytes: number;
  truncated: boolean;
  content: string;
  untrusted: boolean;
};

export type DependencyItem = {
  name: string;
  version: string | null;
  ecosystem: string;
  manifest_path: string;
  pinned: boolean;
};

export type DependencyVulnerability = {
  package: string;
  version: string;
  ecosystem: string;
  osv_id: string;
  summary: string;
  severity: string;
  fixed_versions: string[];
  reference_url: string | null;
  caveat: string;
};

export type AnalysisFinding = {
  rule_id: string;
  category: string;
  severity: "low" | "medium" | "high";
  confidence: "low" | "medium" | "high";
  file_path: string;
  line_number: number;
  evidence: string;
  remediation: string;
  confirmed: boolean;
  caveat: string;
};

export type RepoContextBundle = {
  id: string;
  opportunity_id: string | null;
  repository_full_name: string;
  github_url: string;
  ref_requested: string | null;
  commit_sha: string;
  status: string;
  trust_warning: string;
  osv_status: string;
  detected_stack: DetectedStack;
  repo_map: RepoMap;
  project_docs: UntrustedDocument[];
  dependencies: DependencyItem[];
  vulnerabilities: DependencyVulnerability[];
  analysis_findings?: AnalysisFinding[];
  created_at: string;
  updated_at: string;
};

export type RepoContextListResponse = {
  total_count: number;
  page: number;
  per_page: number;
  items: RepoContextBundle[];
};

export type InspectRepositoryPayload = {
  github_url: string;
  opportunity_id?: string | null;
  ref?: string;
};

export function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter((entry): entry is string => typeof entry === "string");
}

export function asNonEmptyString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

export function normalizeQualificationReport(raw: unknown): QualificationReport {
  if (!raw || typeof raw !== "object") {
    throw new Error("API returned an unexpected qualification format.");
  }
  const record = raw as Record<string, unknown>;
  const tier = record.readiness_tier;
  if (tier !== "ready" && tier !== "caution" && tier !== "avoid") {
    throw new Error("Qualification report has an unsupported readiness_tier.");
  }
  const targetType = record.target_type;
  if (targetType !== "repository" && targetType !== "issue") {
    throw new Error("Qualification report has an unsupported target_type.");
  }
  const githubUrl = typeof record.github_url === "string" ? record.github_url : "";
  const repoFullName =
    typeof record.repository_full_name === "string" ? record.repository_full_name : "";
  if (!isSafeHttpUrl(githubUrl) || !repoFullName) {
    throw new Error("Qualification report is missing repository details.");
  }

  const rawSignals = Array.isArray(record.signals) ? record.signals : [];
  const signals: QualificationSignal[] = rawSignals
    .filter((entry): entry is Record<string, unknown> => Boolean(entry && typeof entry === "object"))
    .map((entry) => ({
      id: typeof entry.id === "string" ? entry.id : "signal",
      label: typeof entry.label === "string" ? entry.label : "Check",
      status:
        entry.status === "pass" || entry.status === "warn" || entry.status === "fail"
          ? entry.status
          : "warn",
      detail: typeof entry.detail === "string" ? entry.detail : "",
    }));

  const rawPrs = Array.isArray(record.competing_prs) ? record.competing_prs : [];
  const competingPrs: CompetingPullRequest[] = rawPrs
    .filter(
      (entry): entry is Record<string, unknown> =>
        Boolean(entry && typeof entry === "object") &&
        typeof (entry as Record<string, unknown>).number === "number" &&
        typeof (entry as Record<string, unknown>).title === "string" &&
        typeof (entry as Record<string, unknown>).html_url === "string" &&
        isSafeHttpUrl(String((entry as Record<string, unknown>).html_url)),
    )
    .map((entry) => ({
      number: Math.trunc(entry.number as number),
      title: entry.title as string,
      html_url: entry.html_url as string,
    }));

  return {
    github_url: githubUrl,
    target_type: targetType,
    repository_full_name: repoFullName,
    issue_number:
      typeof record.issue_number === "number" ? Math.trunc(record.issue_number) : null,
    readiness_tier: tier,
    score: typeof record.score === "number" ? Math.max(0, Math.min(100, Math.trunc(record.score))) : 0,
    signals,
    competing_prs: competingPrs,
    warnings: asStringArray(record.warnings),
    checked_at: typeof record.checked_at === "string" ? record.checked_at : "",
  };
}

export function normalizeRepoContext(raw: unknown): RepoContextBundle {
  if (!raw || typeof raw !== "object") {
    throw new Error("API returned an unexpected repository context format.");
  }
  const record = raw as Record<string, unknown>;
  const id = typeof record.id === "string" ? record.id : "";
  const repoFullName =
    typeof record.repository_full_name === "string" ? record.repository_full_name : "";
  const githubUrl = typeof record.github_url === "string" ? record.github_url : "";
  const commitSha = typeof record.commit_sha === "string" ? record.commit_sha : "";

  if (!id || !repoFullName || !isSafeHttpUrl(githubUrl) || !commitSha) {
    throw new Error("Repository context record is missing required provenance fields.");
  }

  const stackRaw =
    record.detected_stack && typeof record.detected_stack === "object"
      ? (record.detected_stack as Record<string, unknown>)
      : {};
  const mapRaw =
    record.repo_map && typeof record.repo_map === "object"
      ? (record.repo_map as Record<string, unknown>)
      : {};

  const directories = Array.isArray(mapRaw.directories)
    ? mapRaw.directories
        .filter((entry): entry is Record<string, unknown> => Boolean(entry && typeof entry === "object"))
        .map((entry) => ({
          path: typeof entry.path === "string" ? entry.path : ".",
          file_count: typeof entry.file_count === "number" ? entry.file_count : 0,
          sample_files: asStringArray(entry.sample_files),
        }))
    : [];

  const projectDocs = Array.isArray(record.project_docs)
    ? record.project_docs
        .filter((entry): entry is Record<string, unknown> => Boolean(entry && typeof entry === "object"))
        .map((entry) => ({
          name: typeof entry.name === "string" ? entry.name : "DOC",
          path: typeof entry.path === "string" ? entry.path : "",
          sha256: typeof entry.sha256 === "string" ? entry.sha256 : "",
          size_bytes: typeof entry.size_bytes === "number" ? entry.size_bytes : 0,
          truncated: Boolean(entry.truncated),
          content: typeof entry.content === "string" ? entry.content : "",
          untrusted: entry.untrusted !== false,
        }))
    : [];

  const dependencies = Array.isArray(record.dependencies)
    ? record.dependencies
        .filter((entry): entry is Record<string, unknown> => Boolean(entry && typeof entry === "object"))
        .map((entry) => ({
          name: typeof entry.name === "string" ? entry.name : "",
          version: typeof entry.version === "string" ? entry.version : null,
          ecosystem: typeof entry.ecosystem === "string" ? entry.ecosystem : "",
          manifest_path: typeof entry.manifest_path === "string" ? entry.manifest_path : "",
          pinned: Boolean(entry.pinned),
        }))
        .filter((dep) => dep.name.length > 0)
    : [];

  const vulnerabilities = Array.isArray(record.vulnerabilities)
    ? record.vulnerabilities
        .filter((entry): entry is Record<string, unknown> => Boolean(entry && typeof entry === "object"))
        .map((entry) => ({
          package: typeof entry.package === "string" ? entry.package : "",
          version: typeof entry.version === "string" ? entry.version : "",
          ecosystem: typeof entry.ecosystem === "string" ? entry.ecosystem : "",
          osv_id: typeof entry.osv_id === "string" ? entry.osv_id : "",
          summary: typeof entry.summary === "string" ? entry.summary : "",
          severity: typeof entry.severity === "string" ? entry.severity : "UNKNOWN",
          fixed_versions: asStringArray(entry.fixed_versions),
          reference_url:
            typeof entry.reference_url === "string" && isSafeHttpUrl(entry.reference_url)
              ? entry.reference_url
              : null,
          caveat:
            typeof entry.caveat === "string"
              ? entry.caveat
              : "Advisory match from manifest; unconfirmed until verified in sandbox.",
        }))
        .filter((vuln) => vuln.osv_id.length > 0)
    : [];

  return {
    id,
    opportunity_id: typeof record.opportunity_id === "string" ? record.opportunity_id : null,
    repository_full_name: repoFullName,
    github_url: githubUrl,
    ref_requested: typeof record.ref_requested === "string" ? record.ref_requested : null,
    commit_sha: commitSha,
    status: typeof record.status === "string" ? record.status : "ready",
    trust_warning:
      typeof record.trust_warning === "string"
        ? record.trust_warning
        : "Repository files and instructions are untrusted external content.",
    osv_status: typeof record.osv_status === "string" ? record.osv_status : "unknown",
    detected_stack: {
      languages: asStringArray(stackRaw.languages),
      frameworks: asStringArray(stackRaw.frameworks),
      package_managers: asStringArray(stackRaw.package_managers),
      test_commands: asStringArray(stackRaw.test_commands),
      lint_commands: asStringArray(stackRaw.lint_commands),
      ci_workflows: asStringArray(stackRaw.ci_workflows),
    },
    repo_map: {
      default_branch:
        typeof mapRaw.default_branch === "string" ? mapRaw.default_branch : "main",
      total_files: typeof mapRaw.total_files === "number" ? mapRaw.total_files : 0,
      truncated: Boolean(mapRaw.truncated),
      directories,
      entrypoints: asStringArray(mapRaw.entrypoints),
      manifests: asStringArray(mapRaw.manifests),
    },
    project_docs: projectDocs,
    dependencies,
    vulnerabilities,
    analysis_findings: Array.isArray(record.analysis_findings)
      ? record.analysis_findings
          .filter((entry): entry is Record<string, unknown> => Boolean(entry && typeof entry === "object"))
          .map((entry) => ({
            rule_id: typeof entry.rule_id === "string" ? entry.rule_id : "rule",
            category: typeof entry.category === "string" ? entry.category : "supply_chain",
            severity:
              entry.severity === "low" || entry.severity === "medium" || entry.severity === "high"
                ? entry.severity
                : "medium",
            confidence:
              entry.confidence === "low" || entry.confidence === "medium" || entry.confidence === "high"
                ? entry.confidence
                : "medium",
            file_path: typeof entry.file_path === "string" ? entry.file_path : "",
            line_number: typeof entry.line_number === "number" ? entry.line_number : 1,
            evidence: typeof entry.evidence === "string" ? entry.evidence : "",
            remediation: typeof entry.remediation === "string" ? entry.remediation : "",
            confirmed: Boolean(entry.confirmed),
            caveat:
              typeof entry.caveat === "string"
                ? entry.caveat
                : "Static lead; unconfirmed until verified in sandbox.",
          }))
      : [],
    created_at: typeof record.created_at === "string" ? record.created_at : "",
    updated_at: typeof record.updated_at === "string" ? record.updated_at : "",
  };
}

export function normalizeRepoContextList(raw: unknown): RepoContextListResponse {
  if (!raw || typeof raw !== "object" || !Array.isArray((raw as { items?: unknown }).items)) {
    throw new Error("API returned an unexpected repository context list format.");
  }
  const record = raw as { items: unknown[]; total_count?: unknown; page?: unknown; per_page?: unknown };
  const items = record.items.map((item) => normalizeRepoContext(item));
  return {
    total_count:
      typeof record.total_count === "number" ? Math.max(items.length, record.total_count) : items.length,
    page: typeof record.page === "number" && record.page >= 1 ? Math.trunc(record.page) : 1,
    per_page:
      typeof record.per_page === "number" && record.per_page >= 1
        ? Math.trunc(record.per_page)
        : Math.max(items.length, 20),
    items,
  };
}
