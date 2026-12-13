# Step 4a/4b — split coarse TOC entries at numbered clause headings (A2)

**Verdict: implemented, tests green, and shipped DISABLED by default.** The offline
dev measurement showed no improvement (2 regressions, 0 improvements, McNemar
p = 0.48), so per rule 2 it is not enabled until a real-model dev run supports it.
Every number here is **OFFLINE** and none of it is a gate verdict.

## Why (failure A2)

A2 — "wrong section" — is the largest failure bucket in the Sprint-2 taxonomy (44% of
failures). One cause is structural: a bookmark TOC that stops at chapter level
("Chapter 4", pp. 40-95) while the body numbers its clauses (``4.2.1``, ``Article 12``,
``Section 3(b)``). The router then has one candidate for 55 pages: it can route the
right *chapter* and still cite the wrong *clause*.

## What was built (`ingestion/toc_extractor.py`)

`split_coarse_entries(entries, pages)`:

* scans each **leaf** entry whose span is ≥ 8 pages for numbered clause headings in its
  own page text (dotted decimals, ``Article|Section|Rule|Regulation|Clause N``, roman
  numerals, ``3(b)`` sub-clauses);
* accepts only **strictly increasing** numbering, so a running header or a
  cross-reference cannot become a section;
* tiles the parent's span exactly: an optional intro entry for the pages before the
  first clause, then one entry per clause, each ending the page before the next starts.
  The interval-map invariants (contiguous, disjoint, no empty range, same total
  coverage) are re-checked before the split is accepted, and the original entries are
  returned unchanged if anything would break;
* logs each split at INFO; entries with children, short entries and entries with fewer
  than 3 clause headings are returned untouched.

`extract_toc` applies it to Scenario A and B results. The switch is
``TOC_SPLIT_COARSE_CLAUSES`` (default **false** — see the verdict above).

Tests: `ingestion/tests/test_toc_split.py`, 15 tests (decimal/article/section labels,
intro entry, short entry, entry with children, too few headings, decreasing numbers,
exact page coverage, extract_toc integration, the switch, ordering-key parsing).

Also fixed while here (a correctness bug the change exposed): the benchmark's question
cache key did not include the TOC, so a TOC change would have reused cached questions
whose ground-truth section ids no longer existed and silently collapsed every recall
number. `benchmark/runner.py::_questions_fingerprint` now hashes
(section_id, page_start, page_end) per document; `tests/test_questions_cache_key.py`.

## Measurement (OFFLINE, dev, budget 12,000 both arms)

`dev_offline_split_off` (switch off) vs `dev_offline_hierarchical` (switch on),
551 paired answerable cases:

| Metric | off | on | delta | delta 95% CI | regressions | improvements | McNemar p |
|---|---|---|---|---|---|---|---|
| `recall_at_3` | 0.751 | 0.748 | -0.004 | [-0.009, +0.000] | 2 | 0 | 0.48 |
| `recall_at_1` | 0.621 | 0.617 | -0.004 | [-0.011, +0.004] | 3 | 1 | 0.62 |

Only 5 of 90 dev documents changed TOC, so this is a small effect on a small subset:

| Document | sections off → on | answerable | recall@3 off → on |
|---|---|---|---|
| book-postgresql16 | 3,948 → 3,965 | 9 | 8 → 8 |
| gov-nist-csf | 26 → 30 | 6 | 3 → 3 |
| gov-nist-sp800-57 | 190 → 194 | 8 | 5 → 5 |
| gov-nist-sp800-63b | 120 → 123 | 7 | 5 → 3 |
| rfc-9110 | 311 → 320 | 6 | 4 → 4 |

## Why the offline result is weak evidence *for* the mechanism

The offline router scores sections by term overlap. Finer sections add near-duplicate
distractors and shrink the page scope the evidence fusion works over, which is why 63b
loses two cases. A model that reads titles semantically should gain from clause-level
granularity — that is exactly the A2 hypothesis, and it can only be tested with a real
model. This step's real-model half (Step 4b) was **not run**: the free tier's pacing
puts a 286-case dev pass at ~1 h per run, and the sprint's remaining quota went to the
first full real baseline (Step 2) and the held-out run (Step 8). Cost of running it
later: one dev pass with the switch on (same command as Step 2, plus
`TOC_SPLIT_COARSE_CLAUSES=1`).

## Decision (ADR-0024)

Ship the code, default off. Enable when a real-model dev run shows recall@3 up with
p < 0.05 and no regression; the switch makes that a one-line env change plus a re-run,
and the split needs no code revert if it loses.

## Evidence files

| file | what |
|---|---|
| `dev_offline_split_off/` | OFFLINE dev run, switch off |
| `run_split_off.log` | full run log |
| `paired_split_on_vs_off.md/.json` | paired McNemar, off vs on |
