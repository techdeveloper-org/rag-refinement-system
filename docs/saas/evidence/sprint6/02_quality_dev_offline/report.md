# Benchmark report

- Generated: 2026-12-18T15:14:16+00:00
- Split: **dev** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 132; used in this run: 98; missing from cache: 9
- Wall time: 180.6s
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
| `toc_success` | >= 0.95 | 0.878 (86/98) [0.798, 0.928] | **FAIL** |
| `recall_at_3` | >= 0.85 | 0.878 (484/551) [0.849, 0.903] | **PASS** |
| `recall_at_1` | >= 0.65 | 0.711 (392/551) [0.672, 0.748] | **PASS** |
| `fallback_rate` | <= 0.20 | 0.003 (2/729) [0.001, 0.010] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.916 (505/551) [0.890, 0.937] | **PASS** |
| `refusal_rate` | >= 0.85 | 0.893 (159/178) [0.839, 0.931] | **PASS** |
| `faithfulness` | >= 0.90 | 0.997 (3296/3306) [0.994, 0.998] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 729 (551 answerable, 178 refusal-expected) |
| routing recall@1 | 0.711 (392/551) [0.672, 0.748] |
| routing recall@3 | 0.878 (484/551) [0.849, 0.903] |
| fallback rate | 0.003 (2/729) [0.001, 0.010] |
| evidence in scope | 0.940 (518/551) [0.917, 0.957] |
| answer correctness | 0.916 (505/551) [0.890, 0.937] |
| unanswerable correctly refused | 0.893 (159/178) [0.839, 0.931] |
| faithfulness (claims supported by cited text) | 0.997 (3296/3306) [0.994, 0.998] |
| citation precision | 0.998 (3199/3205) [0.996, 0.999] |
| claims / uncited / judged | 3306 / 101 / 0 |
| answers judged | 0 of 729 |
| hierarchical routing | 73 cases used the two-stage path (144 extra calls) |
| citations naming a section that was never routed | 374 |
| /v1/route p50 | 3.7 ms |
| /v1/route p95 | 15.8 ms |
| median token reduction vs full document | 61.2% (p10 9.5%, p90 91.3%, n=727) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 729 | 0.711 (392/551) [0.672, 0.748] | 0.878 (484/551) [0.849, 0.903] | 0.003 (2/729) [0.001, 0.010] | 0.916 (505/551) [0.890, 0.937] |
| `router_only` | 729 | 0.194 (107/551) [0.163, 0.229] | 0.210 (116/551) [0.178, 0.246] | 0.723 (527/729) [0.689, 0.754] | 0.269 (148/551) [0.233, 0.307] |

