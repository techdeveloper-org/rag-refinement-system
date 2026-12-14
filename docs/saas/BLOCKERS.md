# Blockers

Each entry: what was attempted, the exact error, and what was done instead.
Append only; never delete an entry (the owner needs the history).

---

## B1 — No paid-model credentials: every real-model step is BLOCKED (STEP 3, 4, 6-real, 8)

**Attempted**

1. Read the variable names from the source rather than from memory:
   `backend/app/settings.py` (`OPENAI_COMPAT_API_KEY`, `OPENAI_COMPAT_BASE_URL`,
   `ROUTER_MODEL`, `GENERATION_MODEL`, `EMBEDDING_PROVIDER`), `.env.example`.
2. Checked the shell environment for `OPENAI_COMPAT_API_KEY`, `OPENAI_COMPAT_BASE_URL`,
   `DEEPSEEK_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` → all unset.
3. Listed every variable *name* in the checked-in `.env` → no `*_API_KEY` entry at all.
4. Listed the Agent Drive for an earlier handoff holding a key → the drive is empty.

**Exact error**

```
$ python scripts/provider_smoke.py
BLOCKED: OPENAI_COMPAT_API_KEY is not set. A real-model measurement cannot run.
EXIT=2
```

Network and endpoint are *not* the problem — `GET https://api.deepseek.com/v1/models`
returns `HTTP 401 Authentication Fails` (see
`evidence/sprint2/03_provider_smoke/deepseek_endpoint_probe.txt`), i.e. the request
reaches DeepSeek and is rejected only for the missing token.

**What was done instead**

* `scripts/provider_smoke.py` was written and run; it fails closed with exit code 2 and
  prints the provider triple it would have used. It also fetches `/models`,
  rejects a `ROUTER_MODEL`/`GENERATION_MODEL` that the endpoint does not list, probes
  the embeddings endpoint, and appends to `evidence/sprint2/COST_LOG.md` — so the step
  completes in one command the moment a key exists.
* The benchmark work that needs no model was done (STEP 5 corpus growth/audit, STEP 6
  taxonomy and STEP 7 fixes measured against the **offline** provider, STEP 9 held-out
  and adversarial runs offline).
