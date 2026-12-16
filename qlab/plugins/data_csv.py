"""data.csv - read OHLCV from local CSV files (offline, reproducible).

universe.options.path is a template, e.g. "data/sample/{symbol}_{timeframe}.csv".
Columns: timestamp, open, high, low, close, volume. Empty cells stay NaN.
"""
from pathlib import Path

import pandas as pd

from qlab.core.types import DataSource


class CsvSource(DataSource):
    name = "csv"

    def load_symbol(self, symbol, timeframe, start, end, options):
        tpl = options.get("path", "data/{symbol}_{timeframe}.csv")
        path = Path(tpl.format(symbol=symbol.replace("/", ""), timeframe=timeframe))
        if not path.is_absolute() and self.root is not None:
            path = Path(self.root) / path
        if not path.exists():
            raise FileNotFoundError(f"CSV not found: {path.name} (see universe.options.path)")
        df = pd.read_csv(path, keep_default_na=True)
        ts = options.get("timestamp_column", "timestamp")
        df.index = pd.to_datetime(df.pop(ts), utc=True)
        if start:
            df = df.loc[pd.Timestamp(start, tz="UTC"):]
        if end:
            df = df.loc[:pd.Timestamp(end, tz="UTC")]
        return df


def apply(ctx, config):
    ctx.register("data", "csv", CsvSource(ctx.root, config))
