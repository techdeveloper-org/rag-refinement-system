# Benchmark report

- Generated: 2026-12-12T12:29:35+00:00
- Split: **dev** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 48; used in this run: 35; missing from cache: 9
- Wall time: 224.9s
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
| `recall_at_1` | >= 0.65 | 0.556 (104/187) [0.484, 0.625] | **FAIL** |
| `fallback_rate` | <= 0.20 | 0.137 (34/249) [0.099, 0.185] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.733 (137/187) [0.665, 0.791] | **FAIL** |
| `refusal_rate` | >= 0.85 | 0.871 (54/62) [0.765, 0.933] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 249 (187 answerable, 62 refusal-expected) |
| routing recall@1 | 0.556 (104/187) [0.484, 0.625] |
| routing recall@3 | 0.695 (130/187) [0.626, 0.757] |
| fallback rate | 0.137 (34/249) [0.099, 0.185] |
| evidence in scope | 0.807 (151/187) [0.745, 0.858] |
| answer correctness | 0.733 (137/187) [0.665, 0.791] |
| unanswerable correctly refused | 0.871 (54/62) [0.765, 0.933] |
| /v1/route p50 | 18.2 ms |
| /v1/route p95 | 526.2 ms |
| median token reduction vs full document | 83.3% (p10 46.7%, p90 98.2%, n=215) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 249 | 0.556 (104/187) [0.484, 0.625] | 0.695 (130/187) [0.626, 0.757] | 0.137 (34/249) [0.099, 0.185] | 0.733 (137/187) [0.665, 0.791] |
| `router_only` | 249 | 0.225 (42/187) [0.171, 0.290] | 0.251 (47/187) [0.195, 0.318] | 0.623 (155/249) [0.561, 0.680] | 0.326 (61/187) [0.263, 0.396] |

Paired McNemar test, n = 249 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.169 | 0.418 | 64 | 2 | 0.0000 | yes |
| recall_at_3 | 0.189 | 0.522 | 83 | 0 | 0.0000 | yes |
| correct | 0.478 | 0.767 | 76 | 4 | 0.0000 | yes |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| crypto | 8 | 0.667 (4/6) [0.300, 0.903] | 0.833 (5/6) [0.436, 0.970] | 0.000 (0/8) [0.000, 0.324] | 1.000 (6/6) [0.610, 1.000] |
| database | 10 | 0.750 (6/8) [0.409, 0.928] | 0.875 (7/8) [0.529, 0.978] | 0.000 (0/10) [0.000, 0.278] | 0.625 (5/8) [0.306, 0.863] |
| finance | 12 | 0.375 (3/8) [0.137, 0.694] | 0.625 (5/8) [0.306, 0.863] | 0.167 (2/12) [0.047, 0.448] | 0.375 (3/8) [0.137, 0.694] |
| legal | 17 | 0.538 (7/13) [0.291, 0.768] | 0.769 (10/13) [0.497, 0.918] | 0.000 (0/17) [0.000, 0.184] | 0.769 (10/13) [0.497, 0.918] |
| ml | 145 | 0.596 (65/109) [0.502, 0.684] | 0.697 (76/109) [0.606, 0.776] | 0.221 (32/145) [0.161, 0.295] | 0.725 (79/109) [0.634, 0.800] |
| networking | 8 | 0.500 (3/6) [0.188, 0.812] | 0.500 (3/6) [0.188, 0.812] | 0.000 (0/8) [0.000, 0.324] | 0.833 (5/6) [0.436, 0.970] |
| security | 49 | 0.432 (16/37) [0.287, 0.591] | 0.649 (24/37) [0.488, 0.782] | 0.000 (0/49) [0.000, 0.073] | 0.784 (29/37) [0.628, 0.886] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 24 | 0.708 (17/24) [0.508, 0.851] | 0.875 (21/24) [0.690, 0.957] |
| factoid | 156 | 0.686 (107/156) [0.609, 0.753] | 0.744 (116/156) [0.670, 0.806] |
| multi-section | 7 | 0.857 (6/7) [0.487, 0.974] | 0.000 (0/7) [0.000, 0.354] |
| unanswerable | 62 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-attention | 15 | A | 22 | 1014 |
| arxiv-bart | 13 | A | 3 | 107 |
| arxiv-bert | 16 | B | 41 | 253 |
| arxiv-chainofthought | 43 | A | 35 | 582 |
| arxiv-ddpm | 25 | A | 18 | 814 |
| arxiv-electra | 16 | A | 13 | 1363 |
| arxiv-evm | 9 | A | 15 | 62 |
| arxiv-flan | 42 | A | 23 | 566 |
| arxiv-gpt4tech | 4 | A | 2 | 37 |
| arxiv-llama2 | 27 | B | 38 | 206 |
| arxiv-llama3 | 15 | A | 9 | 95 |
| arxiv-longformer | 5 | A | 8 | 350 |
| arxiv-lora | 18 | B | 27 | 157 |
| arxiv-minilm | 87 | A | 44 | 973 |
| arxiv-mixtral | 13 | A | 10 | 2188 |
| arxiv-rag | 19 | A | 29 | 286 |
| arxiv-treeofthoughts | 14 | A | 14 | 289 |
| arxiv-videopoet | 40 | A | 24 | 3225 |
| arxiv-vit | 22 | A | 30 | 398 |
| book-postgresql16 | 3074 | A | 3948 | 15384 |
| edge-encrypted | 0 | error | 0 | 166 |
| edge-garbage | 0 | error | 0 | 11 |
| edge-injection | 1 | C | 0 | 11 |
| edge-onepage | 1 | C | 0 | 10 |
| eu-gdpr-fr | 88 | A | 1 | 777 |
| gov-cfr-title21 | 776 | B | 211 | 15331 |
| gov-nist-ai-rmf | 48 | A | 30 | 1490 |
| gov-nist-csf | 55 | B | 26 | 239 |
| gov-nist-fips140 | 11 | A | 26 | 60 |
| gov-nist-sp800-53 | 492 | A | 357 | 8435 |
| gov-nist-sp800-57 | 171 | A | 190 | 1394 |
| gov-nist-sp800-63b | 80 | A | 120 | 616 |
| gov-rbi-prudential | 1 | B | 1 | 16 |
| irs-p17 | 142 | A | 122 | 3456 |
| rfc-9110 | 194 | A | 311 | 1457 |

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
python -m benchmark.runner --split dev --out docs/saas/evidence/sprint2/07_fixes/02_router_digest_fidelity/after
```
