# Sub-processor list

Customers need this list for their own DPAs. Keep it accurate: it is a contractual
document once it is published.

| Sub-processor | Purpose | Data seen | Hosting region | Terms |
|---|---|---|---|---|
| Anthropic | Routing LLM (Claude Haiku) and, on enterprise tiers, answer generation | Document TOC digest, section summaries, retrieved passages, user queries | US | Commercial terms + DPA; zero-retention option available on request |
| OpenAI | Embeddings (`text-embedding-3-small`) and, when configured, answer generation | Chunk text for indexing; retrieved passages | US | API terms + DPA |
| DeepSeek (optional, opt-in only) | Routing/generation when `LLM_PROVIDER=openai_compat` points at DeepSeek | Same as Anthropic | **China** | Must be explicitly selected per tenant (`data_policy=standard`); never the default. ADR-0012 |
| Google (Gemini) | Self-study Q&A dataset generation (optional feature) | Section text | US | API terms |
| Stripe | Card payments, subscriptions, invoices | Billing identity, email, tax id | US/EU | DPA + SCCs |
| Razorpay | India payments (UPI/cards, INR) | Billing identity, email, GSTIN | India | DPA |
| Hetzner | Application VM and volumes | All tenant data at rest | EU (hel1/nbg1) | DPA |
| Managed PostgreSQL provider | Structure store | All tenant metadata + section text | Chosen region | DPA |
| Qdrant Cloud (or self-hosted) | Vector store | Chunk vectors + payload (ids, pages, titles) | Chosen region | DPA |
| Cloudflare | DNS, TLS termination, WAF | Request metadata (no document bodies at the edge; proxied) | Global edge | DPA |
| Email provider (to be chosen) | Verification / reset / invoice emails | Email address, token links | Chosen region | DPA |

## Notes for the lawyer

* **No third-party mode.** `organizations.data_policy = 'no_third_party'` is served
  by a self-hosted OpenAI-compatible endpoint or offline providers; in that mode no
  customer text reaches Anthropic/OpenAI/DeepSeek/Google, and only the storage
  sub-processors above apply.
* **China transfer.** DeepSeek is opt-in per tenant and must be disclosed in the DPA
  as a cross-border transfer. Do not enable it for EU customers without SCCs.
* The current code does not send anything to Google unless the Q&A dataset generator
  is enabled (`QA_GENERATOR_PROVIDER`).
