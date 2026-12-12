## A5 — unanswerable: refused (production default gate vs gate off)

- before: `docs\saas\evidence\sprint2\04_offline_same_split\results.json`
- after:  `docs\saas\evidence\sprint2\07_fixes\01_answerability_default\after\results.json`
- paired cases: 62 (before 62, after 62)

| Metric | before | after | delta | delta 95% CI | regressions | improvements | McNemar p | kept? |
|---|---|---|---|---|---|---|---|---|
| `refused` | 0.274 | 0.871 | +0.597 | [+0.468, +0.726] | 0 | 37 | 3.25e-09 | YES |
