---
name: paper-step
description: Advance every active paper-trading simulation to the latest complete public bar (idempotent) and refresh the paper reports. Use for /paper-step and for the daily scheduled automation.
---

# Paper step (simulation only, idempotent)

1. `python -m qlab paper step` (all active sessions; add `<id>` for one). Running it twice for the same bar writes nothing the second time.
2. `python -m qlab verify` - if it is not OK, report the problems verbatim and stop.
3. `python -m qlab paper status`.
4. Reply in at most 6 lines: per session the bars processed ("no new bar" is normal on weekends/holidays), return, Sharpe so far vs in-sample, max drawdown, tracking error vs the shadow backtest, and `reports/paper/<id>.html`. Flag a tracking error above 1% p.a. as data drift to look at.
Never edit paper/ or any lab state, never change parameters. Simulated results, no real orders, not investment advice.
