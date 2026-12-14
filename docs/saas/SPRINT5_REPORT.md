# Sprint 5 report — no measurement, and why (honest NO-GO)

**Outcome: NO-GO. There is no Sprint-5 gate number, because no real-model pass ran.**
Step 0 measured the credentials and stopped the sprint. Nothing here is a quality
measurement; the only real-model quality number in the project remains the Sprint-3
20-case pilot (recall@3 0.850, correctness 0.550, faithfulness 0.590, ±0.2 CI), which is
too small to decide a gate.

## Gate table

| gate (held-out, real model) | target (CI-low) | Sprint-5 measured | verdict |
| --- | --- | --- | --- |
| recall@3 | ≥ 0.80 | **not measured** | NOT DECIDED |
| answer correctness | ≥ 0.80 | **not measured** | NOT DECIDED |
| faithfulness (judge) | ≥ 0.90 | **not measured** | NOT DECIDED |
| unanswerable refused | ≥ 0.85 | **not measured** | NOT DECIDED |
| held-out n | ≥ 150 | held-out never run | NOT DECIDED |

The offline dev numbers (recall@3 0.749, recall@1 0.618, fallback 0.166, correctness
0.783) are **OFFLINE** — a deterministic heuristic router and an extractive answerer.
They are not gate evidence and are not used here to decide anything.

## Why the pass could not run (measured, not assumed)

| constraint | measured value | needed | source |
| --- | --- | --- | --- |
| Gemini requests/day/model | 500 (free tier) | 794 router, 729 generation | `evidence/sprint5/00_preflight/provider_smoke_gemini.log`, `endpoint_limits.txt` |
| Gemini bucket state on 2026-12-14 | exhausted before the sprint began | — | same 429 body (`retryDelay 11154s`) |
| Groq requests/day/model | 1,000 | 794 / 729 / 334 (fits) | response headers |
| Groq tokens/minute | 8,000 | 2,147,179 router + 5,053,054 generation input tokens (≥ 15 h of pacing) | response headers, `pass_budget.txt` |
| env key tier | free (`generate_content_free_tier_requests`) | paid / high quota | 429 body |

The owner's expectation was a paid or high-quota key in the env file this time. All three
sprint env files contain the **same key hash** as Sprint 4, and every generation call
reports the free-tier quota id. That is the blocker: `BLOCKED: no key with enough quota`
(BLOCKERS B8).

## What was delivered instead (and verified)

1. **Resumability** (ADR-0025): every finished case is fsynced to `<out>/cases.jsonl`
   before the next request; `--resume` restores them without spending a request;
   `--max-requests N` refuses to start a pass whose request count exceeds N; a fresh pass
   archives the previous journal instead of mixing two code versions. `route_confidence`
   is recorded per case. Verified through the real CLI on offline cases: `--max-requests 1`
   refused (exit 1, zero model calls), then a resumed run restored 1 of 2 cases and kept
   `route_confidence` 0.9923 / 0.7214 (`evidence/sprint5/01_resume/`).
2. **Preflight as a command**: `scripts/pass_budget.py` prints requests, input tokens and
   a per-role verdict against a supplied daily cap, from measured prompt sizes and case
   data; exit 3 when the pass cannot finish.
3. **Test suite**: full suite `EXIT=0`, 0 failures on the final tree
   (`evidence/sprint5/00_preflight/pytest_final.log`); 12 new tests for the two changes.
4. **Spend**: USD 0.000235 of the USD 8 cap (`evidence/sprint5/COST_LOG.md`). No pass was
   started, so no quota was wasted — which is the whole point of the guard.

## Steps 2–8

Not run, all for the same reason: every one of them needs at least one full real-model
dev pass, and Steps 2/4/5/6 need one per change (≈6 passes). With the current keys a
single pass cannot finish, so a partial pass would be the fourth repeat of the Sprint-4
failure mode: quota spent, no baseline.

## What the owner may claim publicly today

* **Nothing new about answer quality.** No claim about routing accuracy, correctness,
  faithfulness or refusal behaviour for the real model is supportable; the only
  real-model evidence is a 20-case pilot with a ±0.2 interval.
* The supportable statements are about mechanism, not quality: the router handles
  documents whose TOC exceeds the prompt budget (90/90 dev documents routed, largest
  prompt 427,652 → 8,729 tokens, `evidence/sprint5/00_preflight/router_prompt_sizes.txt`),
  and a benchmark pass is now crash-safe and budget-guarded.
* Do **not** narrow the product claim to "routing API only" on the strength of the
  offline number either: recall@3 0.749 is OFFLINE and decides no gate.

## Next three fixes, with expected effect

1. **A paid key** (`OPENAI_COMPAT_API_KEY` + model ids in `.env.sprint5`) — removes the
   hard stop. Expected effect: the full 729-case dev pass completes in one attempt and
   Step 3's cause ranking becomes possible for the first time. No code change needed.
2. **Step 2 → Step 3 immediately** once the key exists: failures labelled
   ROUTING/FALLBACK/GENERATION/CITATION/REFUSAL tell us whether the gap is routing
   (offline says 25 % miss at recall@3) or generation (pilot faithfulness 0.59). Expected
   effect: replaces three sprints of guessing with a ranked list of causes.
3. **Generation/citation prompt work (Step 6) only after Step 3**, one change per dev
   pass with McNemar. Expected effect: faithfulness is the largest suspected gap
   (0.59 → 0.90 target), so this is where the biggest movement should come from — but
   that is a hypothesis, not a measurement, until a pass runs.

## Test and evidence index

* `evidence/sprint5/00_preflight/` — suite logs, both smoke logs, endpoint limits,
  router prompt sizes, `pass_budget.txt`, `REPORT.md`.
* `evidence/sprint5/01_resume/` — guard refusal, fresh run, resumed run, journal, results.
* `docs/saas/SPRINT5_PROGRESS.md` — resume-here state, last commands, next three actions.
* `docs/saas/DECISIONS.md` ADR-0025 (journal + guard), ADR-0026 (stop at Step 0).
