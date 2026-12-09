# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: product.spec.ts >> document view: TOC, citations, chat streaming >> asking a question streams a cited answer
- Location: e2e\product.spec.ts:59:3

# Error details

```
Error: expect(locator).toBeVisible() failed

Locator: getByText(/citation/i).first()
Expected: visible
Timeout: 60000ms
Error: element(s) not found

Call log:
  - Expect "toBeVisible" getByText(/citation/i).first() with timeout 60000ms
  - waiting for getByText(/citation/i).first()

```

```yaml
- banner:
  - link "Skip to content":
    - /url: "#main-content"
  - text: RAG Refinement Arxiv 1706.03762 attention JWT session
  - button "Sign out"
- main:
  - text: "What is the mileage reimbursement rate for business travel? Based on the routed sections, the document states: \"The Transformer (big) model trained for English-to-French used dropout rate Pdrop = 0.1, instead of 0.3.\" [Whole document (router fallback), pp. 3-9] \"We varied the learning rate over the course of training, according to the formula: lrate = d−0.5 model · min(step_num−0.5, step_num · warmup_steps−1.5) (3) This corresponds to increasing the learning rate linearly for the first warmup_steps training steps, and decreasing it thereafter proportionally to the inverse square root of the step number.\" [Whole document (router fallback), pp. 3-9] All statements above are extracted verbatim from the retrieved sections; no content outside the routed scope was used."
  - alert:
    - paragraph: Low routing confidence - searched the whole document. The answer below was not scoped to a specific section.
  - region "Routing confidence":
    - heading "Routing confidence" [level=3]
    - meter: FALLBACK Searched the whole document
  - region "Sources (1)":
    - heading "Sources (1)" [level=3]
    - 'article "Citation: Whole document (router fallback), pages 3 to 9"':
      - heading "Whole document (router fallback)" [level=4]
      - text: "1"
      - paragraph: Pages 3-9
  - heading "Why did you look here?" [level=3]:
    - button "Why did you look here?"
  - text: Ask a question about Arxiv 1706.03762 attention
  - textbox "Ask a question about Arxiv 1706.03762 attention":
    - /placeholder: Ask another question about Arxiv 1706.03762 attention...
  - button "Send" [disabled]
```

# Test source

