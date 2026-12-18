# Benchmark report

- Generated: 2026-12-18T15:10:50+00:00
- Split: **heldout** (frozen by document, see `benchmark/split.py`)
- Corpus entries in manifest: 132; used in this run: 25; missing from cache: 9
- Wall time: 36.9s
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
| `toc_success` | >= 0.95 | 0.960 (24/25) [0.805, 0.993] | **PASS** |
| `recall_at_3` | >= 0.85 | 0.884 (130/147) [0.823, 0.926] | **PASS** |
| `recall_at_1` | >= 0.65 | 0.721 (106/147) [0.644, 0.787] | **PASS** |
| `fallback_rate` | <= 0.20 | 0.005 (1/195) [0.001, 0.029] | **PASS** |
| `answer_correctness` | >= 0.80 | 0.912 (134/147) [0.855, 0.948] | **PASS** |
| `refusal_rate` | >= 0.85 | 0.938 (45/48) [0.832, 0.979] | **PASS** |
| `faithfulness` | >= 0.90 | 0.998 (905/907) [0.992, 0.999] | **PASS** |

## Headline metrics

| Metric | Value |
|---|---|
| cases | 195 (147 answerable, 48 refusal-expected) |
| routing recall@1 | 0.721 (106/147) [0.644, 0.787] |
| routing recall@3 | 0.884 (130/147) [0.823, 0.926] |
| fallback rate | 0.005 (1/195) [0.001, 0.029] |
| evidence in scope | 0.891 (131/147) [0.831, 0.932] |
| answer correctness | 0.912 (134/147) [0.855, 0.948] |
| unanswerable correctly refused | 0.938 (45/48) [0.832, 0.979] |
| faithfulness (claims supported by cited text) | 0.998 (905/907) [0.992, 0.999] |
| citation precision | 0.998 (820/822) [0.991, 0.999] |
| claims / uncited / judged | 907 / 85 / 0 |
| answers judged | 0 of 195 |
| hierarchical routing | 8 cases used the two-stage path (16 extra calls) |
| citations naming a section that was never routed | 71 |
| /v1/route p50 | 3.0 ms |
| /v1/route p95 | 11.7 ms |
| median token reduction vs full document | 62.4% (p10 28.7%, p90 85.4%, n=194) |

## Routing modes (paired comparison)

