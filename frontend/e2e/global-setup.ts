import { execSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
const __pw_dirname = path.dirname(fileURLToPath(import.meta.url));

const API_PORT = Number(process.env.E2E_API_PORT ?? 8000);
const API_URL = `http://localhost:${API_PORT}`;
const REPO_ROOT = path.resolve(__pw_dirname, "../..");
const STACK_ENV = path.resolve(REPO_ROOT, "e2e/.local/stack.json");

async function waitForHealth(timeoutMs: number): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${API_URL}/health`);
      if (res.ok) return true;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  return false;
}

/**
 * Ensure the local API stack is running and mint the JWT the suite signs in
 * with. The minted token is written to a session file the tests read via the
 * `auth` fixture.
 */
export default async function globalSetup(): Promise<void> {
  const healthy = await fetch(`${API_URL}/health`)
    .then((r) => r.ok)
    .catch(() => false);

  if (!healthy || !fs.existsSync(STACK_ENV)) {
    // Fresh environments (CI) have neither the stack nor its env file; the
    // start writes stack.json, so both conditions resolve together.
    console.log(`[e2e] starting the local stack on ${API_URL}...`);
    execSync(
      `python e2e/local_stack.py start --port ${API_PORT} --data-dir e2e/.local`,
      { cwd: REPO_ROOT, stdio: "inherit", timeout: 180_000 },
    );
    if (!(await waitForHealth(120_000))) {
      throw new Error(`[e2e] API failed to become healthy on ${API_URL}`);
    }
  }

  if (!fs.existsSync(STACK_ENV)) {
    throw new Error(`[e2e] missing ${STACK_ENV}; run the stack with --data-dir e2e/.local`);
  }

  const stack = JSON.parse(fs.readFileSync(STACK_ENV, "utf-8")) as {
    JWT_SECRET: string;
    JWT_ISSUER: string;
    JWT_AUDIENCE: string;
  };
  const now = Math.floor(Date.now() / 1000);
  const token = mintHs256Jwt(
    {
      sub: "playwright-runner",
      tenant_id: "tenant-prodtest",
      iss: stack.JWT_ISSUER,
      aud: stack.JWT_AUDIENCE,
      exp: now + 14400,
    },
    stack.JWT_SECRET,
  );
  fs.writeFileSync(path.resolve(__pw_dirname, ".auth-token"), token, "utf-8");
  console.log("[e2e] auth token minted for tenant-prodtest");
}

/** Mint an HS256 JWT with node's own crypto - no extra dependency. */
function mintHs256Jwt(
  claims: Record<string, unknown>,
  secret: string,
): string {
  const b64u = (value: object): string =>
    Buffer.from(JSON.stringify(value), "utf-8").toString("base64url");
  const header = b64u({ alg: "HS256", typ: "JWT" });
  const body = b64u(claims);
  const signature = crypto
    .createHmac("sha256", secret)
    .update(`${header}.${body}`)
    .digest("base64url");
  return `${header}.${body}.${signature}`;
}

// The spawned stack is left running on purpose: the suite reuses it, and
// `python e2e/local_stack.py stop --port 8000` tears it down explicitly.
