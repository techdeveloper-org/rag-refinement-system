# Sprint 2 — paid-API cost log

Spend cap: USD 15.00 total. Every paid call made by this sprint is recorded here;
`--dry-run` runs and blocked runs cost nothing.

Provider triple used this sprint: **no real provider was reachable** (no API key — see
`docs/saas/BLOCKERS.md` B1). Every number produced in Sprint 2 comes from the shipped
offline providers unless a row below says otherwise. There are no rows, because there
were no paid calls.

| step | run | router model | generation model | embedder | calls | input tok | output tok | cost USD | cumulative USD |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| — | no paid call made this sprint | — | — | offline (hashing) | 0 | 0 | 0 | 0.000000 | 0.000000 |

`scripts/provider_smoke.py` appends a row automatically on the first successful
real-model run, so this file becomes the audit trail the moment a key exists.
