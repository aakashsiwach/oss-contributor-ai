import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import {
  type AdapterEnv,
  BLOCKED_SUBNETS_CIDR,
  type CommandLike,
  DEFAULT_VERCEL_SANDBOX_IMAGE,
  HOBBY_MAX_TIMEOUT_MS,
  MAX_ARTIFACT_FILES,
  MAX_FILE_BYTES,
  MAX_OUTPUT_CHARS,
  type SandboxInstanceLike,
  type SandboxSdkClient,
  buildSafeNetworkPolicy,
  handleCancelCommand,
  handleCreateSandbox,
  handleFiles,
  handleGetCommandStatus,
  handleHealth,
  handleRunCommand,
  handleStopSandbox,
  parseAndValidateCommand,
  readAdapterEnv,
  resolveVercelCredentials,
  sanitizeSandboxPath,
  validateSandboxImage,
  validateSourceRepo,
} from "./adapter";

const AUTH_ENV: AdapterEnv = {
  runnerToken: "super-secret-runner-token",
  vercelToken: "vc_tok_123",
  vercelProjectId: "prj_123",
  vercelTeamId: "team_123",
  sandboxImage: DEFAULT_VERCEL_SANDBOX_IMAGE,
};

function makeRequest(url: string, options?: { method?: string; token?: string; body?: unknown; vercelOidcToken?: string }) {
  const headers: Record<string, string> = {};
  if (options?.token) {
    headers.authorization = `Bearer ${options.token}`;
  }
  if (options?.vercelOidcToken) {
    headers["x-vercel-oidc-token"] = options.vercelOidcToken;
  }
  if (options?.body !== undefined) {
    headers["content-type"] = "application/json";
  }
  return new Request(url, {
    method: options?.method ?? "GET",
    headers,
    ...(options?.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
  });
}

function createFakeSdk(overrides?: {
  onCreate?: (params: Record<string, unknown>) => void;
  exitCode?: number | null;
  stdout?: string;
  throwOnWriteFiles?: boolean;
  throwOnStop?: boolean;
  throwOnDelete?: boolean;
}): {
  sdk: SandboxSdkClient;
  state: {
    stopped: boolean;
    deleted: boolean;
    killedSignals: string[];
    lastPolicy: unknown;
    written: unknown[];
  };
} {
  const state = {
    stopped: false,
    deleted: false,
    killedSignals: [] as string[],
    lastPolicy: null as unknown,
    written: [] as unknown[],
  };

  const cmdObj: CommandLike = {
    cmdId: "cmd-abc-123",
    exitCode: overrides?.exitCode === undefined ? null : overrides.exitCode,
    durationMs: 420,
    stdout: async () => overrides?.stdout ?? "pytest passed",
    stderr: async () => "",
    wait: async () => ({ exitCode: overrides?.exitCode ?? 0, durationMs: 420 }),
    kill: async (sig = "SIGTERM") => {
      state.killedSignals.push(sig);
    },
  };

  const instance: SandboxInstanceLike = {
    name: "sbx-oss-001",
    status: "running",
    cwd: "/vercel/sandbox",
    vcpus: 1,
    memory: 2048,
    activeCpuUsageMs: 310,
    totalActiveCpuDurationMs: 310,
    totalDurationMs: 620,
    networkTransfer: { ingress: 1024, egress: 0 },
    runCommand: async (params) => {
      if (params.env && ("GITHUB_TOKEN" in params.env || "VERCEL_OIDC_TOKEN" in params.env)) {
        throw new Error("Secret env var leaked into sandbox!");
      }
      return cmdObj;
    },
    getCommand: async () => cmdObj,
    writeFiles: async (files) => {
      if (overrides?.throwOnWriteFiles) {
        throw new Error("disk write failed");
      }
      state.written.push(...files);
    },
    readFileToBuffer: async () => Buffer.from("patch-verified-output", "utf8"),
    updateNetworkPolicy: async (policy) => {
      state.lastPolicy = policy;
      return policy;
    },
    stop: async () => {
      state.stopped = true;
      if (overrides?.throwOnStop) throw new Error("stop failed");
      return {};
    },
    delete: async () => {
      state.deleted = true;
      if (overrides?.throwOnDelete) throw new Error("delete failed");
    },
  };

  return {
    state,
    sdk: {
      create: async (params) => {
        overrides?.onCreate?.(params);
        return instance;
      },
      get: async () => instance,
    },
  };
}

test("adapter health fails closed (503) when SANDBOX_RUNNER_TOKEN is missing", async () => {
  const res = await handleHealth(makeRequest("http://localhost/vercel-sandbox/health"), {});
  assert.equal(res.status, 503);
});

test("adapter rejects invalid or missing Bearer token with 401", async () => {
  const resMissing = await handleHealth(
    makeRequest("http://localhost/vercel-sandbox/health"),
    AUTH_ENV,
  );
  assert.equal(resMissing.status, 401);

  const resWrong = await handleHealth(
    makeRequest("http://localhost/vercel-sandbox/health", { token: "wrong-token" }),
    AUTH_ENV,
  );
  assert.equal(resWrong.status, 401);

  const resOk = await handleHealth(
    makeRequest("http://localhost/vercel-sandbox/health", { token: AUTH_ENV.runnerToken }),
    AUTH_ENV,
  );
  assert.equal(resOk.status, 200);
  assert.equal(resOk.body.credentials_configured, true);
  assert.equal(resOk.body.default_image, DEFAULT_VERCEL_SANDBOX_IMAGE);
});

test("adapter resolves a runtime OIDC token when the worker request has no OIDC header", async () => {
  const env = readAdapterEnv({
    SANDBOX_RUNNER_TOKEN: AUTH_ENV.runnerToken,
    VERCEL_SANDBOX_IMAGE: DEFAULT_VERCEL_SANDBOX_IMAGE,
  });

  const credentials = await resolveVercelCredentials(
    env,
    async () => "short-lived-vercel-oidc-token",
  );

  assert.deepEqual(credentials, {});
  assert.equal(env.vercelOidcToken, "short-lived-vercel-oidc-token");
});

test("adapter reports missing OIDC without leaking resolver details", async () => {
  const env = readAdapterEnv({
    SANDBOX_RUNNER_TOKEN: AUTH_ENV.runnerToken,
  });

  await assert.rejects(
    resolveVercelCredentials(env, async () => {
      throw new Error("token detail must not escape");
    }),
    (error: unknown) =>
      error instanceof Error &&
      error.message.includes("Vercel Sandbox credentials missing") &&
      !error.message.includes("token detail"),
  );
});

test("adapter recognizes Vercel's per-request OIDC header when no static token is configured", async () => {
  const request = makeRequest("http://localhost/vercel-sandbox/health", {
    token: AUTH_ENV.runnerToken,
    vercelOidcToken: "test-oidc-jwt",
  });
  const env = readAdapterEnv(
    {
      SANDBOX_RUNNER_TOKEN: AUTH_ENV.runnerToken,
      VERCEL_SANDBOX_IMAGE: DEFAULT_VERCEL_SANDBOX_IMAGE,
    },
    request,
  );

  const res = await handleHealth(request, env);
  assert.equal(res.status, 200);
  assert.equal(res.body.credentials_configured, true);
  assert.equal(res.body.credential_mode, "oidc");
});

test("policy helpers reject path traversal, unsafe images, forbidden cmds, and unsafe network modes", () => {
  assert.throws(() => sanitizeSandboxPath("../../etc/passwd"));
  assert.throws(() => sanitizeSandboxPath("%2e%2e/secrets.txt"));
  assert.throws(() => sanitizeSandboxPath("/etc/shadow"));
  assert.equal(
    sanitizeSandboxPath("/vercel/sandbox/tests/test_app.py"),
    "/vercel/sandbox/tests/test_app.py",
  );
  assert.equal(sanitizeSandboxPath("src/index.ts"), "src/index.ts");

  assert.throws(() => validateSandboxImage("ubuntu:latest"));
  assert.equal(validateSandboxImage("vercel/sandbox/python:3.14"), "vercel/sandbox/python:3.14");

  assert.throws(() => parseAndValidateCommand({ cmd: "curl", args: ["http://169.254.169.254/"] }));
  assert.throws(() => parseAndValidateCommand({ cmd: "pytest", args: ["tests; rm -rf /"] }));
  assert.throws(() => parseAndValidateCommand({ cmd: "bash", args: ["-c", "id"] }));
  const parsed = parseAndValidateCommand({
    cmd: "pytest",
    args: ["-q"],
    env: { CI: "1", GITHUB_TOKEN: "ghp_secret", VERCEL_OIDC_TOKEN: "oidc" },
    timeoutMs: 99_999_999,
  });
  assert.equal(parsed.timeoutMs, HOBBY_MAX_TIMEOUT_MS);
  assert.deepEqual(parsed.env, { CI: "1" });

  assert.equal(buildSafeNetworkPolicy("deny-all"), "deny-all");
  const regPolicy = buildSafeNetworkPolicy("registries") as {
    allow?: string[];
    subnets?: { deny?: string[] };
  };
  assert.ok(regPolicy.allow?.includes("registry.npmjs.org"));
  assert.ok(!regPolicy.allow?.some((host) => host.includes("github") || host.includes("*")));
  assert.ok(regPolicy.subnets?.deny?.includes("169.254.0.0/16"));
  assert.equal(regPolicy.subnets?.deny?.length, BLOCKED_SUBNETS_CIDR.length);
  assert.throws(() => buildSafeNetworkPolicy("allow-all"));
});

test("repository sources require a canonical credential-free GitHub URL and pinned commit", () => {
  const sha = "0123456789abcdef0123456789abcdef01234567";
  assert.deepEqual(
    validateSourceRepo({
      type: "git",
      url: "https://github.com/octocat/Hello-World.git",
      revision: sha,
      depth: 2,
    }),
    {
      type: "git",
      url: "https://github.com/octocat/Hello-World.git",
      revision: sha,
      depth: 2,
    },
  );

  const invalidSources = [
    { type: "git", url: "https://github.com/octocat/Hello-World.git" },
    { type: "git", url: "https://github.com/octocat/Hello-World.git", revision: "main" },
    { type: "git", url: "https://user:password@github.com/octocat/Hello-World.git", revision: sha },
    { type: "git", url: "https://github.com/octocat/Hello-World.git?token=secret", revision: sha },
    { type: "git", url: "https://github.com/octocat/Hello-World.git/extra", revision: sha },
    { type: "git", url: "https://github.com/octocat%2Fother/Hello-World.git", revision: sha },
  ];
  for (const source of invalidSources) {
    assert.throws(() => validateSourceRepo(source as Parameters<typeof validateSourceRepo>[0]));
  }

  assert.throws(() =>
    validateSourceRepo({
      type: "git",
      url: "https://github.com/octocat/Hello-World.git",
      revision: sha,
      depth: Number.NaN,
    }),
  );
});

test("sandbox image artifacts require scoped paths, matching signatures and exact SHA-256", async () => {
  const png = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00]);
  const contentBase64 = png.toString("base64");
  const sha256 = createHash("sha256").update(png).digest("hex");
  const sdk = createFakeSdk();
  const created = await handleCreateSandbox(
    makeRequest("http://localhost/vercel-sandbox/sandboxes", {
      method: "POST",
      token: AUTH_ENV.runnerToken,
      body: {
        files: [{
          path: "assets/birds/duck.png",
          contentBase64,
          sha256,
        }],
      },
    }),
    sdk.sdk,
    AUTH_ENV,
  );
  assert.equal(created.status, 201);
  assert.equal(sdk.state.written.length, 1);
  const written = sdk.state.written[0] as { path: string; content: Buffer };
  assert.equal(written.path, "assets/birds/duck.png");
  assert.ok(written.content.equals(png));
});

