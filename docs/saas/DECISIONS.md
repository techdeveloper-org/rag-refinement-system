# Architecture Decision Records — SaaS productization

Format:

```
ARCHITECTURE DECISION: {component}
Chosen: {choice}
Why: {2-3 concrete technical reasons}
Alternatives Considered: {Alt A - rejected because ...}
Evidence: {link}
Date / Status
```

---

## ADR-0001 — Long-job execution model (async ingestion)

ARCHITECTURE DECISION: ingestion job queue
Chosen: Postgres-backed queue (`SELECT ... FOR UPDATE SKIP LOCKED`) in a dedicated
worker process (`python -m backend.worker`).
Why: Postgres is already a hard dependency and the transactional outbox for
erasure already uses the same pattern; `SKIP LOCKED` gives at-least-once delivery
with row-level locking and no new infrastructure; a job row commits atomically
with the quota debit, so a crash cannot double-charge.
Alternatives Considered: Celery/Redis — rejected (a second stateful system to
operate, and Redis is only needed for rate limiting); SQS/Cloud Tasks — rejected
(vendor lock-in and a cloud account that does not exist yet).
Evidence: `backend/app/jobs/queue.py`, `tests/saas/test_jobs.py`
Date: 2026-02-11 / Accepted

## ADR-0002 — Rate limiting backend

ARCHITECTURE DECISION: per-tenant/per-plan rate limiting
Chosen: Redis sliding-window (sorted set of request timestamps) behind the existing
`RateLimiter` interface; automatic in-memory fallback when `REDIS_URL` is unset.
Why: the current limiter is per-process memory and silently multiplies the limit by
the replica count; a sorted-set sliding window is atomic (Lua-free, single
pipeline) and needs no extra service beyond Redis which we add for caching anyway;
the fallback keeps `pytest` and `make e2e-local` dependency-free.
Alternatives Considered: token bucket in Redis — equivalent precision, more state
to seed/refill; API-gateway limiting — rejected (not portable across the VM and
k8s deployment targets).
Evidence: `backend/app/security/rate_limit.py`, `tests/saas/test_rate_limit_redis.py`
Date: 2026-02-11 / Accepted

## ADR-0003 — Payment provider

ARCHITECTURE DECISION: billing provider
Chosen: `BillingProvider` interface with Stripe (default, global cards, Checkout +
Customer Portal + webhooks) and Razorpay (India: UPI/cards, INR) implementations,
selected by `BILLING_PROVIDER`.
Why: Stripe has the best metered-billing and webhook tooling (subscription items,
proration, event ids for idempotency) and is the fastest path to a working global
checkout; Razorpay is required for Indian UPI/card customers and INR invoicing with
GST; one interface keeps the state machine testable against a fake provider.
Alternatives Considered: Paddle / Lemon Squeezy (merchant of record, handles
global VAT) — noted as a future option, rejected now because the product is
India-first and MoR adds a second KYC and margin loss; raw Razorpay-only —
rejected (weaker metered-billing primitives).
Evidence: `backend/app/billing/*.py`, `docs/saas/evidence/04_billing/`
Date: 2026-02-11 / Accepted

## ADR-0004 — Real provider credentials are absent in this build environment

ARCHITECTURE DECISION: how to handle missing provider keys
Chosen: build every real-provider path behind an env var, verify with contract
tests against recorded responses, and label every number produced with the offline
deterministic providers as `provider=offline` in the report itself.
Why: fabricating real-provider numbers would violate the non-negotiable rules; the
quality gates are defined on real providers, so the honest move is to ship the
harness plus the "cannot verify here" statement in `HANDOFF.md`; the offline path
still exercises the full pipeline (TOC → route → retrieve → answer) and is
deterministic in CI.
Alternatives Considered: calling a free/unofficial proxy — rejected (unreliable,
possibly against terms); committing a key — forbidden.
Evidence: `docs/saas/evidence/00_baseline/QUALITY_BASELINE.md`
Date: 2026-02-11 / Accepted

## ADR-0005 — Router/generation/embedding provider abstraction

