# Benchmark report

- Generated: 2026-12-12T13:44:27+00:00
- Split: **heldout** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 132; used in this run: 25; missing from cache: 9
- Wall time: 33.6s
- Python: 3.13.17 on Windows

## Provider triple (what produced these numbers)

```json
{
  "llm_provider": "offline",
  "embedding_provider": "offline",
  "answer_generator": "ExtractiveGenerationLLM (offline, deterministic)",
  "router_prompt_version": "1.0.0"
}
```

> **These are OFFLINE, deterministic-provider numbers.** They are a floor on
> pipeline wiring, not a real-model quality measurement. Rerun with
> `OPENAI_COMPAT_BASE_URL`/`ANTHROPIC_API_KEY` set to measure the real system.

## Quality gates (section 6, measured on this split)

| Gate | Target | Measured (95% CI) | Verdict |
|---|---|---|---|
| `toc_success` | >= 0.95 | 0.840 (21/25) [0.653, 0.936] | **FAIL** |
| `recall_at_3` | >= 0.85 | 0.788 (115/146) [0.714, 0.846] | **FAIL** |
| `recall_at_1` | >= 0.65 | 0.685 (100/146) [0.606, 0.755] | **PASS** |
| `fallback_rate` | <= 0.20 | 0.129 (25/194) [0.089, 0.183] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.829 (121/146) [0.759, 0.881] | **PASS** |
| `refusal_rate` | >= 0.85 | 0.958 (46/48) [0.860, 0.989] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 194 (146 answerable, 48 refusal-expected) |
| routing recall@1 | 0.685 (100/146) [0.606, 0.755] |
| routing recall@3 | 0.788 (115/146) [0.714, 0.846] |
| fallback rate | 0.129 (25/194) [0.089, 0.183] |
| evidence in scope | 0.794 (116/146) [0.722, 0.852] |
| answer correctness | 0.829 (121/146) [0.759, 0.881] |
| unanswerable correctly refused | 0.958 (46/48) [0.860, 0.989] |
| /v1/route p50 | 9.2 ms |
| /v1/route p95 | 19.5 ms |
| median token reduction vs full document | 70.3% (p10 0.0%, p90 91.1%, n=169) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 194 | 0.685 (100/146) [0.606, 0.755] | 0.788 (115/146) [0.714, 0.846] | 0.129 (25/194) [0.089, 0.183] | 0.829 (121/146) [0.759, 0.881] |
| `router_only` | 194 | 0.274 (40/146) [0.208, 0.351] | 0.294 (43/146) [0.227, 0.373] | 0.691 (134/194) [0.623, 0.751] | 0.308 (45/146) [0.239, 0.387] |

Paired McNemar test, n = 194 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.206 | 0.515 | 61 | 1 | 0.0000 | yes |
| recall_at_3 | 0.222 | 0.593 | 72 | 0 | 0.0000 | yes |
| correct | 0.469 | 0.861 | 76 | 0 | 0.0000 | yes |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| database | 32 | 0.875 (21/24) [0.690, 0.957] | 0.958 (23/24) [0.798, 0.993] | 0.062 (2/32) [0.017, 0.202] | 0.958 (23/24) [0.798, 0.993] |
| finance | 41 | 0.581 (18/31) [0.408, 0.736] | 0.645 (20/31) [0.469, 0.789] | 0.220 (9/41) [0.120, 0.367] | 0.742 (23/31) [0.568, 0.863] |
| legal | 17 | 0.846 (11/13) [0.578, 0.957] | 1.000 (13/13) [0.772, 1.000] | 0.000 (0/17) [0.000, 0.184] | 1.000 (13/13) [0.772, 1.000] |
| ml | 40 | 0.533 (16/30) [0.361, 0.698] | 0.667 (20/30) [0.488, 0.808] | 0.150 (6/40) [0.071, 0.291] | 0.733 (22/30) [0.555, 0.858] |
| networking | 16 | 0.750 (9/12) [0.468, 0.911] | 0.917 (11/12) [0.646, 0.985] | 0.125 (2/16) [0.035, 0.360] | 1.000 (12/12) [0.757, 1.000] |
| security | 24 | 0.611 (11/18) [0.386, 0.797] | 0.722 (13/18) [0.491, 0.875] | 0.042 (1/24) [0.007, 0.202] | 0.722 (13/18) [0.491, 0.875] |
| statistics | 24 | 0.778 (14/18) [0.548, 0.910] | 0.833 (15/18) [0.608, 0.942] | 0.208 (5/24) [0.092, 0.405] | 0.833 (15/18) [0.608, 0.942] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 14 | 1.000 (14/14) [0.785, 1.000] | 1.000 (14/14) [0.785, 1.000] |
| factoid | 130 | 0.761 (99/130) [0.681, 0.827] | 0.815 (106/130) [0.740, 0.873] |
| multi-section | 2 | 1.000 (2/2) [0.342, 1.000] | 0.500 (1/2) [0.095, 0.905] |
| unanswerable | 48 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-1904-08049v1 | 19 | A | 26 | 183 |
| arxiv-1904-08050v1 | 12 | A | 1 | 57 |
| arxiv-1904-08223v1 | 4 | A | 6 | 122 |
| arxiv-1905-00265v2 | 8 | A | 16 | 113 |
| arxiv-1905-02304v1 | 10 | A | 19 | 165 |
| arxiv-1905-02796v1 | 8 | A | 16 | 78 |
| arxiv-1905-03061v1 | 6 | B | 7 | 44 |
| arxiv-2006-07911v1 | 46 | A | 12 | 514 |
| arxiv-2007-07839v1 | 16 | B | 9 | 53 |
| arxiv-2007-15265v1 | 21 | A | 8 | 82 |
| arxiv-2008-05103v3 | 22 | A | 1 | 190 |
| arxiv-2012-11337v1 | 11 | B | 23 | 253 |
| arxiv-2012-11510v1 | 6 | B | 13 | 9008 |
| arxiv-2012-11595v1 | 18 | B | 11 | 246 |
| arxiv-2012-11723v1 | 10 | A | 14 | 736 |
| arxiv-2012-11971v1 | 5 | A | 9 | 136 |
| arxiv-2012-12137v1 | 45 | A | 23 | 410 |
| arxiv-2012-13096v1 | 8 | B | 7 | 181 |
| arxiv-2012-13293v1 | 13 | A | 26 | 119 |
| arxiv-2012-13807v1 | 14 | A | 24 | 922 |
| arxiv-2012-13816v1 | 16 | B | 11 | 263 |
| arxiv-deepseekmath | 44 | A | 76 | 3077 |
| edge-scanned | 1 | C | 0 | 25 |
| eu-ai-act-en | 144 | A | 14 | 910 |
| eu-gdpr-en | 88 | A | 1 | 300 |

## Not in cache (download with `make corpus`)

- `gov-dpdp-act`
- `gov-uspto-mpep`
- `gov-cbic-gst-faq`
- `gov-faa-phak`
- `gov-epa-air`
- `gov-us-census-method`
- `sec-aapl-10k`
- `wiki-hi-bharat`
- `wiki-es-energia`

## Reproduce

```bash
make corpus      # download + SHA-256 verify (files are never committed)
python -m benchmark.runner --split heldout --out docs/saas/evidence/sprint2/09_heldout_final
```