test("sandbox rejects image artifact traversal, wrong digest, wrong signature and size overflow", async () => {
  const png = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const contentBase64 = png.toString("base64");
  const sha256 = createHash("sha256").update(png).digest("hex");
  const invalidBodies = [
    { files: [{ path: "../../outside.png", contentBase64, sha256 }] },
    { files: [{ path: "assets/duck.png", contentBase64, sha256: "0".repeat(64) }] },
    { files: [{ path: "assets/duck.gif", contentBase64, sha256 }] },
    { files: [{ path: "assets/duck.png", contentBase64: Buffer.alloc(MAX_FILE_BYTES + 1, 1).toString("base64"), sha256 }] },
  ];
  for (const body of invalidBodies) {
    const result = await handleCreateSandbox(
      makeRequest("http://localhost/vercel-sandbox/sandboxes", {
        method: "POST",
        token: AUTH_ENV.runnerToken,
        body,
      }),
      createFakeSdk().sdk,
      AUTH_ENV,
    );
    assert.equal(result.status, 400);
  }
});

test("sandbox caps image artifact count and aggregate bytes", async () => {
  const bytes = Buffer.alloc(450_000);
  bytes.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const contentBase64 = bytes.toString("base64");
  const sha256 = createHash("sha256").update(bytes).digest("hex");
  const tooMany = Array.from({ length: MAX_ARTIFACT_FILES + 1 }, (_, index) => ({
    path: `assets/image-${index}.png`, contentBase64, sha256,
  }));
  const tooManyResult = await handleCreateSandbox(
    makeRequest("http://localhost/vercel-sandbox/sandboxes", {
      method: "POST", token: AUTH_ENV.runnerToken, body: { files: tooMany },
    }),
    createFakeSdk().sdk,
    AUTH_ENV,
  );
  assert.equal(tooManyResult.status, 400);

  const tooLargeBatch = Array.from({ length: 12 }, (_, index) => ({
    path: `assets/image-${index}.png`, contentBase64, sha256,
  }));
  const batchResult = await handleCreateSandbox(
    makeRequest("http://localhost/vercel-sandbox/sandboxes", {
      method: "POST", token: AUTH_ENV.runnerToken, body: { files: tooLargeBatch },
    }),
    createFakeSdk().sdk,
    AUTH_ENV,
  );
  assert.equal(batchResult.status, 400);
});

