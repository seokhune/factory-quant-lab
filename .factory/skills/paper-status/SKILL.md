---
name: paper-status
description: Show the status and live-vs-backtest drift of paper-trading simulations. Use for /paper-status.
---

# Paper status

1. `python -m qlab paper status [<id>]` and `python -m qlab paper report [<id>]`.
2. Reply with a short table: session, label (validated / exploratory), mode (live / replay), last bar, bars, return, Sharpe so far, in-sample Sharpe, max drawdown, tracking error; then the report paths and `reports/index.html` (paper section).
3. Keep validated live sessions separate from exploratory or replay ones; only validated live sessions are forward evidence.
Simulated results, no real orders, not investment advice.
