"""Textbook baseline: equal weight across every investable asset (example, not advice).

On each row the weight is 1/n over assets that are point-in-time members and have a price.
Rebalancing frequency is set by the hypothesis' ``portfolio.rebalance``.
"""
import pandas as pd

from qlab.core.universe import investable
from qlab.strategies.base import Strategy, strategy


@strategy("equal_weight")
class EqualWeight(Strategy):
    defaults = {}

    def target_weights(self, bars):
        ok = investable(bars).astype(float)
        n = ok.sum(axis=1)
        w = ok.div(n.where(n > 0), axis=0)
        return w.where(n > 0, other=float("nan"))
