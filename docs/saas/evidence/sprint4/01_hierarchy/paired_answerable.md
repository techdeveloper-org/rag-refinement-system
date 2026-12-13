## Step 1 — answerable dev cases (OFFLINE)

- before: `docs\saas\evidence\sprint4\01_hierarchy\dev_offline_single_call\results.json`
- after:  `docs\saas\evidence\sprint4\01_hierarchy\dev_offline_hierarchical\results.json`
- paired cases: 553 (before 553, after 553)

| Metric | before | after | delta | delta 95% CI | regressions | improvements | McNemar p | kept? |
|---|---|---|---|---|---|---|---|---|
| `recall_at_3` | 0.750 | 0.749 | -0.002 | [-0.011, +0.007] | 4 | 3 | 1.00e+00 | no |
| `recall_at_1` | 0.624 | 0.618 | -0.005 | [-0.018, +0.005] | 7 | 4 | 5.46e-01 | no |
