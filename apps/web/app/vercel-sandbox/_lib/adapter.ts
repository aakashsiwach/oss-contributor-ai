import { createHash, timingSafeEqual } from "node:crypto";
import { getVercelOidcToken } from "@vercel/oidc";
import { Sandbox, type NetworkPolicy } from "@vercel/sandbox";

export const DEFAULT_VERCEL_SANDBOX_IMAGE = "vercel/sandbox/universal";
export const HOBBY_MAX_TIMEOUT_MS = 45 * 60 * 1000;
export const DEFAULT_SANDBOX_TIMEOUT_MS = 5 * 60 * 1000;
export const DEFAULT_VCPUS = 1;
export const MAX_OUTPUT_CHARS = 65_536;
export const MAX_FILE_BYTES = 1_048_576;
export const MAX_ARTIFACT_FILES = 12;
export const MAX_ARTIFACT_BATCH_BYTES = 5 * 1024 * 1024;

export const BLOCKED_SUBNETS_CIDR = [
  "10.0.0.0/8",
  "172.16.0.0/12",
  "192.168.0.0/16",
  "127.0.0.0/8",
  "::1/128",
  "169.254.0.0/16",
  "fe80::/10",
] as const;

export const ALLOWED_PACKAGE_DOMAINS = [
  "registry.npmjs.org",
  "registry.yarnpkg.com",
  "pypi.org",
  "files.pythonhosted.org",
  "index.crates.io",
  "static.crates.io",
  "proxy.golang.org",
  "sum.golang.org",
] as const;

