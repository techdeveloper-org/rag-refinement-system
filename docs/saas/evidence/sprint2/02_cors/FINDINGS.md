# STEP 2 — unsafe CORS default

## What was already true (Sprint 1)

`Settings.enforce_production_posture()` already refused to start with
`APP_ENV=production` when `CORS_ALLOWED_ORIGINS` contained `*`, and
`tests/test_production_posture.py::test_wildcard_cors_rejected` pinned it. The
pytest warning ("CORS is configured to allow all origins") only fires in
development, which is the documented behaviour.

So the release bug was **narrower than reported**: the wildcard case was covered,
but an **empty** allow-list was not, and `.env.example` did not document `APP_ENV`
or `CORS_ALLOWED_ORIGINS` at all - the variable a deployment must set was
undiscoverable.

## Change (one thing)

`backend/app/settings.py`: production now also refuses to start when the origin
list is empty or contains only blank strings. Development keeps the wildcard and
keeps the empty list working (asserted), so offline runs and tests are unchanged.

Reasoning recorded as ADR-0014 in `docs/saas/DECISIONS.md`.

## Verification

| command | result |
| --- | --- |
| `pytest tests -k cors` | `4 passed, 618 deselected` (`pytest_k_cors.txt`) |
| production + `CORS_ALLOWED_ORIGINS=[]` | refuses to start (`production_empty_cors_refusal.txt`) |
| full suite **before** the change | `EXIT=0`, 100 % (`pytest_baseline_before_cors_change.txt`) |
| full suite **after** the change | `EXIT=0`, 100 % (`pytest_full_after_cors_change.txt`) |

## Note on the pre-existing `.doc` failure

The mission brief expected
`tests/test_word_formats.py::TestLegacyDoc::test_parser_produces_sections_from_inferred_headings`
to fail on this branch. It does not: `pytest tests/test_word_formats.py` reports
`31 passed`. The baseline full suite is green, so there was no pre-existing
failure to quarantine. No test was edited or deleted to achieve that.
