# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: product.spec.ts >> library: upload + cards + pagination >> uploading a real PDF shows the live pipeline and lands a card
- Location: e2e\product.spec.ts:14:3

# Error details

```
Test timeout of 90000ms exceeded.
```

```
Error: expect(locator).toBeVisible() failed

Locator: getByRole('heading', { name: /PW Upload 1796744370840/i })
Expected: visible
Timeout: 90000ms
Error: element(s) not found

Call log:
  - Expect "toBeVisible" getByRole('heading', { name: /PW Upload 1796744370840/i }) with timeout 90000ms
  - waiting for getByRole('heading', { name: /PW Upload 1796744370840/i })

```

```yaml
- banner:
  - link "Skip to content":
    - /url: "#main-content"
  - text: RAG Refinement JWT session
  - button "Sign out"
- main:
  - status:
    - text: No TOC detected - full-doc mode.
    - button "Dismiss notification": ×
  - heading "Your document library" [level=1]
  - paragraph: Drop a PDF — it is parsed, routed, embedded, and turned into a study set of question/answer pairs you can quiz.
  - button "Choose File"
  - button "Drag a PDF here, or browse files"
  - paragraph: Parsed, routed, embedded and turned into a quiz-ready study set. PDF up to 50 MB / 1000 pages.
  - checkbox "No-retention mode"
  - text: "No-retention mode Residency:"
  - combobox "Residency:":
    - option "GLOBAL" [selected]
    - option "IN"
    - option "EU"
    - option "US"
  - region "Your documents":
    - heading "Your documents (41)" [level=2]
    - article:
      - heading "Arxiv 1706.03762 attention" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 57 Q&A pairs
      - button "Open"
      - button "Actions for Arxiv 1706.03762 attention": …
    - article:
      - heading "arxiv_1810.04805_bert" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 93 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_1810.04805_bert": …
    - article:
      - heading "arxiv_1812.03378_bart" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 9 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_1812.03378_bart": …
    - article:
      - heading "arxiv_1904.02204_electra" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 39 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_1904.02204_electra": …
    - article:
      - heading "arxiv_1910.01108_longformer" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 24 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_1910.01108_longformer": …
    - article:
      - heading "arxiv_1911.02150_vitalik_evm" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 45 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_1911.02150_vitalik_evm": …
    - article:
      - heading "arxiv_2005.11401_rag" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 87 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2005.11401_rag": …
    - article:
      - heading "arxiv_2006.11239_ddpm" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 54 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2006.11239_ddpm": …
    - article:
      - heading "arxiv_2010.11929_vit" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 87 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2010.11929_vit": …
    - article:
      - heading "arxiv_2106.09685_clip" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 108 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2106.09685_clip": …
    - article:
      - heading "arxiv_2201.11903_chainofthought" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 105 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2201.11903_chainofthought": …
    - article:
      - heading "arxiv_2204.02311_minilm" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 132 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2204.02311_minilm": …
    - article:
      - heading "arxiv_2205.11916_flan" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 66 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2205.11916_flan": …
    - article:
      - heading "arxiv_2302.13971_llama" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 111 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2302.13971_llama": …
    - article:
      - heading "arxiv_2304.07187_gpt4tech" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 6 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2304.07187_gpt4tech": …
    - article:
      - heading "arxiv_2305.10601_treeofthoughts" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 42 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2305.10601_treeofthoughts": …
    - article:
      - heading "arxiv_2307.03172_lora" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 78 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2307.03172_lora": …
    - article:
      - heading "arxiv_2312.10766_videopoet" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 72 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2312.10766_videopoet": …
    - article:
      - heading "arxiv_2401.04088_mixtral" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 30 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2401.04088_mixtral": …
    - article:
      - heading "arxiv_2402.06196_deepseekmath" [level=3]
      - paragraph: prodtest
      - text: Indexed
      - paragraph: 225 Q&A pairs
      - button "Open"
      - button "Actions for arxiv_2402.06196_deepseekmath": …
    - button "Prev" [disabled]
    - text: Page 1 of 3
    - button "Next"
```

# Test source

