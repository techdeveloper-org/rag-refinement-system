# Benchmark report

- Generated: 2026-12-13T08:18:53+00:00
- Split: **dev** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 132; used in this run: 98; missing from cache: 9
- Wall time: 343.1s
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
| `recall_at_3` | >= 0.85 | 0.751 (414/551) [0.714, 0.786] | **FAIL** |
| `recall_at_1` | >= 0.65 | 0.621 (342/551) [0.580, 0.660] | **FAIL** |
| `fallback_rate` | <= 0.20 | 0.166 (121/729) [0.141, 0.195] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.786 (433/551) [0.750, 0.818] | **FAIL** |
| `refusal_rate` | >= 0.85 | 0.955 (170/178) [0.914, 0.977] | **PASS** |
| `faithfulness` | >= 0.90 | 0.999 (2743/2745) [0.997, 1.000] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 729 (551 answerable, 178 refusal-expected) |
| routing recall@1 | 0.621 (342/551) [0.580, 0.660] |
| routing recall@3 | 0.751 (414/551) [0.714, 0.786] |
| fallback rate | 0.166 (121/729) [0.141, 0.195] |
| evidence in scope | 0.817 (450/551) [0.782, 0.847] |
| answer correctness | 0.786 (433/551) [0.750, 0.818] |
| unanswerable correctly refused | 0.955 (170/178) [0.914, 0.977] |
| faithfulness (claims supported by cited text) | 0.999 (2743/2745) [0.997, 1.000] |
| citation precision | 0.999 (2614/2616) [0.997, 1.000] |
| claims / uncited / judged | 2745 / 129 / 0 |
| answers judged | 0 of 729 |
| hierarchical routing | 65 cases used the two-stage path (135 extra calls) |
| citations naming a section that was never routed | 343 |
| /v1/route p50 | 27.4 ms |
| /v1/route p95 | 49.7 ms |
| median token reduction vs full document | 71.5% (p10 0.0%, p90 94.2%, n=608) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 729 | 0.621 (342/551) [0.580, 0.660] | 0.751 (414/551) [0.714, 0.786] | 0.166 (121/729) [0.141, 0.195] | 0.786 (433/551) [0.750, 0.818] |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| crypto | 8 | 0.667 (4/6) [0.300, 0.903] | 0.833 (5/6) [0.436, 0.970] | 0.000 (0/8) [0.000, 0.324] | 1.000 (6/6) [0.610, 1.000] |
| database | 82 | 0.651 (41/63) [0.527, 0.757] | 0.794 (50/63) [0.678, 0.875] | 0.146 (12/82) [0.086, 0.239] | 0.762 (48/63) [0.644, 0.850] |
| finance | 85 | 0.562 (36/64) [0.441, 0.677] | 0.703 (45/64) [0.582, 0.801] | 0.141 (12/85) [0.083, 0.231] | 0.703 (45/64) [0.582, 0.801] |
| legal | 17 | 0.692 (9/13) [0.424, 0.873] | 0.923 (12/13) [0.667, 0.986] | 0.000 (0/17) [0.000, 0.184] | 0.846 (11/13) [0.578, 0.957] |
| ml | 227 | 0.626 (107/171) [0.551, 0.695] | 0.725 (124/171) [0.654, 0.787] | 0.234 (53/227) [0.183, 0.293] | 0.749 (128/171) [0.678, 0.808] |
| networking | 96 | 0.611 (44/72) [0.496, 0.715] | 0.764 (55/72) [0.654, 0.847] | 0.115 (11/96) [0.065, 0.194] | 0.875 (63/72) [0.779, 0.933] |
| security | 125 | 0.558 (53/95) [0.458, 0.654] | 0.716 (68/95) [0.618, 0.797] | 0.144 (18/125) [0.093, 0.216] | 0.768 (73/95) [0.674, 0.842] |
| statistics | 89 | 0.716 (48/67) [0.599, 0.810] | 0.821 (55/67) [0.713, 0.894] | 0.169 (15/89) [0.105, 0.260] | 0.881 (59/67) [0.782, 0.938] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 66 | 0.758 (50/66) [0.642, 0.845] | 0.818 (54/66) [0.709, 0.893] |
| factoid | 468 | 0.744 (348/468) [0.702, 0.781] | 0.795 (372/468) [0.756, 0.829] |
| multi-section | 17 | 0.941 (16/17) [0.730, 0.990] | 0.412 (7/17) [0.216, 0.640] |
| unanswerable | 178 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-1904-07956v3 | 14 | B | 13 | 260 |
| arxiv-1904-07962v1 | 5 | A | 10 | 393 |
| arxiv-1904-07963v1 | 6 | B | 1 | 298 |
| arxiv-1904-07969v1 | 7 | A | 14 | 126 |
| arxiv-1904-07973v1 | 5 | A | 15 | 443 |
| arxiv-1904-07998v2 | 8 | A | 16 | 270 |
| arxiv-1904-08010v1 | 11 | A | 12 | 186 |
| arxiv-1904-08034v2 | 15 | A | 4 | 412 |
| arxiv-1904-12059v1 | 9 | A | 15 | 1177 |
| arxiv-1904-12068v3 | 18 | A | 39 | 1637 |
| arxiv-1905-00152v5 | 8 | C | 0 | 880 |
| arxiv-1905-02178v1 | 6 | A | 8 | 261 |
| arxiv-1905-02810v1 | 52 | A | 30 | 1232 |
| arxiv-1905-02828v1 | 25 | A | 1 | 281 |
| arxiv-1905-02845v1 | 14 | A | 37 | 1198 |
| arxiv-1905-02872v4 | 16 | B | 9 | 344 |
| arxiv-1905-02898v1 | 25 | B | 26 | 15332 |
| arxiv-1905-03273v1 | 24 | B | 8 | 712 |
| arxiv-1905-03421v3 | 8 | A | 14 | 799 |
| arxiv-1905-03519v1 | 11 | A | 15 | 1216 |
| arxiv-2005-14442v1 | 12 | A | 12 | 232 |
| arxiv-2006-04658v1 | 15 | A | 29 | 386 |
| arxiv-2006-05134v1 | 14 | A | 22 | 449 |
| arxiv-2006-07938v1 | 7 | B | 2 | 75 |
| arxiv-2007-04962v1 | 23 | B | 17 | 187 |
| arxiv-2007-11388v1 | 43 | B | 14 | 714 |
| arxiv-2008-02581v1 | 9 | A | 14 | 667 |
| arxiv-2008-04045v1 | 14 | A | 1 | 252 |
| arxiv-2008-04850v5 | 16 | B | 8 | 158 |
| arxiv-2008-06265v1 | 13 | B | 11 | 125 |
| arxiv-2008-07504v1 | 30 | A | 11 | 326 |
| arxiv-2012-10040v1 | 10 | A | 21 | 260 |
| arxiv-2012-10049v1 | 7 | A | 16 | 174 |
| arxiv-2012-10056v1 | 7 | A | 23 | 299 |
| arxiv-2012-11066v2 | 19 | A | 33 | 415 |
| arxiv-2012-11325v1 | 4 | C | 0 | 652 |
| arxiv-2012-11327v1 | 7 | B | 6 | 258 |
| arxiv-2012-11333v1 | 6 | B | 5 | 194 |
| arxiv-2012-11375v1 | 4 | C | 0 | 73 |
| arxiv-2012-11378v1 | 13 | A | 19 | 372 |
| arxiv-2012-11400v2 | 10 | A | 11 | 680 |
| arxiv-2012-11541v1 | 19 | A | 13 | 184 |
| arxiv-2012-11638v1 | 6 | A | 5 | 2852 |
| arxiv-2012-11922v1 | 18 | A | 1 | 2887 |
| arxiv-2012-12056v1 | 37 | A | 26 | 2257 |
| arxiv-2012-12089v1 | 14 | B | 8 | 120 |
| arxiv-2012-12097v1 | 7 | B | 10 | 171 |
| arxiv-2012-12123v1 | 14 | B | 6 | 153 |
| arxiv-2012-12139v1 | 6 | A | 16 | 144 |
| arxiv-2012-12142v1 | 7 | A | 18 | 386 |
| arxiv-2012-12308v1 | 4 | A | 10 | 5605 |
| arxiv-2012-12951v1 | 24 | B | 5 | 447 |
| arxiv-2012-13028v1 | 8 | A | 14 | 6783 |
| arxiv-2012-13115v1 | 37 | A | 21 | 452 |
| arxiv-2012-13146v1 | 10 | B | 7 | 224 |
| arxiv-2012-13190v2 | 11 | B | 47 | 265 |
| arxiv-2012-13552v1 | 13 | A | 6 | 1228 |
| arxiv-2012-13677v1 | 7 | C | 0 | 157 |
| arxiv-2012-13718v1 | 10 | B | 6 | 236 |
| arxiv-2012-13756v1 | 8 | A | 16 | 273 |
| arxiv-2012-13779v1 | 8 | A | 1 | 11696 |
| arxiv-2012-14111v1 | 12 | B | 14 | 246 |
| arxiv-2012-14234v1 | 17 | A | 1 | 250 |
| arxiv-attention | 15 | A | 22 | 1081 |
| arxiv-bart | 13 | A | 3 | 222 |
| arxiv-bert | 16 | B | 41 | 348 |
| arxiv-chainofthought | 43 | A | 35 | 498 |
| arxiv-ddpm | 25 | A | 18 | 593 |
| arxiv-electra | 16 | A | 13 | 2685 |
| arxiv-evm | 9 | A | 15 | 107 |
| arxiv-flan | 42 | A | 23 | 419 |
| arxiv-gpt4tech | 4 | A | 2 | 55 |
| arxiv-llama2 | 27 | B | 38 | 367 |
| arxiv-llama3 | 15 | A | 9 | 195 |
| arxiv-longformer | 5 | A | 8 | 288 |
| arxiv-lora | 18 | B | 27 | 371 |
| arxiv-minilm | 87 | A | 44 | 1712 |
| arxiv-mixtral | 13 | A | 10 | 3068 |
| arxiv-rag | 19 | A | 29 | 426 |
| arxiv-treeofthoughts | 14 | A | 14 | 224 |
| arxiv-videopoet | 40 | A | 24 | 2999 |
| arxiv-vit | 22 | A | 30 | 876 |
| book-postgresql16 | 3074 | A | 3948 | 22207 |
| edge-encrypted | 0 | error | 0 | 68 |
| edge-garbage | 0 | error | 0 | 1 |
| edge-injection | 1 | C | 0 | 4 |
| edge-onepage | 1 | C | 0 | 5 |
| eu-gdpr-fr | 88 | A | 1 | 912 |
| gov-cfr-title21 | 776 | B | 211 | 19278 |
| gov-nist-ai-rmf | 48 | A | 30 | 2474 |
| gov-nist-csf | 55 | B | 26 | 546 |
| gov-nist-fips140 | 11 | A | 26 | 102 |
| gov-nist-sp800-53 | 492 | A | 357 | 11587 |
| gov-nist-sp800-57 | 171 | A | 190 | 1833 |
| gov-nist-sp800-63b | 80 | A | 120 | 889 |
| gov-rbi-prudential | 1 | B | 1 | 10 |
| irs-p17 | 142 | A | 122 | 4453 |
| rfc-9110 | 194 | A | 311 | 1699 |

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
python -m benchmark.runner --split dev --out docs/saas/evidence/sprint4/04a_toc_split/dev_offline_split_off
```
