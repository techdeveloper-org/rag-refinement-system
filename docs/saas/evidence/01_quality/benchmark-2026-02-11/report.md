# Benchmark report

- Generated: 2026-12-12T07:17:18+00:00
- Split: **all** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 48; used in this run: 30; missing from cache: 9
- Wall time: 133.8s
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
| `toc_success` | >= 0.95 | 0.933 (28/30) [0.787, 0.982] | **FAIL** |
| `recall_at_3` | >= 0.85 | 0.678 (82/121) [0.590, 0.754] | **FAIL** |
| `recall_at_1` | >= 0.65 | 0.529 (64/121) [0.441, 0.616] | **FAIL** |
| `fallback_rate` | <= 0.20 | 0.138 (25/181) [0.095, 0.196] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.678 (82/121) [0.590, 0.754] | **FAIL** |
| `refusal_rate` | >= 0.85 | 0.783 (47/60) [0.664, 0.869] | **FAIL** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 181 (121 answerable, 60 refusal-expected) |
| routing recall@1 | 0.529 (64/121) [0.441, 0.616] |
| routing recall@3 | 0.678 (82/121) [0.590, 0.754] |
| fallback rate | 0.138 (25/181) [0.095, 0.196] |
| evidence in scope | 0.777 (94/121) [0.695, 0.842] |
| answer correctness | 0.678 (82/121) [0.590, 0.754] |
| unanswerable correctly refused | 0.783 (47/60) [0.664, 0.869] |
| /v1/route p50 | 35.4 ms |
| /v1/route p95 | 144.6 ms |
| median token reduction vs full document | 83.8% (p10 53.1%, p90 97.7%, n=156) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 181 | 0.529 (64/121) [0.441, 0.616] | 0.678 (82/121) [0.590, 0.754] | 0.138 (25/181) [0.095, 0.196] | 0.678 (82/121) [0.590, 0.754] |
| `router_only` | 181 | 0.174 (21/121) [0.116, 0.251] | 0.198 (24/121) [0.137, 0.278] | 0.724 (131/181) [0.654, 0.784] | 0.215 (26/121) [0.151, 0.296] |

Paired McNemar test, n = 181 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.116 | 0.354 | 43 | 0 | 0.0000 | yes |
| recall_at_3 | 0.133 | 0.453 | 58 | 0 | 0.0000 | yes |
| correct | 0.459 | 0.713 | 56 | 10 | 0.0000 | yes |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| crypto | 6 | 0.500 (2/4) [0.150, 0.850] | 1.000 (4/4) [0.510, 1.000] | 0.000 (0/6) [0.000, 0.390] | 1.000 (4/4) [0.510, 1.000] |
| finance | 10 | 0.333 (2/6) [0.097, 0.700] | 0.667 (4/6) [0.300, 0.903] | 0.200 (2/10) [0.057, 0.510] | 0.333 (2/6) [0.097, 0.700] |
| legal | 7 | 0.200 (1/5) [0.036, 0.625] | 0.800 (4/5) [0.376, 0.964] | 0.000 (0/7) [0.000, 0.354] | 0.800 (4/5) [0.376, 0.964] |
| ml | 115 | 0.623 (48/77) [0.512, 0.723] | 0.714 (55/77) [0.605, 0.803] | 0.200 (23/115) [0.137, 0.282] | 0.701 (54/77) [0.592, 0.792] |
| networking | 6 | 0.250 (1/4) [0.046, 0.699] | 0.500 (2/4) [0.150, 0.850] | 0.000 (0/6) [0.000, 0.390] | 0.750 (3/4) [0.301, 0.954] |
| security | 37 | 0.400 (10/25) [0.234, 0.593] | 0.520 (13/25) [0.335, 0.700] | 0.000 (0/37) [0.000, 0.094] | 0.600 (15/25) [0.407, 0.766] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 14 | 0.857 (12/14) [0.601, 0.960] | 0.857 (12/14) [0.601, 0.960] |
| factoid | 102 | 0.647 (66/102) [0.550, 0.733] | 0.686 (70/102) [0.591, 0.768] |
| multi-section | 5 | 0.800 (4/5) [0.376, 0.964] | 0.000 (0/5) [0.000, 0.434] |
| unanswerable | 60 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-attention | 15 | A | 22 | 1427 |
| arxiv-bart | 13 | A | 3 | 362 |
| arxiv-bert | 16 | B | 41 | 445 |
| arxiv-chainofthought | 43 | A | 35 | 637 |
| arxiv-ddpm | 25 | A | 18 | 788 |
| arxiv-deepseekmath | 44 | A | 76 | 2685 |
| arxiv-electra | 16 | A | 13 | 3263 |
| arxiv-evm | 9 | A | 15 | 124 |
| arxiv-flan | 42 | A | 23 | 363 |
| arxiv-gpt4tech | 4 | A | 2 | 86 |
| arxiv-llama2 | 27 | B | 38 | 297 |
| arxiv-llama3 | 15 | A | 9 | 230 |
| arxiv-longformer | 5 | A | 8 | 389 |
| arxiv-lora | 18 | B | 27 | 623 |
| arxiv-minilm | 87 | A | 44 | 2904 |
| arxiv-mixtral | 13 | A | 10 | 3664 |
| arxiv-rag | 19 | A | 29 | 1014 |
| arxiv-treeofthoughts | 14 | A | 14 | 204 |
| arxiv-videopoet | 40 | A | 24 | 3016 |
| arxiv-vit | 22 | A | 30 | 1262 |
| gov-cfr-title21 | 776 | B | 211 | 21939 |
| gov-nist-ai-rmf | 48 | A | 30 | 2775 |
| gov-nist-csf | 55 | B | 26 | 726 |
| gov-nist-fips140 | 11 | A | 26 | 124 |
| gov-nist-sp800-53 | 492 | A | 357 | 12863 |
| gov-nist-sp800-57 | 171 | A | 190 | 2119 |
| gov-nist-sp800-63b | 80 | A | 120 | 1215 |
| gov-rbi-prudential | 1 | B | 1 | 30 |
| irs-p17 | 142 | A | 122 | 4800 |
| rfc-9110 | 194 | A | 311 | 1856 |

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
python -m benchmark.runner --split all --out docs/saas/evidence/01_quality/benchmark-2026-02-11
```
