---
name: seal
description: Seal (pre-register) a hypothesis draft with SHA-256 before any result exists, or open the holdout. Use when the user asks to seal, lock or pre-register.
---

# Seal

1. `python -m qlab seal <id>`; holdout only after the in-sample run and only on request: `--phase holdout`.
2. Reply with the printed sha256, attempt number and sealed path. On REFUSED, quote it; a changed idea needs a new id.
