"""Baseline probability forecaster: climatology (the historical base rate of up moves).

Weights: hold every symbol with equal weight (a buy-and-hold baseline, so returns are defined).
``predict_proba``: on row t, the share of bars up to and including t whose close was above the
previous close (expanding mean, at least ``min_obs`` observations, NaN before). This is the
textbook reference forecast that a skilful probability model has to beat on Brier skill.
"""
from qlab.strategies.base import Strategy, strategy


@strategy("base_rate_forecast")
class BaseRateForecast(Strategy):
    defaults = {"min_obs": 20}

    def target_weights(self, bars):
        return bars.close.notna().astype(float).where(bars.close.notna()) / max(len(bars.symbols), 1)

    def predict_proba(self, bars):
        close = bars.close
        prev = close.shift(1)
        up = (close > prev).astype(float).where(close.notna() & prev.notna())
        return up.expanding(min_periods=int(self.params["min_obs"])).mean()
