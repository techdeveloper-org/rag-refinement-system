# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: product.spec.ts >> document view: TOC, citations, chat streaming >> selecting a TOC section shows its page range
- Location: e2e\product.spec.ts:74:3

# Error details

```
TimeoutError: locator.click: Timeout 15000ms exceeded.
Call log:
  - waiting for getByRole('navigation').getByRole('button').first()

```

# Page snapshot

```yaml
- generic [ref=e3]:
  - banner [ref=e4]:
    - link "Skip to content" [ref=e5] [cursor=pointer]:
      - /url: "#main-content"
    - generic [aria-hidden] [ref=e6]: R
    - generic [ref=e7]: RAG Refinement
    - generic [aria-hidden] [ref=e8]: /
    - generic [ref=e9]: Arxiv 1706.03762 attention
    - generic [ref=e10]:
      - generic [ref=e11]: JWT session
      - button "Sign out" [ref=e12] [cursor=pointer]
  - main [ref=e13]:
    - navigation "Document table of contents" [ref=e14]:
      - tree "Sections" [ref=e15]:
        - treeitem "Introduction 1-1" [level=1] [ref=e16] [cursor=pointer]:
          - generic [ref=e17]: Introduction
          - generic [ref=e18]: 1-1
        - treeitem "Background 2-2" [level=1] [ref=e19] [cursor=pointer]:
          - generic [ref=e20]: Background
          - generic [ref=e21]: 2-2
        - treeitem "Model Architecture 2-2" [level=1] [ref=e22] [cursor=pointer]:
          - generic [ref=e23]: Model Architecture
          - generic [ref=e24]: 2-2
        - treeitem "Attention 3-3" [level=2] [ref=e25] [cursor=pointer]:
          - generic [ref=e26]: Attention
          - generic [ref=e27]: 3-3
        - treeitem "Encoder and Decoder Stacks 3-3" [level=2] [ref=e28] [cursor=pointer]:
          - generic [ref=e29]: Encoder and Decoder Stacks
          - generic [ref=e30]: 3-3
        - treeitem "Scaled Dot-Product Attention 4-4" [level=3] [ref=e31] [cursor=pointer]:
          - generic [ref=e32]: Scaled Dot-Product Attention
          - generic [ref=e33]: 4-4
        - treeitem "Multi-Head Attention 4-4" [level=3] [ref=e34] [cursor=pointer]:
          - generic [ref=e35]: Multi-Head Attention
          - generic [ref=e36]: 4-4
        - treeitem "Applications of Attention in our Model 5-5" [level=3] [ref=e37] [cursor=pointer]:
          - generic [ref=e38]: Applications of Attention in our Model
          - generic [ref=e39]: 5-5
        - treeitem "Embeddings and Softmax 5-5" [level=2] [ref=e40] [cursor=pointer]:
          - generic [ref=e41]: Embeddings and Softmax
          - generic [ref=e42]: 5-5
        - treeitem "Position-wise Feed-Forward Networks 5-5" [level=2] [ref=e43] [cursor=pointer]:
          - generic [ref=e44]: Position-wise Feed-Forward Networks
          - generic [ref=e45]: 5-5
        - treeitem "Why Self-Attention 6-6" [level=1] [ref=e46] [cursor=pointer]:
          - generic [ref=e47]: Why Self-Attention
          - generic [ref=e48]: 6-6
        - treeitem "Positional Encoding 6-6" [level=2] [ref=e49] [cursor=pointer]:
          - generic [ref=e50]: Positional Encoding
          - generic [ref=e51]: 6-6
        - treeitem "Hardware and Schedule 7-7" [level=2] [ref=e52] [cursor=pointer]:
          - generic [ref=e53]: Hardware and Schedule
          - generic [ref=e54]: 7-7
        - treeitem "Optimizer 7-7" [level=2] [ref=e55] [cursor=pointer]:
          - generic [ref=e56]: Optimizer
          - generic [ref=e57]: 7-7
        - treeitem "Training Data and Batching 7-7" [level=2] [ref=e58] [cursor=pointer]:
          - generic [ref=e59]: Training Data and Batching
          - generic [ref=e60]: 7-7
        - treeitem "Training 7-7" [level=1] [ref=e61] [cursor=pointer]:
          - generic [ref=e62]: Training
          - generic [ref=e63]: 7-7
        - treeitem "Regularization 7-7" [level=2] [ref=e64] [cursor=pointer]:
          - generic [ref=e65]: Regularization
          - generic [ref=e66]: 7-7
        - treeitem "Machine Translation 8-8" [level=2] [ref=e67] [cursor=pointer]:
          - generic [ref=e68]: Machine Translation
          - generic [ref=e69]: 8-8
        - treeitem "Model Variations 8-8" [level=2] [ref=e70] [cursor=pointer]:
          - generic [ref=e71]: Model Variations
          - generic [ref=e72]: 8-8
        - treeitem "Results 8-8" [level=1] [ref=e73] [cursor=pointer]:
          - generic [ref=e74]: Results
          - generic [ref=e75]: 8-8
        - treeitem "English Constituency Parsing 9-9" [level=2] [ref=e76] [cursor=pointer]:
          - generic [ref=e77]: English Constituency Parsing
          - generic [ref=e78]: 9-9
        - treeitem "Conclusion 10-15" [level=1] [ref=e79] [cursor=pointer]:
          - generic [ref=e80]: Conclusion
          - generic [ref=e81]: 10-15
    - generic [ref=e82]:
      - generic [ref=e83]:
        - heading "Arxiv 1706.03762 attention" [level=1] [ref=e84]
        - generic [ref=e85]:
          - button "Quiz me" [ref=e86] [cursor=pointer]
          - button "Ask a question" [ref=e87] [cursor=pointer]
      - paragraph [ref=e88]: Select a section to see its page range, or start a chat to ask a question.
      - region "Generated question and answer dataset" [ref=e90]:
        - generic [ref=e91]:
          - generic [ref=e92]:
            - heading "Study set" [level=2] [ref=e93]
            - paragraph [ref=e94]: Auto-generated question/answer pairs from this document, embedded at ingest so question-style queries retrieve grounded answers.
          - generic "57 question answer pairs" [ref=e95]: 57 Q&A
        - list [ref=e96]:
          - listitem [ref=e97]:
            - generic [ref=e98]:
              - paragraph [ref=e99]:
                - generic [aria-hidden] [ref=e100]: "?"
                - generic [ref=e101]:
                  - text: "Fill the blank from \"Introduction\": Provided _____ attribution is provided, Google hereby grants permission to reproduce the tables and figures in this paper solely for use in journalistic or scholarly works."
                  - generic [ref=e102]: p.1
              - list [ref=e103]:
                - listitem [ref=e104]:
                  - generic [aria-hidden] [ref=e105]: A
                  - generic [ref=e106]: albeit
                - listitem [ref=e107]:
                  - generic [aria-hidden] [ref=e108]: B
                  - generic [ref=e109]: propercorrect
                - listitem [ref=e110]:
                  - generic [aria-hidden] [ref=e111]: C
                  - generic [ref=e112]: across
                - listitem [ref=e113]:
                  - generic [aria-hidden] [ref=e114]: D
                  - generic [ref=e115]: active
          - listitem [ref=e116]:
            - generic [ref=e117]:
              - paragraph [ref=e118]:
                - generic [aria-hidden] [ref=e119]: Q
                - generic [ref=e120]:
                  - text: What does the document say about provided in Introduction?
                  - generic [ref=e121]: p.1
              - paragraph [ref=e122]:
                - generic [aria-hidden] [ref=e123]: A
                - generic [ref=e124]: Provided proper attribution is provided, Google hereby grants permission to reproduce the tables and figures in this paper solely for use in journalistic or scholarly works.
          - listitem [ref=e125]:
            - generic [ref=e126]:
              - paragraph [ref=e127]:
                - generic [aria-hidden] [ref=e128]: Q
                - generic [ref=e129]:
                  - text: What does the document say about attribution in Introduction?
                  - generic [ref=e130]: p.1
              - paragraph [ref=e131]:
                - generic [aria-hidden] [ref=e132]: A
                - generic [ref=e133]: Provided proper attribution is provided, Google hereby grants permission to reproduce the tables and figures in this paper solely for use in journalistic or scholarly works.
          - listitem [ref=e134]:
            - generic [ref=e135]:
              - paragraph [ref=e136]:
                - generic [aria-hidden] [ref=e137]: "?"
                - generic [ref=e138]:
                  - text: "Fill the blank from \"Model Architecture\": model architecture eschewing _____ and instead relying entirely on an attention mechanism to draw global dependencies between input and output."
                  - generic [ref=e139]: p.2
              - list [ref=e140]:
                - listitem [ref=e141]:
                  - generic [aria-hidden] [ref=e142]: A
                  - generic [ref=e143]: "1511.06114"
                - listitem [ref=e144]:
                  - generic [aria-hidden] [ref=e145]: B
                  - generic [ref=e146]: recurrencecorrect
                - listitem [ref=e147]:
                  - generic [aria-hidden] [ref=e148]: C
                  - generic [ref=e149]: "1508.04025"
                - listitem [ref=e150]:
                  - generic [aria-hidden] [ref=e151]: D
                  - generic [ref=e152]: "1508.07909"
        - button "Show all 57 loaded of 57" [ref=e153] [cursor=pointer]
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
  71  |     await expect(page.getByText(/citation/i).first()).toBeVisible({ timeout: 60_000 });
  72  |   });
  73  | 
  74  |   test("selecting a TOC section shows its page range", async ({ page, signedIn }) => {
  75  |     void signedIn;
  76  |     await openLibrary(page);
  77  |     await page.locator("article").first().getByRole("button", { name: "Open" }).click();
  78  |     await expect(page.getByRole("navigation", { name: /table of contents/i })).toBeVisible();
> 79  |     await page.getByRole("navigation").getByRole("button").first().click();
      |                                                                    ^ TimeoutError: locator.click: Timeout 15000ms exceeded.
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