```ts
  1   | import fs from "node:fs";
  2   | import { fileURLToPath } from "node:url";
  3   | import path from "node:path";
  4   | import { expect, test } from "./fixtures";
  5   | import { buildPdf, openLibrary, uploadPdf } from "./fixtures";
  6   | const __pw_dirname = path.dirname(fileURLToPath(import.meta.url));
  7   | 
  8   | const API_URL = process.env.E2E_API_URL ?? "http://localhost:8000";
  9   | const FIXTURE_PATH = path.resolve(__pw_dirname, "../../e2e/.pw-fixture.pdf");
  10  | 
  11  | test.describe("library: upload + cards + pagination", () => {
  12  |   let uploadedTitle: string | null = null;
  13  | 
  14  |   test("uploading a real PDF shows the live pipeline and lands a card", async ({ page, signedIn }) => {
  15  |     void signedIn;
  16  |     await openLibrary(page);
  17  |     const title = `PW Upload ${Date.now()}`;
  18  |     uploadedTitle = title;
  19  |     buildPdf(3, title);
  20  |     await uploadPdf(page, FIXTURE_PATH, title);
  21  | 
  22  |     // The card must carry the Q&A badge (dataset auto-generated on ingest).
  23  |     const card = page.locator("article", { hasText: title });
  24  |     await expect(card.getByText(/Q&A pairs/)).toBeVisible();
  25  |     await expect(card.getByText("Indexed")).toBeVisible();
  26  |     const doc = ((await signedIn.apiGet(`/v1/documents?limit=50`)) as {
  27  |       data: Array<{ title: string; qa_pair_count?: number }>;
  28  |     }).data.find((d) => d.title === title);
  29  |     expect(doc?.qa_pair_count).toBeGreaterThan(0);
  30  |   });
  31  | 
  32  |   test("document cards open the document view with a real TOC", async ({ page, signedIn }) => {
  33  |     void signedIn;
  34  |     await openLibrary(page);
  35  |     await page.locator("article").first().getByRole("button", { name: "Open" }).click();
  36  |     // The TOC sidebar renders real sections with page ranges.
  37  |     await expect(page.getByRole("navigation", { name: /table of contents/i })).toBeVisible({
  38  |       timeout: 20_000,
  39  |     });
  40  |     const entries = page.getByRole("navigation").getByRole("button");
  41  |     expect(await entries.count()).toBeGreaterThan(0);
  42  |   });
  43  | 
  44  |   test("uploading garbage is rejected in the UI with a visible problem", async ({ page, signedIn }) => {
  45  |     void signedIn;
  46  |     await openLibrary(page);
  47  |     const chooserPromise = page.waitForEvent("filechooser");
  48  |     await page.getByRole("button", { name: /browse files/i }).click();
  49  |     const chooser = await chooserPromise;
  50  |     const garbage = path.resolve(__pw_dirname, ".garbage.pdf");
  51  |     fs.writeFileSync(garbage, "this is not a pdf at all");
  52  |     await chooser.setFiles(garbage);
  53  |     await expect(page.locator("[role=alert]")).toBeVisible({ timeout: 30_000 });
  54  |     fs.unlinkSync(garbage);
  55  |   });
  56  | });
  57  | 
  58  | test.describe("document view: TOC, citations, chat streaming", () => {
  59  |   test("asking a question streams a cited answer", async ({ page, signedIn }) => {
  60  |     void signedIn;
  61  |     await openLibrary(page);
  62  |     await page.locator("article").first().getByRole("button", { name: "Open" }).click();
  63  |     await page.getByRole("button", { name: /ask a question/i }).click();
  64  |     const composer = page.getByRole("textbox", { name: /ask a question/i });
  65  |     await composer.fill("What is the mileage reimbursement rate for business travel?");
  66  |     await page.getByRole("button", { name: /send/i }).click();
  67  |     // The answer streams in and citations render with page anchors.
  68  |     await expect(page.getByRole("heading", { name: /routing confidence/i })).toBeVisible({
  69  |       timeout: 60_000,
  70  |     });
> 71  |     await expect(page.getByText(/citation/i).first()).toBeVisible({ timeout: 60_000 });
      |                                                       ^ Error: expect(locator).toBeVisible() failed
  72  |   });
  73  | 
  74  |   test("selecting a TOC section shows its page range", async ({ page, signedIn }) => {
  75  |     void signedIn;
  76  |     await openLibrary(page);
  77  |     await page.locator("article").first().getByRole("button", { name: "Open" }).click();
  78  |     await expect(page.getByRole("navigation", { name: /table of contents/i })).toBeVisible();
  79  |     await page.getByRole("navigation").getByRole("button").first().click();
  80  |     await expect(page.getByText(/Selected section/i)).toBeVisible();
  81  |   });
  82  | });
  83  | 
  84  | test.describe("quiz: the full interactive loop", () => {
  85  |   test("start -> answer -> submit -> score ring -> history updates", async ({ page, signedIn }) => {
  86  |     void signedIn;
  87  |     await openLibrary(page);
  88  |     await page.locator("article").first().getByRole("button", { name: "Open" }).click();
  89  |     await page.getByRole("button", { name: /quiz me/i }).click();
  90  | 
  91  |     const startButton = page.getByRole("button", { name: /start quiz/i });
  92  |     await expect(startButton).toBeVisible();
  93  |     await startButton.click();
  94  | 
  95  |     // Answer every question: pick the first option, advance, then submit.
  96  |     const total = 10;
  97  |     for (let index = 0; index < total; index += 1) {
  98  |       await expect(page.getByText(new RegExp(`Question ${index + 1} of ${total}`))).toBeVisible();
  99  |       await page.getByRole("radio").first().click();
  100 |       const next = page.getByRole("button", { name: /next question/i });
  101 |       if (index < total - 1) {
  102 |         await next.click();
  103 |       }
  104 |     }
  105 |     await page.getByRole("button", { name: /submit now/i }).click();
  106 | 
  107 |     // Results: the score ring (role=img) + per-question citations.
  108 |     await expect(page.getByRole("heading", { name: /correct/i })).toBeVisible({ timeout: 30_000 });
  109 |     const ring = page.locator("[role=img][aria-label*='Score']");
  110 |     await expect(ring).toBeVisible();
  111 |     await expect(page.getByText(/Source:/).first()).toBeVisible();
  112 | 
  113 |     // Back to setup: the history panel now lists this attempt with a score.
  114 |     await page.getByRole("button", { name: /new quiz/i }).click();
  115 |     await expect(page.getByText(/Your attempts/i)).toBeVisible();
  116 |     await expect(page.getByText(/best/i)).toBeVisible();
  117 |   });
  118 | 
  119 |   test("the quiz start payload never contains the answers (client-side leak check)", async ({ page, signedIn }) => {
  120 |     void signedIn;
  121 |     const leaks: string[] = [];
  122 |     page.on("response", (response) => {
  123 |       if (response.url().includes("/quiz") && response.request().method() === "POST") {
  124 |         leaks.push(response.url());
  125 |       }
  126 |     });
  127 |     await openLibrary(page);
  128 |     await page.locator("article").first().getByRole("button", { name: "Open" }).click();
  129 |     await page.getByRole("button", { name: /quiz me/i }).click();
  130 |     await page.getByRole("button", { name: /start quiz/i }).click();
  131 |     await expect(page.getByRole("radio").first()).toBeVisible({ timeout: 30_000 });
  132 |     // The rendered options must not include any correct-answer marker.
  133 |     const bodyText = await page.locator("body").innerText();
  134 |     expect(bodyText).not.toMatch(/correct_index|answer_index/i);
  135 |     void leaks;
  136 |   });
  137 | });
  138 | 
```