ARCHITECTURE DECISION: model provider layer
Chosen: keep the existing `router/`, `ingestion/embedder.py` and generation
adapters, add an OpenAI-compatible chat adapter
(`OPENAI_COMPAT_BASE_URL` / `OPENAI_COMPAT_API_KEY` / `*_MODEL`) that also serves
DeepSeek, vLLM, Ollama and OpenRouter; provider selection stays env-driven.
Why: OpenAI's chat-completions wire format is the de-facto interoperability
standard, so one adapter covers many vendors with no new dependency (the `openai`
SDK is already installed); it lets an enterprise tenant point at a self-hosted
endpoint (no third-party data transfer); keeps Anthropic/OpenAI behaviour
untouched, so existing tests and traces stay valid.
Alternatives Considered: a LiteLLM dependency — rejected (large dependency, its own
release cadence, and it hides the retry/timeout policy we must control); one
adapter per vendor — rejected (O(n) maintenance for the same wire format).
Evidence: `backend/app/providers/registry.py`, `docs/saas/evidence/02_providers/`
Date: 2026-02-11 / Accepted

## ADR-0006 — Tenancy model

ARCHITECTURE DECISION: multi-tenancy isolation
Chosen: shared schema with a mandatory `tenant_id` column on every domain table,
enforced by repository-layer filters plus a `tenant_id` scoping test per endpoint.
Why: the codebase already threads `tenant_id` through stores and the document
store; row-level security in Postgres would need a per-request `SET LOCAL` on every
pooled connection and break the SQLite dev path; the SaaS plans are small enough
that physical isolation buys nothing today.
Alternatives Considered: schema-per-tenant — rejected (migration fan-out, connection
pool pressure); database-per-tenant — rejected (ops cost for the $12 plan).
Evidence: `migrations/010_tenancy.sql`, `tests/saas/test_tenant_isolation.py`
Date: 2026-02-11 / Accepted

## ADR-0007 — Password hashing and session tokens

ARCHITECTURE DECISION: identity
Chosen: Argon2id (`argon2-cffi`) for passwords; short-lived HS256 JWT access token
(15 min) + opaque rotating refresh token stored hashed with a family id for reuse
detection; per-account lockout after 5 failed logins in 15 minutes.
Why: Argon2id is the OWASP first choice and limits GPU cracking; rotating refresh
tokens with family revocation make token theft detectable rather than silently
persistent; JWT access tokens keep `/v1/route` stateless (no DB round-trip per
call) which the latency gate needs.
Alternatives Considered: bcrypt — fine but weaker against GPU with 72-byte limit;
server-side sessions for access tokens — rejected (adds a DB/Redis read to every
routed call).
Evidence: `backend/app/security/identity.py`, `tests/saas/test_auth.py`
Date: 2026-02-11 / Accepted

## ADR-0008 — Google OAuth left out of scope

ARCHITECTURE DECISION: social login
Chosen: email+password only for v1; OAuth2 (Google) interface sketched, not built.
Why: an OAuth client needs a verified domain, a consent screen review and a
redirect URI per environment — all human/corporate steps we cannot complete here,
and it is >1 day of work including account-linking edge cases.
Alternatives Considered: magic-link email only — rejected (deliverability depends on
SPF/DKIM setup that is a HANDOFF item, and it is harder to test offline).
Evidence: `docs/saas/HANDOFF.md` item 9
Date: 2026-02-11 / Accepted

## ADR-0009 — Quota + usage ledger semantics

ARCHITECTURE DECISION: metering
Chosen: append-only `usage_events` (one row per billable action, unique on
`(tenant_id, idempotency_key)`) written in the same transaction as the action;
`usage_rollups` are derived daily; overage is allowed where the plan sets a price,
otherwise the request is refused with `429 QUOTA_EXCEEDED`.
Why: a unique idempotency key makes retries free of double counting (an HTTP retry
with the same `Idempotency-Key` or request id cannot bill twice); deriving rollups
instead of incrementing counters means the ledger is the single source of truth and
is always reconcilable; charging inside the same transaction prevents the classic
"action succeeded, meter lost" gap.
Alternatives Considered: Redis counters — rejected (lossy on restart, hard to
reconcile, no audit trail); event-sourcing from logs — rejected (logs are sampled
and not transactional).
Evidence: `migrations/010_tenancy.sql`, `backend/app/metering/ledger.py`
Date: 2026-02-11 / Accepted

## ADR-0010 — Benchmark corpus and split discipline

