# Gap analysis — confirmed / refuted against the code

Phase 0.4. Every line reference was read from the working tree on branch
`saas-productization` (commit `fa4acdf`). "Confirmed" means the gap is real;
"refuted" means the repo already handles it and the brief was out of date.

---

## G1 — QUALITY: shipped numbers contradict the README  → **CONFIRMED (root cause: offline providers)**

| Claim | Evidence |
|---|---|
| recall@1 0.492 / accuracy 0.477 | `e2e/prodtest/reports/qa_results.json` → `summary` |
| produced by deterministic offline providers | `e2e/prodtest/live_scenarios.py:3` states the stack runs offline providers; route p50 = 50.8 ms and answer p50 = 53.3 ms are impossible for a hosted LLM; answer text matches the `router/local_llm.py` extractive template |
| README "9/9 quality gates" | `README.md` — the nine gates listed there are the *engineering* gates that `e2e/prodtest/reports/live_scenarios.json` exercises (all PASS), not the §6 retrieval gates |
| no real-provider quality measurement exists | no report in `e2e/prodtest/reports/` records a provider triple; this machine has no provider keys |

Full write-up: `docs/saas/evidence/00_baseline/QUALITY_BASELINE.md`.

## G2 — NO SELF-SERVE  → **CONFIRMED**

* `backend/app/api/` contains `routing.py`, `answer.py`, `documents.py`,
  `observability.py` only. There is no `auth.py`/`accounts.py`/`keys.py` router.
* `grep -rln "signup" backend/app` → only `errors.py` (a problem slug),
  `main.py` (CORS/route table), `security/auth.py` (a comment). No handler.
* JWT is only minted by `e2e/mint_token.py` (dev helper). `settings.jwt_secret`
  (`backend/app/settings.py:82`) is consumed, never issued.
* `migrations/` 001–009 contain no `users` / `organizations` table. `005_api_keys.sql`
  seeds hashed keys from `API_KEYS` env (`settings.api_keys_seed`, `settings.py:96`)
  — an operator step.

## G3 — NO METERING / QUOTAS / BILLING  → **CONFIRMED**

No `usage*`, `plans`, `subscriptions`, `invoices` tables in `migrations/`; no
`billing` package; `rate_limit_default_per_minute` (`settings.py:214`) is the only
quota-like knob and it is a *rate*, not a plan quota.

## G4 — RATE LIMITER IS IN-PROCESS  → **CONFIRMED**

`backend/app/security/rate_limit.py` — fixed-window counter in a process-local
dict, guarded by a `threading.Lock`; the module docstring itself says "a production
deployment swaps the backing store for Redis behind the same interface". With N
replicas the effective limit is N × the configured budget.

## G5 — `/v1/route` is single-document only  → **PARTIALLY REFUTED**

`RouteRequest` accepts `document_id` **or** `document_ids` (`list`, max 25,
uniqueness-validated) — `backend/app/api/schemas.py:44-70`, and the adapter fans out
one route call per document and merges by confidence
(`backend/app/adapters/router.py:1-20`). What is missing is a *stable, named*
corpus object (`collection_id`) that survives document add/remove, plus
document-level shortlisting before section routing. So: keep the multi-document
fan-out, add collections on top of it (Phase 5.2).

## G6 — INGESTION IS SYNCHRONOUS  → **CONFIRMED**

`POST /v1/documents` (`backend/app/api/documents.py:325`) awaits
`ingestor.ingest(...)` and returns the finished document. There is a streaming
variant (`:251`) but it still does the work inline in the request. No `jobs`
table, no status endpoint, no webhook.

## G7 — NOT DEPLOYED  → **CONFIRMED**

`deploy/` holds compose + k8s + a Caddyfile *example*; there is no Terraform, no
CI deploy workflow, no backup job, no alert rules, no status page. Nothing in the
repo was ever applied to a cloud account (no state file, no secrets).

## G8 — COST/MARGIN UNKNOWN  → **CONFIRMED**

No price table, no token accounting on the request path
(`backend/app/productization/metrics.py` counts requests, not tokens), and
`GENERATION_MODEL` defaults to `claude-opus-4-8` (the most expensive tier) with no
per-plan override.

## G9 — GO-TO-MARKET ASSETS MISSING  → **CONFIRMED**

`docs/` has phase documents only; no landing/pricing page, no public API reference
beyond `docs/openapi.yaml`, no SDK directories, no ToS/Privacy/DPA, and the ROI
calculator (`backend/app/productization/roi_calculator.py`) has no customer-facing
surface.

## G10 — SCANNED / TOC-LESS DOCUMENTS  → **PARTIALLY REFUTED (code exists), CONFIRMED (unmeasured honestly)**

`ingestion/ocr.py` (388 lines) and `ingestion/toc_extractor.py` (850 lines,
heuristic headers + back-matter rules) exist, and `e2e/prodtest/edge_pdfs/` holds
edge fixtures. What is missing is a *measured* statement of behaviour per document
class: no report records OCR success rate, TOC-less pseudo-TOC quality, or the
scanned-PDF answer quality. Phase 1.2/1.3 produces that per-class table.

---

## Cross-cutting gaps found while reading (not in the brief)

| # | Gap | Evidence |
|---|---|---|
| X1 | `/v1/route` returns a *display-only* token-reduction estimate, so the headline marketing number is not measured end-to-end | `backend/app/api/helpers.py::estimate_token_reduction` |
| X2 | No `X-Request-Id` propagation into provider calls, so cost attribution per request is impossible today | `backend/app/api/helpers.py::new_query_id` (id is minted, never threaded into adapters) |
| X3 | Prompt has no version marker, so a trace cannot be tied to the prompt that produced it | `router/prompts.py` (no `PROMPT_VERSION`) |
| X4 | `Settings` has no `redis_url`, `billing_*`, `openai_compat_*` fields — every new integration needs a settings change first | `backend/app/settings.py` |
