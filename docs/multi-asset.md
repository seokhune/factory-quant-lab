# Multi-asset research (v2)

A v2 hypothesis lists `universe.assets`, each with its own data source and metadata, and runs on
the weights-based portfolio engine. The v1 form (`source` + `symbols`) still works unchanged.

## Universe

```yaml
universe:
  timeframe: 1d
  base_currency: USD
  calendar_policy: {grid: business_days, max_stale_bars: 5, boundary_ffill_limit: 0, fx_lag_bars: 0}
  assets:
    - {symbol: SPY,      source: csv, asset_class: etf,    currency: USD, calendar: nyse,        options: {path: data/sample/SPY_1d.csv.gz}}
    - {symbol: BTC-USD,  source: csv, asset_class: crypto, currency: USD, calendar: crypto_24_7, options: {path: data/sample/BTC-USD_1d.csv.gz}}
    - {symbol: ES=F,     source: yfinance, asset_class: futures, currency: USD, calendar: weekdays, multiplier: 50}
    - {symbol: ^STOXX50E, source: yfinance, asset_class: index, currency: EUR, calendar: weekdays}
  fx:
    EUR: {symbol: EURUSD=X, source: yfinance, calendar: fx_24_5}     # USD per EUR; invert: true for USDxxx pairs
  survivorship:
    membership: data/universes/my-universe.csv    # or  static: "why this fixed list is not hindsight"
```

* `asset_class`: equity, etf, index, fx, crypto, futures, bond, commodity, cash. Selects the sealed
  cost model. `currency` is the quote currency of the price series. `multiplier` is used for
  contract counts in the trade list (weights are fractions of equity).
* Sources: `csv` (offline, reproducible; `.csv.gz` works), `binance_public` (no key), `ccxt` and
  `yfinance` (optional extras; continuous futures such as `ES=F` are front-month series with roll
  gaps). Check each provider's terms.
* Point-in-time membership: CSV `symbol,start,end` (end empty = still a member; several rows per
  symbol allowed). Weights on non-members are forced to 0 by the engine. If a member's data stops
  before its membership ends (a delisting was dropped), gate `universe_pit` is ERROR.
* `python -m qlab universe <id>` prints coverage (first/last bar, missing, stale, member days)
  without any performance number.

## Calendar alignment

* Calendars (`calendar.builtin`): `nyse` (rule-based holidays incl. Good Friday, Juneteenth from
  2022, observance rules, one-off closures), `fx_24_5`, `crypto_24_7`, `weekdays`. Add your own
  with `ctx.register("calendar", name, obj)`.
* `grid`: `business_days` (default), `all_days`, `union`, or `calendar:<name>`.
* As-of join: a grid date takes the last bar dated on or before it, never a later one.
* Closed vs missing: on a date the asset's calendar is closed, the last value is carried and
  marked `stale` (a flat bar; its return is 0 because the market did not trade). On an expected
  session without a bar the value stays **NaN** and is marked `missing`. A carried value older than
  `max_stale_bars` becomes NaN. Nothing is carried across the holdout boundary beyond
  `boundary_ffill_limit` bars (default 0), and every asset is clipped *before* alignment so a
  holdout bar can never leak in through a fill.
* FX: prices are converted to `base_currency` with the rate as-of the same grid date
  (`fx_lag_bars` earlier if you want to be stricter). A missing or non-positive rate gives NaN.

## Portfolio engine (`engine.portfolio`)

* Strategy targets decided at the close of bar t-1 are filled at the close of bar t
  (`execution: next_close`, default and required for mixed calendars) or the open of bar t
  (`next_open`, single shared calendar only).
* `rebalance`: daily, weekly, monthly, quarterly, never (+ optional `drift_threshold`); the first
  available target is always allocated.
* Per-asset-class `cost_models` (fee, slippage, borrow on shorts, funding p.a.) are filled in from
  `lab.default_cost_models` and sealed. `cash_rate_annual` applies to cash (and to negative cash).
* Risk overlay: `max_weight`, optional `vol_target` (trailing covariance of session returns,
  `vol_lookback`, scale capped by `max_leverage`), then `max_gross` and `max_net`.
* A closed or unpriced market is not traded; its order waits for the next session. A held asset
  with a missing return makes the bar's return NaN (counted against `max_missing_fraction`).

## Strategies (textbook baselines only)

`equal_weight`, `sixty_forty` (`equity`, `bond`, `equity_weight`), `fixed_weights`
(`weights: {SYM: w}`), `inverse_vol` / `naive_risk_parity` (`lookback`, `min_periods`), plus
`sma_cross` and `buy_and_hold`. They are examples of the workflow, not recommendations.

