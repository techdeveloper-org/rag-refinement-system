# Benchmark report

- Generated: 2026-12-13T07:49:05+00:00
- Split: **dev** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 132; used in this run: 98; missing from cache: 9
- Wall time: 340.3s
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
| `recall_at_3` | >= 0.85 | 0.750 (415/553) [0.713, 0.785] | **FAIL** |
| `recall_at_1` | >= 0.65 | 0.624 (345/553) [0.583, 0.663] | **FAIL** |
| `fallback_rate` | <= 0.20 | 0.166 (121/731) [0.140, 0.194] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.785 (434/553) [0.749, 0.817] | **FAIL** |
| `refusal_rate` | >= 0.85 | 0.955 (170/178) [0.914, 0.977] | **PASS** |
| `faithfulness` | >= 0.90 | 0.999 (2749/2751) [0.997, 1.000] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 731 (553 answerable, 178 refusal-expected) |
| routing recall@1 | 0.624 (345/553) [0.583, 0.663] |
| routing recall@3 | 0.750 (415/553) [0.713, 0.785] |
| fallback rate | 0.166 (121/731) [0.140, 0.194] |
| evidence in scope | 0.814 (450/553) [0.779, 0.844] |
| answer correctness | 0.785 (434/553) [0.749, 0.817] |
| unanswerable correctly refused | 0.955 (170/178) [0.914, 0.977] |
| faithfulness (claims supported by cited text) | 0.999 (2749/2751) [0.997, 1.000] |
| citation precision | 0.999 (2622/2624) [0.997, 1.000] |
| claims / uncited / judged | 2751 / 127 / 0 |
| answers judged | 0 of 731 |
| hierarchical routing | 0 cases used the two-stage path (0 extra calls) |
| citations naming a section that was never routed | 348 |
| /v1/route p50 | 24.0 ms |
| /v1/route p95 | 100.5 ms |
| median token reduction vs full document | 72.3% (p10 0.0%, p90 94.4%, n=610) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 731 | 0.624 (345/553) [0.583, 0.663] | 0.750 (415/553) [0.713, 0.785] | 0.166 (121/731) [0.140, 0.194] | 0.785 (434/553) [0.749, 0.817] |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| crypto | 8 | 0.667 (4/6) [0.300, 0.903] | 0.833 (5/6) [0.436, 0.970] | 0.000 (0/8) [0.000, 0.324] | 1.000 (6/6) [0.610, 1.000] |
| database | 82 | 0.651 (41/63) [0.527, 0.757] | 0.794 (50/63) [0.678, 0.875] | 0.146 (12/82) [0.086, 0.239] | 0.762 (48/63) [0.644, 0.850] |
| finance | 85 | 0.562 (36/64) [0.441, 0.677] | 0.703 (45/64) [0.582, 0.801] | 0.141 (12/85) [0.083, 0.231] | 0.688 (44/64) [0.566, 0.788] |
| legal | 17 | 0.538 (7/13) [0.291, 0.768] | 0.769 (10/13) [0.497, 0.918] | 0.000 (0/17) [0.000, 0.184] | 0.769 (10/13) [0.497, 0.918] |
| ml | 227 | 0.626 (107/171) [0.551, 0.695] | 0.725 (124/171) [0.654, 0.787] | 0.234 (53/227) [0.183, 0.293] | 0.749 (128/171) [0.678, 0.808] |
| networking | 96 | 0.625 (45/72) [0.509, 0.728] | 0.750 (54/72) [0.639, 0.836] | 0.115 (11/96) [0.065, 0.194] | 0.875 (63/72) [0.779, 0.933] |
| security | 127 | 0.588 (57/97) [0.488, 0.680] | 0.742 (72/97) [0.647, 0.819] | 0.142 (18/127) [0.092, 0.213] | 0.783 (76/97) [0.692, 0.854] |
| statistics | 89 | 0.716 (48/67) [0.599, 0.810] | 0.821 (55/67) [0.713, 0.894] | 0.169 (15/89) [0.105, 0.260] | 0.881 (59/67) [0.782, 0.938] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 66 | 0.742 (49/66) [0.626, 0.833] | 0.818 (54/66) [0.709, 0.893] |
| factoid | 468 | 0.744 (348/468) [0.702, 0.781] | 0.795 (372/468) [0.756, 0.829] |
| multi-section | 19 | 0.947 (18/19) [0.754, 0.991] | 0.421 (8/19) [0.231, 0.637] |
| unanswerable | 178 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-1904-07956v3 | 14 | B | 13 | 229 |
| arxiv-1904-07962v1 | 5 | A | 10 | 485 |
| arxiv-1904-07963v1 | 6 | B | 1 | 312 |
| arxiv-1904-07969v1 | 7 | A | 14 | 129 |
| arxiv-1904-07973v1 | 5 | A | 15 | 228 |
| arxiv-1904-07998v2 | 8 | A | 16 | 301 |
| arxiv-1904-08010v1 | 11 | A | 12 | 186 |
| arxiv-1904-08034v2 | 15 | A | 4 | 441 |
| arxiv-1904-12059v1 | 9 | A | 15 | 904 |
| arxiv-1904-12068v3 | 18 | A | 39 | 1608 |
| arxiv-1905-00152v5 | 8 | C | 0 | 922 |
| arxiv-1905-02178v1 | 6 | A | 8 | 264 |
| arxiv-1905-02810v1 | 52 | A | 30 | 1128 |
| arxiv-1905-02828v1 | 25 | A | 1 | 262 |
| arxiv-1905-02845v1 | 14 | A | 37 | 1164 |
| arxiv-1905-02872v4 | 16 | B | 9 | 182 |
| arxiv-1905-02898v1 | 25 | B | 26 | 15313 |
| arxiv-1905-03273v1 | 24 | B | 8 | 565 |
| arxiv-1905-03421v3 | 8 | A | 14 | 215 |
| arxiv-1905-03519v1 | 11 | A | 15 | 1276 |
| arxiv-2005-14442v1 | 12 | A | 12 | 156 |
| arxiv-2006-04658v1 | 15 | A | 29 | 498 |
| arxiv-2006-05134v1 | 14 | A | 22 | 525 |
| arxiv-2006-07938v1 | 7 | B | 2 | 64 |
| arxiv-2007-04962v1 | 23 | B | 17 | 159 |
| arxiv-2007-11388v1 | 43 | B | 14 | 590 |
| arxiv-2008-02581v1 | 9 | A | 14 | 416 |
| arxiv-2008-04045v1 | 14 | A | 1 | 313 |
| arxiv-2008-04850v5 | 16 | B | 8 | 158 |
| arxiv-2008-06265v1 | 13 | B | 11 | 159 |
| arxiv-2008-07504v1 | 30 | A | 11 | 342 |
| arxiv-2012-10040v1 | 10 | A | 21 | 264 |
| arxiv-2012-10049v1 | 7 | A | 16 | 195 |
| arxiv-2012-10056v1 | 7 | A | 23 | 298 |
| arxiv-2012-11066v2 | 19 | A | 33 | 390 |
| arxiv-2012-11325v1 | 4 | C | 0 | 732 |
| arxiv-2012-11327v1 | 7 | B | 6 | 227 |
| arxiv-2012-11333v1 | 6 | B | 5 | 202 |
| arxiv-2012-11375v1 | 4 | C | 0 | 102 |
| arxiv-2012-11378v1 | 13 | A | 19 | 368 |
| arxiv-2012-11400v2 | 10 | A | 11 | 695 |
| arxiv-2012-11541v1 | 19 | A | 13 | 168 |
| arxiv-2012-11638v1 | 6 | A | 5 | 2790 |
| arxiv-2012-11922v1 | 18 | A | 1 | 2892 |
| arxiv-2012-12056v1 | 37 | A | 26 | 2276 |
| arxiv-2012-12089v1 | 14 | B | 8 | 189 |
| arxiv-2012-12097v1 | 7 | B | 10 | 164 |
| arxiv-2012-12123v1 | 14 | B | 6 | 152 |
| arxiv-2012-12139v1 | 6 | A | 16 | 194 |
| arxiv-2012-12142v1 | 7 | A | 18 | 574 |
| arxiv-2012-12308v1 | 4 | A | 10 | 6184 |
| arxiv-2012-12951v1 | 24 | B | 5 | 513 |
| arxiv-2012-13028v1 | 8 | A | 14 | 6773 |
| arxiv-2012-13115v1 | 37 | A | 21 | 468 |
| arxiv-2012-13146v1 | 10 | B | 7 | 223 |
| arxiv-2012-13190v2 | 11 | B | 47 | 260 |
| arxiv-2012-13552v1 | 13 | A | 6 | 1253 |
| arxiv-2012-13677v1 | 7 | C | 0 | 160 |
| arxiv-2012-13718v1 | 10 | B | 6 | 186 |
| arxiv-2012-13756v1 | 8 | A | 16 | 268 |
| arxiv-2012-13779v1 | 8 | A | 1 | 11773 |
| arxiv-2012-14111v1 | 12 | B | 14 | 260 |
| arxiv-2012-14234v1 | 17 | A | 1 | 325 |
| arxiv-attention | 15 | A | 22 | 1112 |
| arxiv-bart | 13 | A | 3 | 252 |
| arxiv-bert | 16 | B | 41 | 385 |
| arxiv-chainofthought | 43 | A | 35 | 539 |
| arxiv-ddpm | 25 | A | 18 | 630 |
| arxiv-electra | 16 | A | 13 | 2746 |
| arxiv-evm | 9 | A | 15 | 104 |
| arxiv-flan | 42 | A | 23 | 407 |
| arxiv-gpt4tech | 4 | A | 2 | 88 |
| arxiv-llama2 | 27 | B | 38 | 393 |
| arxiv-llama3 | 15 | A | 9 | 214 |
| arxiv-longformer | 5 | A | 8 | 264 |
| arxiv-lora | 18 | B | 27 | 371 |
| arxiv-minilm | 87 | A | 44 | 1782 |
| arxiv-mixtral | 13 | A | 10 | 3038 |
| arxiv-rag | 19 | A | 29 | 459 |
| arxiv-treeofthoughts | 14 | A | 14 | 200 |
| arxiv-videopoet | 40 | A | 24 | 3041 |
| arxiv-vit | 22 | A | 30 | 897 |
| book-postgresql16 | 3074 | A | 3965 | 23032 |
| edge-encrypted | 0 | error | 0 | 59 |
| edge-garbage | 0 | error | 0 | 1 |
| edge-injection | 1 | C | 0 | 4 |
| edge-onepage | 1 | C | 0 | 43 |
| eu-gdpr-fr | 88 | A | 1 | 926 |
| gov-cfr-title21 | 776 | B | 211 | 18938 |
| gov-nist-ai-rmf | 48 | A | 30 | 2455 |
| gov-nist-csf | 55 | B | 30 | 530 |
| gov-nist-fips140 | 11 | A | 26 | 135 |
| gov-nist-sp800-53 | 492 | A | 357 | 11342 |
| gov-nist-sp800-57 | 171 | A | 194 | 1857 |
| gov-nist-sp800-63b | 80 | A | 123 | 884 |
| gov-rbi-prudential | 1 | B | 1 | 44 |
| irs-p17 | 142 | A | 122 | 4264 |
| rfc-9110 | 194 | A | 320 | 1644 |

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
python -m benchmark.runner --split dev --out docs/saas/evidence/sprint4/01_hierarchy/dev_offline_single_call
```
