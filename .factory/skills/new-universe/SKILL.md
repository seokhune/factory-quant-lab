---
name: new-universe
description: Draft a multi-asset hypothesis universe (crypto, ETFs, indices, FX, futures, CSV) with asset metadata, calendars, point-in-time FX and a survivorship rule, check coverage, and show the spec for confirmation. Drafting only. Use for /new-universe.
---

# New multi-asset universe (draft, then stop)

AGENTS.md applies; field reference in docs/multi-asset.md (read only the section you need).

1. `sh scripts/qlab new <id> --from examples/multi-inverse-vol.yaml`.
2. Edit `hypotheses/<id>.yaml` `universe`: per asset `symbol`, `source`, `asset_class`, `currency`, `calendar` (+ `multiplier` for futures); `base_currency`; an `fx` entry per other currency; `calendar_policy`; `survivorship` (membership CSV, or `static` with one honest sentence). Non-CSV data: `sh scripts/qlab fetch --source yfinance --symbol SPY --out data/SPY_1d.csv`.
3. Set `portfolio`, `period` (before the holdout boundary), `metrics`, `pass_criteria`, optional `validation` (/walk-forward).
4. `sh scripts/qlab universe <id>` (coverage only), then `sh scripts/qlab show <id> --brief`.
5. STOP: reply with the SPEC lines (per-class costs explicit) and ask for an explicit yes. Only after it, in a later message: `sh scripts/qlab run <id> --confirm <token> --brief`.
