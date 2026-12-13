## Step 4b — coarse TOC split OFF vs ON (OFFLINE, dev)

- before: `docs\saas\evidence\sprint4\04a_toc_split\dev_offline_split_off\results.json`
- after:  `docs\saas\evidence\sprint4\01_hierarchy\dev_offline_hierarchical\results.json`
- paired cases: 551 (before 551, after 553)

| Metric | before | after | delta | delta 95% CI | regressions | improvements | McNemar p | kept? |
|---|---|---|---|---|---|---|---|---|
| `recall_at_3` | 0.751 | 0.748 | -0.004 | [-0.009, +0.000] | 2 | 0 | 4.79e-01 | no |
| `recall_at_1` | 0.621 | 0.617 | -0.004 | [-0.011, +0.004] | 3 | 1 | 6.17e-01 | no |
