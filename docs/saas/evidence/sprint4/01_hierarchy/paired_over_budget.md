## Step 1 — the 7 documents OVER the 12k budget (OFFLINE)

- before: `docs\saas\evidence\sprint4\01_hierarchy\dev_offline_single_call\results.json`
- after:  `docs\saas\evidence\sprint4\01_hierarchy\dev_offline_hierarchical\results.json`
- paired cases: 54 (before 54, after 54)

| Metric | before | after | delta | delta 95% CI | regressions | improvements | McNemar p | kept? |
|---|---|---|---|---|---|---|---|---|
| `recall_at_3` | 0.685 | 0.667 | -0.018 | [-0.111, +0.074] | 4 | 3 | 1.00e+00 | no |
| `recall_at_1` | 0.518 | 0.463 | -0.056 | [-0.185, +0.056] | 7 | 4 | 5.46e-01 | no |