const FORBIDDEN_CMD_RE = /[;&|`$<>()\r\n]/;
const FORBIDDEN_EXECUTABLES = new Set([
  "sh",
  "bash",
  "zsh",
  "dash",
  "curl",
  "wget",
  "nc",
  "netcat",
  "ssh",
  "scp",
  "sftp",
  "sudo",
  "su",
  "chmod",
  "chown",
  "mkfs",
  "dd",
  "mount",
  "umount",
]);

const SECRET_ENV_KEY_RE =
  /(TOKEN|SECRET|PASSWORD|PRIVATE_KEY|API_KEY|ENCRYPTION|DATABASE_URL|AWS_|GITHUB_|VERCEL_OIDC)/i;

export class AdapterPolicyError extends Error {
  readonly statusCode: number;
  constructor(message: string, statusCode = 400) {
    super(message);
    this.name = "AdapterPolicyError";
    this.statusCode = statusCode;
  }
}

export interface AdapterJsonResult {
  status: number;
  body: Record<string, unknown>;
}

export interface SandboxTelemetry {
  vcpus: number | null;
  memoryMb: number | null;
  activeCpuUsageMs: number | null;
  totalActiveCpuDurationMs: number | null;
  totalDurationMs: number | null;
  ingressBytes: number | null;
  egressBytes: number | null;
}

export interface CommandLike {
  cmdId: string;
  exitCode: number | null;
  durationMs?: number;
  output?: (stream?: "stdout" | "stderr" | "both") => Promise<string>;
  stdout: () => Promise<string>;
  stderr: () => Promise<string>;
  wait: () => Promise<{ exitCode: number; durationMs?: number }>;
  kill: (signal?: "SIGTERM" | "SIGKILL" | "SIGINT") => Promise<void>;
}

export interface SandboxInstanceLike {
  name: string;
  status: string;
  cwd: string;
  vcpus?: number;
  memory?: number;
  image?: string;
  activeCpuUsageMs?: number;
  totalActiveCpuDurationMs?: number;
  totalDurationMs?: number;
  networkTransfer?: { ingress: number; egress: number };
  totalIngressBytes?: number;
  totalEgressBytes?: number;
  runCommand: (params: {
    cmd: string;
    args?: string[];
    cwd?: string;
    env?: Record<string, string>;
    detached: true;
    timeoutMs?: number;
  }) => Promise<CommandLike>;
  getCommand: (cmdId: string) => Promise<CommandLike>;
  writeFiles: (files: { path: string; content: Buffer | string; mode?: number }[]) => Promise<void>;
  readFileToBuffer: (file: { path: string; cwd?: string }) => Promise<Buffer | null>;
  updateNetworkPolicy: (policy: NetworkPolicy) => Promise<NetworkPolicy>;
  stop: () => Promise<unknown>;
  delete: (opts?: { deleteOrphanSnapshots?: boolean }) => Promise<void>;
}

export interface SandboxSdkClient {
  create: (params: Record<string, unknown>) => Promise<SandboxInstanceLike>;
  get: (params: { name: string } & Record<string, unknown>) => Promise<SandboxInstanceLike>;
}

export interface AdapterEnv {
  runnerToken?: string;
  vercelToken?: string;
  vercelProjectId?: string;
  vercelTeamId?: string;
  vercelOidcToken?: string;
  sandboxImage?: string;
}

export function readAdapterEnv(env: Partial<NodeJS.ProcessEnv> = process.env, request?: Request): AdapterEnv {
  return {
    runnerToken: env.SANDBOX_RUNNER_TOKEN?.trim() || undefined,
    vercelToken: env.VERCEL_TOKEN?.trim() || undefined,
    vercelProjectId: env.VERCEL_PROJECT_ID?.trim() || undefined,
    vercelTeamId: env.VERCEL_TEAM_ID?.trim() || undefined,
    vercelOidcToken: request?.headers.get("x-vercel-oidc-token")?.trim() || env.VERCEL_OIDC_TOKEN?.trim() || undefined,
    sandboxImage: env.VERCEL_SANDBOX_IMAGE?.trim() || DEFAULT_VERCEL_SANDBOX_IMAGE,
  };
}

function sha256Digest(value: string): Buffer {
  return createHash("sha256").update(value, "utf8").digest();
}

export function verifyBearerToken(
  authHeader: string | null,
  env: AdapterEnv,
): { ok: true } | { ok: false; status: 401 | 503; detail: string } {
  if (!env.runnerToken) {
    return {
      ok: false,
      status: 503,
      detail: "Sandbox control-plane token (SANDBOX_RUNNER_TOKEN) is not configured.",
    };
  }
  if (!authHeader || !authHeader.startsWith("Bearer ")) {
    return {
      ok: false,
      status: 401,
      detail: "Missing or malformed Bearer authorization header.",
    };
  }
  const presented = authHeader.slice("Bearer ".length).trim();
  if (!presented) {
    return { ok: false, status: 401, detail: "Empty Bearer token." };
  }
  const match = timingSafeEqual(sha256Digest(presented), sha256Digest(env.runnerToken));
  if (!match) {
    return { ok: false, status: 401, detail: "Invalid sandbox runner token." };
  }
  return { ok: true };
}

export async function resolveVercelCredentials(
  env: AdapterEnv,
  getOidcToken: () => Promise<string> = getVercelOidcToken,
): Promise<Record<string, string>> {
  if (env.vercelToken && env.vercelProjectId && env.vercelTeamId) {
    return {
      token: env.vercelToken,
      projectId: env.vercelProjectId,
      teamId: env.vercelTeamId,
    };
  }
  if (env.vercelOidcToken) {
    return {};
  }
  try {
    // The API worker calls this Vercel Function with its own bearer token, not with
    // a Vercel OIDC header. Retrieve the short-lived deployment identity from the
    // function request context so the Sandbox SDK can use its supported OIDC flow.
    const oidcToken = await getOidcToken();
    if (oidcToken) {
      env.vercelOidcToken = oidcToken;
      return {};
    }
  } catch {
    // Keep credential diagnostics content-free; never expose a token or SDK internals.
  }
  throw new AdapterPolicyError(
    "Vercel Sandbox credentials missing: configure Vercel OIDC for this project or set VERCEL_TOKEN, VERCEL_PROJECT_ID, and VERCEL_TEAM_ID.",
    503,
  );
}

export function validateSandboxImage(image?: string, envDefault?: string): string {
  const candidate = (image || envDefault || DEFAULT_VERCEL_SANDBOX_IMAGE).trim();
  if (
    !candidate ||
    candidate.length > 200 ||
    /\s/.test(candidate) ||
    candidate.includes("..")
  ) {
    throw new AdapterPolicyError("Invalid sandbox image reference.");
  }
  const isManaged = candidate.startsWith("vercel/sandbox/") && /^[a-z0-9:/._-]+$/i.test(candidate);
  const isDigestPinned = /@sha256:[0-9a-f]{64}$/i.test(candidate);
  if (!isManaged && !isDigestPinned) {
    throw new AdapterPolicyError(
      "Sandbox image must be a Vercel managed image or SHA-256 digest-pinned image.",
    );
  }
  return candidate;
}

function decodeURIComponentSafe(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    throw new AdapterPolicyError("Malformed percent-encoding in sandbox path.");
  }
}

export function sanitizeSandboxPath(rawPath: string): string {
  const trimmed = rawPath.trim();
  if (!trimmed || trimmed.length > 300 || trimmed.includes("\0") || trimmed.includes("\\")) {
    throw new AdapterPolicyError(`Unsafe sandbox path '${rawPath}'.`);
  }
  const decoded = decodeURIComponentSafe(trimmed);
  const parts = decoded.split("/").filter(Boolean);
  if (parts.length === 0 || parts.some((p) => p === "." || p === "..")) {
    throw new AdapterPolicyError(`Path traversal is prohibited in sandbox path '${rawPath}'.`);
  }
  const normalized = decoded.startsWith("/") ? `/${parts.join("/")}` : parts.join("/");
  if (normalized.startsWith("/")) {
    if (
      normalized !== "/vercel/sandbox" &&
      !normalized.startsWith("/vercel/sandbox/")
    ) {
      throw new AdapterPolicyError(
        `Absolute paths outside /vercel/sandbox are prohibited ('${rawPath}').`,
      );
    }
  }
  return normalized;
}

function decodeAndVerifyImageArtifact(path: string, rawBase64: string, expectedSha256: string): Buffer {
  if (!rawBase64 || rawBase64.length > Math.ceil(MAX_FILE_BYTES / 3) * 4 + 4) {
    throw new AdapterPolicyError(`Artifact '${path}' is empty or exceeds ${MAX_FILE_BYTES} bytes.`);
  }
  if (!/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(rawBase64)) {
    throw new AdapterPolicyError(`Artifact '${path}' is not valid canonical base64.`);
  }
  const content = Buffer.from(rawBase64, "base64");
  if (!content.length || content.length > MAX_FILE_BYTES || content.toString("base64") !== rawBase64) {
    throw new AdapterPolicyError(`Artifact '${path}' is empty, non-canonical or too large.`);
  }
  const extension = path.toLowerCase().slice(path.lastIndexOf("."));
  const signatures: Record<string, (buffer: Buffer) => boolean> = {
    ".png": (b) => b.length >= 8 && b.subarray(0, 8).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])),
    ".gif": (b) => b.length >= 6 && (b.subarray(0, 6).toString("ascii") === "GIF87a" || b.subarray(0, 6).toString("ascii") === "GIF89a"),
    ".jpg": (b) => b.length >= 3 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff,
    ".jpeg": (b) => b.length >= 3 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff,
    ".webp": (b) => b.length >= 12 && b.subarray(0, 4).toString("ascii") === "RIFF" && b.subarray(8, 12).toString("ascii") === "WEBP",
    ".bmp": (b) => b.length >= 2 && b.subarray(0, 2).toString("ascii") === "BM",
    ".ico": (b) => b.length >= 4 && b[0] === 0 && b[1] === 0 && b[2] === 1 && b[3] === 0,
  };
  const signatureCheck = signatures[extension];
  if (!signatureCheck || !signatureCheck(content)) {
    throw new AdapterPolicyError(`Artifact '${path}' does not match an allowed image file signature.`);
  }
  const digest = createHash("sha256").update(content).digest("hex");
  if (!/^[a-f0-9]{64}$/.test(expectedSha256) || !timingSafeEqual(Buffer.from(digest), Buffer.from(expectedSha256))) {
    throw new AdapterPolicyError(`Artifact '${path}' failed SHA-256 verification.`);
  }
  return content;
}

export function buildSafeNetworkPolicy(mode?: string): NetworkPolicy {
  if (!mode || mode === "deny-all") {
    return "deny-all";
  }
  if (mode === "registries") {
    return {
      allow: [...ALLOWED_PACKAGE_DOMAINS],
      subnets: {
        deny: [...BLOCKED_SUBNETS_CIDR],
      },
    };
  }
  throw new AdapterPolicyError(
    `Unsupported sandbox network policy mode '${mode}'. Only 'deny-all' or 'registries' is allowed.`,
  );
}

export function parseAndValidateCommand(input: {
  cmd: string;
  args?: string[];
  cwd?: string;
  env?: Record<string, string>;
  timeoutMs?: number;
}): {
  cmd: string;
  args: string[];
  cwd?: string;
  env: Record<string, string>;
  timeoutMs: number;
} {
  const cmd = (input.cmd || "").trim();
  const baseName = cmd.split("/").pop()?.toLowerCase() ?? "";
  if (!cmd || FORBIDDEN_CMD_RE.test(cmd) || FORBIDDEN_EXECUTABLES.has(baseName)) {
    throw new AdapterPolicyError(`Command executable '${cmd}' is blocked by sandbox policy.`);
  }
  const args = Array.isArray(input.args) ? input.args.map((a) => String(a)) : [];
  for (const arg of args) {
    if (arg.includes("\0") || FORBIDDEN_CMD_RE.test(arg)) {
      throw new AdapterPolicyError("Command arguments contain forbidden shell control characters.");
    }
    if (arg === "-rf" && cmd === "rm") {
      throw new AdapterPolicyError("Destructive recursive delete command is blocked.");
    }
  }
  const cwd = input.cwd ? sanitizeSandboxPath(input.cwd) : undefined;
  const safeEnv: Record<string, string> = {};
  if (input.env && typeof input.env === "object") {
    for (const [k, v] of Object.entries(input.env)) {
      if (SECRET_ENV_KEY_RE.test(k)) {
        continue;
      }
      safeEnv[k] = String(v);
    }
  }
  const requestedTimeout = Number(input.timeoutMs ?? DEFAULT_SANDBOX_TIMEOUT_MS);
  const timeoutMs = Number.isFinite(requestedTimeout)
    ? Math.max(1000, Math.min(HOBBY_MAX_TIMEOUT_MS, Math.round(requestedTimeout)))
    : DEFAULT_SANDBOX_TIMEOUT_MS;

  return { cmd, args, cwd, env: safeEnv, timeoutMs };
}

export function validateSourceRepo(source?: {
  type?: string;
  url?: string;
  revision?: string;
  depth?: number;
}): Record<string, unknown> | undefined {
  if (!source) return undefined;
  if (source.type !== "git" || typeof source.url !== "string") {
    throw new AdapterPolicyError("Only HTTPS GitHub repository sources are permitted.");
  }
  let parsed: URL;
  try {
    parsed = new URL(source.url);
  } catch {
    throw new AdapterPolicyError("Invalid repository source URL.");
  }
  if (
    parsed.protocol !== "https:" ||
    parsed.hostname.toLowerCase() !== "github.com" ||
    parsed.username ||
    parsed.password ||
    parsed.port ||
    parsed.search ||
    parsed.hash
  ) {
    throw new AdapterPolicyError(
      "Sandbox source URL must be a credential-free HTTPS GitHub repository URL without query or fragment.",
    );
  }

  const path = parsed.pathname;
  if (path.includes("%") || path.includes("\\")) {
    throw new AdapterPolicyError("Encoded or escaped repository source paths are prohibited.");
  }
  const segments = path.split("/").filter(Boolean);
  const repoName = segments[1]?.replace(/\.git$/i, "");
  if (
    segments.length !== 2 ||
    !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(segments[0]) ||
    !repoName ||
    !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(repoName)
  ) {
    throw new AdapterPolicyError("Sandbox source must identify exactly one GitHub owner/repository.");
  }
  if (typeof source.revision !== "string" || !/^[0-9a-f]{40}$/i.test(source.revision)) {
    throw new AdapterPolicyError("Sandbox source revision must be a full 40-character Git commit SHA.");
  }
  const requestedDepth = Number(source.depth ?? 1);
  if (!Number.isFinite(requestedDepth) || !Number.isInteger(requestedDepth)) {
    throw new AdapterPolicyError("Sandbox source depth must be a finite integer.");
  }
  return {
    type: "git",
    url: parsed.toString(),
    revision: source.revision.toLowerCase(),
    depth: Math.max(1, Math.min(5, requestedDepth)),
  };
}
export function truncateOutput(raw: string): { text: string; truncated: boolean } {
  if (raw.length <= MAX_OUTPUT_CHARS) {
    return { text: raw, truncated: false };
  }
  return {
    text: `${raw.slice(0, MAX_OUTPUT_CHARS)}\n...[truncated ${raw.length - MAX_OUTPUT_CHARS} chars]`,
    truncated: true,
  };
}

export function extractTelemetry(sandbox: SandboxInstanceLike): SandboxTelemetry {
  return {
    vcpus: sandbox.vcpus ?? null,
    memoryMb: sandbox.memory ?? null,
    activeCpuUsageMs: sandbox.activeCpuUsageMs ?? null,
    totalActiveCpuDurationMs: sandbox.totalActiveCpuDurationMs ?? null,
    totalDurationMs: sandbox.totalDurationMs ?? null,
    ingressBytes: sandbox.networkTransfer?.ingress ?? sandbox.totalIngressBytes ?? null,
    egressBytes: sandbox.networkTransfer?.egress ?? sandbox.totalEgressBytes ?? null,
  };
}

export function defaultSdkClient(): SandboxSdkClient {
  return {
    create: (params) =>
      Sandbox.create(params as Parameters<typeof Sandbox.create>[0]) as unknown as Promise<SandboxInstanceLike>,
    get: (params) =>
      Sandbox.get(params as Parameters<typeof Sandbox.get>[0]) as unknown as Promise<SandboxInstanceLike>,
  };
}

async function cleanupSandbox(
  sandbox: SandboxInstanceLike,
): Promise<{ verified: boolean; stopError?: string; deleteError?: string }> {
  let stopError: string | undefined;
  let deleteError: string | undefined;

  try {
    await sandbox.stop();
  } catch (error) {
    stopError = error instanceof Error ? error.message : "Sandbox stop failed.";
  }

  // Always attempt deletion, even when stop fails. Deletion is the final cleanup
  // boundary and also removes orphan snapshots.
  try {
    await sandbox.delete({ deleteOrphanSnapshots: true });
  } catch (error) {
    deleteError = error instanceof Error ? error.message : "Sandbox deletion failed.";
  }

  return { verified: deleteError === undefined, stopError, deleteError };
}

function errorResult(detail: string, status: number): AdapterJsonResult {
  return { status, body: { detail } };
}

export function authorizeRequest(
  request: Request,
  env: AdapterEnv = readAdapterEnv(process.env, request),
): { ok: true; env: AdapterEnv } | { ok: false; result: AdapterJsonResult } {
  const auth = verifyBearerToken(request.headers.get("authorization"), env);
  if (!auth.ok) {
    return { ok: false, result: errorResult(auth.detail, auth.status) };
  }
  return { ok: true, env };
}

export async function handleHealth(
  request: Request,
  env: AdapterEnv = readAdapterEnv(process.env, request),
): Promise<AdapterJsonResult> {
  const auth = authorizeRequest(request, env);
  if (!auth.ok) {
    return auth.result;
  }
  let credentialsConfigured = false;
  let credentialMode = "unconfigured";
  try {
    await resolveVercelCredentials(env);
    credentialsConfigured = true;
    credentialMode =
      env.vercelToken && env.vercelProjectId && env.vercelTeamId ? "pat" : "oidc";
  } catch {
    // Health remains readable while accurately reporting missing runner credentials.
  }
  return {
    status: 200,
    body: {
      status: credentialsConfigured ? "ok" : "degraded",
      provider: "vercel-sandbox",
      credentials_configured: credentialsConfigured,
      credential_mode: credentialMode,
      default_image: validateSandboxImage(undefined, env.sandboxImage),
      hobby_limits: {
        max_timeout_ms: HOBBY_MAX_TIMEOUT_MS,
        default_vcpus: DEFAULT_VCPUS,
        default_network_policy: "deny-all",
      },
    },
  };
}

export async function handleCreateSandbox(
  request: Request,
  sdk: SandboxSdkClient = defaultSdkClient(),
  env: AdapterEnv = readAdapterEnv(process.env, request),
): Promise<AdapterJsonResult> {
  const auth = authorizeRequest(request, env);
  if (!auth.ok) {
    return auth.result;
  }

  let body: Record<string, unknown>;
  try {
    body = (await request.json()) as Record<string, unknown>;
  } catch {
    return errorResult("Invalid JSON request body.", 400);
  }

  let creds: Record<string, string>;
  let image: string;
  let networkPolicy: NetworkPolicy;
  let source: Record<string, unknown> | undefined;
  let files: { path: string; content: Buffer | string; mode?: number }[] = [];
  let initialCmd: ReturnType<typeof parseAndValidateCommand> | null = null;
  let timeoutMs: number;
  let vcpus: number;

  try {
    creds = await resolveVercelCredentials(env);
    image = validateSandboxImage(
      typeof body.image === "string" ? body.image : undefined,
      env.sandboxImage,
    );
    networkPolicy = buildSafeNetworkPolicy(
      typeof body.networkMode === "string" ? body.networkMode : undefined,
    );
    source = validateSourceRepo(
      body.source as { type?: string; url?: string; revision?: string; depth?: number } | undefined,
    );
    timeoutMs = Math.max(
      10_000,
      Math.min(HOBBY_MAX_TIMEOUT_MS, Number(body.timeoutMs ?? DEFAULT_SANDBOX_TIMEOUT_MS)),
    );
    vcpus = Math.max(1, Math.min(2, Number(body.vcpus ?? DEFAULT_VCPUS)));

    if (Array.isArray(body.files)) {
      if (body.files.length > 32) {
        throw new AdapterPolicyError("Sandbox initialization accepts at most 32 files.");
      }
      const binaryItems = body.files.filter((item) => Boolean((item as Record<string, unknown>).contentBase64));
      if (binaryItems.length > MAX_ARTIFACT_FILES) {
        throw new AdapterPolicyError(`Sandbox initialization accepts at most ${MAX_ARTIFACT_FILES} binary image artifacts.`);
      }
      let artifactBytes = 0;
      files = body.files.map((item) => {
        const entry = item as { path?: string; content?: string; contentBase64?: string; sha256?: string; mode?: number };
        const safePath = sanitizeSandboxPath(String(entry.path ?? ""));
        if (typeof entry.contentBase64 === "string") {
          const content = decodeAndVerifyImageArtifact(safePath, entry.contentBase64, String(entry.sha256 ?? ""));
          artifactBytes += content.byteLength;
          if (artifactBytes > MAX_ARTIFACT_BATCH_BYTES) {
            throw new AdapterPolicyError(`Binary artifacts exceed the ${MAX_ARTIFACT_BATCH_BYTES}-byte aggregate limit.`);
          }
          return { path: safePath, content, mode: 0o644 };
        }
        if (typeof entry.content !== "string") {
          throw new AdapterPolicyError(`Uploaded file '${safePath}' must provide UTF-8 content or a verified image artifact.`);
        }
        const content = entry.content;
        if (Buffer.byteLength(content, "utf8") > MAX_FILE_BYTES) {
          throw new AdapterPolicyError(`Uploaded file '${safePath}' exceeds ${MAX_FILE_BYTES} bytes.`);
        }
        return { path: safePath, content, mode: entry.mode };
      });
    }
    if (body.command && typeof body.command === "object") {
      initialCmd = parseAndValidateCommand(
        body.command as {
          cmd: string;
          args?: string[];
          cwd?: string;
          env?: Record<string, string>;
          timeoutMs?: number;
        },
      );
    }
  } catch (err) {
    if (err instanceof AdapterPolicyError) {
      return errorResult(err.message, err.statusCode);
    }
    throw err;
  }

  const sandboxName =
    typeof body.name === "string" && /^[a-z0-9-]{4,63}$/.test(body.name)
      ? body.name
      : undefined;

  let sandbox: SandboxInstanceLike | null = null;
  try {
    sandbox = await sdk.create({
      ...creds,
      ...(sandboxName ? { name: sandboxName } : {}),
      ...(source ? { source } : {}),
      image,
      timeout: timeoutMs,
      resources: { vcpus },
      networkPolicy,
    });

    if (files.length > 0) {
      await sandbox.writeFiles(
        files.map((f) => ({ path: f.path, content: Buffer.isBuffer(f.content) ? f.content : Buffer.from(f.content, "utf8"), mode: f.mode })),
      );
    }

    let commandInfo: { cmdId: string; status: string } | null = null;
    if (initialCmd) {
      const cmd = await sandbox.runCommand({
        cmd: initialCmd.cmd,
        args: initialCmd.args,
        cwd: initialCmd.cwd,
        env: initialCmd.env,
        detached: true,
        timeoutMs: initialCmd.timeoutMs,
      });
      commandInfo = {
        cmdId: cmd.cmdId,
        status: cmd.exitCode === null ? "running" : cmd.exitCode === 0 ? "completed" : "failed",
      };
    }

    return {
      status: 201,
      body: {
        sandboxName: sandbox.name,
        status: sandbox.status,
        cwd: sandbox.cwd,
        image,
        networkMode: typeof body.networkMode === "string" ? body.networkMode : "deny-all",
        telemetry: extractTelemetry(sandbox),
        ...(commandInfo ? { command: commandInfo } : {}),
      },
    };
  } catch (err) {
    let cleanupDetail = "";
    if (sandbox) {
      const cleanup = await cleanupSandbox(sandbox);
      if (!cleanup.verified) {
        cleanupDetail = " Sandbox deletion failed; cleanup is unverified.";
      }
    }
    const detail = err instanceof Error ? err.message : "Failed to initialize Vercel Sandbox.";
    return errorResult(`${detail}${cleanupDetail}`, 502);
  }
}

export async function handleGetSandbox(
  request: Request,
  name: string,
  sdk: SandboxSdkClient = defaultSdkClient(),
  env: AdapterEnv = readAdapterEnv(process.env, request),
): Promise<AdapterJsonResult> {
  const auth = authorizeRequest(request, env);
  if (!auth.ok) {
    return auth.result;
  }
  try {
    const creds = await resolveVercelCredentials(env);
    const sandbox = await sdk.get({ name, ...creds });
    return {
      status: 200,
      body: {
        sandboxName: sandbox.name,
        status: sandbox.status,
        cwd: sandbox.cwd,
        telemetry: extractTelemetry(sandbox),
      },
    };
  } catch (err) {
    if (err instanceof AdapterPolicyError) {
      return errorResult(err.message, err.statusCode);
    }
    const detail = err instanceof Error ? err.message : "Sandbox lookup failed.";
    return errorResult(detail, 404);
  }
}

export async function handleRunCommand(
  request: Request,
  name: string,
  sdk: SandboxSdkClient = defaultSdkClient(),
  env: AdapterEnv = readAdapterEnv(process.env, request),
): Promise<AdapterJsonResult> {
  const auth = authorizeRequest(request, env);
  if (!auth.ok) {
    return auth.result;
  }
  let body: Record<string, unknown>;
  try {
    body = (await request.json()) as Record<string, unknown>;
  } catch {
    return errorResult("Invalid JSON request body.", 400);
  }

  let creds: Record<string, string>;
  let validatedCmd: ReturnType<typeof parseAndValidateCommand>;
  let nextPolicy: NetworkPolicy | null = null;
  try {
    creds = await resolveVercelCredentials(env);
    validatedCmd = parseAndValidateCommand({
      cmd: String(body.cmd ?? ""),
      args: Array.isArray(body.args) ? body.args.map(String) : [],
      cwd: typeof body.cwd === "string" ? body.cwd : undefined,
      env: (body.env as Record<string, string> | undefined) ?? undefined,
      timeoutMs: typeof body.timeoutMs === "number" ? body.timeoutMs : undefined,
    });
    if (typeof body.networkMode === "string") {
      nextPolicy = buildSafeNetworkPolicy(body.networkMode);
    }
  } catch (err) {
    if (err instanceof AdapterPolicyError) {
      return errorResult(err.message, err.statusCode);
    }
    throw err;
  }

  try {
    const sandbox = await sdk.get({ name, ...creds });
    if (nextPolicy !== null) {
      await sandbox.updateNetworkPolicy(nextPolicy);
    }
    const cmd = await sandbox.runCommand({
      cmd: validatedCmd.cmd,
      args: validatedCmd.args,
      cwd: validatedCmd.cwd,
      env: validatedCmd.env,
      detached: true,
      timeoutMs: validatedCmd.timeoutMs,
    });
    return {
      status: 202,
      body: {
        sandboxName: sandbox.name,
        cmdId: cmd.cmdId,
        status: cmd.exitCode === null ? "running" : cmd.exitCode === 0 ? "completed" : "failed",
        exitCode: cmd.exitCode,
      },
    };
  } catch (err) {
    const detail = err instanceof Error ? err.message : "Failed to start sandbox command.";
    return errorResult(detail, 502);
  }
}

export async function handleGetCommandStatus(
  request: Request,
  name: string,
  cmdId: string,
  sdk: SandboxSdkClient = defaultSdkClient(),
  env: AdapterEnv = readAdapterEnv(process.env, request),
): Promise<AdapterJsonResult> {
  const auth = authorizeRequest(request, env);
  if (!auth.ok) {
    return auth.result;
  }
  try {
    const creds = await resolveVercelCredentials(env);
    const sandbox = await sdk.get({ name, ...creds });
    const cmd = await sandbox.getCommand(cmdId);
    const finished = cmd.exitCode !== null;
    let stdout = "";
    let stderr = "";
    let truncated = false;
    if (finished) {
      const [rawOut, rawErr] = await Promise.all([cmd.stdout(), cmd.stderr()]);
      const outRes = truncateOutput(rawOut);
      const errRes = truncateOutput(rawErr);
      stdout = outRes.text;
      stderr = errRes.text;
      truncated = outRes.truncated || errRes.truncated;
    }
    const status = !finished ? "running" : cmd.exitCode === 0 ? "completed" : "failed";
    return {
      status: 200,
      body: {
        sandboxName: sandbox.name,
        cmdId: cmd.cmdId,
        status,
        exitCode: cmd.exitCode,
        durationMs: cmd.durationMs ?? null,
        stdout,
        stderr,
        truncated,
        telemetry: extractTelemetry(sandbox),
      },
    };
  } catch (err) {
    if (err instanceof AdapterPolicyError) {
      return errorResult(err.message, err.statusCode);
    }
    const detail = err instanceof Error ? err.message : "Failed to read command status.";
    return errorResult(detail, 404);
  }
}

export async function handleCancelCommand(
  request: Request,
  name: string,
  cmdId: string,
  sdk: SandboxSdkClient = defaultSdkClient(),
  env: AdapterEnv = readAdapterEnv(process.env, request),
): Promise<AdapterJsonResult> {
  const auth = authorizeRequest(request, env);
  if (!auth.ok) {
    return auth.result;
  }
  let signal: "SIGTERM" | "SIGKILL" | "SIGINT" = "SIGTERM";
  try {
    const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
    if (body.signal === "SIGKILL" || body.signal === "SIGINT") {
      signal = body.signal;
    }
  } catch {
    signal = "SIGTERM";
  }

  try {
    const creds = await resolveVercelCredentials(env);
    const sandbox = await sdk.get({ name, ...creds });
    const cmd = await sandbox.getCommand(cmdId);
    await cmd.kill(signal);
    return {
      status: 200,
      body: {
        sandboxName: sandbox.name,
        cmdId,
        status: "cancelled",
        signal,
      },
    };
  } catch (err) {
    if (err instanceof AdapterPolicyError) {
      return errorResult(err.message, err.statusCode);
    }
    const detail = err instanceof Error ? err.message : "Failed to cancel command.";
    return errorResult(detail, 502);
  }
}

export async function handleFiles(
  request: Request,
  name: string,
  sdk: SandboxSdkClient = defaultSdkClient(),
  env: AdapterEnv = readAdapterEnv(process.env, request),
): Promise<AdapterJsonResult> {
  const auth = authorizeRequest(request, env);
  if (!auth.ok) {
    return auth.result;
  }
  let body: Record<string, unknown>;
  try {
    body = (await request.json()) as Record<string, unknown>;
  } catch {
    return errorResult("Invalid JSON request body.", 400);
  }

  let creds: Record<string, string>;
  let writeItems: { path: string; content: Buffer; mode?: number }[] = [];
  let readPaths: string[] = [];
  try {
    creds = await resolveVercelCredentials(env);
    if (Array.isArray(body.write)) {
      writeItems = body.write.map((entry) => {
        const item = entry as { path?: string; content?: string; mode?: number };
        const safePath = sanitizeSandboxPath(String(item.path ?? ""));
        const content = String(item.content ?? "");
        if (Buffer.byteLength(content, "utf8") > MAX_FILE_BYTES) {
          throw new AdapterPolicyError(`File '${safePath}' exceeds ${MAX_FILE_BYTES} bytes.`);
        }
        return { path: safePath, content: Buffer.from(content, "utf8"), mode: item.mode };
      });
    }
    if (Array.isArray(body.read)) {
      readPaths = body.read.map((p) => sanitizeSandboxPath(String(p)));
    }
  } catch (err) {
    if (err instanceof AdapterPolicyError) {
      return errorResult(err.message, err.statusCode);
    }
    throw err;
  }

  try {
    const sandbox = await sdk.get({ name, ...creds });
    if (writeItems.length > 0) {
      await sandbox.writeFiles(writeItems);
    }
    const downloaded: Record<string, { content: string | null; truncated: boolean }> = {};
    for (const filePath of readPaths) {
      const buf = await sandbox.readFileToBuffer({ path: filePath });
      if (buf === null) {
        downloaded[filePath] = { content: null, truncated: false };
      } else {
        const res = truncateOutput(buf.toString("utf8"));
        downloaded[filePath] = { content: res.text, truncated: res.truncated };
      }
    }
    return {
      status: 200,
      body: {
        sandboxName: sandbox.name,
        writtenCount: writeItems.length,
        files: downloaded,
      },
    };
  } catch (err) {
    const detail = err instanceof Error ? err.message : "Sandbox file operation failed.";
    return errorResult(detail, 502);
  }
}

export async function handleStopSandbox(
  request: Request,
  name: string,
  sdk: SandboxSdkClient = defaultSdkClient(),
  env: AdapterEnv = readAdapterEnv(process.env, request),
): Promise<AdapterJsonResult> {
  const auth = authorizeRequest(request, env);
  if (!auth.ok) {
    return auth.result;
  }
  try {
    const creds = await resolveVercelCredentials(env);
    const sandbox = await sdk.get({ name, ...creds });
    const telemetry = extractTelemetry(sandbox);
    const cleanup = await cleanupSandbox(sandbox);
    if (!cleanup.verified) {
      return errorResult(
        `Sandbox '${name}' could not be deleted; cleanup is unverified.`,
        502,
      );
    }
    return {
      status: 200,
      body: {
        sandboxName: name,
        status: "stopped",
        cleanupVerified: true,
        ...(cleanup.stopError ? { stopWarning: cleanup.stopError } : {}),
        telemetry,
      },
    };
  } catch (err) {
    if (err instanceof AdapterPolicyError) {
      return errorResult(err.message, err.statusCode);
    }
    const detail = err instanceof Error ? err.message : "Failed to stop sandbox.";
    return errorResult(detail, 502);
  }
}
