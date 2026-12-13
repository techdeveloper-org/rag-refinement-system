# Benchmark report

- Generated: 2026-12-13T06:24:31+00:00
- Split: **dev** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 132; used in this run: 5; missing from cache: 9
- Wall time: 398.7s
- Python: 3.13.17 on Windows

## Provider triple (what produced these numbers)

```json
{
  "llm_provider": "openai_compat",
  "pooled_roles": {
    "roles": {
      "router": {
        "role": "router",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-3.5-flash-lite",
        "credential_source": "shared"
      },
      "generation": {
        "role": "generation",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-3.5-flash-lite",
        "credential_source": "shared"
      },
      "judge": {
        "role": "judge",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-3.5-flash-lite",
        "credential_source": "shared"
      }
    },
    "pooled": false
  },
  "embedding_provider": "offline",
  "answer_generator": "backend.app.providers.registry.build_generation(openai_compat) (real model)",
  "router_model": "gemini-3.5-flash-lite",
  "generation_model": "gemini-3.5-flash-lite",
  "router_prompt_version": "1.0.0"
}
```

## Quality gates (section 6, measured on this split)

| Gate | Target | Measured (95% CI) | Verdict |
|---|---|---|---|
| `toc_success` | >= 0.95 | 1.000 (5/5) [0.566, 1.000] | **PASS** |
| `recall_at_3` | >= 0.85 | 0.850 (17/20) [0.640, 0.948] | **PASS** |
| `recall_at_1` | >= 0.65 | 0.700 (14/20) [0.481, 0.855] | **PASS** |
| `fallback_rate` | <= 0.20 | 0.000 (0/20) [0.000, 0.161] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.550 (11/20) [0.342, 0.742] | **FAIL** |
| `refusal_rate` | >= 0.85 | not measured | **N/A** |
| `faithfulness` | >= 0.90 | 0.569 (33/58) [0.441, 0.688] | **FAIL** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 20 (20 answerable, 0 refusal-expected) |
| routing recall@1 | 0.700 (14/20) [0.481, 0.855] |
| routing recall@3 | 0.850 (17/20) [0.640, 0.948] |
| fallback rate | 0.000 (0/20) [0.000, 0.161] |
| evidence in scope | 0.900 (18/20) [0.699, 0.972] |
| answer correctness | 0.550 (11/20) [0.342, 0.742] |
| unanswerable correctly refused | 0.000 (0/0) [0.000, 1.000] |
| faithfulness (claims supported by cited text) | 0.569 (33/58) [0.441, 0.688] |
| citation precision | 0.308 (4/13) [0.127, 0.576] |
| claims / uncited / judged | 58 / 49 / 58 |
| citations naming a section that was never routed | 11 |
| /v1/route p50 | 1952.4 ms |
| /v1/route p95 | 9932.3 ms |
| median token reduction vs full document | 74.1% (p10 32.2%, p90 79.2%, n=20) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 20 | 0.700 (14/20) [0.481, 0.855] | 0.850 (17/20) [0.640, 0.948] | 0.000 (0/20) [0.000, 0.161] | 0.550 (11/20) [0.342, 0.742] |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| ml | 20 | 0.700 (14/20) [0.481, 0.855] | 0.850 (17/20) [0.640, 0.948] | 0.000 (0/20) [0.000, 0.161] | 0.550 (11/20) [0.342, 0.742] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 2 | 1.000 (2/2) [0.342, 1.000] | 0.500 (1/2) [0.095, 0.905] |
| factoid | 18 | 0.833 (15/18) [0.608, 0.942] | 0.556 (10/18) [0.337, 0.754] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-attention | 15 | A | 22 | 3680 |
| arxiv-bart | 13 | A | 3 | 464 |
| arxiv-bert | 16 | B | 41 | 916 |
| arxiv-electra | 16 | A | 13 | 4900 |
| arxiv-longformer | 5 | A | 8 | 438 |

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
python -m benchmark.runner --split dev --out docs/saas/evidence/sprint3/02_real_baseline_dev/dev_pilot_gemini
```
