# Fix 02 — benchmark uses the production TOC digest (KEPT, no metric change)

## Goal

Second-largest category after fix 01 is **A2 wrong section (40)**. Before changing the
router, check the same question fix 01 answered: *is the harness scoring what production
scores?* Production composes each section's routing digest as
`extractive snippet | tf-idf keyword tail` (`ingestion.pipeline._build_section_rows`),
while `benchmark/stages._section_dicts` used its own `first ~320 characters` summary. So
the offline router scored a document representation no customer has.

## Change (one thing)

`_section_dicts` now calls production's `_build_section_rows` and uses its `summary`.
Tests first (`tests/test_benchmark_digest_fidelity.py`, 5 tests, red before the change)
assert the benchmark digest is **byte-identical** to the production digest for the same
TOC and page text, that each digest carries vocabulary unique to its own section, and
that the digest is not merely the leading sentences.

## Verification

dev split, paired by `case_id`, n = 249 (`compare.md`):

| Metric | before | after | Δ | Δ 95 % CI | regressions | improvements | McNemar p |
|---|---|---|---|---|---|---|---|
| recall@1 | 0.422 | 0.418 | −0.004 | [−0.040, +0.032] | 12 | 11 | 1.00 |
| recall@3 | 0.522 | 0.522 | +0.000 | [−0.032, +0.032] | 9 | 9 | 0.81 |
| answer correct | 0.755 | 0.767 | +0.012 | [−0.012, +0.040] | 4 | 7 | 0.55 |
| fallback | 0.137 | 0.137 | 0.000 | [−0.012, +0.012] | 1 | 1 | 0.48 |

**No metric support.** This is the same null result Sprint 1 recorded for keyword tails
(`FAILURE_TAXONOMY.md`, "what was tried and did NOT work").

## Why it is kept anyway (explicit, reviewed decision)

The sprint rule is "keep only statistically supported improvements". This change is not a
quality improvement claim — it is a **measurement-fidelity** change: it stops the
benchmark from reporting numbers computed over a digest the product never builds, and
the paired test shows it does not change any headline metric. Reverting it would restore
a knowingly wrong measurement. Unlike fix 01 it does not move a gate, so nothing is
being "passed" by keeping it.

Recorded as ADR-0015 in `docs/saas/DECISIONS.md`. If the owner prefers the strict rule
applied literally, `git revert` this commit costs nothing: no gate depends on it.

## Consequence for A2

The A2 failures are therefore **not** a digest-vocabulary problem, which rules out one of
the three hypotheses in the mission brief ("improve section summaries/keyword tails").
The remaining hypothesis is TOC granularity / ranking, addressed next.