ARCHITECTURE DECISION: evaluation data
Chosen: a manifest-driven corpus (`e2e/corpus/manifest.json`) of public-domain /
open-licence documents with URL, licence, SHA-256, page count, domain, language and
difficulty tags; a frozen held-out split assigned **by document** (hash of the
document id) before any tuning.
Why: tuning on the evaluation set is the single easiest way to lie to yourself;
splitting by document (never by question) prevents a document's phrasing from
leaking between splits; SHA-256 pinning makes a number reproducible months later
even if the upstream file changes; recording the licence keeps redistribution legal.
Alternatives Considered: reuse `e2e/prodtest/corpus` — rejected (no licences, no
hashes, arXiv-only, and already used for tuning); LLM-generated synthetic documents
— rejected (not the "real documents from the public web" the mission requires).
Evidence: `e2e/corpus/manifest.json`, `benchmark/split.py`
Date: 2026-02-11 / Accepted

## ADR-0011 — Deployment target

ARCHITECTURE DECISION: staging target
Chosen: one managed VM (Hetzner/DO class) running Docker Compose with a managed
Postgres, self-hosted Qdrant with snapshots, Redis, Caddy for TLS, Cloudflare DNS;
k8s manifests kept for later. Terraform for the VM + DNS + firewall + backups.
Why: a solo operator can debug Compose; the cost is one VM instead of a control
plane; the existing `deploy/docker-compose.prod.yml` already encodes the topology,
so this is a small delta; India-region availability exists on the recommended
providers.
Alternatives Considered: managed Kubernetes — rejected (control-plane cost and
operational surface for a first launch); ECS/Fargate — rejected (vendor-specific
IaC we cannot test here).
Evidence: `deploy/terraform/`, `docs/saas/evidence/07_deploy/`
Date: 2026-02-11 / Accepted

## ADR-0012 — Provider data-handling posture

ARCHITECTURE DECISION: which providers may see tenant document text
Chosen: per-tenant `organizations.data_policy` with two values, `standard` and
`no_third_party`; the `enterprise` plan defaults to `no_third_party`, which must be
served by a self-hosted OpenAI-compatible endpoint (`OPENAI_COMPAT_BASE_URL`
pointing at vLLM/Ollama) or `LLM_PROVIDER=offline`. DeepSeek's hosted API is
supported but documented as **China-hosted**: it is opt-in, never the default, and
listed in the sub-processor table.
Why: an EU/India enterprise buyer cannot sign a DPA that silently ships their
contracts to an undisclosed jurisdiction; making the policy a per-tenant column
means the choice is auditable rather than a deployment-wide accident; the
abstraction already exists (ADR-0005), so enforcement is a lookup, not a rewrite.
Alternatives Considered: one global provider — rejected (kills the enterprise sale);
per-request provider override by the caller — rejected (a customer could route their
own text to a provider their DPA excludes).
Evidence: `backend/app/providers/registry.py`, `docs/saas/evidence/06_security/SUB_PROCESSORS.md`
Date: 2026-02-11 / Accepted

## ADR-0013 — Default generation model per tier

ARCHITECTURE DECISION: which model answers questions on each plan
Chosen: `claude-3-haiku` for the personal tiers and the free plan,
`claude-sonnet-4-5` for Enterprise Starter/Growth, `claude-opus-4-8` only for
Enterprise custom contracts. Routing is `claude-3-haiku` everywhere.
Why: `docs/saas/UNIT_ECONOMICS.md` shows the previous default (`claude-opus-4-8`)
makes the $12 Pro plan lose $60/month at its own included volume (−503 % margin),
while Haiku at the same volume yields +96 %; the visible quality difference is
bounded for *extractive, cited* answers because the generator is constrained to the
retrieved passages; routing quality is unaffected (it is a separate call).
Alternatives Considered: keep Opus and cut the personal limits to ~30 answers —
rejected (unusable product); pin one model for everyone — rejected (either
unprofitable or needlessly lossy for enterprise).
Evidence: `docs/saas/UNIT_ECONOMICS.md` (measured prompt sizes × `config/model_prices.yaml`)
Date: 2026-02-11 / Accepted

## ADR-0014 — APP_ENV=production rejects an empty CORS allow-list

