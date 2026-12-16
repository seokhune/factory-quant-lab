---
name: new-universe
description: Draft a multi-asset hypothesis universe (crypto, ETFs, indices, FX, futures, CSV) with explicit asset metadata, calendars, FX and a point-in-time survivorship rule, and check its data coverage. Use for /new-universe or when the user wants to test something across several assets.
---

# New multi-asset universe

Rules: AGENTS.md applies. See docs/multi-asset.md. Strategies must be from `python -m qlab plugins` (textbook baselines: equal_weight, sixty_forty, fixed_weights, inverse_vol / naive_risk_parity, sma_cross, buy_and_hold).

1. Pick a new kebab-case id. Start from `examples/multi-inverse-vol.yaml`: `python -m qlab new <id> --from examples/multi-inverse-vol.yaml`.
2. Edit `hypotheses/<id>.yaml` `universe`:
   - one entry per asset with `symbol`, `source` (csv, yfinance, binance_public, ccxt), `asset_class`, `currency`, `calendar` (nyse, fx_24_5, crypto_24_7, weekdays) and `multiplier` for futures;
   - `base_currency`; a `fx` entry for every other quote currency (point-in-time rates);
   - `calendar_policy` (grid business_days by default; max_stale_bars; boundary_ffill_limit 0);
   - `survivorship`: a `membership` CSV (symbol,start,end with listing/delisting dates, never chosen by hindsight) or `static` with one honest sentence.
   For non-CSV sources, first store data: `python -m qlab fetch --source yfinance --symbol SPY --out data/SPY_1d.csv`.
3. Set `portfolio` (rebalance, execution next_close for mixed calendars, caps, optional vol_target), `period` ending before the holdout boundary, `metrics`, `pass_criteria`, and optionally `validation` (see /walk-forward).
4. `python -m qlab universe <id>` - check coverage (first/last bar, missing, stale) and survivorship warnings. This shows no performance.
5. Show the user a 6-line summary, then continue with `/seal` and `/backtest`. After sealing, any change is a new hypothesis id.
Backtest results are not proof of future performance and not investment advice.
