---
name: paper-start
description: Start a paper-trading SIMULATION for a sealed PASS hypothesis (no real orders). Use for /paper-start or when the user asks to paper trade.
---

# Paper start (simulation only)

1. `sh scripts/qlab paper start <id> --brief`. `--exploratory` only if the user explicitly asks after a non-PASS refusal. `--replay-from YYYY-MM-DD` only inside an opened holdout.
2. On REFUSED, quote it and stop. Otherwise reply with session, label, mode and that `/paper-step` advances it.
Simulated results, no real orders, not investment advice.
