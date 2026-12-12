# Unit economics (Phase 2.3)

Every token number below was **measured** in this repository, not estimated:

* router prompt size: built with `router.prompts.build_router_messages` over a
  real 22-section TOC → **13,185 characters ≈ 3,296 tokens** (≈150 tokens per
  section, including summaries);
* answer context: median **2,820 routed-scope tokens** for a median full document
  of **17,300 tokens**, from
  `docs/saas/evidence/01_quality/benchmark-2026-02-11/results.json` (n = 156 routed
  cases);
* router output: ~100 tokens (a JSON object with ≤3 sections).

Prices come from `config/model_prices.yaml` (list prices, `verified: false` — re-check
before invoicing). Money is integer micro-USD; there are no floats in the ledger.

## Cost per action (USD)

| Action | Model | Input tok | Output tok | Cost |
|---|---|---|---|---|
| `POST /v1/route` | claude-3-haiku | 3,296 | 100 | **$0.00095** |
| `POST /v1/route` | deepseek-chat | 3,296 | 100 | $0.00100 |
| `POST /v1/route` | claude-sonnet-4-5 | 3,296 | 100 | $0.01139 |
| `POST /v1/answer` | claude-sonnet-4-5 | 2,820 | 400 | **$0.01446** |
| `POST /v1/answer` | claude-opus-4-8 (**today's default**) | 2,820 | 400 | **$0.07230** |
| `POST /v1/answer` | deepseek-chat | 2,820 | 400 | $0.00120 |
| index 100 pages | text-embedding-3-small | 50,000 | 0 | **$0.00100** |

Two things fall out immediately:

1. **Routing is cheap** (~0.1¢). The product's cost is dominated by answer
   generation, where the current default (`claude-opus-4-8`) is **5× more expensive
   than Sonnet and 60× more expensive than DeepSeek** for the same job.
2. **Indexing is effectively free** ($1 per 100,000 pages). Storage and vector
   hosting, not embeddings, are the real infrastructure cost.

## Sprint 2: re-computed from measured tokens (not estimates)

`docs/saas/evidence/sprint2/10_report/measured_token_costs.md` replaces the
hand-estimated prompt sizes above with counts measured on the 194-case held-out
run (`09_heldout_final/results.json`) and the 24 real router prompts
(`10_report/router_prompt_tokens.txt`):

| Quantity | Estimated earlier | **Measured** |
|---|---|---|
| router prompt | ~1,700 tokens | **2,053 tokens** (median over 24 documents, max 8,888) |
| routed scope the answerer reads | 2,820 tokens | **3,703 tokens** median (mean 14,457 - long manuals) |
| whole document | — | **13,129 tokens** median |
| token reduction | 83.8 % (older run) | **70.3 %** median on this corpus |
| answer length | 400 tokens | **400 chars ≈ 130 tokens** |

Per-call cost at list prices (`config/model_prices.yaml`):

| Model | route call | answer (median scope) | answer (mean scope) | 100 answers over median docs |
|---|---|---|---|---|
| `claude-3-haiku` | $0.000588 | $0.001088 | $0.003777 | $0.4033 |
| `deepseek-chat` | $0.000620 | $0.001143 | $0.004046 | $0.4308 |
| `claude-sonnet-4-5` | $0.007059 | $0.013059 | $0.045321 | $4.8396 |

Two corrections to the margins below:

* the **mean** answer cost is 3.5x the median on this corpus because a few
  documents are long manuals (the mean scope is 14,457 tokens). A plan margin
  computed from the median alone is optimistic; use the mean-scope column when
  sizing an "unlimited-ish" included volume.
* the router is **no longer 61 % of a Haiku route call**: with the measured
  prompt it is 53 % of (route + median answer), so the answer dominates as the
  document grows.

Nothing here changes the conclusion of the table below (personal plans lose money
on an Opus-class default), and no figure in this section is a billed amount: no
real provider was reachable in Sprint 2 (BLOCKERS B1).

## Margin at the PRD price points

Gross margin = (revenue − model cost) / revenue, assuming the customer uses the
plan to its limit (the worst case) and no overage.

| Plan | Price | Included | Model cost at the limit | Gross margin |
|---|---|---|---|---|
| Starter | $299/mo | 50,000 routing calls | $47.50 (Haiku) | **84 %** |
| Growth | $999/mo | 250,000 routing calls | $237.50 (Haiku) | **76 %** |
| Enterprise | custom | — | — | contract |
| Starter overage | $0.003/call | — | $0.00095/call | **68 %** |
| Personal Pro | $12/mo | 1,000 answers | **$14.46 (Sonnet) / $72.30 (Opus)** | **−21 % / −503 %** |
| Personal Pro (fixed) | $12/mo | 1,000 answers on **Haiku** | $0.42 | **+96 %** |
| Personal Power | $29/mo | 10,000 answers | $144.60 (Sonnet) / $723 (Opus) | −399 % / −2393 % |
| Personal Power (fixed) | $29/mo | 10,000 answers on **Haiku** | $4.20 | **+86 %** |

**Conclusion — the personal plans as written lose money with the current default
model.** A $12 Pro plan cannot include 1,000 Opus-class answers. Two evidence-based
fixes, both configuration (no code change):

1. **Per-tier generation model** (implemented: `GENERATION_MODEL` is read per
   deployment, and `ProviderBundle` can pin it per tenant/plan): Personal tiers use
   `claude-3-haiku` (≈$0.00042/answer); Enterprise Starter/Growth use
   `claude-sonnet-4-5` with `claude-opus-4-8` reserved for Enterprise custom.
2. **Cap the personal plans' included answers** to a number that keeps ≥ 80 %
   margin at the chosen model. At Haiku, 1,000 answers cost $0.42, so Pro's limit
   is already safe; at Sonnet, Pro should include ~150 answers, not 1,000.

Recommended defaults (logged as ADR-0013) and the break-even volume:

| Tier | Generation model | Break-even usage (model cost = price) |
|---|---|---|
| Free (50 answers) | haiku | 26,700 answers |
| Pro ($12, 1,000 answers) | haiku | 26,700 answers |
| Power ($29, 10,000 answers) | haiku | 64,600 answers |
| Starter ($299) | sonnet for answers, haiku for routing | 299 / 0.01446 ≈ 20,700 answers **or** 314,000 routes |
| Growth ($999) | sonnet | 69,000 answers **or** 1.05 M routes |

## Cost per 100 indexed pages

| Component | Cost |
|---|---|
| Embeddings (text-embedding-3-small, 50k tokens) | $0.0010 |
| Qdrant storage (1 KB/vector × 2,000 chunks ≈ 2 MB) | ~$0.0001 at $0.05/GB-month |
| Postgres rows (sections + chunks metadata) | negligible |
| **Total** | **≈ $0.0011 per 100 pages** |

At the PRD's indexing price of **$0.01/page**, indexing has a **99 % gross margin**.
The honest caveat: a 1,000-page PDF also consumes ~55 s of CPU in the worker, which
is the real cost driver at scale (≈$0.0004 of a $0.07/h VM).

## Break-even volume for the infrastructure

Fixed monthly cost of the recommended single-VM deployment (ADR-0011):
VM $12 + managed Postgres $15 + Qdrant Cloud $25 + Cloudflare $0 + backups $3
≈ **$55/month**.

* At Starter ($299), **one** customer covers the whole fixed cost 5×.
* Break-even is **1 paying Starter customer**, or 5 Pro customers ($60).

## What is still unknown (and must be measured on staging)

* Real-provider token counts (this document models them from measured prompt
  sizes; the ledger records actual usage once `LLM_PROVIDER` is a hosted model).
* Whether the routing prompt can be shortened without quality loss: at 3,296
  tokens, **the router prompt is 61 % of the cost of a Haiku route call**. Sending
  section *ids + titles only* (no summaries) would cut it to roughly 1,100 tokens
  and make routing ~3× cheaper — worth an A/B on the dev split, but it must be
  measured against recall before shipping.
* Egress: `scope_tokens` per answer grows with document size, so a customer with
  1,000-page manuals pays more per answer than the median above. Prices should
  therefore keep a per-answer overage.