test("detached lifecycle: create -> runCommand -> poll status -> cancel -> stop/delete", async () => {
  let capturedPolicy: unknown = null;
  const runningSdk = createFakeSdk({
    onCreate: (p) => {
      capturedPolicy = p.networkPolicy;
    },
    exitCode: null,
  });

  const createRes = await handleCreateSandbox(
    makeRequest("http://localhost/vercel-sandbox/sandboxes", {
      method: "POST",
      token: AUTH_ENV.runnerToken,
      body: {
        source: {
          type: "git",
          url: "https://github.com/octocat/Hello-World.git",
          revision: "0123456789abcdef0123456789abcdef01234567",
          depth: 1,
        },
        files: [{ path: "patch.diff", content: "--- a/x\n+++ b/x\n" }],
        command: { cmd: "pytest", args: ["-q"] },
      },
    }),
    runningSdk.sdk,
    AUTH_ENV,
  );
  assert.equal(createRes.status, 201);
  assert.equal(capturedPolicy, "deny-all");
  assert.equal(createRes.body.sandboxName, "sbx-oss-001");
  assert.equal((createRes.body.command as { status: string }).status, "running");

  const runRes = await handleRunCommand(
    makeRequest("http://localhost/vercel-sandbox/sandboxes/sbx-oss-001/commands", {
      method: "POST",
      token: AUTH_ENV.runnerToken,
      body: { cmd: "ruff", args: ["check", "."], networkMode: "deny-all" },
    }),
    "sbx-oss-001",
    runningSdk.sdk,
    AUTH_ENV,
  );
  assert.equal(runRes.status, 202);
  assert.equal(runningSdk.state.lastPolicy, "deny-all");

  const hugeOut = "x".repeat(MAX_OUTPUT_CHARS + 500);
  const doneSdk = createFakeSdk({ exitCode: 0, stdout: hugeOut });
  const statusRes = await handleGetCommandStatus(
    makeRequest("http://localhost/vercel-sandbox/sandboxes/sbx-oss-001/commands/cmd-abc-123", {
      token: AUTH_ENV.runnerToken,
    }),
    "sbx-oss-001",
    "cmd-abc-123",
    doneSdk.sdk,
    AUTH_ENV,
  );
  assert.equal(statusRes.status, 200);
  assert.equal(statusRes.body.status, "completed");
  assert.equal(statusRes.body.truncated, true);
  assert.ok(String(statusRes.body.stdout).includes("...[truncated 500 chars]"));
  assert.equal((statusRes.body.telemetry as { activeCpuUsageMs: number }).activeCpuUsageMs, 310);

  const cancelRes = await handleCancelCommand(
    makeRequest("http://localhost/vercel-sandbox/sandboxes/sbx-oss-001/commands/cmd-abc-123", {
      method: "POST",
      token: AUTH_ENV.runnerToken,
      body: { signal: "SIGKILL" },
    }),
    "sbx-oss-001",
    "cmd-abc-123",
    doneSdk.sdk,
    AUTH_ENV,
  );
  assert.equal(cancelRes.status, 200);
  assert.deepEqual(doneSdk.state.killedSignals, ["SIGKILL"]);

  const filesRes = await handleFiles(
    makeRequest("http://localhost/vercel-sandbox/sandboxes/sbx-oss-001/files", {
      method: "POST",
      token: AUTH_ENV.runnerToken,
      body: { read: ["patch.diff"] },
    }),
    "sbx-oss-001",
    doneSdk.sdk,
    AUTH_ENV,
  );
  assert.equal(filesRes.status, 200);

  const stopRes = await handleStopSandbox(
    makeRequest("http://localhost/vercel-sandbox/sandboxes/sbx-oss-001/stop", {
      method: "POST",
      token: AUTH_ENV.runnerToken,
    }),
    "sbx-oss-001",
    doneSdk.sdk,
    AUTH_ENV,
  );
  assert.equal(stopRes.status, 200);
  assert.equal(doneSdk.state.stopped, true);
  assert.equal(doneSdk.state.deleted, true);
});

