import { test as base, expect, type Page } from "@playwright/test";
import fs from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { execSync } from "node:child_process";
const __pw_dirname = path.dirname(fileURLToPath(import.meta.url));

const API_PORT = Number(process.env.E2E_API_PORT ?? 8000);
export const API_URL = `http://localhost:${API_PORT}`;
const TOKEN_FILE = path.resolve(__pw_dirname, ".auth-token");
const REPO_ROOT = path.resolve(__pw_dirname, "../..");

export interface Auth {
  token: string;
  /** Authenticated API helper for direct API assertions/arrangement. */
  apiGet: (path: string) => Promise<Record<string, unknown>>;
  apiPost: (path: string, body?: unknown) => Promise<Record<string, unknown>>;
}

/** The signed-in session, injected into sessionStorage before the app boots. */
export const test = base.extend<{ signedIn: Auth }>({
  signedIn: async ({ context }, use) => {
    const token = fs.readFileSync(TOKEN_FILE, "utf-8").trim();
    const auth: Auth = {
      token,
      apiGet: async (path_) => {
        const res = await fetch(`${API_URL}${path_}`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        return (await res.json()) as Record<string, unknown>;
      },
      apiPost: async (path_, body) => {
        const res = await fetch(`${API_URL}${path_}`, {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: body === undefined ? undefined : JSON.stringify(body),
        });
        return (await res.json()) as Record<string, unknown>;
      },
    };
    await context.addInitScript(
      ([tokenValue]) => {
        window.sessionStorage.setItem("rag_refinement_jwt", tokenValue);
        window.sessionStorage.setItem("rag_refinement_cred_kind", "jwt");
      },
      [token],
    );
    await use(auth);
  },
});

export { expect };

/** Open the app signed in and wait for the library to render. */
export async function openLibrary(page: Page): Promise<void> {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /document library/i })).toBeVisible();
}

/** Build a real multi-page PDF for upload tests (deterministic content). */
export function buildPdf(pages: number, title = "Playwright Fixture"): Buffer {
  const script = [
    "import fitz",
    `doc = fitz.open()`,
    `for i in range(${pages}):`,
    `    page = doc.new_page()`,
    `    page.insert_text((72, 72), "${title}")`,
    `    page.insert_text((72, 100), "Section ${pages > 1 ? "{'%d}' % (i + 1)" : "1"}: The mileage reimbursement rate for business travel is 30 cents per kilometre, and the retention period for receipts is 35 days.")`,
    `doc.set_metadata({"title": "${title}"})`,
    `doc.save(r"${path.resolve(REPO_ROOT, "e2e/.pw-fixture.pdf")}")`,
  ].join("\n");
  fs.writeFileSync(path.resolve(REPO_ROOT, "e2e/.pw-build.py"), script, "utf-8");
  execSync("python e2e/.pw-build.py", { cwd: REPO_ROOT, stdio: "pipe" });
  return fs.readFileSync(path.resolve(REPO_ROOT, "e2e/.pw-fixture.pdf"));
}

/**
 * Open a document view by walking the library pagination to its card.
 * Resolves the target from the live API (first doc with a generated Q&A
 * dataset) so it works on both a fresh CI stack (the seed upload) and a
 * long-lived local stack.
 */
