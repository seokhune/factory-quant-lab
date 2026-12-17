---
name: seal
description: Seal (pre-register) a confirmed hypothesis draft before any result exists, or open the holdout. Use when the user asks to seal, lock or pre-register.
---

# Seal

1. `sh scripts/qlab show <id> --brief`, show the printed SPEC to the user and wait for an explicit yes (skip only if they already said yes to this exact token).
2. `sh scripts/qlab seal <id> --confirm <token>`. Holdout (after the in-sample run, only on request): `sh scripts/qlab seal <id> --phase holdout`.
3. Reply with the printed sha256 (it starts with the token), attempt number and path. On REFUSED, quote it.
