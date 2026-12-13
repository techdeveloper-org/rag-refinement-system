# Provider smoke — machine cost log

One row per provider call made by `scripts/provider_smoke.py`. The
authoritative spend record is `docs/saas/evidence/sprint3/COST_LOG.md`;
prices come from `config/model_prices.yaml`, so a model missing from
that table shows the conservative default (today: Gemini free tier).

| step | run | router model | generation model | embedder | calls | input tok | output tok | cost USD | cumulative USD |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 03 | provider_smoke 2026-12-13T06:39:23Z | gemini-3.5-flash-lite | gemini-3.5-flash-lite | openai_compat:models/gemini-embedding-001 | 1 | 975 | 44 | 0.017925 | 0.025245 |
| 03 | provider_smoke 2026-12-13T06:39:23Z | gemini-3.5-flash-lite | gemini-3.5-flash-lite | openai_compat:models/gemini-embedding-001 | 1 | 153 | 67 | 0.007320 | 0.025245 |
