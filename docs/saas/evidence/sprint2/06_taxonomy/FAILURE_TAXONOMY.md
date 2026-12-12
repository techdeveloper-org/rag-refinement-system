# Failure taxonomy — grown dev split (90 docs, 729 cases), offline providers

Source: `docs/saas/evidence/sprint2/06_taxonomy/dev_grown_baseline/results.json` (729 cases, 563 passed, 166 failed).

Regenerate with:

```bash
python scripts/failure_taxonomy.py docs/saas/evidence/sprint2/06_taxonomy/dev_grown_baseline --out docs/saas/evidence/sprint2/06_taxonomy
```

## Provider triple

```json
{
  "llm_provider": "offline",
  "embedding_provider": "offline",
  "answer_generator": "ExtractiveGenerationLLM (offline, deterministic)",
  "router_prompt_version": "1.0.0"
}
```

## Counts by category (ranked)

| Rank | # | Category | Count | Share of failures |
|---|---|---|---|---|
| 1 | A2 | Wrong section (ground truth outside the top 3) | 73 | 44.0% |
| 2 | A1 | Needless fallback (abstained on an answerable question) | 65 | 39.2% |
| 3 | A3 | Evidence outside retrieved scope | 11 | 6.6% |
| 4 | A4 | Evidence in scope, answer scoring miss | 9 | 5.4% |
| 5 | A5 | Unanswerable question answered | 8 | 4.8% |

Answerable cases: 551; unanswerable cases: 178.

## A2 — worst documents

| Document | A2 count |
|---|---|
| `arxiv-2012-11378v1` | 5 |
| `arxiv-1904-07969v1` | 4 |
| `arxiv-vit` | 3 |
| `arxiv-chainofthought` | 3 |
| `gov-nist-sp800-53` | 3 |
| `gov-nist-sp800-57` | 3 |
| `gov-nist-csf` | 3 |
| `gov-cfr-title21` | 3 |
| `rfc-9110` | 3 |
| `irs-p17` | 3 |

## A2 — by domain

| Domain | A2 count |
|---|---|
| ml | 21 |
| security | 16 |
| finance | 11 |
| networking | 10 |
| statistics | 6 |
| database | 5 |
| legal | 3 |
| crypto | 1 |

## Largest category: next fix

`A2` (73 cases). Section granularity (split coarse chapter-level TOC entries) and/or the router digest used for scoring; this is a routing problem. Sprint 2 works on this category first; see `docs/saas/evidence/sprint2/07_fixes/`.

## Sample cases per category

### A2 — Wrong section (ground truth outside the top 3)

- `arxiv-attention-05` (arxiv-attention, factoid): 'Which section covers encoder-decoder self-attention architectures transduction?' — routed 2 sections, reason `keyword_coverage=0.43`
- `arxiv-bert-02` (arxiv-bert, factoid): 'semantically classifi- determine questions?' — routed 1 sections, reason `refused_answerable`
- `arxiv-bert-06` (arxiv-bert, factoid): 'What does the document say about fine-tuning selected learning among?' — routed 3 sections, reason `span`

### A5 — Unanswerable question answered

- `gov-nist-ai-rmf-08` (gov-nist-ai-rmf, unanswerable): 'What does the document say about NIST SP 800-53 Rev. 5, Security and Privacy Controls for Information Systems and Organizations?' — routed 3 sections, reason `answered_an_unanswerable`
- `gov-nist-sp800-63b-09` (gov-nist-sp800-63b, unanswerable): 'What does the document say about NIST SP 800-53 Rev. 5, Security and Privacy Controls for Information Systems and Organizations?' — routed 3 sections, reason `answered_an_unanswerable`
- `gov-nist-sp800-57-10` (gov-nist-sp800-57, unanswerable): 'What does the document say about NIST SP 800-53 Rev. 5, Security and Privacy Controls for Information Systems and Organizations?' — routed 3 sections, reason `answered_an_unanswerable`

### A1 — Needless fallback (abstained on an answerable question)

- `arxiv-bart-01` (arxiv-bart, factoid): 'Find information about extension vectorial aronsson equation.' — routed 0 sections, reason `refused_answerable`
- `arxiv-bart-05` (arxiv-bart, factoid): 'katzourakis appropriate minimisers substitute?' — routed 0 sections, reason `refused_answerable`
- `arxiv-electra-03` (arxiv-electra, factoid): 'Which section covers f-evaluations algorithm denote number?' — routed 0 sections, reason `refused_answerable`

### A3 — Evidence outside retrieved scope

- `arxiv-rag-03` (arxiv-rag, factoid): 'rag-sequence abstractive outperforms answering?' — routed 3 sections, reason `keyword_coverage=0.57`
- `arxiv-lora-05` (arxiv-lora, factoid): 'Find information about contextualiza- query-aware performance worst-case.' — routed 1 sections, reason `keyword_coverage=0.57`
- `arxiv-gpt4tech-01` (arxiv-gpt4tech, definition): 'What does the document say about constant-sum equilibrium two-player game?' — routed 1 sections, reason `span`

### A4 — Evidence in scope, answer scoring miss

- `arxiv-minilm-07` (arxiv-minilm, multi-section): 'How does the document cover 6 Evaluation?' — routed 3 sections, reason `keyword_coverage=0.67`
- `gov-nist-sp800-63b-07` (gov-nist-sp800-63b, multi-section): 'How does the document cover 8 Threats and Security Considerations?' — routed 3 sections, reason `keyword_coverage=0.50`
- `irs-p17-07` (irs-p17, multi-section): 'How does the document cover Chapter 3 Dependents?' — routed 3 sections, reason `keyword_coverage=0.67`
