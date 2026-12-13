# Step 2 — real-model dev baseline: attempted four times, **no number produced**

**Status: BLOCKED by the free tier's daily request cap, not by the code.** Every
configuration error was fixed between attempts; the last attempt reached 50 of 271 cases
before the router model's 500-requests-per-day bucket ran out. An aborted run writes no
`results.json`, so **no partial metric is reported** — a number from 50 cases with a ±0.14
CI would not be a baseline.

Provider triple used on the last attempts (all from `/models`, smoke-tested):
`router=gemini-3.5-flash-lite`, `generation=gemini-flash-lite-latest`,
`judge=gemini-flash-lite-latest`, embeddings `offline`, base
`https://generativelanguage.googleapis.com/v1beta/openai`.
Probe evidence (each model answered a routing + generation prompt with non-empty
content): `model_probe.txt`.

## What each attempt hit

| # | configuration | cases reached | what stopped it |
|---|---|---|---|
| 1 | `--per-doc 8`, judge 30% | 125 / 284 | `gemini-3.1-flash-lite`: *"requests per day limit exceeded, limit: 500"* (`run_dev_real_quota_exhausted_125cases.log`) |
| 2 | `--per-doc 2`, generation moved to the `-preview` id | 0 | the `-preview` id **shares the bucket** of its stable id; still `gemini-3.1-flash-lite`, still 500/day (`run_dev_real_quota_abort2.log`) |
| 3 | `--per-doc 2`, generation+judge on `gemini-3.8-flash` | 0 | `gemini-3.8-flash` has **20 requests/day** on this tier (`run_dev_real_quota_abort3_3.8flash.log`) |
| 4 | `--per-doc 1` (271 cases, all 90 documents), judge 10% on `gemini-flash-lite-latest` | 50 / 271 | `gemini-3.5-flash-lite`: 500/day exhausted (`run_dev_real.log`) |

Two earlier attempts died on *my* configuration (a run whose environment silently kept
the old models, and a duplicate-run collision that produced a burst of 429s); both are in
this folder and are not counted as measurements.

## Measured quota (this is the sprint's real constraint)

| model | free-tier requests/day (measured) | notes |
|---|---|---|
| `gemini-3.5-flash-lite` | **500** | usable as one role for a full 271-case pass, if nothing else touches it |
| `gemini-3.1-flash-lite` (and its `-preview` alias) | **500**, shared bucket | exhausted by attempt 1 |
| `gemini-3.8-flash` | **20** | unusable for a pass |
| `gemini-3.6-flash` | — | HTTP 500 on every probe |
| `gemini-3.7-flash`, `gemini-4-neon`, `gemini-flash-latest` | **0** (no free quota) | RateLimitError on the first call |
| Groq `gpt-oss-20b` / `gpt-oss-120b` | 1,000 requests/day but **8,000 tokens/minute** | the router prompt alone is 2–9k tokens, so a pass is paced to days (BLOCKERS B5) |

A 271-case dev pass needs **271 router + 271 generation requests**. That fits *one*
500-request bucket per role — but only if the buckets are untouched that day. Learning
which ids share buckets (attempts 1–3) consumed the day's allowance, which is why attempt
4 ran out at case 50.

## What to run tomorrow, exactly

Buckets reset daily. The first command below is a complete dev baseline; it needs no code
change and no money:

```bash
# .env.sprint4.gemini: only these three lines matter, one role per untouched bucket
ROUTER_MODEL=gemini-3.5-flash-lite        # 271 requests, bucket untouched today
GENERATION_MODEL=gemini-3.1-flash-lite    # 271 requests, bucket untouched today
FAITHFULNESS_JUDGE=0                      # judging needs a third bucket; see below

python scripts/run_with_env.py --env-file .env.sprint4.gemini -- \
    python -m benchmark.runner --split dev --modes evidence --per-doc 1 \
    --out docs/saas/evidence/sprint4/02_real_baseline_dev/dev_real
```

That yields recall@3 / recall@1 / fallback / correctness at n = 271 with faithfulness
**not measured** (judge off). To judge as well, run the judge as a second pass the next day
(`FAITHFULNESS_JUDGE=1 FAITHFULNESS_JUDGE_SAMPLE=0.1`, ~10 answers × ~4 claims = ~40
calls) — a judged faithfulness number is required by the gate, so the two-pass structure is
the cheapest honest way on this tier.

## Why no pilot number is reported here either

The Sprint-3 pilot (n = 20, same tier, `evidence/sprint3/02_real_baseline_dev/dev_pilot_gemini/`)
already showed the harness working end to end with a hosted model on the shipped path, and
its own CI is ±0.2. Repeating it would add nothing to the record, so the quota was spent
trying to get past n = 100 instead.

## Cost

**billed: USD 0.00** (free tier). Requests spent on the four attempts are logged in
`docs/saas/evidence/sprint4/COST_LOG.md`; the token counts are visible in each log's
per-case progress and in `model_probe.txt`.
