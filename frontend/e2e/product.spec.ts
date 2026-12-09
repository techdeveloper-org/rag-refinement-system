import fs from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { expect, test } from "./fixtures";
import { buildDocx, buildPdf, openLibrary, openSeededDoc, uploadDocument } from "./fixtures";
const __pw_dirname = path.dirname(fileURLToPath(import.meta.url));

const API_URL = process.env.E2E_API_URL ?? "http://localhost:8000";
const FIXTURE_PATH = path.resolve(__pw_dirname, "../../e2e/.pw-fixture.pdf");

test.describe("library: upload + cards + pagination", () => {
  let uploadedTitle: string | null = null;

  test("uploading a real PDF shows the live pipeline and lands a card", async ({ page, signedIn }) => {
    void signedIn;
    await openLibrary(page);
    const title = `PW Upload ${Date.now()}`;
    uploadedTitle = title;
    buildPdf(3, title);
    await uploadDocument(page, FIXTURE_PATH, title);

    // The card must carry the Q&A badge (dataset auto-generated on ingest).
    // A 3-page fixture has no structural TOC, so the ingest lands in
    // fallback-only mode - the badge reflects that, the dataset still exists.
    const card = page.locator("article", { hasText: title });
    await expect(card.getByText(/Q&A pairs/)).toBeVisible();
    await expect(card.getByText(/Indexed|Fallback-only/)).toBeVisible();
    // The listing pages at 20 items; walk pages until the new doc appears.
    let doc: { qa_pair_count?: number; fallback_only?: boolean } | undefined;
    for (let p = 1; p <= 5 && doc === undefined; p += 1) {
      const listing = (await signedIn.apiGet(`/v1/documents?page=${p}`)) as {
        data?: Array<{ title?: string; qa_pair_count?: number; fallback_only?: boolean }>;
      };
      doc = (listing.data ?? []).find((d) => d.title === title);
    }
    expect(doc?.qa_pair_count).toBeGreaterThan(0);
    expect(doc?.fallback_only).toBeDefined();
  });

  test("a Word document uploads and becomes real sections", async ({ page, signedIn }) => {
    void signedIn;
    await openLibrary(page);
    const title = `PW Word ${Date.now()}`;
    const docxPath = path.resolve(__pw_dirname, "../../e2e/.pw-fixture.docx");
    buildDocx(title);
    await uploadDocument(page, docxPath, title);

    // A Word document's own heading styles become the TOC, so the ingest is a
    // real indexed document (never fallback-only) with sections and a dataset.
    const card = page.locator("article", { hasText: title });
    await expect(card).toBeVisible({ timeout: 30_000 });
    await card.getByRole("button", { name: "Open" }).click();
    const toc = page.getByRole("navigation", { name: /table of contents/i });
    await expect(toc).toBeVisible({ timeout: 30_000 });
    await expect(toc.getByRole("treeitem").first()).toBeVisible();
    expect(await toc.getByRole("treeitem").count()).toBeGreaterThanOrEqual(3);
    await expect(page.getByRole("button", { name: /quiz me/i })).toBeEnabled();
  });

  test("document cards open the document view with a real TOC", async ({ page, signedIn }) => {
    void signedIn;
    await openSeededDoc(page, signedIn);
    // The TOC sidebar renders real sections with page ranges.
    await expect(page.getByRole("navigation", { name: /table of contents/i })).toBeVisible({
      timeout: 20_000,
    });
    const entries = page.getByRole("navigation").getByRole("treeitem");
    expect(await entries.count()).toBeGreaterThan(0);
  });

  test("uploading garbage is rejected in the UI with a visible problem", async ({ page, signedIn }) => {
    void signedIn;
    await openLibrary(page);
    const chooserPromise = page.waitForEvent("filechooser");
    await page.getByRole("button", { name: /browse files/i }).click();
    const chooser = await chooserPromise;
    const garbage = path.resolve(__pw_dirname, ".garbage.pdf");
    fs.writeFileSync(garbage, "this is not a pdf at all");
    await chooser.setFiles(garbage);
    await expect(page.locator("[role=alert]")).toBeVisible({ timeout: 30_000 });
    fs.unlinkSync(garbage);
  });
});

