# Benchmark report

- Generated: 2026-12-12T12:22:19+00:00
- Split: **dev** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 48; used in this run: 35; missing from cache: 9
- Wall time: 153.0s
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
| `toc_success` | >= 0.95 | 0.800 (28/35) [0.641, 0.900] | **FAIL** |
| `recall_at_3` | >= 0.85 | 0.695 (130/187) [0.626, 0.757] | **FAIL** |
| `recall_at_1` | >= 0.65 | 0.561 (105/187) [0.490, 0.631] | **FAIL** |
| `fallback_rate` | <= 0.20 | 0.137 (34/249) [0.099, 0.185] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.717 (134/187) [0.648, 0.776] | **FAIL** |
| `refusal_rate` | >= 0.85 | 0.871 (54/62) [0.765, 0.933] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 249 (187 answerable, 62 refusal-expected) |
| routing recall@1 | 0.561 (105/187) [0.490, 0.631] |
| routing recall@3 | 0.695 (130/187) [0.626, 0.757] |
| fallback rate | 0.137 (34/249) [0.099, 0.185] |
| evidence in scope | 0.797 (149/187) [0.733, 0.848] |
| answer correctness | 0.717 (134/187) [0.648, 0.776] |
| unanswerable correctly refused | 0.871 (54/62) [0.765, 0.933] |
| /v1/route p50 | 18.0 ms |
| /v1/route p95 | 290.1 ms |
| median token reduction vs full document | 83.5% (p10 39.7%, p90 98.2%, n=215) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 249 | 0.561 (105/187) [0.490, 0.631] | 0.695 (130/187) [0.626, 0.757] | 0.137 (34/249) [0.099, 0.185] | 0.717 (134/187) [0.648, 0.776] |
| `router_only` | 249 | 0.150 (28/187) [0.106, 0.208] | 0.176 (33/187) [0.129, 0.237] | 0.715 (178/249) [0.656, 0.767] | 0.219 (41/187) [0.166, 0.284] |

Paired McNemar test, n = 249 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.112 | 0.422 | 77 | 0 | 0.0000 | yes |
| recall_at_3 | 0.133 | 0.522 | 97 | 0 | 0.0000 | yes |
| correct | 0.406 | 0.755 | 93 | 6 | 0.0000 | yes |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| crypto | 8 | 0.500 (3/6) [0.188, 0.812] | 0.833 (5/6) [0.436, 0.970] | 0.000 (0/8) [0.000, 0.324] | 1.000 (6/6) [0.610, 1.000] |
| database | 10 | 0.625 (5/8) [0.306, 0.863] | 0.875 (7/8) [0.529, 0.978] | 0.000 (0/10) [0.000, 0.278] | 0.625 (5/8) [0.306, 0.863] |
| finance | 12 | 0.375 (3/8) [0.137, 0.694] | 0.625 (5/8) [0.306, 0.863] | 0.167 (2/12) [0.047, 0.448] | 0.375 (3/8) [0.137, 0.694] |
| legal | 17 | 0.538 (7/13) [0.291, 0.768] | 0.846 (11/13) [0.578, 0.957] | 0.000 (0/17) [0.000, 0.184] | 0.846 (11/13) [0.578, 0.957] |
| ml | 145 | 0.624 (68/109) [0.530, 0.709] | 0.697 (76/109) [0.606, 0.776] | 0.221 (32/145) [0.161, 0.295] | 0.734 (80/109) [0.644, 0.808] |
| networking | 8 | 0.333 (2/6) [0.097, 0.700] | 0.500 (3/6) [0.188, 0.812] | 0.000 (0/8) [0.000, 0.324] | 0.667 (4/6) [0.300, 0.903] |
| security | 49 | 0.460 (17/37) [0.310, 0.616] | 0.622 (23/37) [0.461, 0.759] | 0.000 (0/49) [0.000, 0.073] | 0.676 (25/37) [0.515, 0.804] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 24 | 0.792 (19/24) [0.595, 0.908] | 0.875 (21/24) [0.690, 0.957] |
| factoid | 156 | 0.673 (105/156) [0.596, 0.742] | 0.724 (113/156) [0.649, 0.788] |
| multi-section | 7 | 0.857 (6/7) [0.487, 0.974] | 0.000 (0/7) [0.000, 0.354] |
| unanswerable | 62 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-attention | 15 | A | 22 | 719 |
| arxiv-bart | 13 | A | 3 | 92 |
| arxiv-bert | 16 | B | 41 | 151 |
| arxiv-chainofthought | 43 | A | 35 | 259 |
| arxiv-ddpm | 25 | A | 18 | 308 |
| arxiv-electra | 16 | A | 13 | 1683 |
| arxiv-evm | 9 | A | 15 | 74 |
| arxiv-flan | 42 | A | 23 | 176 |
| arxiv-gpt4tech | 4 | A | 2 | 30 |
| arxiv-llama2 | 27 | B | 38 | 162 |
| arxiv-llama3 | 15 | A | 9 | 469 |
| arxiv-longformer | 5 | A | 8 | 126 |
| arxiv-lora | 18 | B | 27 | 140 |
| arxiv-minilm | 87 | A | 44 | 844 |
| arxiv-mixtral | 13 | A | 10 | 2159 |
| arxiv-rag | 19 | A | 29 | 148 |
| arxiv-treeofthoughts | 14 | A | 14 | 232 |
| arxiv-videopoet | 40 | A | 24 | 2256 |
| arxiv-vit | 22 | A | 30 | 526 |
| book-postgresql16 | 3074 | A | 3948 | 14990 |
| edge-encrypted | 0 | error | 0 | 36 |
| edge-garbage | 0 | error | 0 | 3 |
| edge-injection | 1 | C | 0 | 3 |
| edge-onepage | 1 | C | 0 | 4 |
| eu-gdpr-fr | 88 | A | 1 | 1161 |
| gov-cfr-title21 | 776 | B | 211 | 8559 |
| gov-nist-ai-rmf | 48 | A | 30 | 1264 |
| gov-nist-csf | 55 | B | 26 | 346 |
| gov-nist-fips140 | 11 | A | 26 | 90 |
| gov-nist-sp800-53 | 492 | A | 357 | 5284 |
| gov-nist-sp800-57 | 171 | A | 190 | 568 |
| gov-nist-sp800-63b | 80 | A | 120 | 423 |
| gov-rbi-prudential | 1 | B | 1 | 14 |
| irs-p17 | 142 | A | 122 | 1598 |
| rfc-9110 | 194 | A | 311 | 600 |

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
python -m benchmark.runner --split dev --out docs/saas/evidence/sprint2/07_fixes/01_answerability_default/after
```
