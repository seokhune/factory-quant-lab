# Data

Sample files for offline tests and the textbook examples. They are not investment data products;
refresh them from the provider and check its terms before any other use.

| file | instrument | source | period | notes |
|---|---|---|---|---|
| `sample/BTCUSDT_1d.csv` | BTC/USDT spot | Binance public market data API (`data-api.binance.vision`, no key) | 2017-08-17 .. 2026-11-30 | UTC daily klines |
| `sample/SPY_1d.csv.gz` | SPDR S&P 500 ETF | Yahoo Finance via yfinance 1.8.0 | 2010-01-04 .. 2026-11-30 | adjusted OHLC, NYSE sessions |
| `sample/TLT_1d.csv.gz` | iShares 20+ Year Treasury ETF | Yahoo Finance via yfinance | 2010-01-04 .. 2026-11-30 | adjusted OHLC |
| `sample/GLD_1d.csv.gz` | SPDR Gold Shares | Yahoo Finance via yfinance | 2010-01-04 .. 2026-11-30 | adjusted OHLC |
| `sample/BTC-USD_1d.csv.gz` | Bitcoin in USD (Yahoo composite) | Yahoo Finance via yfinance | 2014-09-17 .. 2026-11-30 | 7 days a week, UTC dates |
| `sample/EURUSD_X_1d.csv.gz` | EUR/USD (USD per EUR) | Yahoo Finance via yfinance | 2010-01-01 .. 2026-11-30 | volume empty (NaN); 7 weekday bars missing at the source, kept as NaN |
| `universes/multi-textbook.csv` | point-in-time membership | listing / first-quote dates | - | used by `examples/multi-inverse-vol.yaml` |

Retrieved on 2026-12-16 (UTC). Columns: `timestamp, open, high, low, close, volume`; timestamps are
session dates. Empty cells stay NaN, never 0. The `.csv.gz` files are gzip-compressed CSV
(`pandas.read_csv` reads them directly; the `csv` data source accepts them as paths).

Terms: Binance market data is subject to Binance's terms of use. Yahoo Finance data is provided for
personal, non-commercial use under Yahoo's terms
(https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html). yfinance is an unofficial client
(Apache-2.0) not affiliated with Yahoo. These files are included only as small samples so the
tests and examples run offline.

Refresh (keyless):

```
python -m qlab fetch --source yfinance --symbol SPY --out data/sample/SPY_1d.csv.gz
python -m qlab fetch --source binance_public --symbol BTCUSDT --out data/sample/BTCUSDT_1d.csv
```

`data/cache/` is git-ignored for your own downloads (the `binance_vision` and `fred` sources cache there;
see [docs/data-and-execution.md](../docs/data-and-execution.md)). Binance archive files
(`data.binance.vision`) are subject to Binance's terms; FRED data is subject to the FRED terms of use
(https://fred.stlouisfed.org/legal/) and some series carry their own copyright notes.
