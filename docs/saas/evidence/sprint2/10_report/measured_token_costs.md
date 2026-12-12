# Measured token counts and cost per call

Tokens measured from `docs/saas/evidence/sprint2/09_heldout_final/results.json` (194 cases, 169 routed) and `router_prompt_tokens.txt`; prices from `config/model_prices.yaml` (version 2026-02-11).

| Quantity | Value | Measured or assumed |
|---|---|---|
| router prompt (median over 24 held-out docs) | 2053 tokens | measured |
| router reply | 60 tokens | assumed (1-3 section ids) |
| routed scope the answerer reads, median | 3703 tokens | measured |
| routed scope, mean | 14457 tokens | measured |
| whole document, median | 13129 tokens | measured |
| token reduction, median | 70.3 % | measured |
| answer length, median | 400 chars (~130 tokens) | measured |
| route latency p50 / p95 | 9.2 / 19.5 ms | measured, OFFLINE router |

| Model | route call | answer call (median scope) | answer call (mean scope) | 100 answers over median documents |
|---|---|---|---|---|
| `claude-3-haiku-20240307` | $0.000588 | $0.001088 | $0.003777 | $0.4033 |
| `deepseek-chat` | $0.000620 | $0.001143 | $0.004046 | $0.4308 |
| `claude-sonnet-4-5` | $0.007059 | $0.013059 | $0.045321 | $4.8396 |

'100 answers over median documents' = (route call + answer call on a median-sized full document) x 100, i.e. the price of answering 100 corpus-sized documents. It is the conservative bound (no scope reduction): with the measured 70.3 % reduction the answer call costs the routed scope column instead.

No real model was reachable this sprint, so none of these numbers is a billed amount: they are measured token counts times list prices, and every offline call cost USD 0.00.
