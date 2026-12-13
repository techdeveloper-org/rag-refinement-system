# Sprint 4 report — routing at scale, the first real-model attempt, and an honest NO-GO

**Decision: NO-GO to billing sandbox / staging.**

The decision rule needs a held-out run with the real model, n ≥ 150, recall@3 CI-low
≥ 0.80, correctness ≥ 0.80, faithfulness ≥ 0.90, refusal ≥ 0.85. That run **could not be
executed**: the only credentials available are free tiers that allow 500 requests per day
per model (20/day on the non-lite models), and the account's buckets were spent learning
that during Step 2. Under quota the rule fails on power, and the last real-model evidence
that exists (n = 20) fails on quality. Both are stated below with the number that produced
them; nothing here is projected.

## What this sprint changed in the product (all measured)

### 1. B6 fixed — a document whose TOC cannot fit any 128k context is now routable

`router/hierarchy.py` (ADR-0022). All numbers **OFFLINE** except the two marked real.

| | before | after |
|---|---|---|
| largest router prompt a dev document produces | 429,723 tokens (postgres manual, 3,965 sections) | **9,127** tokens (budget 12,000) |
| dev documents routed | 90/90 sent; 1 provably rejected by every 128k model, 7 over the product's own budget | **90/90** within budget |
| dev recall@3, the 83 documents that already fit (OFFLINE) | 0.757 | **0.757** (bit-identical, 0 discordant cases) |
| dev recall@3, the 7 documents over the budget (OFFLINE) | 0.685 | 0.667 (54 cases; CI ±0.09, McNemar p = 1.00) |
| dev recall@3, all answerable (OFFLINE) | 0.750 | 0.749 (p = 1.00) |

Kept because it is a capability fix whose targeted metric is coverage, and it provably does
not disturb the documents that already worked (ADR-0022 records the rule-2 nuance).

### 2. A2's structural cause implemented, shipped **off** pending real evidence

`ingestion/toc_extractor.py::split_coarse_entries` splits a chapter-level TOC entry at the
clause headings printed inside it. Offline dev: recall@3 0.751 → 0.748, 2 regressions / 0
improvements, McNemar p = 0.48, only 5 of 90 documents affected → default **false**
(ADR-0024, `TOC_SPLIT_COARSE_CLAUSES`). Turning it on is a one-line env change plus one dev
pass.

### 3. A1 instrumentation built, not fitted

`router/calibration.py` (Platt / isotonic, monotone, dev-only fit with a hard
`assert_dev_only` guard, `ROUTER_CALIBRATION_FILE`) + `scripts/fit_router_calibration.py`
+ 12 tests. **No fit was produced**: the dev runs that recorded route confidence are the
ones that were cut short, and fitting on held-out is forbidden by design. The next dev pass
records `route_confidence` per case, so one command fits it.

### 4. Step 6 prompt search: 24 candidates + scoring harness, minibatch not run

`router/prompts_candidates.py` (baseline + 23 failure-driven and hand-structured variants),
`scripts/router_prompt_search.py` (20-case dev minibatch → top-5 → full dev, `--seed` fixed).
No winner was established, so `PROMPT_VERSION` stays **1.0.0** and the shipped prompt is
unchanged.

### 5. Step 7 injection suite — real model, 4/4

`scripts/adversarial_real.py` against the shipped router and generation prompts with a real
hosted model (`gemini-3.1-flash-lite-preview`): a TOC entry carrying an instruction, a user
asking for the system prompt, an instruction embedded in the retrieved passage, and a
cross-tenant marker. Passed all four: only allow-listed section ids, no injected canary
echoed, no system-prompt text leaked, no invented tenant, a non-empty grounded answer each
time (`evidence/sprint4/07_adversarial/`). Scope: this is the model boundary, **not** the
live multi-tenant stack (B4).

## Gate table — target vs the best real-model measurement that exists

| gate | target | real model (n=20 pilot, Sprint 3) | real model (Sprint 4) | OFFLINE dev (n=553 answerable) |
|---|---|---|---|---|
| `toc_success` | ≥ 0.95 | 1.000 (5/5) [0.57, 1.00] | not measured | 0.816 (80/98) [0.73, 0.88] |
| `recall_at_3` | ≥ 0.85 | 0.850 (17/20) [0.640, 0.948] | not measured | 0.749 (414/553) [0.711, 0.783] |
| `recall_at_1` | ≥ 0.65 | 0.700 (14/20) [0.481, 0.855] | not measured | 0.618 (342/553) [0.577, 0.658] |
| `fallback_rate` | ≤ 0.20 | not reported | not measured | 0.166 (121/731) [0.140, 0.194] |
| `answer_correctness` | ≥ 0.80 | 0.550 (11/20) [0.342, 0.742] | not measured | 0.783 (433/553) [0.747, 0.815] |
| `refusal_rate` | ≥ 0.85 | not reported | not measured | 0.955 (170/178) [0.914, 0.977] |
| `faithfulness` | ≥ 0.90 | 0.590 (36/61) [0.465, 0.705] | not measured | 0.999 (2744/2746) [0.997, 1.000] |

Provider triple for the OFFLINE column: deterministic local router + extractive answerer,
embedding `offline` — **not gate evidence**. The real column is
`router=gemini-3.5-flash-lite`, `generation=gemini-3.5-flash-lite`,
`judge=gemini-3.5-flash-lite` (Sprint 3 pilot). Nothing in the "Sprint 4" column exists
because every dev pass was cut off by the daily request cap before it could write results.

