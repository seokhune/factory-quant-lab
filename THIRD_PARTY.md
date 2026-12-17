# Third-party software and data

Only permissive licenses (MIT / BSD / Apache-2.0 / NCSA) are used. No GPL, AGPL or Commons Clause
components are included or required. Licenses were checked against PyPI metadata, the npm
registry and each project's LICENSE file on 2026-12-17.

## Required Python dependencies

| package | version tested | license | source checked |
|---|---|---|---|
| numpy | 2.5.5 | BSD-3-Clause (bundled parts: 0BSD, MIT, Zlib, CC0-1.0) | https://pypi.org/project/numpy/ |
| pandas | 3.1.2 | BSD-3-Clause | https://pypi.org/project/pandas/ , https://github.com/pandas-dev/pandas/blob/main/LICENSE |
| PyYAML | 6.0.5 | MIT | https://pypi.org/project/PyYAML/ , https://github.com/yaml/pyyaml/blob/main/LICENSE |

## Optional Python dependencies (extras)

| package | extra | version checked | license | source checked |
|---|---|---|---|---|
| ccxt | `[ccxt]` | 4.5.97 | MIT | https://pypi.org/project/ccxt/ , https://github.com/ccxt/ccxt/blob/master/LICENSE.txt |
| yfinance | `[yfinance]` | 1.8.0 | Apache-2.0 | https://pypi.org/project/yfinance/ , https://github.com/ranaroussi/yfinance/blob/main/LICENSE.txt |
| arch | `[stats]`, `[dev]` | 9.0.0 | NCSA (University of Illinois/NCSA Open Source License) | https://pypi.org/project/arch/ , https://github.com/bashtage/arch/blob/main/LICENSE.md |
| scikit-learn | `[stats]`, `[dev]` | 1.10.0 | BSD-3-Clause | https://pypi.org/project/scikit-learn/ , https://github.com/scikit-learn/scikit-learn/blob/main/COPYING |
| quantstats | `[quantstats]` | 0.0.86 | Apache-2.0 | https://pypi.org/project/quantstats/ (License-Expression: Apache-2.0) , https://github.com/ranaroussi/quantstats |
| pytest | `[dev]` | 9.2.0 | MIT | https://pypi.org/project/pytest/ |

## Vendored

| component | version | license | location |
|---|---|---|---|
| TradingView Lightweight Charts™ (standalone production build) | 5.4.0 | Apache-2.0 | `qlab/vendor/lightweight-charts.standalone.production.js`, license text `qlab/vendor/LIGHTWEIGHT-CHARTS-LICENSE.txt` |

The vendored file is unmodified (from https://unpkg.com/lightweight-charts@5.4.0/dist/). Its
copyright header is kept, and reports show the TradingView attribution logo and link required by
the project's terms.

Note: quantstats pulls in its own dependencies (matplotlib, seaborn, scipy, tabulate, yfinance, ...).
They are only installed with the `[quantstats]` extra and are never imported by the core; check their
licenses if you redistribute an environment that contains them.

## Ported code

| project | license | what was ported | where |
|---|---|---|---|
| QuantConnect LEAN https://github.com/QuantConnect/Lean (Copyright 2014 QuantConnect Corporation) | Apache-2.0 | rules from `Common/Orders/Fills/EquityFillModel.cs` (stop-market fill with gap-to-open, limit fill on trade-through with favourable gap), `Common/Orders/Slippage/VolumeShareSlippageModel.cs` (volume-share price impact), `Common/Orders/Fees/BinanceFeeModel.cs` and `BinanceFuturesFeeModel.cs` (maker/taker rule, tier-1 rates as documented defaults); read from the `master` branch on 2026-12-17 | `qlab/plugins/execution_lean.py` (attribution header, list of changes), license text `qlab/vendor/LEAN-LICENSE.txt` |

The port is an independent Python re-implementation of those rules for a weights-based daily engine
(modified: fractions of equity instead of order objects, fees in basis points per asset class,
funding added). LEAN ships no NOTICE file, so only the license and attribution are carried.
`FutureFillModel.cs` and `FuturesExpiryFunctions.cs` were read; nothing from them was needed.

## Design inspiration (no code included)

| project | license | what was borrowed |
|---|---|---|
| DeepSeek Harness (`dsh`) https://github.com/deepseek-ai/deepseek-harness | MIT | the "everything is a plugin" idea: context, services, typed events, undoable registrations |
| Cordis https://github.com/cordiverse/cordis | MIT | same idea (the framework under dsh) |

## Considered and not used

| package | reason |
|---|---|
| backtrader, backtesting.py, vectorbt | GPL / AGPL / Commons Clause style terms, excluded by policy |
| plotly (MIT) | not needed; all charts use Lightweight Charts and HTML tables |

No new required dependency was added in v2: multi-asset alignment, the portfolio engine, purged CV, PBO,
effective trials and paper trading use only numpy and pandas (BSD-3-Clause) and the standard
library. scipy was considered and not needed. yfinance stays an optional extra (Apache-2.0).

## Data

Details and terms per file: [data/README.md](data/README.md).

`data/sample/BTCUSDT_1d.csv` contains Binance spot BTC/USDT daily klines (2017-08-17 to
2026-11-30, open/high/low/close/volume) downloaded from Binance's public market-data API
(`https://data-api.binance.vision/api/v3/klines`), included only for offline tests and the
example. Market data remains subject to the provider's terms of use; check them before any
redistribution or commercial use.

`data/sample/{SPY,TLT,GLD,BTC-USD,EURUSD_X}_1d.csv.gz` contain daily OHLCV bars (split/dividend
adjusted, `auto_adjust=True`) from Yahoo Finance, retrieved with yfinance 1.8.0 (Apache-2.0) on
2026-12-16 for 2010-01-01 to 2026-11-30 (BTC-USD from 2014-09-17), gzip-compressed. Yahoo Finance
data is provided for personal, non-commercial use under Yahoo's terms
(https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html); the files are included only as small
samples for offline tests and the textbook example. Refresh them yourself with
`python -m qlab fetch --source yfinance ...` and check the terms before any redistribution or
commercial use. No data from commercial backtesting platforms is used.

The `data.binance_vision` and `data.fred` sources download nothing at install time and no archive or
FRED data is committed; downloads go to the git-ignored `data/cache/`. Binance archive data
(https://data.binance.vision) is subject to Binance's terms of use; FRED data to
https://fred.stlouisfed.org/legal/ (some series carry third-party copyrights).
