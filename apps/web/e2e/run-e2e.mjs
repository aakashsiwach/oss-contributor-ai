import { spawn } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { startMockExternalsServer } from "./mock-externals.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const webDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(webDir, "..", "..");
const apiDir = path.join(repoRoot, "services", "api");

async function findFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      srv.close(() => resolve(addr.port));
    });
    srv.on("error", reject);
  });
}

async function waitForHttp(url, timeoutMs = 45_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok || res.status < 500) {
        return;
      }
    } catch {
      // Wait for server startup.
    }
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

function resolvePythonBin() {
  const winVenv = path.join(apiDir, ".venv", "Scripts", "python.exe");
  if (fs.existsSync(winVenv)) return winVenv;
  const nixVenv = path.join(apiDir, ".venv", "bin", "python");
  if (fs.existsSync(nixVenv)) return nixVenv;
  return process.env.PYTHON_BIN || "python3";
}

function runCommandSync(cmd, args, opts) {
  return new Promise((resolve, reject) => {
    const child = spawn(cmd, args, { ...opts, stdio: "inherit" });
    child.on("exit", (code) => {
      if (code === 0) resolve();
      else reject(new Error(`${cmd} ${args.join(" ")} exited with ${code}`));
    });
  });
}

async function main() {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "oss-e2e-"));
  const dbPath = path.join(tmpDir, "e2e.db").replace(/\\/g, "/");
  const databaseUrl = `sqlite:///${dbPath}`;
  const pythonBin = resolvePythonBin();
  const mock = await startMockExternalsServer();
  const apiPort = await findFreePort();
  const webPort = await findFreePort();
  const deadRedisPort = await findFreePort();
  const apiBase = `http://127.0.0.1:${apiPort}`;
  const webBase = `http://127.0.0.1:${webPort}`;

  const envApi = {
    ...process.env,
    DATABASE_URL: databaseUrl,
    GITHUB_API_URL: mock.url,
    GITHUB_OAUTH_URL: mock.url,
    GITHUB_CLIENT_ID: "e2e-github-client",
    GITHUB_CLIENT_SECRET: "e2e-github-client-secret",
    GITHUB_OAUTH_REDIRECT_URI: `${apiBase}/api/v1/auth/github/callback`,
    FRONTEND_URL: webBase,
    // E2E runs over local HTTP; use Lax cookies here. Production cross-site
    // sessions use SameSite=None; Secure=true behind HTTPS.
    SESSION_COOKIE_SAMESITE: "lax",
    SESSION_COOKIE_SECURE: "false",
    REQUIRE_USER_APPROVAL: "false",
    TOKEN_ENCRYPTION_KEY: crypto.randomBytes(32).toString("base64url"),
    // Exercise the same user-scoped workflow authorization as production.
    AUTH_REQUIRED: "true",
    EXECUTION_MODE: "AI_MODE",
    SANDBOX_RUNNER_URL: `${mock.url}/vercel-sandbox`,
    SANDBOX_RUNNER_TOKEN: "e2e-sandbox-token",
    SANDBOX_PROVIDER: "vercel",
    SANDBOX_POLL_INTERVAL_SECONDS: "0.1",
    E2E_MOCK_MODEL_PROVIDER: "true",
    WORKER_POLL_INTERVAL_SECONDS: "0.2",
    CORS_ORIGINS: `${webBase},http://localhost:${webPort}`,
    // Point at a closed port: the whole journey runs with Redis unreachable to prove
    // the API degrades to process-local rate limits instead of returning 503s.
    REDIS_URL: `redis://127.0.0.1:${deadRedisPort}/0`,
    RATE_LIMIT_REQUIRE_REDIS: "false",
  };

  let apiProc = null;
  let workerProc = null;
  let webProc = null;
  try {
    await runCommandSync(pythonBin, ["-m", "alembic", "upgrade", "head"], {
      cwd: apiDir,
      env: envApi,
    });
    // Seed only the GitHub identity. The browser journey configures and validates
    // the provider and Coding agent through the real API before discovery.
    await runCommandSync(pythonBin, [path.join(__dirname, "seed_e2e_user.py")], {
      cwd: apiDir,
      env: envApi,
    });

    apiProc = spawn(
      pythonBin,
      ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(apiPort)],
      { cwd: apiDir, env: envApi, stdio: "inherit" },
    );
    await waitForHttp(`${apiBase}/ready`);

    workerProc = spawn(pythonBin, ["-m", "app.worker"], {
      cwd: apiDir,
      env: envApi,
      stdio: "inherit",
    });

    const npxBin = process.platform === "win32" ? "npx.cmd" : "npx";
    const shellOpt = process.platform === "win32";
    const nextStartArgs = ["next", "dev", "--hostname", "127.0.0.1", "--port", String(webPort)];
    webProc = spawn(npxBin, nextStartArgs, {
      cwd: webDir,
      env: {
        ...process.env,
        NEXT_PUBLIC_API_BASE_URL: apiBase,
        NEXT_PUBLIC_USE_API_PROXY: "false",
        SANDBOX_RUNNER_URL: mock.url + "/vercel-sandbox",
        SANDBOX_RUNNER_TOKEN: "e2e-sandbox-token",
      },
      shell: shellOpt,
      stdio: "inherit",
    });
    await waitForHttp(webBase, 60_000);

    await runCommandSync(npxBin, ["playwright", "test"], {
      cwd: webDir,
      env: {
        ...process.env,
        E2E_WEB_URL: webBase,
        E2E_API_URL: apiBase,
        E2E_MOCK_URL: mock.url,
      },
      shell: shellOpt,
    });
  } finally {
    if (webProc) webProc.kill();
    if (workerProc) workerProc.kill();
    if (apiProc) apiProc.kill();
    await mock.close();
    await new Promise((r) => setTimeout(r, 400));
    try {
      fs.rmSync(tmpDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
    } catch {
      // Best-effort temp cleanup on Windows file locks.
    }
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
