"""Textbook moving-average crossover (example only, not investment advice).

Long when the fast simple moving average is above the slow one, flat otherwise.
Works per symbol; with several symbols the weights are split equally.
"""
import pandas as pd

from qlab.strategies.base import Strategy, strategy


@strategy("sma_cross")
class SmaCross(Strategy):
    defaults = {"fast": 50, "slow": 200}

    def target_weights(self, bars):
        close = bars.close
        fast = close.rolling(int(self.params["fast"]), min_periods=int(self.params["fast"])).mean()
        slow = close.rolling(int(self.params["slow"]), min_periods=int(self.params["slow"])).mean()
        long_ = (fast > slow).astype(float)
        weights = long_.where(fast.notna() & slow.notna())  # warm-up stays NaN (= no signal)
        return weights / max(len(bars.symbols), 1)
