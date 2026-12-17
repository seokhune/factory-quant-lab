---
name: backtest
description: Run an already sealed hypothesis exactly once and report the Python-decided verdict. Use when the user asks to backtest or run a sealed hypothesis.
---

# Backtest

1. `sh scripts/qlab run <id> --sealed-only --brief` (add `--phase holdout` only if the holdout is sealed). Or delegate to the `backtester` droid. If the hypothesis is not sealed yet, use /seal first.
2. Reply with the printed lines unchanged. On REFUSED, say so and stop; reruns are not allowed.
