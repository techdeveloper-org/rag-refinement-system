## Step 1 — all dev cases (OFFLINE)

- before: `docs\saas\evidence\sprint4\01_hierarchy\dev_offline_single_call\results.json`
- after:  `docs\saas\evidence\sprint4\01_hierarchy\dev_offline_hierarchical\results.json`
- paired cases: 731 (before 731, after 731)

| Metric | before | after | delta | delta 95% CI | regressions | improvements | McNemar p | kept? |
|---|---|---|---|---|---|---|---|---|
| `recall_at_3` | 0.568 | 0.566 | -0.001 | [-0.008, +0.005] | 4 | 3 | 1.00e+00 | no |
| `recall_at_1` | 0.472 | 0.468 | -0.004 | [-0.012, +0.004] | 7 | 4 | 5.46e-01 | no |
