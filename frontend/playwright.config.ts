import { defineConfig, devices } from "@playwright/test";
import path from "node:path";
import { fileURLToPath } from "node:url";
const __pw_dirname = path.dirname(fileURLToPath(import.meta.url));

/**
 * Deep end-to-end browser suite (Playwright) for the RAG refinement SPA.
 *
 * The suite drives the REAL product against the REAL local stack:
 *   - API:    http://localhost:8000 (python e2e/local_stack.py, expected to be
 *             running; the global setup boots it when missing)
 *   - SPA:    http://localhost:5173 (vite dev server, auto-started here)
 *
 * Auth is minted from the stack's JWT secrets (same scheme the prodtest
 * harness uses) and injected as sessionStorage before the app loads, so every
 * test starts signed in without walking the sign-in screen unless the test is
 * specifically about signing in.
 */

const API_PORT = Number(process.env.E2E_API_PORT ?? 8000);
const SPA_PORT = Number(process.env.E2E_SPA_PORT ?? 5173);
const API_URL = `http://localhost:${API_PORT}`;
const SPA_URL = `http://localhost:${SPA_PORT}`;
const STACK_ENV = path.resolve(__pw_dirname, "../e2e/.local/stack.json");

export default defineConfig({
  testDir: "./e2e",
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false, // shared stack state; keep tests ordered per worker
  workers: 1,
  retries: process.env.CI ? 2 : 0,
  reporter: [
    ["list"],
    ["html", { open: "never", outputFolder: "playwright-report" }],
  ],
  use: {
    baseURL: SPA_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
    actionTimeout: 15_000,
    navigationTimeout: 30_000,
  },
  projects: [
    { name: "chromium-desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    { name: "chromium-mobile", use: { ...devices["Pixel 7"] } },
  ],
  globalSetup: "./e2e/global-setup.ts",
  webServer: {
    command: `npm run dev -- --port ${SPA_PORT} --strictPort`,
    url: SPA_URL,
    reuseExistingServer: true,
    cwd: path.resolve(__pw_dirname),
    timeout: 60_000,
    // Point the SPA at the same API the suite drives (apiBaseUrl reads this).
    env: { VITE_API_BASE_URL: API_URL },
  },
});
