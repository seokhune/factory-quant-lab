---
name: new-universe
description: Draft a multi-asset hypothesis universe (crypto, ETFs, indices, FX, futures, CSV) with asset metadata, calendars, point-in-time FX and a survivorship rule, and check coverage. Use for /new-universe.
---

# New multi-asset universe

AGENTS.md applies; field reference in docs/multi-asset.md (read only the section you need).

1. `python -m qlab new <id> --from examples/multi-inverse-vol.yaml`.
2. Edit `hypotheses/<id>.yaml` `universe`: per asset `symbol`, `source`, `asset_class`, `currency`, `calendar` (+ `multiplier` for futures); `base_currency`; an `fx` entry per other currency; `calendar_policy`; `survivorship` (membership CSV, or `static` with one honest sentence). Non-CSV data: `python -m qlab fetch --source yfinance --symbol SPY --out data/SPY_1d.csv`.
3. Set `portfolio`, `period` (before the holdout boundary), `metrics`, `pass_criteria`, optional `validation` (/walk-forward).
4. `python -m qlab universe <id>`: coverage only, no performance.
5. Show a 6-line summary, then `python -m qlab run <id> --brief --open`.
