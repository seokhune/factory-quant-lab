---
name: paper-step
description: Advance every active paper-trading simulation to the latest complete bar (idempotent) and refresh paper reports. Use for /paper-step and the daily scheduled automation.
---

# Paper step (simulation only, idempotent)

1. `sh scripts/qlab verify --brief`; if not OK, quote the problems and stop.
2. `sh scripts/qlab paper step --brief`, then `sh scripts/qlab paper status --brief`.
3. Reply in at most 6 lines from the printed output ("no new bar" is normal on weekends). Flag tracking error above 1% p.a.
Never edit lab state or change parameters; never open the paper ledger or HTML. Simulated, not investment advice.
