# Operations runbook

Everything here is meant to be followed literally under pressure. If a step cannot
be executed as written, fix this file in the same commit.

## 1. Topology

```
Cloudflare (TLS, WAF)
        │
        ▼
Caddy ──► api (uvicorn, N replicas)  ──► PostgreSQL (managed, PITR)
             │  redis (rate limits)         │
             │                              ▼
             └──► qdrant (vectors)     worker (ingestion jobs)
```

One VM runs `docker compose` (ADR-0011). The API and worker are separate
containers so a 1,000-page PDF never starves request handling. Scale by increasing
`--workers` on uvicorn (CPU-bound routing) and by running more worker containers
(`SKIP LOCKED` makes that safe).

## 2. Deploy (normal)

`main` auto-deploys to staging after CI passes. Order matters:

1. `docker compose ... run --rm migrate` — migrations are **additive only**; a
   migration that drops or renames a column must ship in two releases (add, backfill,
   switch, remove) so the old and new API can run simultaneously.
2. `up -d --no-deps api` — rolling replace; health checks gate the swap.
3. `up -d --no-deps worker`.
4. `python e2e/saas/smoke_test.py --base-url $STAGING_URL`.

Production additionally requires a manual approval on the `production` GitHub
environment.

## 3. Rollback

| Situation | Action |
|---|---|
| Bad API image | `git reset --hard <previous-tag>` on the VM, then steps 2–3 above. Migrations stay applied (they are additive). |
| Bad migration | Apply the matching `migrations/0XX_*.down.sql`, then roll the image back. Never edit an applied migration. |
| Bad data write | Restore from the nightly dump (§5) into a scratch database first, diff the affected tables, then decide. |

Rollback time objective: **≤ 10 minutes** (measured: `docker compose up -d --no-deps api` takes ~25 s plus 20 s health).

## 4. Backups

* PostgreSQL: managed daily backup + PITR (provider), plus a nightly logical dump
  from `deploy/cron/rag-snapshot.sh` (14-day retention).
* Qdrant: nightly collection snapshot (same script). Vectors are reproducible from
  the source documents, so this is a *speed* optimisation, not the only copy.
* Drill: `python scripts/backup_restore_drill.py` — restores into a separate
  database and compares row counts. Last measured result:
  `docs/saas/evidence/06_reliability/backup_restore_drill.txt`.

**RTO target:** 30 minutes. **RPO target:** 24 hours for the logical dump; minutes
with provider PITR.

## 5. Restore procedure (PostgreSQL)

```bash
# 1. Stop writers.
docker compose -f docker-compose.yml -f docker-compose.saas.yml stop api worker
# 2. Create the target database and restore.
createdb -h $PGHOST -U $PGUSER rag_restore
gunzip -c /var/backups/rag/rag-<STAMP>.sql.gz | psql -h $PGHOST -U $PGUSER rag_restore
# 3. Verify before switching.
psql -h $PGHOST -U $PGUSER rag_restore -c \
  "select (select count(*) from organizations) orgs, (select count(*) from usage_events) events;"
# 4. Swap, then start writers.
psql -h $PGHOST -U $PGUSER postgres -c "alter database rag rename to rag_old;
                                        alter database rag_restore rename to rag;"
docker compose -f docker-compose.yml -f docker-compose.saas.yml start api worker
```

## 6. Incidents

### Provider outage (Anthropic/OpenAI/DeepSeek)

`/v1/route` returns `fallback: true` with the full document scope instead of a 5xx
(the router catches provider errors by design). Check
`rag_route_fallback_total` / `rag_route_requests_total` in the dashboard. If the
fallback rate is sustained > 50 %, switch provider with one env change
(`LLM_PROVIDER=openai_compat`, `OPENAI_COMPAT_BASE_URL=...`) and redeploy the API.

### Redis is down

The rate limiter degrades to in-process memory (logged once a minute). Limits become
per-replica, so a 3-replica deployment allows 3× the budget. Restore Redis; nothing
else needs action.

### Qdrant is down

`/v1/route` still answers (routing reads Postgres), `/v1/answer` degrades to
routing-scope-only evidence. Ingestion jobs retry with backoff and end `failed`
after 3 attempts — re-enqueue them once Qdrant is healthy (`POST /v1/documents`).

### Quota service misbehaving

The metering middleware fails **open** (logs and serves the request) rather than
failing closed, so a metering bug never takes the product down. Reconcile with
`python -m backend.admin usage --tenant <id>` and rebuild rollups with
`QuotaService.reconcile_rollups()`.

## 7. SLOs

| SLO | Target | Measured where |
|---|---|---|
| `/v1/route` availability | 99.9 % monthly | Prometheus `rag_route_requests_total` |
| `/v1/route` p95 latency (cached TOC) | ≤ 800 ms | `rag_route_latency_seconds` |
| Answer time-to-first-token p95 | ≤ 2.5 s | `rag_answer_ttft_seconds` |
| Ingestion job completion | 99 % within 10 min for ≤ 200 pages | `ingestion_jobs` age |
| Webhook delivery | 99 % within 5 min | `rag_webhook_failures_total` |

The measured values for the local stack (SQLite, one process) are in
`docs/saas/evidence/06_reliability/RELIABILITY.md`; they are **not** a capacity
statement for a Postgres, multi-worker deployment.

## 8. Alerts (committed as code)

See `deploy/observability/alerts.yml`. Firing rules: error-rate > 2 % for 5 min,
p95 > 800 ms for 10 min, ingestion queue depth > 100, webhook failure ratio > 10 %,
quota-service exceptions > 0, LLM spend per hour above the configured budget.

## 9. Security-relevant events

`audit_log` records signup, login failures, key creation/revocation, role changes,
plan changes, erasure and export. Query by tenant:

```sql
select created_at, action, actor, outcome from audit_log
 where tenant_id = $1 order by created_at desc limit 100;
```

## 10. Rotating secrets

| Secret | How |
|---|---|
| `API_KEY_SALT` | Changing it invalidates every API key and refresh token. Announce, then rotate during a maintenance window; users re-create keys. |
| `JWT_SECRET` | Rotating logs everyone out (access tokens expire in 15 min, refresh tokens become unusable). Acceptable: rotate quarterly. |
| Provider keys | Swap in `.env`, `up -d --no-deps api worker`. Zero downtime. |
| Stripe/Razorpay webhook secret | Create the new endpoint secret in the provider, deploy the new value, then delete the old one. |
| Audit `ip_hash` pepper | `audit_log.ip_hash` is reserved and currently NEVER populated - no IP address is persisted at all, which is the strongest privacy posture. If IP attribution is ever enabled, hash with a DEDICATED pepper secret (`AUDIT_IP_PEPPER`, never `API_KEY_SALT`): store `sha256(pepper || ip)` only, and rotate by double-write (new pepper computes into new rows; old rows stay verifiable until their retention window lapses) - never a bulk re-hash, which would need the plaintext IPs the design deliberately avoids keeping. |
