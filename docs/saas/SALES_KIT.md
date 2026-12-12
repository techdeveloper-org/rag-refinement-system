# Sales kit

Internal, for the first 20 conversations. Every claim here traces to a file in this
repository; if you cannot point at the file, do not say it.

## 1. The one-sentence pitch

"Your team asks a 400-page manual a question and gets the exact clause with the page
number — because we find the right section first instead of stuffing the whole document
into a model."

## 2. The problem, in the buyer's words

* "Our support agents search a PDF by Ctrl-F and paste the wrong clause."
* "We tried a chatbot on our manuals; it made up a warranty condition and we had to
  retract it."
* "The LLM bill for whole-document Q&A at our volume is more than the product is worth."

All three are the same root cause: whole-document retrieval sends the wrong text and pays
for it. Routing first fixes the relevance and the cost at the same time.

## 3. Proof (use the numbers, cite the page)

| Claim | Evidence |
|---|---|
| Median 83.8% fewer tokens per answer | `docs/saas/evidence/01_quality/benchmark-2026-02-11/report.md` |
| recall@3 0.198 → 0.678 by fusing router with section evidence | same report, paired McNemar p < 0.0001 |
| Routing p50 35 ms, p95 145 ms | same report |
| Structured abstention instead of hallucination | `router/extractive.py` (coverage gate), refusal rate 0.783 on unanswerable questions |
| Every answer cites a page | `/v1/answer` response `citations[]` |
| Per-plan limits, metered | `docs/saas/UNIT_ECONOMICS.md`, `migrations/010` |
| Data can stay in the customer's network | `organizations.data_policy = no_third_party`, ADR-0012 |

**Say this before they ask:** "The retrieval numbers are ours and reproducible; the
answer-quality numbers with a hosted model are not measured yet — we are running that now.
If a hosted model's answer quality on your corpus is a blocker, we will pilot it with you
and report the number whether it is good or bad."

## 4. Discovery questions

1. How many pages is the largest document your team searches today, and how often per
   person per day?
2. When someone gets an answer wrong from these documents, what does it cost?
3. Which model providers are allowed to see this text? (Regulated → `no_third_party`.)
4. Do you need a UI, or an API for your own product?
5. Who signs, and what is the security review process (SOC 2 / ISO / DPA / residency)?

## 5. Objection handling

| Objection | Answer |
|---|---|
| "We already use a vector RAG." | Chunk retrieval has no notion of document structure, so it returns plausible paragraphs from the wrong section and cannot abstain. Ask for ten failed answers from their current bot; routing fixes the class of failures that come from the wrong section. |
| "Why not just use a bigger context window?" | Cost and attention both scale with length. Our median answer sends 2.8k tokens instead of 17.3k (`UNIT_ECONOMICS.md`), and a citation to page 142 is more useful than a citation to "somewhere in 17k tokens". |
| "Can you prove answer accuracy?" | Not yet with a hosted model — that gate is open and listed in `FINAL_REPORT.md`. We will run it on your corpus during a pilot and share the number. |
| "Is our data safe?" | Tenant id is enforced in the data layer on every query; audit log on security events; region-selectable storage; self-hosted inference option. The DPA draft is in `docs/legal/DPA.md`. |
| "Your company is new." | True. Mitigations: data export and deletion via API, no lock-in (your vectors are reproducible from your documents), and an escrow/exit clause we will negotiate for annual contracts. |
| "Price is high vs. a $20 chat subscription." | That is a personal tool. This is a metered API with per-tenant isolation, audit logs, a DPA and support; the Starter plan is one support agent's daily waste. |

## 6. Motion

1. **Self-serve start** — sign up on the free plan, upload one real document, ask five
   questions. Ten minutes, no call.
2. **Pilot** (2 weeks, $0) — up to 3 documents from their corpus, a written report with
   recall@3, abstention behaviour and token reduction on *their* documents.
3. **Paid** — Starter or Growth, annual with a 2-month discount if they want the discount.
4. **Expansion** — seats for the web app, a collection per product line, and the
   `no_third_party` enterprise tier when security review demands it.

## 7. Email templates

**Cold, 90 words.**

> Subject: the clause is on page 142
>
> Hi [Name] — if your team searches a long manual or policy PDF, the failure is usually
> the right answer from the wrong section. We route a question to the specific sections
> before any model call, so the answer comes back with a page number, and it says "not
> found" instead of guessing.
>
> Measured on public documents: 83.8% fewer tokens per answer, routing in 35 ms. Free plan
> is 50 answers, no card: [link].
>
> Worth ten minutes on your worst document?

**Follow-up after a pilot, 60 words.**

> Hi [Name] — the pilot report is attached: recall@3 [x] on your [n] documents, [y]% fewer
> tokens per answer, and the two cases where it correctly abstained. The one weakness is
> [honest weakness].
>
> If that is enough to move, Starter is $299/month for 50,000 routing calls; I can have
> your keys and the collection set up today.

## 8. What we do not say

* Do not claim SOC 2, ISO 27001, HIPAA or "enterprise-grade security" — none are held.
* Do not quote an accuracy percentage for a hosted model until it is measured.
* Do not promise uptime beyond the SLO table in `docs/saas/RUNBOOK.md`.
* Do not claim "no data leaves your network" except on the `no_third_party` tier.
* Do not name a customer without written permission.

## 9. Demo script (12 minutes)

1. Upload the buyer's own PDF (2 min) — show TOC extraction and section count.
2. Ask a question they know the answer to (2 min) — show the routed sections, then the
   citation with the page number.
3. Ask something the document does **not** answer (2 min) — show the structured
   abstention. This is the differentiator; do not skip it.
4. Show the usage screen and the 429 upgrade prompt (2 min).
5. Show the API call in a terminal (2 min) — the buyer is often an engineer.
6. Close on the pilot, not on the price (2 min).
