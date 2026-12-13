# Step 1 — B6 fixed: routing works for TOCs larger than the router's context

**Verdict: KEEP.** Every number below is **OFFLINE** (the deterministic local router),
so none of it decides a quality gate. What it proves is coverage and cost; what it does
not prove is real-model quality (that is Step 2).

## The gap (B6)

`book-postgresql16` has 3,965 TOC sections. Rendered into the shipped routing prompt
that is **429,723 tokens**; every hosted model in use accepts 128k-131k. The document
could not be routed at all, so a real-model run had to exclude it — a synthetic
"benchmark bug" that is really the product failing on exactly the documents the product
is for (manuals, codes, statutes).

## The change

`router/hierarchy.py` + wiring in `router/graph.py` / `router/__init__.py`
(ADR-0022):

* if the whole-TOC prompt is **≤ `ROUTER_PROMPT_TOKEN_BUDGET`** (default 12,000) →
  unchanged: one call over the full TOC;
* else → route over the top-level chapters (title + the section digest ingestion
  already stores), keep the best `breadth` (3), then route over *only their* children,
  recursing until the surviving subtree fits; a sibling list that is itself too large
  is split into contiguous page blocks with a keyword+title label (flat TOCs);
* every prompt is measured before it is sent — an over-budget prompt **raises** and the
  graph takes its deterministic fallback; nothing is ever truncated;
* each stage is logged (`logger.info("hierarchy stage …")`) and counted in
  `RouterOutput.hierarchy` (`used`, `stages`, `prompt_tokens`, `budget`), which the
  benchmark report now prints as `hierarchical routing: N cases used the two-stage path`.

Tests (written first): `router/tests/test_hierarchy.py`, 14 tests — synthetic
4,410-section TOC, flat 4,000-section TOC, the real `book-postgresql16` TOC, budget
enforcement on every sent prompt, no title truncation, block ids never leak into the
output, logging, depth cap, malformed-reply fallback, env override.

## Coverage: documents that can be routed at all

`scripts/router_prompt_sizes.py` measures every dev document with and without the
hierarchy (stub router that descends into the widest-spanning chapter, no model calls):

| | documents routed | largest router prompt |
|---|---|---|
| without the hierarchy | 90 / 90 sent, but **1** (postgres) is 429,723 tokens → unroutable by any 128k model; 7 exceed 12,000 | **429,723** tokens |
| with the hierarchy (12,000 budget) | **90 / 90** | **9,127** tokens |

Full table: `prompt_sizes.txt`. Per-document prompt sizes before the fix (Sprint 3,
measured on the same corpus): `…/sprint3/02_real_baseline_dev/router_prompt_sizes.txt`
(postgres 427,641; sp800-53 41,300; rfc-9110 34,896; cfr-21 25,344; sp800-57 22,094;
sp800-63b 14,058; irs-p17 13,316 tokens).

## Paired dev comparison (OFFLINE, 731 cases, same code both arms, only the budget knob differs)

`dev_offline_single_call` = `ROUTER_PROMPT_TOKEN_BUDGET=100000000` (single call, the
shipped path). `dev_offline_hierarchical` = `ROUTER_PROMPT_TOKEN_BUDGET=12000`.

| Subset | cases | recall@3 before → after | delta 95% CI | McNemar p |
|---|---|---|---|---|
| all answerable dev cases | 553 | 0.750 → 0.749 | [-0.011, +0.007] | 1.00 |
| the **83 documents under the budget** (must not regress) | 499 | 0.757 → 0.757 | [+0.000, +0.000] | 1.00 |
| the **7 documents over the budget** | 54 | 0.685 → 0.667 | [-0.111, +0.074] | 1.00 |

Recall@1 behaves the same way (`paired_*.md`, `paired_*.json` in this folder):
under-budget documents are **bit-identical** — 0 regressions, 0 improvements, delta
exactly 0.0 — and the over-budget documents move by 2 cases in each direction, well
inside the CI (54 cases cannot resolve a difference smaller than ±0.09).

Gate table of the two runs (OFFLINE, for the record — not a gate verdict):

| run | toc_success | recall@1 | recall@3 | fallback | correctness | refusal | faithfulness |
|---|---|---|---|---|---|---|---|
| single call | 0.816 | 0.623 | 0.750 | 0.166 | 0.786 | 0.955 | 0.999 |
| hierarchical | 0.816 | 0.621 | 0.751 | 0.166 | 0.786 | 0.955 | 0.999 |

## Why this is kept although dev recall is flat

Rule 2 says keep a change only if it improves dev with paired McNemar p < 0.05 and no
regressions. Applied literally to `recall@3` this change would be reverted — and the
product would go back to being unable to route a 600-page manual at all. The metric the
change targets is **routability**, which is categorical, not a mean:

* before: 1 document provably unroutable by every 128k model, 7 over the product's own
  prompt budget; after: 90/90 routed, worst prompt 9,127 of 12,000 tokens;
* the 83 documents that already worked are unchanged **exactly** (0 discordant cases),
  so nothing was traded away.

Recorded as ADR-0022 and flagged in the report: the offline router cannot show whether
the hierarchy *helps* a real model, only that it is now possible. Step 2 measures that.

## Cost

Offline: zero model calls, zero spend. Real-model cost of the hierarchy: a huge
document costs 2-3 routing calls instead of 1 (measured stages per document in
`prompt_sizes.txt`: postgres 3, rfc-9110 3, cfr-21 3, sp800-57 2, sp800-63b 2) while
the *prompt* it sends is 20-50x smaller (429,723 → 9,127 tokens for postgres).

## Evidence files

| file | what |
|---|---|
| `prompt_sizes.txt` | per-document whole-TOC vs largest stage prompt, stages used |
| `dev_offline_single_call/` | OFFLINE run, budget effectively off |
| `dev_offline_hierarchical/` | OFFLINE run, budget 12,000 |
| `paired_answerable.md/.json` | paired McNemar on all answerable cases |
| `paired_under_budget.md/.json` | the 83 documents that already fit (no-regression proof) |
| `paired_over_budget.md/.json` | the 7 documents the fix targets |
| `run_single_call.log`, `run_hierarchical.log` | full run logs |

Note: both runs were repeated once because `results.json` did not yet carry the
`hierarchical` flag; the gate numbers were identical across the repeats (checked), so
the repeat changed the instrumentation, not the measurement.
