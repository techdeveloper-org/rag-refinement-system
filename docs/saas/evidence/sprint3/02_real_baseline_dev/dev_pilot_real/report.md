# Benchmark report

- Generated: 2026-12-13T05:25:12+00:00
- Split: **dev** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 132; used in this run: 2; missing from cache: 9
- Wall time: 110.2s
- Python: 3.13.17 on Windows

## Provider triple (what produced these numbers)

```json
{
  "llm_provider": "offline",
  "embedding_provider": "offline",
  "answer_generator": "backend.app.providers.registry.build_generation(openai_compat) (real model)",
  "router_model": "openai/gpt-oss-20b",
  "generation_model": "openai/gpt-oss-120b",
  "router_prompt_version": "1.0.0"
}
```

> **These are OFFLINE, deterministic-provider numbers.** They are a floor on
> pipeline wiring, not a real-model quality measurement. Rerun with
> `OPENAI_COMPAT_BASE_URL`/`ANTHROPIC_API_KEY` set to measure the real system.

## Quality gates (section 6, measured on this split)

| Gate | Target | Measured (95% CI) | Verdict |
|---|---|---|---|
| `toc_success` | >= 0.95 | 1.000 (2/2) [0.342, 1.000] | **PASS** |
| `recall_at_3` | >= 0.85 | 1.000 (2/2) [0.342, 1.000] | **PASS** |
| `recall_at_1` | >= 0.65 | 0.500 (1/2) [0.095, 0.905] | **FAIL** |
| `fallback_rate` | <= 0.20 | 0.000 (0/2) [0.000, 0.658] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.000 (0/2) [0.000, 0.658] | **FAIL** |
| `refusal_rate` | >= 0.85 | not measured | **N/A** |
| `faithfulness` | >= 0.90 | 0.800 (4/5) [0.376, 0.964] | **FAIL** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 2 (2 answerable, 0 refusal-expected) |
| routing recall@1 | 0.500 (1/2) [0.095, 0.905] |
| routing recall@3 | 1.000 (2/2) [0.342, 1.000] |
| fallback rate | 0.000 (0/2) [0.000, 0.658] |
| evidence in scope | 1.000 (2/2) [0.342, 1.000] |
| answer correctness | 0.000 (0/2) [0.000, 0.658] |
| unanswerable correctly refused | 0.000 (0/0) [0.000, 1.000] |
| faithfulness (claims supported by cited text) | 0.800 (4/5) [0.376, 0.964] |
| citation precision | not measured (no citations) |
| claims / uncited / judged | 5 / 5 / 0 |
| /v1/route p50 | 39335.8 ms |
| /v1/route p95 | 47188.8 ms |
| median token reduction vs full document | 74.2% (p10 73.7%, p90 74.8%, n=2) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 2 | 0.500 (1/2) [0.095, 0.905] | 1.000 (2/2) [0.342, 1.000] | 0.000 (0/2) [0.000, 0.658] | 0.000 (0/2) [0.000, 0.658] |
| `router_only` | 2 | 0.500 (1/2) [0.095, 0.905] | 0.500 (1/2) [0.095, 0.905] | 0.000 (0/2) [0.000, 0.658] | 0.000 (0/2) [0.000, 0.658] |

Paired McNemar test, n = 2 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.500 | 0.500 | 0 | 0 | 1.0000 | no |
| recall_at_3 | 0.500 | 1.000 | 1 | 0 | 1.0000 | no |
| correct | 0.000 | 0.000 | 0 | 0 | 1.0000 | no |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| ml | 2 | 0.500 (1/2) [0.095, 0.905] | 1.000 (2/2) [0.342, 1.000] | 0.000 (0/2) [0.000, 0.658] | 0.000 (0/2) [0.000, 0.658] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| factoid | 2 | 1.000 (2/2) [0.342, 1.000] | 0.000 (0/2) [0.000, 0.658] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-attention | 15 | A | 22 | 1443 |
| arxiv-bert | 16 | B | 41 | 258 |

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
python -m benchmark.runner --split dev --out docs/saas/evidence/sprint3/02_real_baseline_dev/dev_pilot_real
```
