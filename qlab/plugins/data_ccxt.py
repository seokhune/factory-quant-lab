"""data.ccxt - any ccxt exchange's public OHLCV (no key). Install: pip install -e .[ccxt]

universe.options.exchange defaults to "binance". Symbol format: BTC/USDT.
"""
import pandas as pd

from qlab.core.types import DataSource


class CcxtSource(DataSource):
    name = "ccxt"

    def load_symbol(self, symbol, timeframe, start, end, options):
        try:
            import ccxt  # noqa: WPS433 - optional dependency
        except ImportError as exc:
            raise RuntimeError("ccxt is not installed: pip install -e .[ccxt]") from exc
        ex = getattr(ccxt, options.get("exchange", "binance"))({"enableRateLimit": True})
        since = ex.parse8601(f"{start or '2017-01-01'}T00:00:00Z")
        until = ex.parse8601(f"{end}T23:59:59Z") if end else None
        rows = []
        while True:
            batch = ex.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
            if not batch:
                break
            rows += batch
            since = batch[-1][0] + 1
            if len(batch) < 2 or (until and since > until):
                break
        df = pd.DataFrame(rows, columns=["t", "open", "high", "low", "close", "volume"])
        df.index = pd.to_datetime(df.pop("t"), unit="ms", utc=True)
        df = df[~df.index.duplicated()]
        return df.loc[:pd.Timestamp(end, tz="UTC")] if end else df


def apply(ctx, config):
    ctx.register("data", "ccxt", CcxtSource(ctx.root, config))