export async function openSeededDoc(page: Page, auth: Auth): Promise<void> {
  const listing = (await auth.apiGet("/v1/documents?limit=50")) as {
    data?: Array<{ title?: string; doc_id: string; qa_pair_count?: number }>;
  };
  const target = (listing.data ?? []).find((d) => (d.qa_pair_count ?? 0) > 0);
  if (target === undefined) {
    throw new Error("[e2e] no document with a generated dataset to open");
  }
  const title = target.title ?? target.doc_id;
  await openLibrary(page);
  // Wait for the first page's cards to actually render before judging
  // visibility - otherwise the walk races the library's own load skeleton
  // and clicks Next away from the page that holds the target.
  await expect(page.locator("article").first()).toBeVisible({ timeout: 30_000 });
  const card = page.getByRole("heading", { name: new RegExp(escapeRegExp(title), "i") });
  for (let attempt = 0; attempt < 12; attempt += 1) {
    if (await card.isVisible().catch(() => false)) {
      break;
    }
    const indicator = page.getByText(/Page \d+ of \d+/);
    const before = await indicator.textContent().catch(() => "");
    const next = page.getByRole("button", { name: /^Next$/i });
    if (!(await next.isEnabled().catch(() => false))) {
      break;
    }
    await next.click();
    await expect
      .poll(async () => await indicator.textContent(), { timeout: 10_000 })
      .not.toBe(before);
  }
  // Several uploads can legitimately share a title (a Word file re-saved with
  // new metadata has different bytes, so it is a different document); the
  // first matching card is enough to reach a document view.
  const firstCard = page.getByRole("heading", { name: new RegExp(escapeRegExp(title), "i") }).first();
  await expect(firstCard).toBeVisible({ timeout: 30_000 });
  await page
    .locator("article", { hasText: title })
    .first()
    .getByRole("button", { name: "Open" })
    .click();
  await expect(page.getByRole("button", { name: /quiz me/i })).toBeVisible({ timeout: 30_000 });
}

/** Build a real Word document for upload tests (headings + body + a table). */
export function buildDocx(title = "Playwright Word Fixture"): Buffer {
  const target = path.resolve(REPO_ROOT, "e2e/.pw-fixture.docx");
  const script = [
    "import docx",
    "document = docx.Document()",
    `document.core_properties.title = "${title}"`,
    'document.add_heading("1. Introduction", level=1)',
    `document.add_paragraph("${title} explains the mileage reimbursement rate for business travel.")`,
    'document.add_heading("1.1 Scope", level=2)',
    'document.add_paragraph("This document covers travel, expenses and the retention period for receipts.")',
    'document.add_heading("2. Retention", level=1)',
    'document.add_paragraph("The retention period for receipts is 35 days from the expense date.")',
    "table = document.add_table(rows=2, cols=2)",
    'table.cell(0, 0).text = "Item"',
    'table.cell(0, 1).text = "Limit"',
    'table.cell(1, 0).text = "Meals"',
    'table.cell(1, 1).text = "50 USD per day"',
    `document.save(r"${target}")`,
  ].join("\n");
  fs.writeFileSync(path.resolve(REPO_ROOT, "e2e/.pw-build-docx.py"), script, "utf-8");
  execSync("python e2e/.pw-build-docx.py", { cwd: REPO_ROOT, stdio: "pipe" });
  return fs.readFileSync(target);
}

/** Upload a document (PDF or Word) through the real dropzone UI. */
export async function uploadDocument(
  page: Page,
  filePath: string,
  title: string,
): Promise<void> {
  const chooserPromise = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: /browse files/i }).click();
  const chooser = await chooserPromise;
  await chooser.setFiles(filePath);
  // Wait for the ingest result toast (Indexed / deduplicated / fallback) so
  // the walk below never races a loading library (Next is disabled while the
  // skeleton shows, which would end the walk early).
  await page.getByText(/Indexed -|deduplicated|No TOC detected/i).first().waitFor({
    state: "visible",
    timeout: 120_000,
  });
  // The library is ordered alphabetically (20 cards per page), so a fresh
  // upload lands on a later page. Walk the pagination, keyed to the page
  // indicator so a re-render can never swallow a click.
  const card = page.getByRole("heading", { name: new RegExp(escapeRegExp(title), "i") });
  for (let attempt = 0; attempt < 12; attempt += 1) {
    if (await card.isVisible().catch(() => false)) {
      break;
    }
    const indicator = page.getByText(/Page \d+ of \d+/);
    const before = await indicator.textContent().catch(() => "");
    const next = page.getByRole("button", { name: /^Next$/i });
    if (!(await next.isEnabled().catch(() => false))) {
      break;
    }
    await next.click();
    await expect
      .poll(async () => await indicator.textContent(), { timeout: 10_000 })
      .not.toBe(before);
  }
  await expect(card).toBeVisible({ timeout: 90_000 });
}

export function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
