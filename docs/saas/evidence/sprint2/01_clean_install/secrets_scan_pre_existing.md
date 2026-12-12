# detect-secrets: findings present on the UNTOUCHED baseline (pre-existing)

Command (the CI security job's scan, run on the branch before any Sprint-2 commit):

    python -m detect_secrets scan --exclude-files '\.env\.example$' backend ingestion router db tests

Compared with the committed `.secrets.baseline` using the CI's key
(filename, line_number, type, hashed_secret). Count: 19

These are not introduced by Sprint 2 and were deliberately NOT added to the
baseline (see docs/saas/BLOCKERS.md B2). Hashes omitted: they are detector
artefacts, not evidence the owner needs to read.

- `tests\saas\conftest.py` line 40 — Secret Keyword
- `tests\saas\conftest.py` line 41 — Secret Keyword
- `tests\saas\conftest.py` line 191 — Secret Keyword
- `tests\saas\test_accounts.py` line 22 — Secret Keyword
- `tests\saas\test_accounts.py` line 35 — Secret Keyword
- `tests\saas\test_accounts.py` line 85 — Secret Keyword
- `tests\saas\test_accounts.py` line 100 — Secret Keyword
- `tests\saas\test_accounts.py` line 104 — Secret Keyword
- `tests\saas\test_accounts.py` line 159 — Secret Keyword
- `tests\saas\test_admin_cli.py` line 33 — Secret Keyword
- `tests\saas\test_billing_providers.py` line 28 — Secret Keyword
- `tests\saas\test_billing_providers.py` line 29 — Secret Keyword
- `tests\saas\test_billing_providers.py` line 30 — Secret Keyword
- `tests\saas\test_billing_providers.py` line 31 — Secret Keyword
- `tests\saas\test_billing_providers.py` line 32 — Secret Keyword
- `tests\saas\test_jobs_collections.py` line 253 — Secret Keyword
- `tests\saas\test_jobs_collections.py` line 340 — Basic Auth Credentials
- `tests\saas\test_providers.py` line 230 — Secret Keyword
- `tests\saas\test_quota.py` line 18 — Secret Keyword
