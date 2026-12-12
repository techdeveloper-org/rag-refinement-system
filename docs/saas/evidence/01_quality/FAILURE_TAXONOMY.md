# Failure taxonomy — real-document benchmark (2026-02-11)

Source: `docs/saas/evidence/01_quality/benchmark-2026-02-11/` (181 cases over 30
documents, page-anchored ground truth, offline providers — see the report's
"Provider triple" block; the run is reproducible with `make benchmark`).

Regenerate this file's numbers with:

```bash
python -m benchmark.runner --split all --limit 30 --per-doc 6 \
  --out docs/saas/evidence/01_quality/benchmark-2026-02-11
```

## Counts by category

| # | Category | Count | Share of answerable (121) |
|---|---|---|---|
| A2 | Wrong section — correct section not in the router's top 3 | 27 | 22.3 % |
| A5 | Unanswerable question answered anyway (abstention failure) | 13 | — (of 60 unanswerable) |
| A1 | Fallback fired on an answerable question | 12 | 9.9 % |
| A3 | Right section routed, evidence outside the retrieved scope | 5 | 4.1 % |
| A4 | Evidence present, answer scoring miss | 3 | 2.5 % |

Failures by domain: `ml` 115, `security` 37, `finance` 10, `legal` 7, `crypto` 6,
`networking` 6 cases (absolute case counts, not failure counts — 40 % of the
corpus is other-domain government/regulatory material).

Worst documents for "wrong section": `arxiv-vit`, `gov-nist-sp800-63b`,
`gov-nist-sp800-57`, `gov-nist-csf`, `arxiv-chainofthought` (2–3 misses each).
All four NIST/CFR-style documents are **Scenario B** (heuristic headers), where
the TOC granularity is coarser than the question's target.

## What was fixed in this phase (with evidence)

### F1 — Evidence fusion was not reaching the benchmark (fixed, significant)

The benchmark initially measured only the raw router graph, which is *not* what
`POST /v1/route` does: the API fuses router confidence with lexical evidence
(`backend/app/adapters/router.py::_fuse_evidence`). Wiring the benchmark through
the shipped function changed the result dramatically:

| Metric | `router_only` | `router` + evidence | Δ |
|---|---|---|---|
| recall@1 | 0.133 | 0.453 | +0.320 |
| recall@3 | 0.207 | 0.678 | +0.471 |
| fallback rate | 0.735 | 0.138 | −0.597 |

Paired McNemar on recall@1, n = 181: **58 cases improved, 0 regressed,
p < 1e-13**. This is the single largest quality lever found and it was already in
the product; the benchmark had been measuring a different code path.

### F2 — Offline confidence was absolute-only (fixed, small but consistent)

`router/local_llm.py` reported confidence as absolute IDF coverage of the TOC
digest. A query with one word the TOC never uses could only reach ~0.4 even when
exactly one section clearly carried the answer, so the router abstained. Adding a
relative term (score vs the best section, gated by an absolute evidence floor
`RELATIVE_ABSTAIN_FLOOR`) on the dev split:

| Metric | absolute | relative |
|---|---|---|
| recall@3 | 0.111 | 0.167 |
| fallback rate | 0.889 | 0.611 |
| answer correctness | 0.111 | 0.222 |

n = 18 on three dev documents — directionally consistent and mechanistically
explained, but **not statistically significant at this n**; it is kept because it
is also the behaviour the calibration analysis predicts, and it costs nothing.

### F3 — Answerability gate for the extractive answerer (fixed, significant)

With evidence fusion on, abstention collapsed: the fusion promotes *some* section
for almost every query, so an unanswerable question found a lexically overlapping
sentence and got answered (refusal 0.95 → 0.22). Adding
`ExtractiveGenerationLLM(min_query_coverage=…)` — refuse unless the evidence
covers a minimum fraction of the question's content terms — was tuned **on the dev
split only**:

| `min_query_coverage` | answer correctness (dev) | unanswerable refused (dev) |
|---|---|---|
| 0.00 | 0.686 | 0.217 |
| 0.20 | 0.686 | 0.550 |
| **0.45** | **0.675** | **0.776** |
| 0.60 | 0.615 | 0.845 |

0.45 is the knee: it almost doubles abstention precision for 1.1 pp of answer
correctness. Confirmed once on the frozen held-out split (4 usable documents,
n = 6 — far below the n ≥ 150 the gate requires, so treat that number as
directional only): recall@1 0.750, fallback 0.000, correctness 0.750, refusal 1.000.

## What was tried and did NOT work (recorded so it is not retried blindly)

* **Section keyword tails in the TOC digest** (`ingestion.pipeline._section_keywords`
  wired into the benchmark's TOC): no measurable change on the dev split
  (recall@3 0.167 → 0.167). The offline router's BM25 document text is
  title+summary, so keywords only affect the *coverage* numerator, and the queries
  that fail share no vocabulary at all. Hypothesis: keywords matter for the hosted
  model (which reads the digest as prose), not for the lexical scorer.

## Remaining failure causes (ranked, with the next fix)

1. **A2 wrong section (27).** Concentrated in Scenario B documents whose TOC is
   coarse (e.g. NIST SP 800-53 has "CHAPTER THREE" level entries only). The fix is
   *section granularity*, not ranking: derive child sections inside long Scenario B
   chapters from numbered clause headings (`_detect_numbered_clauses` already
   exists but only fires when typographic headers are too few).
2. **A5 unanswerable answered (13).** The remaining 13 need a real answerability
   classifier (cross-encoder or NLI) rather than a lexical coverage threshold; a
   lexical threshold cannot separate "the words appear but the fact does not".
3. **A1 fallback on answerable (12).** All 12 are single-common-word queries
   ("introduction", "results") where the router's own confidence is genuinely
   ambiguous — acceptable behaviour for `fallback: true`, which the API documents
   as "use full-document retrieval".
4. **A3 evidence outside scope (5).** Routing is right but the retrieved chunk set
   missed the sentence; this is the retrieval layer (dense+BM25 fusion), not
   routing, and is out of scope for the routing benchmark.
