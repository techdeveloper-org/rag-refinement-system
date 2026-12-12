# Benchmark report

- Generated: 2026-12-12T07:14:32+00:00
- Split: **heldout** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 48; used in this run: 4; missing from cache: 9
- Wall time: 15.9s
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
| `toc_success` | >= 0.95 | 0.500 (2/4) [0.150, 0.850] | **FAIL** |
| `recall_at_3` | >= 0.85 | 0.750 (3/4) [0.301, 0.954] | **FAIL** |
| `recall_at_1` | >= 0.65 | 0.750 (3/4) [0.301, 0.954] | **PASS** |
| `fallback_rate` | <= 0.20 | 0.000 (0/6) [0.000, 0.390] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.750 (3/4) [0.301, 0.954] | **FAIL** |
| `refusal_rate` | >= 0.85 | 1.000 (2/2) [0.342, 1.000] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 6 (4 answerable, 2 refusal-expected) |
| routing recall@1 | 0.750 (3/4) [0.301, 0.954] |
| routing recall@3 | 0.750 (3/4) [0.301, 0.954] |
| fallback rate | 0.000 (0/6) [0.000, 0.390] |
| evidence in scope | 0.750 (3/4) [0.301, 0.954] |
| answer correctness | 0.750 (3/4) [0.301, 0.954] |
| unanswerable correctly refused | 1.000 (2/2) [0.342, 1.000] |
| /v1/route p50 | 48.4 ms |
| /v1/route p95 | 68.1 ms |
| median token reduction vs full document | 92.4% (p10 92.0%, p90 93.5%, n=6) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 6 | 0.750 (3/4) [0.301, 0.954] | 0.750 (3/4) [0.301, 0.954] | 0.000 (0/6) [0.000, 0.390] | 0.750 (3/4) [0.301, 0.954] |
| `router_only` | 6 | 0.250 (1/4) [0.046, 0.699] | 0.250 (1/4) [0.046, 0.699] | 0.833 (5/6) [0.436, 0.970] | 0.250 (1/4) [0.046, 0.699] |

Paired McNemar test, n = 6 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.167 | 0.500 | 2 | 0 | 0.4795 | no |
| recall_at_3 | 0.167 | 0.500 | 2 | 0 | 0.4795 | no |
| correct | 0.500 | 0.833 | 2 | 0 | 0.4795 | no |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| ml | 6 | 0.750 (3/4) [0.301, 0.954] | 0.750 (3/4) [0.301, 0.954] | 0.000 (0/6) [0.000, 0.390] | 0.750 (3/4) [0.301, 0.954] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 1 | 1.000 (1/1) [0.206, 1.000] | 1.000 (1/1) [0.206, 1.000] |
| factoid | 3 | 0.667 (2/3) [0.208, 0.939] | 0.667 (2/3) [0.208, 0.939] |
| unanswerable | 2 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-deepseekmath | 44 | A | 76 | 4116 |
| edge-scanned | 1 | C | 0 | 57 |
| eu-ai-act-en | 144 | A | 14 | 2131 |
| eu-gdpr-en | 88 | A | 1 | 1021 |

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
python -m benchmark.runner --split heldout --out docs/saas/evidence/01_quality/heldout-confirm-2026-02-11
```
