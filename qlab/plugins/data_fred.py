"""data.fred - FRED economic series without an API key (fredgraph.csv). Stdlib only.

    universe: {source: fred, symbols: [DGS10], timeframe: 1d,
               options: {publication_lag_days: 1}}

Each series becomes a flat bar: open = high = low = close = value, volume NaN. Missing
observations (``.`` or empty) stay NaN. Downloads are cached in ``data/cache/fred/`` (git-ignored);
``options.refresh: true`` downloads again.

POINT-IN-TIME WARNING: fredgraph.csv returns the LATEST REVISED value for every date, not the
value that was known on that date (vintages, see ALFRED). Revised series such as GDP, payrolls or
CPI therefore leak later information into a backtest. FRED also stamps a monthly value with the
first day of the month it describes (CPI for November is dated 11-01 but published in December).
``options.publication_lag_days`` shifts every observation that many calendar days later, so a value
is only visible once it would have been published; choose it per series (e.g. 1 for daily
Treasury yields, ~45 for monthly CPI). The warning is attached to the source and the HTML report.
"""
from __future__ import annotations

import io
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

import pandas as pd

from qlab.core.types import DataSource

URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
PIT_WARNING = ("FRED via fredgraph.csv returns the latest revised values, not point-in-time vintages; "
               "revised series can leak later information. publication_lag_days delays each "
               "observation to reduce look-ahead but cannot undo revisions.")


def http_get(url: str, timeout: float = 60) -> bytes:  # single network choke point (mocked in tests)
    req = urllib.request.Request(url, headers={"User-Agent": "factory-quant-lab"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def parse_fredgraph(text: str, series: str) -> pd.Series:
    df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
    if df.shape[1] < 2:
        raise ValueError(f"FRED {series}: unexpected CSV layout")
    dcol = df.columns[0]
    vcol = series if series in df.columns else df.columns[1]
    vals = pd.to_numeric(df[vcol].replace({".": "", "NA": ""}), errors="coerce")   # missing -> NaN
    idx = pd.to_datetime(df[dcol], utc=True)
    return pd.Series(vals.to_numpy(float), index=pd.DatetimeIndex(idx), name=series)


class FredSource(DataSource):
    name = "fred"
    default_periods_per_year = 252
    pit_warning = PIT_WARNING

    def _cache_path(self, series: str) -> Optional[Path]:
        if self.config.get("cache") is False or self.root is None:
            return None
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", series)
        return Path(self.root) / self.config.get("cache_dir", "data/cache/fred") / f"{safe}.csv"

    def fetch(self, series: str, refresh: bool = False) -> pd.Series:
        path = self._cache_path(series)
        if path is not None and path.exists() and not refresh:
            text = path.read_text(encoding="utf-8")
        else:
            text = http_get(URL.format(series=urllib.parse.quote(series))).decode("utf-8")
            if path is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8", newline="\n")
        return parse_fredgraph(text, series)

    def load_symbol(self, symbol, timeframe, start, end, options):
        lag = options.get("publication_lag_days", self.config.get("publication_lag_days", 0)) or 0
        try:
            lag = int(lag)
        except (TypeError, ValueError):
            raise ValueError("publication_lag_days must be an integer number of days") from None
        if lag < 0:
            raise ValueError("publication_lag_days must be >= 0 (a negative lag is look-ahead)")
        s = self.fetch(symbol, bool(options.get("refresh")))
        s.index = s.index + pd.Timedelta(days=lag)          # visible only once published
        df = pd.DataFrame({"open": s, "high": s, "low": s, "close": s, "volume": float("nan")})
        if start:
            df = df.loc[pd.Timestamp(start, tz="UTC"):]
        if end:
            df = df.loc[:pd.Timestamp(end, tz="UTC")]
        df.attrs["pit_warning"] = PIT_WARNING
        df.attrs["publication_lag_days"] = lag
        return df


def apply(ctx, config):
    ctx.register("data", "fred", FredSource(ctx.root, config))
