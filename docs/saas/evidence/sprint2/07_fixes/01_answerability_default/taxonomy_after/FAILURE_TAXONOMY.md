# Failure taxonomy — dev split, offline providers, answerer default restored

Source: `docs/saas/evidence/sprint2/07_fixes/01_answerability_default/after/results.json` (249 cases, 171 passed, 78 failed).

Regenerate with:

```bash
python scripts/failure_taxonomy.py docs/saas/evidence/sprint2/07_fixes/01_answerability_default/after --out docs/saas/evidence/sprint2/07_fixes/01_answerability_default/taxonomy_after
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
| 1 | A2 | Wrong section (ground truth outside the top 3) | 40 | 51.3% |
| 2 | A1 | Needless fallback (abstained on an answerable question) | 17 | 21.8% |
| 3 | A5 | Unanswerable question answered | 8 | 10.3% |
| 4 | A3 | Evidence outside retrieved scope | 7 | 9.0% |
| 5 | A4 | Evidence in scope, answer scoring miss | 6 | 7.7% |

Answerable cases: 187; unanswerable cases: 62.

## A2 — worst documents

| Document | A2 count |
|---|---|
| `gov-nist-sp800-57` | 4 |
| `arxiv-vit` | 3 |
| `arxiv-chainofthought` | 3 |
| `gov-nist-sp800-53` | 3 |
| `gov-nist-sp800-63b` | 3 |
| `gov-nist-csf` | 3 |
| `rfc-9110` | 3 |
| `irs-p17` | 3 |
| `arxiv-bert` | 2 |
| `arxiv-videopoet` | 2 |

## A2 — by domain

| Domain | A2 count |
|---|---|
| ml | 16 |
| security | 14 |
| networking | 3 |
| finance | 3 |
| legal | 2 |
| crypto | 1 |
| database | 1 |

## Largest category: next fix

`A2` (40 cases). Section granularity (split coarse chapter-level TOC entries) and/or the router digest used for scoring; this is a routing problem. Sprint 2 works on this category first; see `docs/saas/evidence/sprint2/07_fixes/`.

## Sample cases per category

### A2 — Wrong section (ground truth outside the top 3)

- `arxiv-attention-05` (arxiv-attention, factoid): 'Which section covers encoder-decoder self-attention architectures transduction?' — routed 1 sections, reason `span`
- `arxiv-bert-05` (arxiv-bert, factoid): 'Which section covers pre-trained importance effective fine-tune?' — routed 3 sections, reason `keyword_coverage=0.14`
- `arxiv-bert-06` (arxiv-bert, factoid): 'What does the document say about fine-tuning selected learning among?' — routed 3 sections, reason `span`

### A5 — Unanswerable question answered

- `gov-nist-sp800-53-08` (gov-nist-sp800-53, unanswerable): 'What does the document say about NIST SP 800-63B, Digital Identity Guidelines: Authentication and Lifecycle Management?' — routed 3 sections, reason `answered_an_unanswerable`
- `gov-nist-ai-rmf-08` (gov-nist-ai-rmf, unanswerable): 'What does the document say about NIST SP 800-53 Rev. 5, Security and Privacy Controls for Information Systems and Organizations?' — routed 3 sections, reason `answered_an_unanswerable`
- `gov-nist-sp800-63b-09` (gov-nist-sp800-63b, unanswerable): 'What does the document say about NIST SP 800-53 Rev. 5, Security and Privacy Controls for Information Systems and Organizations?' — routed 3 sections, reason `answered_an_unanswerable`

### A1 — Needless fallback (abstained on an answerable question)

- `arxiv-bert-02` (arxiv-bert, factoid): 'semantically classifi- determine questions?' — routed 0 sections, reason `refused_answerable`
- `arxiv-bart-01` (arxiv-bart, factoid): 'Find information about extension vectorial aronsson equation.' — routed 0 sections, reason `refused_answerable`
- `arxiv-bart-05` (arxiv-bart, factoid): 'katzourakis appropriate minimisers substitute?' — routed 0 sections, reason `refused_answerable`

### A3 — Evidence outside retrieved scope

- `arxiv-rag-02` (arxiv-rag, factoid): 'What does the document say about retrieval-augmented knowledge-intensive implementation open-domain?' — routed 3 sections, reason `span`
- `arxiv-rag-03` (arxiv-rag, factoid): 'rag-sequence abstractive outperforms answering?' — routed 3 sections, reason `keyword_coverage=0.57`
- `arxiv-lora-05` (arxiv-lora, factoid): 'Find information about contextualiza- query-aware performance worst-case.' — routed 1 sections, reason `keyword_coverage=0.57`

### A4 — Evidence in scope, answer scoring miss

- `gov-nist-sp800-63b-07` (gov-nist-sp800-63b, multi-section): 'How does the document cover 8 Threats and Security Considerations?' — routed 3 sections, reason `keyword_coverage=0.50`
- `irs-p17-07` (irs-p17, multi-section): 'How does the document cover Chapter 3 Dependents?' — routed 3 sections, reason `keyword_coverage=0.17`
- `irs-p17-08` (irs-p17, multi-section): 'How does the document cover Chapter 5 Wages, Salaries, and Other Earnings?' — routed 3 sections, reason `keyword_coverage=0.33`
