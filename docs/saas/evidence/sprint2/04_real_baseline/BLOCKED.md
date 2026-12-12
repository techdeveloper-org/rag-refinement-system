# STEP 4 — real-model baseline: BLOCKED

Required command:

```
LLM_PROVIDER=openai_compat OPENAI_COMPAT_BASE_URL=https://api.deepseek.com/v1 \
  ROUTER_MODEL=<id from /models> GENERATION_MODEL=<id from /models> \
  python -m benchmark.runner --split dev --out docs/saas/evidence/sprint2/04_real_baseline
```

Cannot run: `OPENAI_COMPAT_API_KEY` is absent from the environment, `.env` and Agent
Drive (`docs/saas/BLOCKERS.md` B1). `scripts/provider_smoke.py` exits 2 with that reason
(`03_provider_smoke/BLOCKED_run.txt`), and `GET https://api.deepseek.com/v1/models`
returns HTTP 401, so the endpoint is reachable and only the credential is missing.

What was run instead, into `04_offline_same_split/`: the identical command with
`LLM_PROVIDER=offline` on the same dev split (249 cases, 35 documents), which is the
paired baseline the sprint's fixes are measured against. Its report prints the provider
triple at the top (offline router + offline extractive answerer), so the two runs cannot
be confused.

Additionally, even with a key this run would measure a **real router with an offline
answerer**: `benchmark/stages.generate_answer` always builds
`ExtractiveGenerationLLM` (`BLOCKERS.md` B3). Fixing that is prerequisite work for a
meaningful real-model baseline.