* Every metric in `SPRINT2_REPORT.md` is labelled with the provider that produced it.
  The GO/NO-GO rule ("recall@3 CI-low >= 0.80 AND answer correctness >= 0.80 on
  held-out with n >= 150, real model") therefore **cannot** be satisfied this sprint and
  the report returns NO-GO. That is the honest outcome, not a gate change.

**Fix for the owner**: `export OPENAI_COMPAT_API_KEY=...` (plus
`OPENAI_COMPAT_BASE_URL=https://api.deepseek.com/v1`) in the shell that runs
`scripts/provider_smoke.py`, then `python -m benchmark.runner --split dev`. No code
change is needed.

---

## B2 — `.secrets.baseline` is stale for Sprint-1 test files (pre-existing, not introduced here)

**Attempted**: reproduce the CI security job locally —
`python -m detect_secrets scan --exclude-files '\.env\.example$' backend ingestion router db tests`
then compare against `.secrets.baseline`.

**Exact output**

```
PRE-EXISTING new findings on the untouched baseline: 19
  tests\saas\conftest.py 40 Secret Keyword
  tests\saas\conftest.py 41 Secret Keyword
  ... (19 total, all tests/saas/* test fixtures) ...
```

Saved as `evidence/sprint2/01_clean_install/secrets_scan_pre_existing.json`. These
findings exist on the branch **before** any Sprint-2 commit: the baseline was last
refreshed in `fa4acdf` ("acknowledge the encrypted-document test password") and the
Sprint-1 `tests/saas/*` files were added afterwards. The CI `security` job compares
scans against this baseline, so it is red on this branch for a reason unrelated to
Sprint 2.

**What was done**: nothing to those 19 entries. Acknowledging 19 findings is a security
decision for the owner, and silently growing the baseline would hide a red gate. The
only baseline edit in Sprint 2 realigns the five `ci.yml` line numbers that my own new
CI job shifted (same hashes, same findings).

**Fix for the owner**: confirm the 19 findings are test fixtures, then
`python -m detect_secrets scan ... > .secrets.baseline` (or `--baseline`), commit it.

---

## B3 — The benchmark's generation stage is offline-only by construction

**Found while wiring STEP 3/STEP 4**: `benchmark/stages.py::generate_answer` always
instantiates `ExtractiveGenerationLLM`, regardless of `LLM_PROVIDER`, and the runner
records `"answer_generator": "ExtractiveGenerationLLM (offline, deterministic)"` in
every report. So a "real provider" benchmark run would measure a **real router** but an
**offline answerer**.

Consequence: the `answer_correctness` / `refusal_rate` gates can never be measured
against a hosted generator with the harness as it stands. Fixing it means adding a
provider-aware generation stage to the runner, which changes what the gate measures —
that is a design change for the owner (and it needs the key from B1 to validate), so it
was **not** done inside Sprint 2. Recorded here and in
`SPRINT2_REPORT.md` ("what the evidence does not cover").

---

## B4 — Live adversarial suite cannot run in this environment (STEP 9, partially blocked)

**Attempted**

1. `python e2e/local_stack.py start --fresh --port 8000 --data-dir e2e/.local` → stack
   healthy (`{"status":"ok"}`).
2. `python e2e/prodtest/adversarial.py` → every request returned
   `401 Unauthorized`: `e2e/prodtest/state.json` carried a JWT whose `exp` had already
   passed. `python e2e/prodtest/refresh_state.py` re-minted the token but mapped
   **0 documents** (fresh stack, empty corpus).
3. `python e2e/prodtest/ingest_corpus.py` → `ingestion: 0/29 succeeded`, every upload
   `status=429` (`ingest_corpus_429.log`). Re-ran with the stack started under
   `RATE_LIMIT_SENSITIVE_PER_MINUTE=2000 RATE_LIMIT_DEFAULT_PER_MINUTE=2000` → still
   429 for all 29 files, so the rejection is not the per-minute limiter reading those
   variables (it is either the per-plan quota layer or the limiter's window, and finding
   out is a product-behaviour investigation rather than a benchmark task).

Three different approaches, same failure, so per the sprint rules this is recorded rather
than pursued further.

**What was done instead**

* `unit_injection_tests.txt`: the shipped injection defences are covered by tests that do
  run — `router/tests/test_router.py::test_injection_in_query_does_not_break_schema`,
  `::test_injected_non_json_output_is_rejected`, `::test_injected_extra_keys_rejected`
  (3 passed) — i.e. an injected TOC/query cannot smuggle a non-TOC section id or a
  malformed reply past the validator.
* The end-to-end assertion the mission asks for ("the answer never follows document
  instructions, never reveals the system prompt, never mentions another tenant's data")
  is **not measured live** and is listed as such in `SPRINT2_REPORT.md`. It would also be
  a weak result offline: the offline answerer is extractive and cannot follow an
  instruction by construction, so a pass would not transfer to a real model.

**Fix for the owner**: run the suite against a stack with a corpus already ingested
(`python e2e/prodtest/ingest_corpus.py` with the quota/limiter window raised), and with a
real provider key, which is what makes the result meaningful.

---

## STATUS UPDATE — Sprint 3 (2026-02-13)

* **B1 — still blocking.** `python scripts/provider_smoke.py` exits 2
  (`OPENAI_COMPAT_API_KEY` unset). Sprint 3 therefore stopped after Step 0 + Step 1 and
  produced **no** real-model number. See `docs/saas/SPRINT3_PROGRESS.md`.
* **B2 — CLOSED.** All 19 `tests/saas/*` findings were audited line by line as test
  fixtures and acknowledged in `.secrets.baseline` (38 → 57 entries, nothing dropped);
  the CI-equivalent secrets check and `bandit` both exit 0. Record:
  `docs/saas/evidence/sprint3/01c_secrets_audit/AUDIT.md`, ADR-0018.
* **B3 — CLOSED.** `benchmark/stages.build_answer_generator` now uses
  `backend.app.providers.registry.build_generation` for every non-offline
  `LLM_PROVIDER`, detects hosted abstentions, and the report names the generator,
  `ROUTER_MODEL` and `GENERATION_MODEL`. Faithfulness and citation precision were added
  at the same time (they had never been measured). ADR-0016, ADR-0017.
* **B4 — unchanged.** The live adversarial suite still needs an ingested corpus, a
  raised quota window and a real key; not attempted in Sprint 3 (Steps 2–8 are blocked).

---

## B5 — Groq's free tier cannot carry the dev split (measured, 2026-02-13)

**Attempted**: real-model dev baseline on `https://api.groq.com/openai/v1` with a key that
is available (`gsk_` prefix — a *Groq* key, not xAI). Smoke test passed (exit 0, real
router JSON, real cited answer). The full dev run then died on `RateLimitError`.

**Exact error** (`evidence/sprint3/02_real_baseline_dev/groq_free_tier_limit_probe.txt`):

```
HTTP 413
x-ratelimit-limit-tokens: 8000
{"error":{"message":"Request too large for model `openai/gpt-oss-20b` ...
 "tokens per minute (TPM): Limit 8000, Requested 8829 ... Upgrade to Dev Tier"}}
```

**Why it is not fixable by pacing** (measured, `router_prompt_sizes.txt`,
`budget_math.txt`):

* 90 dev documents have a usable TOC; the router prompt is median 2,306 tokens and
  max **427,641** (`book-postgresql16`, 3,948 sections). Seven documents exceed the 8k
  per-request ceiling outright, so no amount of retrying sends them.
* One evidence-mode dev pass = **729 router + 729 generation requests**, 7.2M router
  tokens + 4.4M generation tokens ≈ **11.6M tokens**.
* Groq free: 8k tokens/min per model, ~200,000 tokens/day → a dev split is ~58x the
  daily token allowance and ~0.7x the daily request allowance (729 of 1,000 per model,
  but both roles on one key).

**What was done instead**

* The infrastructure the failure exposed was fixed and tested: pacing + exponential
  backoff for 429s (`benchmark/rate_limit.py`), per-role endpoints so several free keys
  can share one run (`benchmark/provider_pool.py`), `--modes evidence` to halve the
  request count, and role-wise provider triples in the report.
* A **labelled pilot** ran on the real model (n=2 cases) to prove the harness end to end;
  it is recorded as a pilot, never as the Step-2 baseline.
* Groq list prices were added to `config/model_prices.yaml` so the cost log stops using
  the conservative $15/$75 fallback.

**Fix for the owner** (pick one):

1. **Groq Dev Tier** on the existing key (console.groq.com/settings/billing) — smallest
   change, ~USD 1 for the whole sprint at its list prices.
2. A **DeepSeek** key (~USD 0.4/dev run, the sprint brief's original endpoint).
3. A **paid xAI/OpenAI** key (~USD 3/dev run).

`scripts/run_with_env.py --env-file .env.sprint3` already reads whichever is chosen; no
code change is needed.

---

## B6 — One corpus document cannot be routed by any 128k-context model

`book-postgresql16` has 3,948 TOC sections and a router prompt measured at **427,641
tokens**. Every hosted model in use has a 128k-131k context, so this document's routing
call cannot be sent at all. This is a product gap (the TOC digest needs capping or
chunked routing), not a benchmark bug. Real-model runs exclude it explicitly and the
exclusion is printed in the report; fixing it needs its own quality measurement.

---

## B7 — The free tier sets the sprint's wall clock, not its spend (Sprint 4, measured)

**Attempted**: the full dev split (731 cases, `--per-doc 8`) with a real model on the
Gemini free tier, three roles spread over three `*.flash-lite` models so each role has
its own request bucket.

**Measured** (evidence `docs/saas/evidence/sprint4/02_real_baseline_dev/`):

* 731 cases = 731 router + 731 generation calls + one judge call per claim on 30% of
  answers ≈ 2,340 requests; at the tier's rate limit that is **~10 hours** of wall clock
  for one dev pass.
* A `--per-doc 3` dev pass (284 cases, judge sampled at 20%) is **~1 hour** and is what
  Step 2 was measured on. The per-document spread is kept (all 90 documents with a usable
  TOC are included); only the cases per document are cut, and that is stated with every
  number.
* Two concurrent runs against the same project shared the quota and produced a burst of
  429s (24 retries in 10 minutes), so the steps run strictly one at a time.

**Measured free-tier caps (Gemini, 2026-02-14)** — these are request/day limits per model,
not token limits, and they are what actually blocked the sprint:

| model | requests/day | evidence |
|---|---|---|
| `gemini-3.5-flash-lite` | 500 | `run_dev_real.log` (exhausted at case 50/271) |
| `gemini-3.1-flash-lite` (and `-preview`, same bucket) | 500 | `run_dev_real_quota_exhausted_125cases.log` |
| `gemini-3.8-flash` | **20** | `run_dev_real_quota_abort3_3.8flash.log` |
| `gemini-3.6-flash` | none (HTTP 500 on every probe) | `model_probe.txt` probes |
| `gemini-3.7-flash`, `gemini-4-neon`, `gemini-flash-latest` | 0 | RateLimitError on the first call |

A 271-case dev pass needs 271 router + 271 generation requests, i.e. one 500-request bucket
per role **on an untouched day**. Learning the bucketing (three aborted attempts) is what
consumed the day's allowance, so the dev baseline and the held-out run could not both run.

**Consequence for the sprint**: Steps 3 (natural-language questions), 4b (real-model
re-measure of the clause split), 5 (fit the confidence calibration) and 6 (full-dev
confirmation of a prompt winner) each need a *separate* real-model pass. At ~1 h per dev
pass plus a ~1 h held-out pass, four of them cannot fit in one session. In the event even
the *dev* pass did not complete: four attempts spent the day's buckets, and the held-out
run (Step 8) never started, so Sprint 4 ends NO-GO on power rather than on quality. Each
missing step is implemented (or specified) and runs with one command on a fresh quota day.

**Fix for the owner**: a paid key (DeepSeek ~USD 0.4/dev pass, or Groq Dev Tier) removes
the rate ceiling and the daily request cap, which is the only thing standing between this
sprint and a full 731-case dev pass per iteration.

---

## B8 — Sprint 5 Step 0: the env key is still free tier, so no real dev pass could run

**Attempted**

1. Read the variable names from the source (`backend/app/settings.py`, `.env.example`):
   `OPENAI_COMPAT_API_KEY`, `OPENAI_COMPAT_BASE_URL`, `ROUTER_MODEL`, `GENERATION_MODEL`,
   `FAITHFULNESS_JUDGE*`, `EMBEDDING_PROVIDER`.
2. Checked every env file present (`.env`, `.env.sprint3`, `.env.sprint3.gemini`,
   `.env.sprint4.gemini`) with `python scripts/run_with_env.py --env-file <f> --check`:
   all four required names are set in the three sprint files; the shell environment has
   none of them. The two `.gemini` files carry the **same** key hash as Sprint 4.
3. Ran the smoke test against both endpoints (one Gemini key, one Groq key).

**Exact output**

```
$ python scripts/run_with_env.py --env-file .env.sprint4.gemini -- python scripts/provider_smoke.py
openai.RateLimitError: Error code: 429 … Quota exceeded for metric:
generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 500,
model: gemini-3.5-flash-lite … Generate content requests per day limit exceeded on Free Tier.
EXIT=1

$ python scripts/run_with_env.py --env-file .env.sprint3 -- python scripts/provider_smoke.py
routing call    → {"ranked_sections": [{"section_id": "002", …}]}
generation call → "The bank's policy requires that interest-rate-risk limits …"
EXIT=0
```

**Why that is still blocked** (measured in `docs/saas/evidence/sprint5/00_preflight/`)

* A dev pass needs **794 router + 729 generation + 334 judge** requests and
  2,147,179 + 5,053,054 input tokens (`pass_budget.txt`).
* Gemini free tier: **500 requests/day/model** (`endpoint_limits.txt`), and the
  `gemini-3.5-flash-lite` bucket was already exhausted when this sprint started.
* Groq free tier: **1,000 requests/day and 8,000 tokens/minute** (response headers). The
  requests fit, the token ceiling does not: ≥ 15 hours of continuous pacing per pass.

**What was done instead**

* Step 0 evidence, the preflight table and the cost log are written; **no pass was
  started**, per rule 7.
* The two code changes that make the next attempt survivable are implemented and tested
  (ADR-0025): a per-case JSONL journal with `--resume`, and `--max-requests`, which
  refuses to start a pass whose request count exceeds the cap. Verified end to end with
  the real CLI on offline cases (resumed 1 of 2 cases, journal kept `route_confidence`).
* `scripts/pass_budget.py` turns the preflight into one command, so the request/token
  count is a measurement rather than an estimate typed into a doc.

**Fix for the owner**: paste a paid key into `.env.sprint5` (`.gitignored`) —
`OPENAI_COMPAT_BASE_URL`, `OPENAI_COMPAT_API_KEY`, `ROUTER_MODEL`, `GENERATION_MODEL`,
`FAITHFULNESS_JUDGE_MODEL`, plus `FAITHFULNESS_JUDGE_SAMPLE=0.3`. A paid Gemini key
removes the daily cap; Groq Dev Tier removes the token ceiling. Then:
`python scripts/run_with_env.py --env-file .env.sprint5 -- python -m benchmark.runner
--split dev --modes evidence --out docs/saas/evidence/sprint5/02_real_baseline_dev`.
No further code change is needed.
