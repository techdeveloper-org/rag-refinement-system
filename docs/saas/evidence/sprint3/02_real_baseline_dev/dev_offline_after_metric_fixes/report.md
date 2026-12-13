# Benchmark report

- Generated: 2026-12-13T05:35:26+00:00
- Split: **dev** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 132; used in this run: 98; missing from cache: 9
- Wall time: 383.3s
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
| `toc_success` | >= 0.95 | 0.816 (80/98) [0.728, 0.880] | **FAIL** |
| `recall_at_3` | >= 0.85 | 0.750 (413/551) [0.712, 0.784] | **FAIL** |
| `recall_at_1` | >= 0.65 | 0.623 (343/551) [0.581, 0.662] | **FAIL** |
| `fallback_rate` | <= 0.20 | 0.166 (121/729) [0.141, 0.195] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.786 (433/551) [0.750, 0.818] | **FAIL** |
| `refusal_rate` | >= 0.85 | 0.955 (170/178) [0.914, 0.977] | **PASS** |
| `faithfulness` | >= 0.90 | 0.999 (2742/2744) [0.997, 1.000] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 729 (551 answerable, 178 refusal-expected) |
| routing recall@1 | 0.623 (343/551) [0.581, 0.662] |
| routing recall@3 | 0.750 (413/551) [0.712, 0.784] |
| fallback rate | 0.166 (121/729) [0.141, 0.195] |
| evidence in scope | 0.819 (451/551) [0.784, 0.849] |
| answer correctness | 0.786 (433/551) [0.750, 0.818] |
| unanswerable correctly refused | 0.955 (170/178) [0.914, 0.977] |
| faithfulness (claims supported by cited text) | 0.999 (2742/2744) [0.997, 1.000] |
| citation precision | 0.999 (2616/2618) [0.997, 1.000] |
| claims / uncited / judged | 2744 / 126 / 0 |
| citations naming a section that was never routed | 342 |
| /v1/route p50 | 25.9 ms |
| /v1/route p95 | 134.0 ms |
| median token reduction vs full document | 71.5% (p10 0.0%, p90 94.4%, n=608) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 729 | 0.623 (343/551) [0.581, 0.662] | 0.750 (413/551) [0.712, 0.784] | 0.166 (121/729) [0.141, 0.195] | 0.786 (433/551) [0.750, 0.818] |
| `router_only` | 729 | 0.209 (115/551) [0.177, 0.245] | 0.223 (123/551) [0.190, 0.260] | 0.711 (518/729) [0.677, 0.742] | 0.276 (152/551) [0.240, 0.315] |