ARCHITECTURE DECISION: is an empty `CORS_ALLOWED_ORIGINS` a safe default?
Chosen: no. `APP_ENV=production` now refuses to start when the list is empty or
contains only blank strings, in addition to the existing rejection of `*`.
Why: the guard already treated `*` as unsafe, but an empty list is the same class
of accident from the other side - a production manifest that forgot the variable
starts a same-origin-only API that no browser client can call, and the failure is
discovered by users rather than at boot. Requiring an explicit list makes the
deployment state its origins. Development and tests keep the wildcard and the
empty list, so nothing in the offline suite or local stack changes.
Alternatives Considered: warn instead of refusing - rejected (a warning in a
container log is exactly what nobody reads); default to `*` when empty - rejected
(re-opens the wildcard hole the guard exists to close).
Evidence: `backend/app/settings.py::enforce_production_posture`,
`tests/test_production_posture.py`, `docs/saas/evidence/sprint2/02_cors/`
Date: 2026-02-12 / Accepted

## ADR-0015 — The benchmark's TOC digest is production's digest, even when the metric does not move

ARCHITECTURE DECISION: should a harness change with no measurable quality effect be kept?
Chosen: yes, when the change removes a *measurement* error rather than claiming a quality
gain. `benchmark/stages._section_dicts` now uses
`ingestion.pipeline._build_section_rows`'s summary (extractive snippet + tf-idf keyword
tail) instead of its own leading-text summary.
Why: a benchmark that scores a representation the product never builds produces numbers
that describe no shipped system. Measured on the dev split (n=249, paired): recall@3
+0.000, recall@1 -0.004, correctness +0.012 (p=0.55), fallback unchanged - no gate moves,
so nothing is being "passed" by keeping it. `tests/test_benchmark_digest_fidelity.py`
pins the two digests together so they cannot drift again.
Alternatives Considered: revert for rule literalism - acceptable and free (`git revert`),
but leaves a knowingly wrong measurement in CI; change the product digest instead -
rejected (production's digest is the documented ADR-6 routing signal and works).
Evidence: `docs/saas/evidence/sprint2/07_fixes/02_router_digest_fidelity/`
Date: 2026-02-12 / Accepted

## ADR-0016 — The benchmark answers with the provider's real generator (B3)

ARCHITECTURE DECISION: should the benchmark's answer stage follow `LLM_PROVIDER`?
Chosen: yes. `benchmark/stages.py::build_answer_generator` returns
`ExtractiveGenerationLLM` (with the production answerability threshold) only for
`offline|deterministic|local`; every other provider goes through
`backend.app.providers.registry.build_generation` — the same factory `POST /v1/answer`
uses. Hosted abstentions are detected separately (`HOSTED_REFUSAL_MARKERS`), because the
extractive marker list cannot match "the context does not contain the answer", which
would have reported a hosted run's refusals as answers.
Why: with the old code a "real provider" run measured a real router against an offline
reader, so `answer_correctness` / `refusal_rate` could never be measured against a
hosted model (BLOCKERS B3). A number that describes a product nobody ships is worse than
no number.
Consequence: the report's provider triple now names `answer_generator`,
`router_model` and `generation_model`, so an offline number and a real-model number can
never be confused. No gate changed.
Alternatives Considered: keep the reader and label it — rejected, it was already
labelled and still produced a gate that could not pass; build a second benchmark-only
generator — rejected, that measures a third code path instead of the product.
Evidence: `tests/test_benchmark_provider_generation.py`,
`docs/saas/evidence/sprint3/01_measurement_gaps/README.md`
Date: 2026-02-13 / Accepted

## ADR-0017 — Faithfulness is a gate; the model judge only runs on a real provider

ARCHITECTURE DECISION: how should "every claim is supported by the cited section" be
measured, and with what denominator?
Chosen: two levels. (1) A deterministic string-overlap check always runs: an answer is
split into claims; a claim is supported when the section it cites contains its content
tokens and **all** of its numbers (a wrong figure fails even when the words match). (2) A
model judge (one call per claim, verdict `SUPPORTED`/`UNSUPPORTED`) runs only when
`LLM_PROVIDER` is not offline and `FAITHFULNESS_JUDGE != 0`. Reported as
`faithfulness` (supported claims / claims, refusals excluded) and `citation_precision`
(citations naming a routed section that supports their claim / all citations), both
with 95 % Wilson CIs. `faithfulness` joins `GATES` at 0.90 — the value the GO/NO-GO rule
already required. A run with no claims reports "not measured"/N/A, never a pass.
Why: the Sprint-2 gate "faithfulness NOT MEASURED" made the product's central promise
(the one the sales kit repeats) untested. An offline judge was rejected outright: it
would be the same string check with a second label, and reporting it as a judged score
is exactly the offline-as-real substitution this sprint exists to stop.
Alternatives Considered: judge everything always — rejected (per-claim cost on every
offline run, and an offline judge is not a judge); measure citations only — rejected,
a citation can be correctly formatted and still wrong; reuse a RAGAS-style scalar —
rejected, it hides the claim-level failures the taxonomy needs.
Evidence: `benchmark/faithfulness.py`, `benchmark/judge.py`,
`tests/test_benchmark_faithfulness*.py`, `tests/test_benchmark_judge.py`
Date: 2026-02-13 / Accepted

## ADR-0018 — The 19 `tests/saas` secret findings are false positives; acknowledge them in the baseline

ARCHITECTURE DECISION: how should the pre-existing red `security` job be resolved
(BLOCKERS B2)?
Chosen: audit all 19 findings line by line, record the verdict for each in
`docs/saas/evidence/sprint3/01c_secrets_audit/AUDIT.md`, and acknowledge them in
`.secrets.baseline` (38 → 57 entries; nothing dropped). All 19 are test fixtures:
dummy JWT secret/salt constants, password-policy and negative-login literals, literal
`*_dummy` billing keys, one `http://user:pass@example.com/hook` URL, `api_key="test-key"`.
None is a live credential; nothing was removed and no source line was silenced with a
suppress comment (a suppress comment would also hide future hits on that line).
Why: the baseline is the mechanism this repo already uses for acknowledged
false positives, and CI compares against it — so this is the only change that makes the
gate green *without* hiding a future finding. Inline `# pragma: allowlist secret` was
rejected for the same reason a suppression is wrong: it is invisible to the audit trail
whereas a baseline entry carries type, line and hash.
Also fixed so the job is green end to end (not just the secrets step):
`bandit` was already failing on `main` with three pre-existing `scripts/` findings, plus
one new one of mine in `benchmark/judge.py` (restructured). The three are annotated
`# nosec B311/B310` with the justification already present as `# noqa: S311 - not crypto`.
Bandit now exits 0.
Alternatives Considered: delete the test literals — rejected, they are the fixtures the
tests need; exclude `tests/` from the scan — rejected, that is a gate change and hides
real leaks in tests forever.
Evidence: `docs/saas/evidence/sprint3/01c_secrets_audit/`
Date: 2026-02-13 / Accepted

## ADR-0019 — The measurement provider is chosen by availability; the gate is unchanged

ARCHITECTURE DECISION: which provider produces the Sprint-3 real-model numbers?
Chosen: whatever key the owner can supply, wired through `OPENAI_COMPAT_*` in a
gitignored env file (`scripts/run_with_env.py`). The first attempt used **Groq**
(a `gsk_` key — not xAI) with router `openai/gpt-oss-20b`, generation
`openai/gpt-oss-120b`, judge `qwen/qwen3.8-27b`. That run was blocked by the free tier's
8,000-token-per-minute request ceiling (BLOCKERS B5), so the provider will be switched to
whichever option the owner enables (Groq Dev Tier, DeepSeek, or paid xAI). Every report
prints the per-role triple, so a reader always knows which model produced a number.
Why: the sprint brief names DeepSeek as a preference, not a requirement; the binding
constraint is a credential, and a gate number from a real hosted model on any of these
endpoints is more useful than no number. Thresholds and gates are untouched.
Alternatives Considered: wait for a DeepSeek key and produce nothing — rejected; run
local Ollama — rejected on measured hardware (Intel Arc iGPU, 15 GB RAM: ~2-3 tok/s for a
20B model, i.e. days for one split).
Evidence: `docs/saas/evidence/sprint3/02_real_baseline_dev/`
Date: 2026-02-13 / Accepted

## ADR-0020 — Answer correctness is scored with stemming, and a paraphrase is not a wrong answer

ARCHITECTURE DECISION: how should `answer_correctness` be measured for a hosted model?
Chosen: the expected-keyword check compares **stems as whole tokens**
(`benchmark.stages.stem`), so "the models were *trained*" satisfies the keyword
"training", and "rain" no longer matches inside "training" (it used to, as a substring).
The 0.70 coverage threshold and the 0.80 gate are unchanged. Applied identically to every
provider, so offline and hosted runs are comparable.
Why: the pilot scored a substantively correct answer as wrong (`keyword_coverage=0.29`)
because the rule was written for the offline extractive answerer, which quotes the
document verbatim. Reporting that as an answer-quality failure would have produced a
false NO-GO — the exact error class this sprint exists to remove.
Alternatives Considered: a model judge for correctness — deferred (it doubles spend and
needs its own agreement study against the keyword rule); lowering the threshold —
rejected, that is a gate change.
Evidence: `tests/test_benchmark_measurement_fixes.py`,
`docs/saas/evidence/sprint3/02_real_baseline_dev/dev_pilot_real/`
Date: 2026-02-13 / Accepted

## ADR-0021 — A citation to a section the router never sent is counted separately

ARCHITECTURE DECISION: how should a hosted answer that cites a section outside the routed
scope be scored?
Chosen: `citations_unrouted` counts those citations separately from "uncited" claims, and
the report lists the count. Such a claim is scored against the union of the routed context
(so it still has to be supported somewhere), and it cannot contribute to citation
precision.
Why: the pilot showed the model citing "Hardware and Schedule" while the router had sent
three other sections — the answer looked grounded and cited, but the citation pointed at
text the model never received. Folding that into "uncited" hid a distinct failure mode; a
memory-citing model is worse than one that does not cite.
Alternatives Considered: count it as a citation error in citation precision — rejected,
that would conflate "cited the wrong routed section" with "cited a section that was never
sent"; fail the whole answer — rejected, the claim itself may still be supported.
Evidence: `tests/test_benchmark_measurement_fixes.py`,
`docs/saas/evidence/sprint3/02_real_baseline_dev/dev_pilot_real/`
Date: 2026-02-13 / Accepted

## ADR-0022 — A TOC too large for the router's context is routed hierarchically, never truncated or dropped

ARCHITECTURE DECISION: what should routing do when a document's Table of Contents does not
fit the router's prompt budget (B6: `book-postgresql16`, 3,948 sections, 427,641 tokens)?
Chosen: route over the chapter hierarchy (`router/hierarchy.py`). If the whole-TOC prompt is
over `ROUTER_PROMPT_TOKEN_BUDGET` (default 12,000 tokens), the router first scores the
top-level chapters, keeps the best three, then scores *only their* children, recursing until
the surviving subtree fits; a level that is still too large is split into contiguous
page blocks with a keyword+title label. The final call always uses real TOC section ids, and
every prompt is measured before it is sent — an over-budget prompt raises instead of being
sent, and no title or page range is ever cut.
Why: the alternatives were "reject the document" (unacceptable for manuals, codes and
statutes, which are the documents this product is for) and "truncate the TOC" (a silent
quality cliff: the answer would look routed but be unreachable). The hierarchy costs more
calls only for documents that need it — a TOC that fits keeps the shipped single call, so
the measured dev split is unchanged for 83 of 90 documents.
Alternatives Considered: a semantic/embedding index over section titles — deferred, it needs
embeddings the benchmark does not run; a map-reduce over fixed page chunks — rejected, it
loses the chapter structure the router is scored on; raising the budget — rejected, the limit
is the model's context, not ours.
Evidence: `router/tests/test_hierarchy.py`, `docs/saas/evidence/sprint4/01_hierarchy/`
Date: 2026-02-14 / Accepted

## ADR-0023 — The faithfulness judge samples answers, and the sample size is printed

ARCHITECTURE DECISION: the judge costs one model call per claim, so a full dev pass would be
thousands of calls. How should it be bounded?
Chosen: `FAITHFULNESS_JUDGE_SAMPLE` (default 1.0) selects a fraction of *answers* by a
SHA-256 of the case id — reproducible, order-independent, and reported in the run summary
(`answers judged: N of M`). A run that judges a sample never reports the number as if every
answer had been judged.
Why: the pinned budget is USD 10 and the only working credentials are free tiers with a daily
request cap. Sampling at the answer level keeps the estimator unbiased and its denominator
known; a prefix ("first 30% of cases") would correlate with document order and domain.
Alternatives Considered: judging only the failing cases — rejected, that biases faithfulness
downwards; dropping the judge — rejected, faithfulness is a gate (ADR-0017).
Evidence: `benchmark/judge.py`, `tests/test_judge_sampling.py`
Date: 2026-02-14 / Accepted

## ADR-0024 — The clause-level TOC split ships behind a switch that defaults to OFF

ARCHITECTURE DECISION: `TOC_SPLIT_COARSE_CLAUSES` (split a coarse chapter entry at the
numbered clauses printed inside it) — on or off by default?
Chosen: **off by default**, with the implementation, the tests and the switch shipped.
Why: the paired offline dev measurement is flat-to-negative (recall@3 0.751 → 0.748,
2 regressions / 0 improvements, McNemar p = 0.48; only 5 of 90 documents changed TOC).
Rule 2 says keep a change only when it improves dev with statistical support, and the
offline router is a poor instrument for this hypothesis: it scores by term overlap, so
finer sections mostly add near-duplicate distractors, while the failure it targets (A2,
wrong section) is a *semantic* mistake a real model makes. So the change is not disabled
because it is bad — it is disabled because the only measurement we could afford does not
support it, and shipping an unmeasured granularity change would move every citation in
the product without evidence.
Alternatives Considered: ship it on and let the held-out run decide — rejected, the
held-out split is measured once and must describe shipped behaviour, not an experiment;
delete it — rejected, it is the only code that addresses A2's structural cause and the
real-model measurement is a single re-run away.
Evidence: `ingestion/tests/test_toc_split.py`,
`docs/saas/evidence/sprint4/04a_toc_split/REPORT.md`
Date: 2026-02-14 / Accepted

---

## ADR-0025 — A correlated benchmark case is journaled, and a pass that cannot finish refuses to start

ARCHITECTURE DECISION: real-model benchmark execution
Chosen: every finished case is appended to `<out>/cases.jsonl` and fsynced *before* the
next request; `--resume <out>` restores those cases from disk instead of re-requesting
them; the run computes its minimum request count up front and refuses to start when
`--max-requests` is lower than that count.
Why: quota, not code, is what ended Sprint 4 — four dev passes died on a 500-request/day
free tier and each one discarded the cases it had already paid for, which is why the
sprint produced a NO-GO instead of a measurement. A case is a non-replayable asset:
resuming it costs nothing, recomputing it costs a request that the next attempt needs.
The guard is the other half of the same rule: a pass whose request count exceeds the
endpoint's daily cap cannot finish, so starting it converts quota into no evidence.
Alternatives Considered: write results only at the end — rejected, it is the failure that
already happened four times; retry the whole run on a fresh day — rejected after the
first two attempts, because it cannot survive a mid-run cap either; store partial state in
SQLite — rejected as a new dependency for one file of append-only JSON; size the pass only
in documentation — rejected, prose does not stop a command, an exit code does.
Evidence: `benchmark/journal.py`, `tests/test_benchmark_resume.py`,
`scripts/pass_budget.py`, `tests/test_pass_budget.py`,
`docs/saas/evidence/sprint5/00_preflight/pass_budget.txt`
Date: 2026-12-14 / Accepted

## ADR-0026 — Sprint 5 stops at Step 0: the env key is still on a free tier

ARCHITECTURE DECISION: sprint scope
Chosen: do not start a real-model dev pass this sprint; write `BLOCKED: no key with enough
quota`, keep the two code changes that make the next attempt survivable (ADR-0025), and
leave Steps 2–8 unrun.
Why: `pass_budget.txt` measures 794 router + 729 generation requests against a measured
cap of 500/day/model on both Gemini keys; the Groq key has 1,000 requests/day but 8,000
tokens/minute, and the pass needs 2.15 M + 5.05 M input tokens (≥ 15 h of pacing). Rule 7
says never start a pass that cannot finish, and a partial pass is not a baseline. The
owner's expectation that a paid key would be present is the plan's assumption, not a
measurement; the files contain the same free-tier keys as Sprint 4.
Alternatives Considered: run a reduced pass (e.g. 200 cases) and label it — rejected, it
would be a second pilot with a ±0.07 CI and could not decide any gate, which is exactly
what wasted quota in Sprints 3 and 4; pool roles across sibling Gemini ids — rejected,
their combined cap (~1,020/day over three ids, two of them already exhausted) is still
below the router count, and a pooled-model triple is a different product; run the pass
across days on Groq — rejected for now: 15 h/pass × ~6 passes is not a sprint, and an
unknown daily token cap could end it mid-way (it is the plan we hand the owner instead).
Evidence: `docs/saas/evidence/sprint5/00_preflight/REPORT.md`,
`docs/saas/evidence/sprint5/00_preflight/endpoint_limits.txt`,
`docs/saas/evidence/sprint5/00_preflight/pass_budget.txt`,
`docs/saas/evidence/sprint5/COST_LOG.md`
Date: 2026-12-14 / Accepted
