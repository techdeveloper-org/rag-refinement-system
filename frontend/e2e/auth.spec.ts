import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "./fixtures";
import { openLibrary } from "./fixtures";

const TOKEN_FILE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), ".auth-token");

/**
 * The SPA's default gate is the email/password account screen (SaaS
 * self-serve); the personal bearer-token screen lives behind the
 * "Sign in with a token" fallback. Navigate there first.
 */
async function openTokenSignIn(page: import("@playwright/test").Page): Promise<void> {
  await page.goto("/");
  await page.getByRole("button", { name: /sign in with a token/i }).click();
}

test.describe("auth: sign-in gate", () => {
  test("an unsigned-in visitor sees the sign-in screen, not the library", async ({ page }) => {
    // No credential injection: this test uses a bare context.
    await page.addInitScript(() => {
      window.sessionStorage.clear();
    });
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /sign in/i })).toBeVisible();
    await expect(page.getByRole("heading", { name: /document library/i })).toBeHidden();
  });

  test("a garbage token is rejected with the visible problem message", async ({ page }) => {
    await page.addInitScript(() => {
      window.sessionStorage.clear();
    });
    await openTokenSignIn(page);
    const input = page.getByLabel(/bearer token/i);
    await input.fill("not-a-real-token");
    await page.getByRole("button", { name: /verify & sign in/i }).click();
    await expect(page.getByText(/rejected/i)).toBeVisible({ timeout: 20_000 });
  });

  test("a valid token signs in via the UI and survives a reload", async ({ page }) => {
    // NOTE: no init scripts here - a context is already fresh per test, and
    // an init script would re-run on reload and wipe the credential the app
    // just stored (that exact race failed the first CI run).
    await openTokenSignIn(page);
    const input = page.getByLabel(/bearer token/i);
    const token = fs.readFileSync(TOKEN_FILE, "utf-8").trim();
    await input.fill(token);
    await page.getByRole("button", { name: /verify & sign in/i }).click();
    await expect(page.getByRole("heading", { name: /document library/i })).toBeVisible({ timeout: 20_000 });
    await page.reload();
    await expect(page.getByRole("heading", { name: /document library/i })).toBeVisible();
  });

  test("sign out clears the stored credential", async ({ page, signedIn }) => {
    void signedIn; // init script injects the credential
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /document library/i })).toBeVisible();
    await page.getByRole("button", { name: /sign out/i }).click();
    await expect(page.getByRole("heading", { name: /sign in/i })).toBeVisible();
    // The credential must actually be gone from storage. (A reload assertion
    // would be meaningless here: the fixture's init script re-injects the
    // token on every navigation by design.)
    const stored = await page.evaluate(() => window.sessionStorage.getItem("rag_refinement_jwt"));
    expect(stored).toBeNull();
  });
});

test.describe("auth: signed-in smoke", () => {
  test("library loads with documents and the design system renders", async ({ page, signedIn }) => {
    await openLibrary(page);
    // The display face is wired through the token system (our code), not
    // whether Google's CDN answered this run: the heading must COMPUTE to
    // the Fraunces-first family list.
    const headingFont = await page.evaluate(
      () => getComputedStyle(document.querySelector("h1") as HTMLElement).fontFamily,
    );
    expect(headingFont).toContain("Fraunces");
    const docCount = ((await signedIn.apiGet("/v1/documents?limit=1")) as { pagination?: { total_count?: number } })
      .pagination?.total_count ?? 0;
    expect(docCount).toBeGreaterThan(0);
  });
});
