# Archive data, listing ledger, execution realism, FRED, tear sheets

All of this is opt-in. A hypothesis that does not use these sources or an `execution_model`
section runs exactly as before.

## Binance public archive (`data.binance_vision`)

Monthly zip files from `https://data.binance.vision` (listing via the public S3 bucket), each
verified against its `.CHECKSUM` (SHA-256) and cached in `data/cache/binance_vision/` (git-ignored;
cached files are re-verified on every read, a mismatch is an error). Works where the live REST APIs
are blocked.

```yaml
assets:
  - {symbol: BTCUSDT, source: binance_vision, asset_class: futures, currency: USD, calendar: crypto_24_7,
     options: {market: um}}   # um = USD-M perpetuals (default) | spot; kind: markPriceKlines for mark price (volume NaN)
```

Monthly archives lag by up to one month, and the still-forming month is not in the archive.

### Delisted-inclusive listing ledger

```
python -m qlab.plugins.data_binance_vision ledger --out data/universes/binance_listing_ledger.csv
python -m qlab.plugins.data_binance_vision membership --ledger data/universes/binance_listing_ledger.csv \
    --market um --symbols BTCUSDT,ETHUSDT,LUNAUSDT --out data/universes/my_perps.csv
```

The crawl lists every spot and USD-M symbol once, delisted ones included, with its first and last
monthly kline file; for symbols missing from the newest archive month it reads the daily listing to
pin the last trading day (`status: delisted`, `last_day`). `membership` turns it into the usual
`symbol,start,end` file for `universe.survivorship.membership`, so a universe can hold coins that
were later delisted and never holds one before listing or after delisting.

Point `gate.universe_pit` at the ledger to enforce it on every run:

```yaml
config:
  gate.universe_pit: {listing_ledger: data/universes/binance_listing_ledger.csv}
```

Every `binance_vision` asset must then be in the ledger, and membership before its first month or
after its delisting day is an ERROR. An unreadable ledger is an ERROR, never a skip.

## Execution realism (`execution.lean`)

Rules ported from QuantConnect LEAN (Apache-2.0; see THIRD_PARTY.md). Add a top-level section to a
hypothesis that uses the portfolio engine (multi-asset, or any spec with a `portfolio` section); it
is sealed with the rest of the spec. On the single-asset vector engine it is refused (ERROR).

```yaml
execution_model:
  name: lean
  order_type: market        # market = taker fee; limit = resting order, maker fee when filled
  limit_offset_bps: 0       # buy limit = decision close * (1 - offset); sell = * (1 + offset)
  fees:                     # bps per asset class; classes not listed use cost_models fee_bps
    crypto:  {maker_bps: 10, taker_bps: 10}
    futures: {maker_bps: 2,  taker_bps: 4}
  slippage: {model: volume_share, price_impact: 0.1, volume_limit: 0.025, missing_volume: error}
  stop_loss_pct: 0.1        # optional protective stop per position
  funding:
    BTCUSDT: {source: binance_vision}      # or {path: data/funding/BTCUSDT.csv}
```

* **Fees**: maker for resting limit orders, taker otherwise (LEAN `BinanceFeeModel` rule).
* **Volume-share slippage**: `min(qty / bar volume, volume_limit)^2 * price_impact` of the price
  (LEAN `VolumeShareSlippageModel`). Uses the bar's volume for `next_close` and the previous bar's
  for `next_open`. Missing volume raises unless `missing_volume: fixed`.
* **Limit orders** fill only if a later bar trades strictly through the limit, at the limit or at a
  better open; unfilled orders wait until the next decision replaces them.
* **Stops**: triggered when the bar's low (high for shorts) reaches the stop; filled at the stop, or
  at the open when the bar gapped through it (the worse price), minus slippage. Flat until the next
  decision.
* **Funding**: rates with time in `[bar open, next bar open)` are charged to the weights held in that
  bar (`weight * sum(rates)`; shorts receive positive rates) and show up in `financing`. A held
  funded position on a bar without funding data makes that bar's return NaN. Set
  `cost_models.<class>.funding_bps_annual: 0` for perps when you use real funding.
* Fill prices are applied as `d * (fill / mark - 1)` on top of the engine's mark (close or open).

## FRED (`data.fred`)

`{source: fred, symbols: [DGS10], options: {publication_lag_days: 1}}` reads
`fredgraph.csv` without a key and caches it in `data/cache/fred/`.

**Not point in time**: fredgraph returns the latest revised value for every date, not the value
known then. `publication_lag_days` delays every observation (e.g. 1 for daily yields, about 45 for a
monthly CPI dated the first of its month) but cannot undo revisions. The HTML report shows this
warning for every hypothesis that uses the source.

## QuantStats tear sheet (`report.quantstats`)

`pip install -e .[quantstats]`, then uncomment `report.quantstats` in `lab.yaml`. After each report
it writes `reports/<id>/quantstats_<phase>.html` from the stored net returns. If QuantStats is missing
or fails, it prints a clear skip message; reports are never gates.