`router_only` is the raw router graph; `evidence` adds the production
lexical-evidence fusion that `POST /v1/route` applies
(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.

| Mode | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| `evidence` | 195 | 0.721 (106/147) [0.644, 0.787] | 0.884 (130/147) [0.823, 0.926] | 0.005 (1/195) [0.001, 0.029] | 0.912 (134/147) [0.855, 0.948] |
| `router_only` | 195 | 0.272 (40/147) [0.207, 0.349] | 0.292 (43/147) [0.225, 0.371] | 0.661 (129/195) [0.593, 0.724] | 0.333 (49/147) [0.262, 0.413] |

Paired McNemar test, n = 195 shared cases (`router_only` vs `evidence`):

| Metric | baseline | candidate | b_only | a_only | p | significant? |
|---|---|---|---|---|---|
| recall_at_1 | 0.205 | 0.544 | 67 | 1 | 0.0000 | yes |
| recall_at_3 | 0.221 | 0.667 | 87 | 0 | 0.0000 | yes |
| correct | 0.497 | 0.918 | 85 | 3 | 0.0000 | yes |

## Per domain

| Domain | cases | recall@1 | recall@3 | fallback | answer correct |
|---|---|---|---|---|---|
| database | 33 | 0.680 (17/25) [0.484, 0.828] | 0.920 (23/25) [0.750, 0.978] | 0.000 (0/33) [0.000, 0.104] | 0.920 (23/25) [0.750, 0.978] |
| finance | 41 | 0.774 (24/31) [0.602, 0.886] | 0.903 (28/31) [0.751, 0.967] | 0.000 (0/41) [0.000, 0.086] | 0.968 (30/31) [0.838, 0.994] |
| legal | 17 | 0.615 (8/13) [0.355, 0.823] | 0.923 (12/13) [0.667, 0.986] | 0.000 (0/17) [0.000, 0.184] | 1.000 (13/13) [0.772, 1.000] |
| ml | 40 | 0.700 (21/30) [0.521, 0.833] | 0.867 (26/30) [0.703, 0.947] | 0.025 (1/40) [0.004, 0.129] | 0.833 (25/30) [0.664, 0.927] |
| networking | 16 | 0.750 (9/12) [0.468, 0.911] | 0.917 (11/12) [0.646, 0.985] | 0.000 (0/16) [0.000, 0.194] | 1.000 (12/12) [0.757, 1.000] |
| security | 24 | 0.667 (12/18) [0.438, 0.837] | 0.778 (14/18) [0.548, 0.910] | 0.000 (0/24) [0.000, 0.138] | 0.778 (14/18) [0.548, 0.910] |
| statistics | 24 | 0.833 (15/18) [0.608, 0.942] | 0.889 (16/18) [0.672, 0.969] | 0.000 (0/24) [0.000, 0.138] | 0.944 (17/18) [0.742, 0.990] |

## Per question type

| Type | cases | recall@3 | answer correct / refused |
|---|---|---|---|
| definition | 14 | 0.929 (13/14) [0.685, 0.987] | 0.929 (13/14) [0.685, 0.987] |
| factoid | 130 | 0.877 (114/130) [0.809, 0.923] | 0.923 (120/130) [0.864, 0.958] |
| multi-section | 3 | 1.000 (3/3) [0.439, 1.000] | 0.333 (1/3) [0.061, 0.792] |
| unanswerable | 48 | 0.000 (0/0) [0.000, 1.000] | 0.000 (0/0) [0.000, 1.000] |

## Per document stage (parse → TOC)

| Document | pages | scenario | sections | parse+TOC ms |
|---|---|---|---|---|
| arxiv-1904-08049v1 | 19 | A | 26 | 155 |
| arxiv-1904-08050v1 | 12 | B | 11 | 68 |
| arxiv-1904-08223v1 | 4 | A | 6 | 132 |
| arxiv-1905-00265v2 | 8 | A | 16 | 132 |
| arxiv-1905-02304v1 | 10 | A | 19 | 184 |
| arxiv-1905-02796v1 | 8 | A | 16 | 140 |
| arxiv-1905-03061v1 | 6 | B | 5 | 55 |
| arxiv-2006-07911v1 | 46 | A | 12 | 590 |
| arxiv-2007-07839v1 | 16 | B | 9 | 58 |
| arxiv-2007-15265v1 | 21 | A | 8 | 113 |
| arxiv-2008-05103v3 | 22 | B | 20 | 231 |
| arxiv-2012-11337v1 | 11 | B | 34 | 153 |
| arxiv-2012-11510v1 | 6 | B | 13 | 6126 |
| arxiv-2012-11595v1 | 18 | B | 11 | 169 |
| arxiv-2012-11723v1 | 10 | A | 14 | 553 |
| arxiv-2012-11971v1 | 5 | A | 9 | 130 |
| arxiv-2012-12137v1 | 45 | A | 23 | 311 |
| arxiv-2012-13096v1 | 8 | B | 7 | 142 |
| arxiv-2012-13293v1 | 13 | A | 26 | 279 |
| arxiv-2012-13807v1 | 14 | A | 24 | 637 |
| arxiv-2012-13816v1 | 16 | B | 11 | 182 |
| arxiv-deepseekmath | 44 | A | 76 | 1640 |
| edge-scanned | 1 | C | 0 | 20 |
| eu-ai-act-en | 144 | A | 14 | 944 |
| eu-gdpr-en | 88 | B | 132 | 589 |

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
python -m benchmark.runner --split heldout --out .cache/bench-fix4
```
