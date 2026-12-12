# Clean-room verification (Phase 8.1)

The point of this check is to prove the branch works from a **fresh clone** with no
leftover caches, no `.env`, and no state from the development session. Nothing below was
run in the working tree; it was run in a throwaway clone.

```
git clone --branch saas-productization <repo> /tmp/rag-clean
cd /tmp/rag-clean
```

| # | Command | Expected | Result |
|---|---|---|---|
| 1 | `ruff check .` | clean | **All checks passed** |
| 2 | `mypy backend ingestion router db` | clean | **no issues, 101 files** |
| 3 | `pytest -q --cov=backend --cov=ingestion --cov=router --cov=db --cov=benchmark --cov-fail-under=80` | ≥ 80 % | **80.38 %, 792 passed, 1 skipped** |
| 4 | `python e2e/local_stack.py start --fresh --port 8021` | API healthy + worker started | **healthy, worker pid recorded** |
| 5 | `python e2e/saas/signup_to_quota.py --base-url http://127.0.0.1:8021` | PASS | **PASS** (3 routing calls, 429 on free plan, ledger matches) |
| 6 | `python e2e/saas/smoke_test.py --base-url http://127.0.0.1:8021` | all checks pass | **17/17** |
| 7 | `python scripts/build_site.py` | regenerates `site/` from evidence | **8 pages written, benchmark read** |
| 8 | `cd frontend && npm ci && npx tsc --noEmit` | clean | **clean** |
| 9 | `npx vitest run` | all pass | **85 passed** |
| 10 | `npm run build` | builds | **built in 3.4 s** |

What this proves: a new machine can clone the branch, run the gates, start the stack, drive
the whole self-serve funnel, and regenerate the published numbers.

What it does **not** prove (impossible in this environment, listed in `HANDOFF.md`):

* the same flow against a **hosted** model (no API keys here);
* the compose/Terraform deployment (no Docker daemon, no cloud account);
* Stripe/Razorpay sandbox transactions (no sandbox keys);
* `trivy` image scans (need Docker).
