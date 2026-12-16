---
name: seal
description: Seal (pre-register) a hypothesis draft with SHA-256 into the hash-chained ledger before any result exists. Use when the user asks to seal, lock or pre-register a hypothesis, or to open the holdout.
---

# Seal

1. In-sample: `python -m qlab seal <id>` (Windows fallback `py -3 -m qlab ...`, macOS `python3 -m qlab ...`).
2. Holdout (only after the in-sample run, and only when the user asks): `python -m qlab seal <id> --phase holdout`.
3. Report the printed sha256, attempt number and `sealed/<id>/<phase>.json`.
4. If it prints REFUSED, quote the reason. Do not work around it. A changed idea needs a new id and counts as another attempt.
Never edit files under sealed/ or ledger/.
