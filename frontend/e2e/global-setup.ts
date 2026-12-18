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

  // Provision the harness tenant through the real self-serve flow: metering
  // refuses tenants that were never provisioned (ADR-0011), so a hand-minted
  // JWT is no longer enough to drive the data plane.
  const { accessToken } = await provisionTenant();
  fs.writeFileSync(path.resolve(__pw_dirname, ".auth-token"), accessToken, "utf-8");
  console.log("[e2e] harness tenant provisioned; access token written");
  await seedCorpusIfEmpty(accessToken);
}

/**
 * Create a tenant the way a customer would: signup -> verify-email -> login ->
 * activate the Starter plan through the fake-provider webhook (the local stack
 * runs BILLING_PROVIDER=fake, so no money is ever involved).
 */
async function provisionTenant(): Promise<{ tenantId: string; accessToken: string }> {
  const stamp = crypto.randomBytes(4).toString("hex");
  const email = `e2e-prodtest-${stamp}@example.com`;
  const password = `e2e-prodtest-${stamp}-long-password`;
  const signup = await fetch(`${API_URL}/v1/auth/signup`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password, organization_name: "E2E Prodtest" }),
  });
  if (signup.status !== 201) {
    throw new Error(`[e2e] signup failed: ${signup.status} ${await signup.text()}`);
  }
  const body = (await signup.json()) as { tenant_id: string; verification_token?: string };
  if (body.verification_token) {
    const verify = await fetch(`${API_URL}/v1/auth/verify-email`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: body.verification_token }),
    });
    if (verify.status !== 204) {
      throw new Error(`[e2e] verify-email failed: ${verify.status} ${await verify.text()}`);
    }
  }
  const login = await fetch(`${API_URL}/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (login.status !== 200) {
    throw new Error(`[e2e] login failed: ${login.status} ${await login.text()}`);
  }
  const accessToken = ((await login.json()) as { access_token: string }).access_token;
  const activate = await fetch(`${API_URL}/v1/billing/dev/simulate`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${accessToken}` },
    body: JSON.stringify({
      tenant_id: body.tenant_id,
      event_type: "subscription.activated",
      plan_id: "starter",
    }),
  });
  if (activate.status !== 202) {
    throw new Error(`[e2e] plan activation failed: ${activate.status} ${await activate.text()}`);
  }
  // The webhook applies synchronously; poll briefly so a slow store can never
  // turn into a flaky 429 one request later.
  const deadline = Date.now() + 10_000;
  while (Date.now() < deadline) {
    const plan = await fetch(`${API_URL}/v1/plan`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    if (plan.status === 200 && ((await plan.json()) as { id?: string }).id === "starter") {
      return { tenantId: body.tenant_id, accessToken };
    }
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`[e2e] starter plan did not apply to tenant ${body.tenant_id}`);
}

/** The canonical seeded document every browser test targets. */
export const SEED_TITLE = "Acme Employee Handbook";

/**
 * CI boots a FRESH stack with zero documents; the browser tests target a
 * known seeded document. Upload the committed handbook fixture once when the
 * tenant is empty and wait for its generated dataset.
 */
async function seedCorpusIfEmpty(token: string): Promise<void> {
  const listing = await fetch(`${API_URL}/v1/documents?limit=1`, {
    headers: { Authorization: `Bearer ${token}` },
  }).then((r) => r.json() as Promise<{ pagination?: { total_count?: number } }>);
  if ((listing.pagination?.total_count ?? 0) > 0) {
    console.log("[e2e] tenant already has documents; skipping the seed upload");
    return;
  }
  console.log("[e2e] empty tenant; uploading the handbook seed corpus...");
  const pdf = fs.readFileSync(
    path.resolve(__pw_dirname, "../../e2e/fixtures/employee_handbook.pdf"),
  );
  const form = new FormData();
  form.append("file", new Blob([new Uint8Array(pdf)], { type: "application/pdf" }), "employee_handbook.pdf");
  form.append("title", SEED_TITLE);
  form.append("domain", "hr-policy");
  form.append("residency_region", "GLOBAL");
  const res = await fetch(`${API_URL}/v1/documents`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: form,
  });
  if (!res.ok) {
    throw new Error(`[e2e] seed upload failed: ${res.status} ${await res.text()}`);
  }
  // Wait until the generated Q&A dataset is in (the quiz tests need pairs).
  const deadline = Date.now() + 180_000;
  while (Date.now() < deadline) {
    const docs = await fetch(`${API_URL}/v1/documents?limit=5`, {
      headers: { Authorization: `Bearer ${token}` },
    }).then((r) => r.json() as Promise<{ data?: Array<{ qa_pair_count?: number }> }>);
    const seeded = (docs.data ?? []).find((d) => (d.qa_pair_count ?? 0) > 0);
    if (seeded !== undefined) {
      console.log("[e2e] seed corpus ready with Q&A pairs");
      return;
    }
    await new Promise((r) => setTimeout(r, 2000));
  }
  throw new Error("[e2e] seed corpus never produced Q&A pairs");
}

// The spawned stack is left running on purpose: the suite reuses it, and
// `python e2e/local_stack.py stop --port 8000` tears it down explicitly.
