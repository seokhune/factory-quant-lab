"""data.yfinance - Yahoo Finance via yfinance. Install: pip install -e .[yfinance]

Unofficial source; check Yahoo's terms for your use. 252 periods/year by default.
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
        df.index = pd.to_datetime(df.index, utc=True)
        return df


def apply(ctx, config):
    ctx.register("data", "yfinance", YFinanceSource(ctx.root, config))