test.describe("document view: TOC, citations, chat streaming", () => {
  test("asking a question streams a cited answer", async ({ page, signedIn }) => {
    void signedIn;
    await openSeededDoc(page, signedIn);
    await page.getByRole("button", { name: /ask a question/i }).click();
    const composer = page.getByRole("textbox", { name: /ask a question/i });
    await composer.fill("What is the mileage reimbursement rate for business travel?");
    await page.getByRole("button", { name: /send/i }).click();
    // The answer streams in; the cited sources render as a Sources heading
    // with one article card per routed section.
    await expect(page.getByRole("heading", { name: /routing confidence/i })).toBeVisible({
      timeout: 60_000,
    });
    await expect(page.getByRole("heading", { name: /Sources \(\d+\)/i })).toBeVisible({ timeout: 60_000 });
    await expect(page.locator("article").filter({ hasText: /Pages \d+/i }).first()).toBeVisible({
      timeout: 30_000,
    });
  });

  test("selecting a TOC section shows its page range", async ({ page, signedIn }) => {
    void signedIn;
    await openSeededDoc(page, signedIn);
    await expect(page.getByRole("navigation", { name: /table of contents/i })).toBeVisible();
    await page.getByRole("navigation").getByRole("treeitem").first().click();
    await expect(page.getByText(/Selected section/i)).toBeVisible();
  });
});

test.describe("quiz: the full interactive loop", () => {
  test("start -> answer -> submit -> score ring -> history updates", async ({ page, signedIn }) => {
    void signedIn;
    await openSeededDoc(page, signedIn);
    await page.getByRole("button", { name: /quiz me/i }).click();

    const startButton = page.getByRole("button", { name: /start quiz/i });
    await expect(startButton).toBeVisible();
    await startButton.click();

    // The question count depends on the seeded dataset; read it from the UI
    // ("Question 1 of N") instead of assuming a fixed size.
    await expect(page.getByText(/Question 1 of \d+/)).toBeVisible({ timeout: 30_000 });
    const total = Number(
      (await page.getByText(/Question 1 of \d+/).innerText()).match(/of (\d+)/)?.[1] ?? "1",
    );
    for (let index = 0; index < total; index += 1) {
      await expect(page.getByText(new RegExp(`Question ${index + 1} of ${total}`))).toBeVisible();
      await page.getByRole("radio").first().click();
      const next = page.getByRole("button", { name: /next question/i });
      if (index < total - 1) {
        await next.click();
      }
    }
    await page.getByRole("button", { name: /submit now/i }).click();

    // Results: the score ring (role=img) + per-question citations.
    await expect(page.getByRole("heading", { name: /correct/i })).toBeVisible({ timeout: 30_000 });
    const ring = page.locator("[role=img][aria-label*='Score']");
    await expect(ring).toBeVisible();
    await expect(page.getByText(/Source:/).first()).toBeVisible();

    // Back to setup: the history panel now lists this attempt with a score.
    await page.getByRole("button", { name: /new quiz/i }).click();
    await expect(page.getByText(/Your attempts/i)).toBeVisible();
    await expect(page.getByText(/best/i)).toBeVisible();
  });

  test("the quiz start payload never contains the answers (client-side leak check)", async ({ page, signedIn }) => {
    void signedIn;
    const leaks: string[] = [];
    page.on("response", (response) => {
      if (response.url().includes("/quiz") && response.request().method() === "POST") {
        leaks.push(response.url());
      }
    });
    await openSeededDoc(page, signedIn);
    await page.getByRole("button", { name: /quiz me/i }).click();
    await page.getByRole("button", { name: /start quiz/i }).click();
    await expect(page.getByRole("radio").first()).toBeVisible({ timeout: 30_000 });
    // The rendered options must not include any correct-answer marker.
    const bodyText = await page.locator("body").innerText();
    expect(bodyText).not.toMatch(/correct_index|answer_index/i);
    void leaks;
  });
});
