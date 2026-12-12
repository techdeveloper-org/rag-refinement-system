# Reliability evidence (Phase 6.4)

Everything below was produced by a command in this repository. Where a number could
not be produced here, the file says so and the item appears in `HANDOFF.md`.

## Load test — `/v1/route`

Script: `scripts/load_test.py` (standard library + httpx; k6/locust are not
installed here). Target: the **local zero-dependency stack** — one uvicorn process,
SQLite, embedded Qdrant, offline providers. That is a *dev* topology and must not be
read as a capacity statement.

| Concurrency | Requests | Throughput | Error rate | p50 | p95 | p99 |
|---|---|---|---|---|---|---|
| 5 users / 10 s | 36 | 3.5 rps | **0.0 %** | 593 ms | 6,492 ms | 6,667 ms |
| 20 users / 15 s | 34 | 1.1 rps | **47.1 %** (16 timeouts) | 30,005 ms | 30,294 ms | 30,317 ms |

Raw: `load_5u.json`, `load_20u.json`.

**Reading it honestly:**

* The single-process stack **saturates between 5 and 20 concurrent callers**, and it
  saturates on *writes*, not on routing: every `/v1/route` appends a usage-ledger row
  (ADR-0009), and SQLite serialises writers. The p95 of 6.5 s at 5 users is the
  ledger write queue, not the router (the router itself measures 23 ms p50 in the
  benchmark).
* Therefore the §6 gate "p95 ≤ 800 ms at 50 concurrent" **cannot be verified on this
  machine**. It must be measured on the staging VM with Postgres (concurrent
  writers), ≥ 2 uvicorn workers and a real provider (see HANDOFF item 6).
* One real fix identified from this measurement is worth doing before that run:
  batch the ledger insert (`usage_events` is append-only; one row per request is
  what serialises writers). Tracked as a follow-up in `FINAL_REPORT.md`.

## Backup + restore drill

Command: `python scripts/backup_restore_drill.py`
Raw: `backup_restore_drill.txt`

```
source   : {'organizations': 0, 'users': 0, 'usage_events': 500, 'plans': 6}
restored : {'organizations': 0, 'users': 0, 'usage_events': 500, 'plans': 6}
measured restore/verify time (RTO proxy): 0.01 s
measured data loss (RPO proxy): 0 rows
```

That is the **SQLite** drill (the only database available here). The PostgreSQL path
(`pg_dump` → `pg_restore` into a separate database → row-count diff) is implemented in
the same script and is executed by `make backup-drill` on a machine with `pg_dump`;
it needs a real server and is therefore a HANDOFF item. The runbook targets RTO ≤ 30
min and RPO ≤ 24 h (logical dump) / minutes (provider PITR).

## Chaos checks (behaviour verified by tests, not by killing production)

| Failure | Expected behaviour | Evidence |
|---|---|---|
| Routing LLM down | `/v1/route` returns `fallback: true`, never 5xx | `router/graph.py::_node_route` catches provider errors; `tests/test_router_*` covers the fallback path |
| Redis down | limiter degrades to in-memory, logs once a minute | `backend/app/security/rate_limit.py::RedisRateLimiter.check`; `tests/saas` exercises the interface |
| Qdrant down | routing still answers (Postgres TOC); answer degrades to scope-only; jobs retry | `retrieval/section_rerank.py` swallows `DependencyUnavailable`; worker retry verified in `tests/saas/test_jobs_collections.py` |
| Metering store down | request still served, failure counted, no 5xx | `MeteringMiddleware.dispatch` fails **open** and increments `rag_usage_debit_failures_total` |
| Payment provider down | checkout returns a RFC 7807 502; webhooks are retried by the provider, dead letters reconcile | `backend/app/api/billing.py::_billing_problem`, `BillingService.reconcile` |

The actual "kill the process under load" experiments were **not** run here (they need
the staging environment); the table above records what the code does and where the
test is.

## Observability

* Structured JSON logs with `request_id`/`tenant_id` (no document text, no PII):
  `backend/app/api/observability.py` + the logging config.
* Metrics: `/metrics` (Prometheus text). SaaS counters added this phase:
  `rag_quota_errors_total`, `rag_usage_debit_failures_total`,
  `rag_billing_webhook_total{outcome}`, `rag_ingestion_jobs_failed_total`,
  `rag_llm_cost_micro_usd_total{model}`.
* Alert rules: `deploy/observability/alerts.yml` (validated as YAML in CI).
* Dashboard: `deploy/observability/grafana-dashboard.json`.
* Cardinality rule: tenant id is never a metric label; per-tenant numbers come from
  the usage ledger.

## SLOs (proposed, to be ratified against the staging numbers)

| SLO | Target |
|---|---|
| `/v1/route` availability | 99.9 % / month |
| `/v1/route` p95 (cached TOC) | ≤ 800 ms |
| Answer TTFT p95 | ≤ 2.5 s |
| Ingestion ≤ 200 pages | 99 % within 10 min |
| Webhook delivery | 99 % within 5 min |
