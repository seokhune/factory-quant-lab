---
name: paper-start
description: Start a paper-trading SIMULATION for a sealed, PASS hypothesis (no real orders). Use when the user types /paper-start or asks to paper trade a hypothesis.
---

# Paper start (simulation only)

Rules: AGENTS.md applies. No broker, no keys, no real orders, ever.

1. `python -m qlab status` and pick the hypothesis id the user means. It must be sealed and backtested.
2. `python -m qlab paper start <id>`.
   - REFUSED because the corrected verdict is not PASS: tell the user. Only if they explicitly ask for an exploratory run, use `python -m qlab paper start <id> --exploratory` (it is labelled exploratory and shown separately).
   - REFUSED for any other reason (unsealed, ERROR, tampering, holdout rules): report it verbatim and stop.
   - Replay over stored data (`--replay-from YYYY-MM-DD`) is only for a hypothesis whose holdout was sealed and run.
3. Reply with the session id, label, mode, the seal it is locked to, and that `/paper-step` (or the automation in docs/automation.md) advances it one bar at a time.
Always add: simulated results, no real orders, not investment advice.
