---
name: audit
description: Verify lab integrity and recompute attempt-aware corrected verdicts. Use when the user asks to audit, verify or check for tampering or overfitting.
---

# Audit

1. `sh scripts/qlab verify --brief`, then `sh scripts/qlab audit --brief`.
2. Reply with the printed lines. For a written review, delegate to the read-only `auditor` droid with `reports/audit.json`.
Never "fix" a problem by editing lab state; tampering can only be reported.
