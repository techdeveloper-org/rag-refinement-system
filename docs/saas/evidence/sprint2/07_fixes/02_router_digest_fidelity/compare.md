## A2 — production TOC digest (summary + tf-idf tail) vs benchmark digest

- before: `docs\saas\evidence\sprint2\07_fixes\01_answerability_default\after\results.json`
- after:  `docs\saas\evidence\sprint2\07_fixes\02_router_digest_fidelity\after\results.json`
- paired cases: 249 (before 249, after 249)

| Metric | before | after | delta | delta 95% CI | regressions | improvements | McNemar p | kept? |
|---|---|---|---|---|---|---|---|---|
| `recall_at_1` | 0.422 | 0.418 | -0.004 | [-0.040, +0.032] | 12 | 11 | 1.00e+00 | no |
| `recall_at_3` | 0.522 | 0.522 | +0.000 | [-0.032, +0.032] | 9 | 9 | 8.14e-01 | no |
| `correct` | 0.755 | 0.767 | +0.012 | [-0.012, +0.040] | 4 | 7 | 5.46e-01 | no |
| `refused` | 0.313 | 0.317 | +0.004 | [-0.008, +0.020] | 1 | 2 | 1.00e+00 | no |
| `fallback` | 0.137 | 0.137 | +0.000 | [-0.012, +0.012] | 1 | 1 | 4.79e-01 | no |