Paired McNemar test, n = 729 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.147 | 0.538 | 289 | 4 | 0.0000 | yes |
| recall_at_3 | 0.159 | 0.664 | 368 | 0 | 0.0000 | yes |
| correct | 0.444 | 0.911 | 358 | 18 | 0.0000 | yes |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| crypto | 8 | 0.667 (4/6) [0.300, 0.903] | 0.833 (5/6) [0.436, 0.970] | 0.000 (0/8) [0.000, 0.324] | 1.000 (6/6) [0.610, 1.000] |
| database | 82 | 0.682 (43/63) [0.560, 0.784] | 0.905 (57/63) [0.807, 0.956] | 0.000 (0/82) [0.000, 0.045] | 0.905 (57/63) [0.807, 0.956] |
| finance | 85 | 0.766 (49/64) [0.649, 0.853] | 0.922 (59/64) [0.830, 0.966] | 0.024 (2/85) [0.006, 0.082] | 0.906 (58/64) [0.810, 0.956] |
| legal | 17 | 0.462 (6/13) [0.232, 0.709] | 0.615 (8/13) [0.355, 0.823] | 0.000 (0/17) [0.000, 0.184] | 0.615 (8/13) [0.355, 0.823] |
| ml | 227 | 0.754 (129/171) [0.685, 0.813] | 0.895 (153/171) [0.840, 0.932] | 0.000 (0/227) [0.000, 0.017] | 0.912 (156/171) [0.860, 0.946] |
| networking | 88 | 0.682 (45/66) [0.562, 0.781] | 0.894 (59/66) [0.797, 0.948] | 0.000 (0/88) [0.000, 0.042] | 0.985 (65/66) [0.919, 0.997] |
| security | 133 | 0.663 (67/101) [0.567, 0.748] | 0.832 (84/101) [0.747, 0.892] | 0.000 (0/133) [0.000, 0.028] | 0.891 (90/101) [0.815, 0.938] |
| statistics | 89 | 0.731 (49/67) [0.615, 0.823] | 0.881 (59/67) [0.782, 0.938] | 0.000 (0/89) [0.000, 0.041] | 0.970 (65/67) [0.897, 0.992] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 67 | 0.866 (58/67) [0.764, 0.928] | 0.925 (62/67) [0.837, 0.968] |
| factoid | 467 | 0.878 (410/467) [0.845, 0.905] | 0.934 (436/467) [0.907, 0.953] |
| multi-section | 17 | 0.941 (16/17) [0.730, 0.990] | 0.412 (7/17) [0.216, 0.640] |
| unanswerable | 178 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-1904-07956v3 | 14 | B | 16 | 151 |
| arxiv-1904-07962v1 | 5 | A | 10 | 225 |
| arxiv-1904-07963v1 | 6 | C | 0 | 185 |
| arxiv-1904-07969v1 | 7 | A | 14 | 113 |
| arxiv-1904-07973v1 | 5 | A | 15 | 144 |
| arxiv-1904-07998v2 | 8 | A | 16 | 137 |
| arxiv-1904-08010v1 | 11 | A | 12 | 178 |
| arxiv-1904-08034v2 | 15 | A | 4 | 247 |
| arxiv-1904-12059v1 | 9 | A | 15 | 390 |
| arxiv-1904-12068v3 | 18 | A | 39 | 1010 |
| arxiv-1905-00152v5 | 8 | C | 0 | 450 |
| arxiv-1905-02178v1 | 6 | A | 8 | 147 |
| arxiv-1905-02810v1 | 52 | A | 30 | 521 |
| arxiv-1905-02828v1 | 25 | B | 15 | 222 |
| arxiv-1905-02845v1 | 14 | A | 37 | 558 |
| arxiv-1905-02872v4 | 16 | B | 9 | 89 |
| arxiv-1905-02898v1 | 25 | B | 29 | 6949 |
| arxiv-1905-03273v1 | 24 | B | 8 | 285 |
| arxiv-1905-03421v3 | 8 | A | 14 | 106 |
| arxiv-1905-03519v1 | 11 | A | 15 | 522 |
| arxiv-2005-14442v1 | 12 | A | 12 | 106 |
| arxiv-2006-04658v1 | 15 | A | 29 | 274 |
| arxiv-2006-05134v1 | 14 | A | 22 | 261 |
| arxiv-2006-07938v1 | 7 | B | 2 | 67 |
| arxiv-2007-04962v1 | 23 | B | 17 | 93 |
| arxiv-2007-11388v1 | 43 | B | 1 | 242 |
| arxiv-2008-02581v1 | 9 | A | 14 | 202 |
| arxiv-2008-04045v1 | 14 | B | 8 | 170 |
| arxiv-2008-04850v5 | 16 | B | 8 | 92 |
| arxiv-2008-06265v1 | 13 | B | 11 | 106 |
| arxiv-2008-07504v1 | 30 | A | 11 | 171 |
| arxiv-2012-10040v1 | 10 | A | 21 | 126 |
| arxiv-2012-10049v1 | 7 | A | 16 | 172 |
| arxiv-2012-10056v1 | 7 | A | 23 | 219 |
| arxiv-2012-11066v2 | 19 | A | 33 | 231 |
| arxiv-2012-11325v1 | 4 | B | 1 | 468 |
| arxiv-2012-11327v1 | 7 | B | 5 | 155 |
| arxiv-2012-11333v1 | 6 | B | 4 | 128 |
| arxiv-2012-11375v1 | 4 | C | 0 | 61 |
| arxiv-2012-11378v1 | 13 | A | 19 | 227 |
| arxiv-2012-11400v2 | 10 | A | 11 | 274 |
| arxiv-2012-11541v1 | 19 | A | 13 | 104 |
| arxiv-2012-11638v1 | 6 | A | 5 | 1420 |
| arxiv-2012-11922v1 | 18 | B | 18 | 1796 |
| arxiv-2012-12056v1 | 37 | A | 26 | 1270 |
| arxiv-2012-12089v1 | 14 | B | 8 | 86 |
| arxiv-2012-12097v1 | 7 | B | 10 | 230 |
| arxiv-2012-12123v1 | 14 | B | 5 | 116 |
| arxiv-2012-12139v1 | 6 | A | 16 | 109 |
| arxiv-2012-12142v1 | 7 | A | 18 | 256 |
| arxiv-2012-12308v1 | 4 | A | 10 | 2452 |
| arxiv-2012-12951v1 | 24 | B | 5 | 213 |
| arxiv-2012-13028v1 | 8 | A | 14 | 3747 |
| arxiv-2012-13115v1 | 37 | A | 21 | 353 |
| arxiv-2012-13146v1 | 10 | B | 7 | 180 |
| arxiv-2012-13190v2 | 11 | B | 50 | 196 |
| arxiv-2012-13552v1 | 13 | A | 6 | 668 |
| arxiv-2012-13677v1 | 7 | C | 0 | 109 |
| arxiv-2012-13718v1 | 10 | B | 6 | 105 |
| arxiv-2012-13756v1 | 8 | A | 16 | 335 |
| arxiv-2012-13779v1 | 8 | B | 6 | 4942 |
| arxiv-2012-14111v1 | 12 | B | 14 | 166 |
| arxiv-2012-14234v1 | 17 | B | 12 | 242 |
| arxiv-attention | 15 | A | 22 | 515 |
| arxiv-bart | 13 | A | 3 | 137 |
| arxiv-bert | 16 | B | 54 | 290 |
| arxiv-chainofthought | 43 | A | 35 | 313 |
| arxiv-ddpm | 25 | A | 18 | 408 |
| arxiv-electra | 16 | A | 13 | 1257 |
| arxiv-evm | 9 | A | 15 | 119 |
| arxiv-flan | 42 | A | 23 | 238 |
| arxiv-gpt4tech | 4 | B | 8 | 52 |
| arxiv-llama2 | 27 | B | 43 | 173 |
| arxiv-llama3 | 15 | A | 9 | 139 |
| arxiv-longformer | 5 | A | 8 | 133 |
| arxiv-lora | 18 | B | 27 | 143 |
| arxiv-minilm | 87 | A | 44 | 916 |
| arxiv-mixtral | 13 | A | 10 | 1526 |
| arxiv-rag | 19 | A | 29 | 266 |
| arxiv-treeofthoughts | 14 | A | 14 | 129 |
| arxiv-videopoet | 40 | A | 24 | 1370 |
| arxiv-vit | 22 | A | 30 | 372 |
| book-postgresql16 | 3074 | A | 3948 | 17299 |
| edge-encrypted | 0 | error | 0 | 79 |
| edge-garbage | 0 | error | 0 | 10 |
| edge-injection | 1 | C | 0 | 11 |
| edge-onepage | 1 | C | 0 | 34 |
| eu-gdpr-fr | 88 | B | 119 | 500 |
| gov-cfr-title21 | 776 | B | 207 | 8943 |
| gov-nist-ai-rmf | 48 | A | 30 | 1102 |
| gov-nist-csf | 55 | B | 26 | 350 |
| gov-nist-fips140 | 11 | A | 26 | 76 |
| gov-nist-sp800-53 | 492 | A | 357 | 5162 |
| gov-nist-sp800-57 | 171 | A | 190 | 930 |
| gov-nist-sp800-63b | 80 | A | 120 | 391 |
| gov-rbi-prudential | 1 | B | 1 | 106 |
| irs-p17 | 142 | A | 122 | 2326 |
| rfc-9110 | 194 | A | 311 | 801 |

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
python -m benchmark.runner --split dev --out .cache/bench-dev-fix4
```
