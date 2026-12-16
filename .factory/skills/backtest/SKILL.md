---
name: backtest
description: Run a sealed hypothesis exactly once (in-sample or sealed holdout) and report the Python-decided verdict. Use when the user asks to backtest or run a sealed hypothesis.
---

# Backtest

1. `python -m qlab backtest <id>` (or `--phase holdout` if the holdout is sealed). Windows fallback `py -3 -m qlab ...`, macOS `python3 -m qlab ...`.
2. Then `python -m qlab report <id> --open`.
3. Reply with the VERDICT line exactly as printed (PASS / FAIL / ERROR), any gate that is not PASS, the paths `reports/<id>/report.html` and `reports/index.html`.
4. If REFUSED (already run / not sealed / holdout locked): say so and stop. Reruns are not allowed.
Always add: backtest results are not proof of future performance and not investment advice.
