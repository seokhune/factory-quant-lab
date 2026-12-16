"""data.binance_public - Binance public spot klines over HTTPS. No API key, stdlib only.

Tries api.binance.com, then the public market-data mirror data-api.binance.vision.
Symbol format: BTCUSDT. Timeframes: Binance intervals (1d, 4h, 1h, ...).
"""
import json
import urllib.request

import pandas as pd

from qlab.core.types import DataSource

HOSTS = ("https://api.binance.com", "https://data-api.binance.vision")


def _get(path):
    last = None
    for host in HOSTS:
        try:
            with urllib.request.urlopen(host + path, timeout=30) as r:
                data = json.load(r)
            if isinstance(data, list):
                return data
            last = RuntimeError(str(data)[:200])
        except Exception as exc:  # network / region restrictions -> try the next host
            last = exc
    raise RuntimeError(f"Binance public API unreachable: {last}")


class BinancePublicSource(DataSource):
    name = "binance_public"

    def load_symbol(self, symbol, timeframe, start, end, options):
        sym = symbol.replace("/", "").upper()
        t0 = int(pd.Timestamp(start or "2017-01-01", tz="UTC").timestamp() * 1000)
        t1 = int(pd.Timestamp(end, tz="UTC").timestamp() * 1000) if end else None
        rows = []
        while True:
            batch = _get(f"/api/v3/klines?symbol={sym}&interval={timeframe}&startTime={t0}&limit=1000")
            if not batch:
                break
            rows += batch
            t0 = batch[-1][0] + 1
            if len(batch) < 1000 or (t1 and t0 > t1):
                break
        df = pd.DataFrame([r[:6] for r in rows], columns=["t", "open", "high", "low", "close", "volume"])
        df.index = pd.to_datetime(df.pop("t"), unit="ms", utc=True)
        df = df.astype(float)
        return df.loc[:pd.Timestamp(end, tz="UTC")] if end else df


def apply(ctx, config):
    ctx.register("data", "binance_public", BinancePublicSource(ctx.root, config))