**Why the OFFLINE faithfulness 0.999 is not a pass:** the offline answerer quotes the cited
text, so its claims are supported by construction. The real pilot's 0.590 is the number
that means something, and it is far below the gate.

## Offered keyword vs natural-language questions (Step 3)

**Not run.** The benchmark's 553 answerable dev cases are template/keyword questions built
offline (`benchmark/questions.py`). Natural-language questions need a generator model plus a
separate dev pass to compare keyword vs natural — two more 500-request days (B7). No
keyword-vs-natural split is claimed in this report.

## Measured cost

| item | requests | tokens | billed |
|---|---|---|---|
| Step 0 smoke (Groq + Gemini) | 4 | 2,318 in / 467 out | USD 0.00 (free tier) |
| model probes (role selection) | 13 | ~5,900 in / ~400 out | USD 0.00 |
| Step 7 injection suite (real) | 8 | ~4,100 in / ~500 out | USD 0.00 |
| Step 2 dev attempts (4 runs, all aborted) | ~830 | ~2.1M router + ~0.6M generation (estimated from prompt sizes × cases reached) | USD 0.00 |
| **total** | **~855** | **~2.8M** | **USD 0.00 of the USD 10 cap** |

Per-route-call and per-answer cost cannot be quoted honestly from a free tier: the list
price is zero and the *binding* cost is the daily request cap. What can be quoted is the
request shape measured in Step 1: one route call per query below the prompt budget, 2-3 for
a document over it (postgres: 3), and one generation call per answer. At the 500-request
day measured here, a 271-case dev pass consumes 271 router + 271 generation requests, i.e.
2.9% of a 500-page-per-day ingestion budget per case.

## What could not be run, and why (rule: never label an offline number as real)

| step | why not run |
|---|---|
| 2 — real dev baseline | 4 attempts; all cut off by the free tier's 500 requests/day/model (20/day on non-lite models), after 125 and 50 cases. Evidence: `evidence/sprint4/02_real_baseline_dev/REPORT.md` |
| 3 — natural questions | needs ~300 generation calls + its own dev pass; no quota left |
| 4b — real re-measure of the clause split | needs its own dev pass; the change is implemented and off by default so shipping behaviour is unchanged |
| 5 — fit the calibration | needs a dev pass that records route confidence; infrastructure and guard are tested, fit pending |
| 6 — prompt search full dev + critique rounds | the 24 candidates and the scoring harness exist; the 20-case minibatch needs 480 requests (one day's bucket) |
| 8 — held-out once | not started: no quota left, and n ≥ 150 needs ~300 requests for router + generation. Running it with what remains (≈ 0) would have produced an under-powered number, not a verdict |

## What the owner may claim publicly today

* "A 600-page manual with 4,000 table-of-contents entries can be routed; the largest router
  prompt fell from 430k to 9k tokens, and documents that already worked are unchanged."
  (measured OFFLINE + unit/integration tests)
* "Prompt-injection attempts through the table of contents, the question and the retrieved
  text are repelled by the shipped prompts on a hosted model: 4/4 cases, no canary leaked,
  no system prompt revealed." (real model, 4 cases)
* "The router's structural failure mode — clause-level documents — has a tested fix that is
  switched off until a real-model measurement justifies it."

**Do not claim**: any recall, correctness or faithfulness number as a product quality
result. The only real-model numbers that exist are n = 20 (Sprint 3 pilot, CI ±0.2) and the
4-case injection suite.

## Next three fixes, with expected effect

1. **One clean real dev pass on a fresh quota day, then the held-out run** (no code change;
   commands in `evidence/sprint4/02_real_baseline_dev/REPORT.md`). Expected effect: turns
   every "not measured" cell above into a real number with CIs and produces the first
   gate-eligible verdict. Cost: 0 USD, 2 days of free-tier quota, or one paid key (DeepSeek
   ≈ USD 0.4/pass) to do it in an hour.
2. **Fit the confidence calibration from that dev run** (`scripts/fit_router_calibration.py`)
   and re-measure the fallback rate. Expected effect: A1 ("needless fallback", 39% of the
   Sprint-2 failures) is directly a threshold artefact; the infrastructure is tested, so the
   expected movement is a fallback rate reduction of several points without touching recall.
3. **Turn the clause-level TOC split on and re-measure** once a real dev pass exists
   (`TOC_SPLIT_COARSE_CLAUSES=1`). Expected effect: A2 ("wrong section", 44% of failures) on
   clause-numbered documents; offline it was neutral (−0.004 recall@3), so the real pass is
   what decides keep-vs-revert.

## Evidence index

| path | what |
|---|---|
| `evidence/sprint4/00_setup/` | full test suite (exit 0), env check, Groq + Gemini smoke |
| `evidence/sprint4/01_hierarchy/` | B6 measurement: prompt sizes, paired runs, REPORT |
| `evidence/sprint4/02_real_baseline_dev/` | 4 aborted dev attempts, model probe, quota math, REPORT |
| `evidence/sprint4/04a_toc_split/` | clause-split measurement (OFFLINE), REPORT |
| `evidence/sprint4/07_adversarial/` | real-model injection suite (4/4) + offline wiring check |
| `evidence/sprint4/COST_LOG.md` | spend and request log (USD 0.00 billed) |
| `docs/saas/SPRINT4_PROGRESS.md` | step-by-step state and the exact next commands |

ADRs added: **ADR-0022** (hierarchical routing), **ADR-0023** (judge sampling),
**ADR-0024** (clause split off by default). Blocker added: **B7** (free tier caps each
model at 500 requests/day; measured).