Paired McNemar test, n = 729 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.158 | 0.470 | 233 | 5 | 0.0000 | yes |
| recall_at_3 | 0.169 | 0.567 | 290 | 0 | 0.0000 | yes |
| correct | 0.449 | 0.827 | 282 | 6 | 0.0000 | yes |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| crypto | 8 | 0.667 (4/6) [0.300, 0.903] | 0.833 (5/6) [0.436, 0.970] | 0.000 (0/8) [0.000, 0.324] | 1.000 (6/6) [0.610, 1.000] |
| database | 82 | 0.651 (41/63) [0.527, 0.757] | 0.794 (50/63) [0.678, 0.875] | 0.146 (12/82) [0.086, 0.239] | 0.762 (48/63) [0.644, 0.850] |
| finance | 85 | 0.562 (36/64) [0.441, 0.677] | 0.703 (45/64) [0.582, 0.801] | 0.141 (12/85) [0.083, 0.231] | 0.688 (44/64) [0.566, 0.788] |
| legal | 17 | 0.538 (7/13) [0.291, 0.768] | 0.769 (10/13) [0.497, 0.918] | 0.000 (0/17) [0.000, 0.184] | 0.769 (10/13) [0.497, 0.918] |
| ml | 227 | 0.626 (107/171) [0.551, 0.695] | 0.725 (124/171) [0.654, 0.787] | 0.234 (53/227) [0.183, 0.293] | 0.749 (128/171) [0.678, 0.808] |
| networking | 96 | 0.625 (45/72) [0.509, 0.728] | 0.750 (54/72) [0.639, 0.836] | 0.115 (11/96) [0.065, 0.194] | 0.875 (63/72) [0.779, 0.933] |
| security | 125 | 0.579 (55/95) [0.478, 0.673] | 0.737 (70/95) [0.640, 0.815] | 0.144 (18/125) [0.093, 0.216] | 0.789 (75/95) [0.697, 0.859] |
| statistics | 89 | 0.716 (48/67) [0.599, 0.810] | 0.821 (55/67) [0.713, 0.894] | 0.169 (15/89) [0.105, 0.260] | 0.881 (59/67) [0.782, 0.938] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 66 | 0.742 (49/66) [0.626, 0.833] | 0.818 (54/66) [0.709, 0.893] |
| factoid | 468 | 0.744 (348/468) [0.702, 0.781] | 0.795 (372/468) [0.756, 0.829] |
| multi-section | 17 | 0.941 (16/17) [0.730, 0.990] | 0.412 (7/17) [0.216, 0.640] |
| unanswerable | 178 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-1904-07956v3 | 14 | B | 13 | 123 |
| arxiv-1904-07962v1 | 5 | A | 10 | 418 |
| arxiv-1904-07963v1 | 6 | B | 1 | 267 |
| arxiv-1904-07969v1 | 7 | A | 14 | 73 |
| arxiv-1904-07973v1 | 5 | A | 15 | 270 |
| arxiv-1904-07998v2 | 8 | A | 16 | 130 |
| arxiv-1904-08010v1 | 11 | A | 12 | 79 |
| arxiv-1904-08034v2 | 15 | A | 4 | 653 |
| arxiv-1904-12059v1 | 9 | A | 15 | 531 |
| arxiv-1904-12068v3 | 18 | A | 39 | 848 |
| arxiv-1905-00152v5 | 8 | C | 0 | 905 |
| arxiv-1905-02178v1 | 6 | A | 8 | 373 |
| arxiv-1905-02810v1 | 52 | A | 30 | 856 |
| arxiv-1905-02828v1 | 25 | A | 1 | 131 |
| arxiv-1905-02845v1 | 14 | A | 37 | 1560 |
| arxiv-1905-02872v4 | 16 | B | 9 | 104 |
| arxiv-1905-02898v1 | 25 | B | 26 | 9705 |
| arxiv-1905-03273v1 | 24 | B | 8 | 449 |
| arxiv-1905-03421v3 | 8 | A | 14 | 127 |
| arxiv-1905-03519v1 | 11 | A | 15 | 1668 |
| arxiv-2005-14442v1 | 12 | A | 12 | 573 |
| arxiv-2006-04658v1 | 15 | A | 29 | 260 |
| arxiv-2006-05134v1 | 14 | A | 22 | 241 |
| arxiv-2006-07938v1 | 7 | B | 2 | 33 |
| arxiv-2007-04962v1 | 23 | B | 17 | 69 |
| arxiv-2007-11388v1 | 43 | B | 14 | 267 |
| arxiv-2008-02581v1 | 9 | A | 14 | 247 |
| arxiv-2008-04045v1 | 14 | A | 1 | 277 |
| arxiv-2008-04850v5 | 16 | B | 8 | 66 |
| arxiv-2008-06265v1 | 13 | B | 11 | 90 |
| arxiv-2008-07504v1 | 30 | A | 11 | 166 |
| arxiv-2012-10040v1 | 10 | A | 21 | 119 |
| arxiv-2012-10049v1 | 7 | A | 16 | 94 |
| arxiv-2012-10056v1 | 7 | A | 23 | 152 |
| arxiv-2012-11066v2 | 19 | A | 33 | 171 |
| arxiv-2012-11325v1 | 4 | C | 0 | 319 |
| arxiv-2012-11327v1 | 7 | B | 6 | 156 |
| arxiv-2012-11333v1 | 6 | B | 5 | 88 |
| arxiv-2012-11375v1 | 4 | C | 0 | 51 |
| arxiv-2012-11378v1 | 13 | A | 19 | 335 |
| arxiv-2012-11400v2 | 10 | A | 11 | 312 |
| arxiv-2012-11541v1 | 19 | A | 13 | 79 |
| arxiv-2012-11638v1 | 6 | A | 5 | 1585 |
| arxiv-2012-11922v1 | 18 | A | 1 | 2106 |
| arxiv-2012-12056v1 | 37 | A | 26 | 1420 |
| arxiv-2012-12089v1 | 14 | B | 8 | 67 |
| arxiv-2012-12097v1 | 7 | B | 10 | 118 |
| arxiv-2012-12123v1 | 14 | B | 6 | 98 |
| arxiv-2012-12139v1 | 6 | A | 16 | 72 |
| arxiv-2012-12142v1 | 7 | A | 18 | 304 |
| arxiv-2012-12308v1 | 4 | A | 10 | 4981 |
| arxiv-2012-12951v1 | 24 | B | 5 | 228 |
| arxiv-2012-13028v1 | 8 | A | 14 | 3704 |
| arxiv-2012-13115v1 | 37 | A | 21 | 257 |
| arxiv-2012-13146v1 | 10 | B | 7 | 118 |
| arxiv-2012-13190v2 | 11 | B | 47 | 150 |
| arxiv-2012-13552v1 | 13 | A | 6 | 870 |
| arxiv-2012-13677v1 | 7 | C | 0 | 65 |
| arxiv-2012-13718v1 | 10 | B | 6 | 108 |
| arxiv-2012-13756v1 | 8 | A | 16 | 149 |
| arxiv-2012-13779v1 | 8 | A | 1 | 7037 |
| arxiv-2012-14111v1 | 12 | B | 14 | 100 |
| arxiv-2012-14234v1 | 17 | A | 1 | 113 |
| arxiv-attention | 15 | A | 22 | 612 |
| arxiv-bart | 13 | A | 3 | 108 |
| arxiv-bert | 16 | B | 41 | 162 |
| arxiv-chainofthought | 43 | A | 35 | 262 |
| arxiv-ddpm | 25 | A | 18 | 322 |
| arxiv-electra | 16 | A | 13 | 1311 |
| arxiv-evm | 9 | A | 15 | 44 |
| arxiv-flan | 42 | A | 23 | 213 |
| arxiv-gpt4tech | 4 | A | 2 | 32 |
| arxiv-llama2 | 27 | B | 38 | 189 |
| arxiv-llama3 | 15 | A | 9 | 179 |
| arxiv-longformer | 5 | A | 8 | 126 |
| arxiv-lora | 18 | B | 27 | 157 |
| arxiv-minilm | 87 | A | 44 | 1019 |
| arxiv-mixtral | 13 | A | 10 | 1324 |
| arxiv-rag | 19 | A | 29 | 224 |
| arxiv-treeofthoughts | 14 | A | 14 | 106 |
| arxiv-videopoet | 40 | A | 24 | 1422 |
| arxiv-vit | 22 | A | 30 | 399 |
| book-postgresql16 | 3074 | A | 3948 | 13785 |
| edge-encrypted | 0 | error | 0 | 25 |
| edge-garbage | 0 | error | 0 | 1 |
| edge-injection | 1 | C | 0 | 2 |
| edge-onepage | 1 | C | 0 | 2 |
| eu-gdpr-fr | 88 | A | 1 | 387 |
| gov-cfr-title21 | 776 | B | 211 | 18452 |
| gov-nist-ai-rmf | 48 | A | 30 | 1393 |
| gov-nist-csf | 55 | B | 26 | 331 |
| gov-nist-fips140 | 11 | A | 26 | 42 |
| gov-nist-sp800-53 | 492 | A | 357 | 8992 |
| gov-nist-sp800-57 | 171 | A | 190 | 2425 |
| gov-nist-sp800-63b | 80 | A | 120 | 626 |
| gov-rbi-prudential | 1 | B | 1 | 7 |
| irs-p17 | 142 | A | 122 | 2293 |
| rfc-9110 | 194 | A | 311 | 1196 |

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
python -m benchmark.runner --split dev --out docs/saas/evidence/sprint3/02_real_baseline_dev/dev_offline_after_metric_fixes
```
