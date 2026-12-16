---
name: audit
description: Verify lab integrity (ledger chain, seals, run tokens, results) and recompute attempt-aware corrected verdicts. Use when the user asks to audit, verify or check for tampering or overfitting.
---

# Audit

1. `python -m qlab verify` (tamper check) then `python -m qlab audit` (writes `reports/audit.json` and refreshes `reports/index.html`). Windows fallback `py -3 -m qlab ...`, macOS `python3 -m qlab ...`.
2. Optionally delegate a read-only review to the `auditor` droid with the path `reports/audit.json`.
3. Reply: integrity OK or the exact problem lines; per hypothesis raw verdict, DSR (current attempt count), Holm adjusted p, corrected verdict; the dashboard path.
Never "fix" a problem by editing sealed/, ledger/ or results/. Tampering cannot be repaired, only reported.