test("cleans up sandbox automatically when initial file write fails", async () => {
  const failing = createFakeSdk({ throwOnWriteFiles: true });
  const res = await handleCreateSandbox(
    makeRequest("http://localhost/vercel-sandbox/sandboxes", {
      method: "POST",
      token: AUTH_ENV.runnerToken,
      body: { files: [{ path: "patch.diff", content: "hi" }] },
    }),
    failing.sdk,
    AUTH_ENV,
  );
  assert.equal(res.status, 502);
  assert.equal(failing.state.stopped, true);
  assert.equal(failing.state.deleted, true);
});



test("sandbox deletion is attempted even when stop fails", async () => {
  const sdk = createFakeSdk({ throwOnStop: true });
  const res = await handleStopSandbox(
    makeRequest("http://localhost/vercel-sandbox/sandboxes/sbx-oss-001/stop", {
      method: "POST",
      token: AUTH_ENV.runnerToken,
    }),
    "sbx-oss-001",
    sdk.sdk,
    AUTH_ENV,
  );
  assert.equal(res.status, 200);
  assert.equal(res.body.cleanupVerified, true);
  assert.equal(sdk.state.stopped, true);
  assert.equal(sdk.state.deleted, true);
  assert.equal(typeof res.body.stopWarning, "string");
});

test("sandbox cleanup reports unverified when deletion fails", async () => {
  const sdk = createFakeSdk({ throwOnDelete: true });
  const res = await handleStopSandbox(
    makeRequest("http://localhost/vercel-sandbox/sandboxes/sbx-oss-001/stop", {
      method: "POST",
      token: AUTH_ENV.runnerToken,
    }),
    "sbx-oss-001",
    sdk.sdk,
    AUTH_ENV,
  );
  assert.equal(res.status, 502);
  assert.equal(String(res.body.detail).includes("cleanup is unverified"), true);
  assert.equal(sdk.state.stopped, true);
  assert.equal(sdk.state.deleted, true);
});
