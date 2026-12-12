# Phase 1 quality — honest status

The §6 quality gates are **NOT met**. This file states exactly which, why, what
was tried, and what the evidence supports as a product claim. Nothing here is a
projection: every number is copied from
`docs/saas/evidence/01_quality/benchmark-2026-02-11/report.md`, produced by
`python -m benchmark.runner`.

## Measured vs target (30 documents, 181 cases, **offline providers**)

| Gate (§6) | Target | Measured | 95 % CI | Verdict |
|---|---|---|---|---|
| TOC extraction success | ≥ 0.95 | 0.933 (28/30) | [0.787, 0.982] | FAIL |
| routing recall@3 | ≥ 0.85 (CI-low ≥ 0.80) | 0.678 (82/121) | [0.590, 0.754] | FAIL |
| routing recall@1 | ≥ 0.65 | 0.529 (64/121) | [0.441, 0.616] | FAIL |
| fallback rate | ≤ 0.20 | 0.138 (25/181) | [0.095, 0.196] | **PASS** |
| answer correctness | ≥ 0.80 | 0.678 (82/121) | [0.590, 0.754] | FAIL |
| unanswerable refused | ≥ 0.85 | 0.783 (47/60) | [0.664, 0.869] | FAIL |
| median token reduction | report truthfully | **83.8 %** (p10 53.1 %, p90 97.7 %, n=156) | — | — |
| `/v1/route` p50 / p95 (offline) | p95 ≤ 800 ms | 23.3 / 91.8 ms | — | PASS (offline) |

Gates **not measurable here at all** (no provider keys, no cloud, no load
generator run against a real LLM): faithfulness / citation precision, latency
under 50 concurrent *real-provider* users, end-to-end answer time-to-first-token.
See `HANDOFF.md`.

## Why the numbers are what they are

1. **The router measured here is the offline deterministic one.** `LLM_PROVIDER`
   is `offline` on this machine (no `ANTHROPIC_API_KEY`, no `DEEPSEEK_API_KEY`);
   ADR-0004 records the decision to publish the offline number, labelled, rather
   than fabricate a hosted one. The offline router is a lexical scorer over the
   TOC digest; the production router is Claude Haiku reading the same digest plus
   section summaries and keyword tails. *The two are not interchangeable and the
   §6 gates were specified for the hosted one.*
2. **The corpus is real but the query distribution is generated.** Questions are
   synthesised deterministically from evidence sentences (no LLM in the loop, so
   the generator can never see router output). They are keyword-style, which
   systematically under-represents how humans phrase questions, and they are
   *harder* for a lexical router than natural questions (measured: natural
   questions such as "What is multi-head attention?" route with confidence 1.0;
   generated keyword strings often fall below the abstention floor).
3. **Two of 30 documents have no usable TOC** (`arxiv-gpt4tech`,
   `gov-rbi-prudential`), which is a genuine Scenario-C outcome and correctly
   reported as a TOC failure rather than hidden.
4. **The held-out split is too small to be conclusive.** 10 of 48 manifest
   entries failed to download (7 dead URLs recorded in the manifest, 1 HTML-only
   SEC filing, 2 Wikimedia-PDF-export 503s), and most of those land in the held-out
   bucket, leaving n = 6. The gate requires n ≥ 150 on the held-out split.

## What the evidence DOES support as a product claim

* Routing to sections cuts context by a **median 83.8 %** versus sending the whole
  document (95 % CI is not meaningful for a median here — the p10/p90 spread is
  reported instead: 53.1 % / 97.7 %). The old README claim of "40–70 %" understated
  the reduction and was replaced with the measured figure.
* Evidence fusion (router + lexical sections) lifts recall@1 from 0.133 to 0.453
  with **zero regressions across 181 paired cases (McNemar p < 1e-13)**. This is a
  real, statistically significant product improvement and it ships on by default.
* Abstention is a tunable, measured trade-off, not a slogan: at
  `EXTRACTIVE_MIN_QUERY_COVERAGE=0.45`, 78 % of unanswerable questions are refused
  at a cost of 1.1 pp of answer correctness.

## Exact next steps (in order)

1. **Get a provider key and run the same harness unchanged.**
   `OPENAI_COMPAT_API_KEY=… OPENAI_COMPAT_BASE_URL=https://api.deepseek.com/v1
   LLM_PROVIDER=openai_compat make benchmark`. This is the only way to answer
   whether §6 passes; nothing in this repository currently claims it does.
2. **Grow the held-out split to ≥ 25 documents** (fix the dead URLs, add licensed
   replacements) so n ≥ 150 on held-out.
3. **Scenario-B section granularity** (taxonomy A2, 27 cases): split long
   chapter-level TOC entries at numbered clause headings.
4. **Answerability classifier** (taxonomy A5, 13 cases): replace the lexical
   coverage threshold with a trained/LLM-judged gate; measure refusal *and*
   correctness together.
5. **Human audit of 10 % of questions** (`corpus/AUDIT.md`), then a prompt-
   optimisation round (APE/APO) **on the dev split only**, confirmed once on
   held-out, with McNemar reported (`PROMPT_VERSION` already exists in
   `router/prompts.py` for exactly this).
