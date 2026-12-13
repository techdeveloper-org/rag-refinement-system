# Benchmark report

- Generated: 2026-12-13T04:15:31+00:00
- Split: **dev** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 132; used in this run: 3; missing from cache: 9
- Wall time: 3.6s
- Python: 3.13.17 on Windows

## Provider triple (what produced these numbers)

```json
{
  "llm_provider": "offline",
  "embedding_provider": "offline",
  "answer_generator": "ExtractiveGenerationLLM (offline, deterministic)",
  "router_model": "offline heuristic (no model)",
  "generation_model": "none (extractive)",
  "router_prompt_version": "1.0.0"
}
```

> **These are OFFLINE, deterministic-provider numbers.** They are a floor on
> pipeline wiring, not a real-model quality measurement. Rerun with
> `OPENAI_COMPAT_BASE_URL`/`ANTHROPIC_API_KEY` set to measure the real system.

## Quality gates (section 6, measured on this split)

| Gate | Target | Measured (95% CI) | Verdict |
|---|---|---|---|
| `toc_success` | >= 0.95 | 1.000 (3/3) [0.439, 1.000] | **PASS** |
| `recall_at_3` | >= 0.85 | 0.667 (12/18) [0.438, 0.837] | **FAIL** |
| `recall_at_1` | >= 0.65 | 0.556 (10/18) [0.337, 0.754] | **FAIL** |
| `fallback_rate` | <= 0.20 | 0.111 (2/18) [0.031, 0.328] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.722 (13/18) [0.491, 0.875] | **FAIL** |
| `refusal_rate` | >= 0.85 | not measured | **N/A** |
| `faithfulness` | >= 0.90 | 1.000 (86/86) [0.957, 1.000] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 18 (18 answerable, 0 refusal-expected) |
| routing recall@1 | 0.556 (10/18) [0.337, 0.754] |
| routing recall@3 | 0.667 (12/18) [0.438, 0.837] |
| fallback rate | 0.111 (2/18) [0.031, 0.328] |
| evidence in scope | 0.778 (14/18) [0.548, 0.910] |
| answer correctness | 0.722 (13/18) [0.491, 0.875] |
| unanswerable correctly refused | 0.000 (0/0) [0.000, 1.000] |
| faithfulness (claims supported by cited text) | 1.000 (86/86) [0.957, 1.000] |
| citation precision | 1.000 (86/86) [0.957, 1.000] |
| claims / uncited / judged | 86 / 0 / 0 |
| /v1/route p50 | 11.3 ms |
| /v1/route p95 | 17.2 ms |
| median token reduction vs full document | 75.1% (p10 69.0%, p90 82.4%, n=16) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 18 | 0.556 (10/18) [0.337, 0.754] | 0.667 (12/18) [0.438, 0.837] | 0.111 (2/18) [0.031, 0.328] | 0.722 (13/18) [0.491, 0.875] |
| `router_only` | 18 | 0.222 (4/18) [0.090, 0.452] | 0.222 (4/18) [0.090, 0.452] | 0.556 (10/18) [0.337, 0.754] | 0.222 (4/18) [0.090, 0.452] |

Paired McNemar test, n = 18 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.222 | 0.556 | 6 | 0 | 0.0412 | yes |
| recall_at_3 | 0.222 | 0.667 | 8 | 0 | 0.0133 | yes |
| correct | 0.222 | 0.722 | 9 | 0 | 0.0077 | yes |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| ml | 18 | 0.556 (10/18) [0.337, 0.754] | 0.667 (12/18) [0.438, 0.837] | 0.111 (2/18) [0.031, 0.328] | 0.722 (13/18) [0.491, 0.875] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 1 | 1.000 (1/1) [0.206, 1.000] | 1.000 (1/1) [0.206, 1.000] |
| factoid | 17 | 0.647 (11/17) [0.413, 0.827] | 0.706 (12/17) [0.469, 0.867] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-attention | 15 | A | 22 | 501 |
| arxiv-bart | 13 | A | 3 | 93 |
| arxiv-bert | 16 | B | 41 | 162 |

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
python -m benchmark.runner --split dev --out docs/saas/evidence/sprint3/01_measurement_gaps/offline_mechanism_check
```
