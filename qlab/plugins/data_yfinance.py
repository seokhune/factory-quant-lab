"""data.yfinance - Yahoo Finance via yfinance. Install: pip install -e .[yfinance]

Unofficial source; check Yahoo's terms for your use. 252 periods/year by default.
Works for equities, ETFs, indices (^GSPC), FX (EURUSD=X), crypto (BTC-USD) and continuous futures
(ES=F, front month with roll gaps). Daily bars are labelled by exchange-local session date.
"""
import pandas as pd

from qlab.core.types import DataSource


class YFinanceSource(DataSource):
    name = "yfinance"
    default_periods_per_year = 252

    def load_symbol(self, symbol, timeframe, start, end, options):
        try:
            import yfinance as yf  # noqa: WPS433 - optional dependency
        except ImportError as exc:
            raise RuntimeError("yfinance is not installed: pip install -e .[yfinance]") from exc
        df = yf.Ticker(symbol).history(start=start or "2000-01-01", end=end, interval=timeframe,
                                       auto_adjust=bool(options.get("auto_adjust", True)))
        df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
        idx = pd.DatetimeIndex(df.index)
        if timeframe in ("1d", "1wk", "1w") and idx.tz is not None:
            # label daily bars by their exchange-local session date (00:00 CET must not become the
            # previous UTC day), then mark them UTC like every other source
            idx = idx.tz_localize(None).normalize().tz_localize("UTC")
        else:
            idx = pd.to_datetime(idx, utc=True)
        df.index = idx
        return df


def apply(ctx, config):
    ctx.register("data", "yfinance", YFinanceSource(ctx.root, config))
