# Step 1c — B2 secrets audit (19 findings)

## Method

1. Reproduced the CI `security` job's scan scope exactly (`ci.yml`: `backend ingestion
   router db tests`, `--exclude-files '\.env\.example$'`) and compared it to
   `.secrets.baseline` by `(path, line, type, hashed_secret)`.
   Result before any change: **19 findings not in the baseline** — `ci_equivalent_pre_audit.txt`.
2. Read every one of the 19 source lines (`scan_ci_scope.json` → the table below) and
   classified it. The question asked of each line: *could this value be a live
   credential?* — i.e. does it come from a real provider, is it unencrypted in the
   repo, and would it grant access if leaked.
3. Acknowledge the false positives in `.secrets.baseline` (the repo's existing
   mechanism — CI compares against it), and remove any real secret. **No line was a
   real secret, so nothing was removed and no source line was edited to silence a
   finding** (detect-secrets suppress-comments would hide future hits on the same
   line; the baseline is the auditable route the repo already uses).
4. Re-ran the CI comparison: `ci_equivalent_post_audit.txt` → no new secrets,
   57 acknowledged findings, exit 0.

## The 19 findings, one verdict each

| # | Location | Value shape | Verdict |
|---|---|---|---|
| 1 | `tests/saas/conftest.py:40` | `TEST_JWT_SECRET = "test-secret-…-only"` — JWT signing key for the test app | False positive: test fixture, not a deployed signing key |
| 2 | `tests/saas/conftest.py:41` | `TEST_API_KEY_SALT = "test-salt-…"` | False positive: test fixture for API-key hashing |
| 3 | `tests/saas/conftest.py:191` | fixture user `password: "correct horse battery"` | False positive: dummy login password for an in-memory test user |
| 4 | `tests/saas/test_accounts.py:22` | `password: "a-very-long-password"` | False positive: password-policy test literal |
| 5 | `tests/saas/test_accounts.py:35` | `password: "short"` | False positive: rejects-too-short test input |
| 6 | `tests/saas/test_accounts.py:85` | `password: "wrong-password-123"` | False positive: negative login test |
| 7 | `tests/saas/test_accounts.py:100` | `password: "definitely-wrong-1"` | False positive: negative login test |
| 8 | `tests/saas/test_accounts.py:104` | `password: "correct horse battery"` | False positive: the positive-path fixture password |
| 9 | `tests/saas/test_accounts.py:159` | `new_password: "another-long-password"` | False positive: password-reset test literal |
| 10 | `tests/saas/test_admin_cli.py:33` | `TEST_PASSWORD = "correct-horse-battery-staple"` | False positive: test-only CLI credential |
| 11 | `tests/saas/test_billing_providers.py:28` | `STRIPE_SECRET = "sk_test_dummy"` | False positive: literal `dummy`, and Stripe test-mode prefix; cannot authenticate |
| 12 | `tests/saas/test_billing_providers.py:29` | `STRIPE_WEBHOOK_SECRET = "whsec_test_dummy"` | False positive: dummy webhook secret |
| 13 | `tests/saas/test_billing_providers.py:30` | `RZP_KEY_SECRET = "rzp_secret_dummy"` | False positive: dummy Razorpay secret |
| 14 | `tests/saas/test_billing_providers.py:31` | `RAZORPAY_WEBHOOK_SECRET = "rzp_whsec_dummy"` | False positive: dummy webhook secret |
| 15 | `tests/saas/test_billing_providers.py:32` | `WRONG_SECRET = "whsec_wrong_value"` | False positive: deliberately wrong value for a rejection test |
| 16 | `tests/saas/test_jobs_collections.py:253` | `password: "another-long-password"` | False positive: test literal |
| 17 | `tests/saas/test_jobs_collections.py:340` | `"http://user:pass@example.com/hook"` | False positive: Basic-Auth-shaped URL for a webhook validation test; `example.com`, literal `pass` |
| 18 | `tests/saas/test_providers.py:230` | `api_key="test-key"` | False positive: stub provider argument |
| 19 | `tests/saas/test_quota.py:18` | `TEST_PASSWORD = "a-very-long-password"` | False positive: test constant |

No finding matched a live credential shape (no `sk_live_`, no `pk_live_`, no real JWT,
no private key, nothing issued by a provider, nothing used outside `tests/`).

## Baseline change

`.secrets.baseline`: 38 → 57 acknowledged findings; the only non-additive change is
`generated_at`. No pre-existing entry was dropped (`git diff` adds 158 lines and
changes 11, of which 10 are unchanged JSON lines re-emitted around the new entries).

## Also fixed so the `security` job is actually green

`bandit -c pyproject.toml -r backend ingestion router db benchmark scripts` was already
failing on `main` with three pre-existing findings in `scripts/`, and my new
`benchmark/judge.py` added a fourth (`B112`, try/except/continue). All four are now
clean (`bandit.txt`, exit 0):

* `benchmark/judge.py` — restructured, no `continue` inside an `except` block.
* `scripts/benchmark_audit.py:139`, `scripts/paired_compare.py:64` — `random.Random` for
  reproducible sampling/statistics; annotated `# nosec B311` (the lines already carried
  the equivalent `# noqa: S311 - not crypto`).
* `scripts/corpus_grow.py:76` — `urllib.request.urlopen` on a URL built from the
  module-level `ARXIV_API` https constant; annotated `# nosec B310`.