```ts
  1  | import { test as base, expect, type Page } from "@playwright/test";
  2  | import fs from "node:fs";
  3  | import { fileURLToPath } from "node:url";
  4  | import path from "node:path";
  5  | import { execSync } from "node:child_process";
  6  | const __pw_dirname = path.dirname(fileURLToPath(import.meta.url));
  7  | 
  8  | const API_PORT = Number(process.env.E2E_API_PORT ?? 8000);
  9  | export const API_URL = `http://localhost:${API_PORT}`;
  10 | const TOKEN_FILE = path.resolve(__pw_dirname, ".auth-token");
  11 | const REPO_ROOT = path.resolve(__pw_dirname, "../..");
  12 | 
  13 | export interface Auth {
  14 |   token: string;
  15 |   /** Authenticated API helper for direct API assertions/arrangement. */
  16 |   apiGet: (path: string) => Promise<Record<string, unknown>>;
  17 |   apiPost: (path: string, body?: unknown) => Promise<Record<string, unknown>>;
  18 | }
  19 | 
  20 | /** The signed-in session, injected into sessionStorage before the app boots. */
  21 | export const test = base.extend<{ signedIn: Auth }>({
  22 |   signedIn: async ({ context }, use) => {
  23 |     const token = fs.readFileSync(TOKEN_FILE, "utf-8").trim();
  24 |     const auth: Auth = {
  25 |       token,
  26 |       apiGet: async (path_) => {
  27 |         const res = await fetch(`${API_URL}${path_}`, {
  28 |           headers: { Authorization: `Bearer ${token}` },
  29 |         });
  30 |         return (await res.json()) as Record<string, unknown>;
  31 |       },
  32 |       apiPost: async (path_, body) => {
  33 |         const res = await fetch(`${API_URL}${path_}`, {
  34 |           method: "POST",
  35 |           headers: {
  36 |             Authorization: `Bearer ${token}`,
  37 |             "Content-Type": "application/json",
  38 |           },
  39 |           body: body === undefined ? undefined : JSON.stringify(body),
  40 |         });
  41 |         return (await res.json()) as Record<string, unknown>;
  42 |       },
  43 |     };
  44 |     await context.addInitScript(
  45 |       ([tokenValue]) => {
  46 |         window.sessionStorage.setItem("rag_refinement_jwt", tokenValue);
  47 |         window.sessionStorage.setItem("rag_refinement_cred_kind", "jwt");
  48 |       },
  49 |       [token],
  50 |     );
  51 |     await use(auth);
  52 |   },
  53 | });
  54 | 
  55 | export { expect };
  56 | 
  57 | /** Open the app signed in and wait for the library to render. */
  58 | export async function openLibrary(page: Page): Promise<void> {
  59 |   await page.goto("/");
  60 |   await expect(page.getByRole("heading", { name: /document library/i })).toBeVisible();
  61 | }
  62 | 
  63 | /** Build a real multi-page PDF for upload tests (deterministic content). */
  64 | export function buildPdf(pages: number, title = "Playwright Fixture"): Buffer {
  65 |   const script = [
  66 |     "import fitz",
  67 |     `doc = fitz.open()`,
  68 |     `for i in range(${pages}):`,
  69 |     `    page = doc.new_page()`,
  70 |     `    page.insert_text((72, 72), "${title}")`,
  71 |     `    page.insert_text((72, 100), "Section ${pages > 1 ? "{'%d}' % (i + 1)" : "1"}: The mileage reimbursement rate for business travel is 30 cents per kilometre, and the retention period for receipts is 35 days.")`,
  72 |     `doc.set_metadata({"title": "${title}"})`,
  73 |     `doc.save(r"${path.resolve(REPO_ROOT, "e2e/.pw-fixture.pdf")}")`,
  74 |   ].join("\n");
  75 |   fs.writeFileSync(path.resolve(REPO_ROOT, "e2e/.pw-build.py"), script, "utf-8");
  76 |   execSync("python e2e/.pw-build.py", { cwd: REPO_ROOT, stdio: "pipe" });
  77 |   return fs.readFileSync(path.resolve(REPO_ROOT, "e2e/.pw-fixture.pdf"));
  78 | }
  79 | 
  80 | /** Upload a PDF through the real dropzone UI and wait for the ingest. */
  81 | export async function uploadPdf(page: Page, filePath: string, title: string): Promise<void> {
  82 |   const chooserPromise = page.waitForEvent("filechooser");
  83 |   await page.getByRole("button", { name: /browse files/i }).click();
  84 |   const chooser = await chooserPromise;
  85 |   await chooser.setFiles(filePath);
  86 |   // The library refreshes after a successful ingest; wait for the new card.
> 87 |   await expect(page.getByRole("heading", { name: new RegExp(escapeRegExp(title), "i") })).toBeVisible({
     |                                                                                           ^ Error: expect(locator).toBeVisible() failed
  88 |     timeout: 90_000,
  89 |   });
  90 | }
  91 | 
  92 | export function escapeRegExp(value: string): string {
  93 |   return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  94 | }
  95 | 
```