## Answerable: correctness and recall@3 (guard against collateral damage)

- before: `docs\saas\evidence\sprint2\04_offline_same_split\results.json`
- after:  `docs\saas\evidence\sprint2\07_fixes\01_answerability_default\after\results.json`
- paired cases: 187 (before 187, after 187)

| Metric | before | after | delta | delta 95% CI | regressions | improvements | McNemar p | kept? |
|---|---|---|---|---|---|---|---|---|
| `correct` | 0.727 | 0.717 | -0.011 | [-0.027, +0.000] | 2 | 0 | 4.79e-01 | no |
| `recall_at_3` | 0.695 | 0.695 | +0.000 | [+0.000, +0.000] | 0 | 0 | 1.00e+00 | no |
