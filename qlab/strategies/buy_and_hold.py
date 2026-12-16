"""Baseline: hold every symbol with equal weight. Useful as a benchmark."""
from qlab.strategies.base import Strategy, strategy


@strategy("buy_and_hold")
class BuyAndHold(Strategy):
    defaults = {}

    def target_weights(self, bars):
        return bars.close.notna().astype(float).where(bars.close.notna()) / max(len(bars.symbols), 1)