## Validation gates

Configured under `validation` before sealing; each configured gate becomes required.

| gate | what | sealed keys |
|---|---|---|
| `walk_forward` | best training config of `param_grid` scored on the next window; stitched OOS Sharpe and share of positive folds | n_splits, mode, min_train_bars, train_bars, min_oos_sharpe, min_positive_folds |
| `purged_cv` | K contiguous folds, training rows whose label window overlaps the test fold are purged, plus an embargo after it | k, label_horizon, embargo_bars, min_mean_sharpe |
| `pbo` | Probability of Backtest Overfitting by CSCV (Bailey, Borwein, López de Prado, Zhu 2017) | n_blocks, max_pbo |
| `placebo` | circular-shift placebo: eval-window weights rotated by random offsets (near-zero offsets excluded), engine re-run with costs; p = (1 + #placebo ≥ observed) / (1 + n). Tests timing skill (constant weights get p = 1) | n, seed, metric (sharpe\|mean), min_shift, min_block, max_p |
| `reality_check` | Hansen SPA (consistent p), White Reality Check (upper p) and Romano-Wolf StepM over the sealed config + `param_grid` vs a zero or buy-and-hold benchmark; stationary bootstrap, `optimal_block_length`. Needs `pip install -e .[stats]` (arch, NCSA), else ERROR | tests, benchmark (zero\|asset), max_p, reps, seed, block_size |
| `originality` | complexity cap (strategy params + `n_rules` ≤ `max_params`, refused at seal) and duplicate check: max \|corr\| of in-sample returns vs every earlier sealed hypothesis' in-sample results ≥ `max_corr` is FAIL (holdout results are never read) | max_params (required), max_corr (0.9), min_overlap (60) |
| `universe_pit` | survivorship / membership (automatic for multi-asset) | - |

Any plugin gate can be configured this way: a key under `validation` is accepted only when a gate
of that name is mounted, and it then becomes required for the hypothesis. A gate may also expose
`validate_spec(spec, ctx) -> [errors]` to refuse a bad configuration at seal time.

**Effective number of trials** (`lab.dsr_trials`): `raw` = sealed attempts (v1); `grid`
(default) = attempts − 1 + correlation-clustered count of this hypothesis' grid (never fewer than
the raw attempts); `effective` = clustered count over the stored returns of every trial in the lab
(attempts without stored returns count as independent). Clustering is average linkage, merging
while mean pairwise correlation ≥ `lab.trial_cluster_rho` (0.5). The result is the N of the
Deflated Sharpe Ratio; `n_trials_raw` is always reported next to it.

**Attempts that never got sealed count too.** The `ledger.attempts` plugin appends to the
hash-chained `ledger/attempts.jsonl` whenever a draft is created or shown (`qlab new` / `qlab show`;
one record per distinct spec fingerprint, so every parameter variant put in front of the user is on
record, while rewording the title or statement is not) and for exploratory looks
(`ledger_attempts.record_exploratory(lab, label)`). Every record beyond the sealed attempts adds one
independent trial to N in every mode, so N is never below the mode's own count
(`lab.attempts_count_variants: false` counts one per hypothesis id). Each seal anchors the
attempts ledger's length and head hash, so `qlab verify` detects truncation or edits. The dsr_holm
gate data, `qlab audit` (non-brief and `audit.json`) and the HTML report show the **evaporation
curve**: the result's DSR as a function of N.

## Probability forecasts (`metrics.proba`)

A strategy that also implements `predict_proba(bars)` (probability, known at the close of bar t,
that `close[t + horizon] > close[t]`) can be judged with `brier`, `brier_skill` (vs climatology or a
sealed constant `forecast.reference`), `ece` (equal-width bins) and `ece_mass` (equal-mass bins) in
`metrics` and `pass_criteria`. Optional sealed block: `forecast: {horizon: 1, n_bins: 10,
reference: null}`. Forecasts pass the same truncation (lookahead) probe as weights; without a
forecast these metrics are null and their criteria ERROR. A reliability table is stored as
`reliability.csv`. Example: `examples/btc-base-rate-forecast.yaml` (climatological base rate).

## Reports

Multi-asset reports add: equity vs an equal-weight universe, drawdown, stacked weights over time,
rolling Sharpe and volatility, candles for any asset (selector, trade markers), monthly heatmap,
correlation heatmap, per-asset and per-asset-class attribution (additive daily weight × return,
costs and financing), cumulative costs, universe coverage and the validation folds / PBO.
The dashboard lists the asset classes of each hypothesis.
