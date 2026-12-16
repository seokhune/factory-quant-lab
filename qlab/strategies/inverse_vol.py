"""Textbook baseline: inverse-volatility weights, a.k.a. naive risk parity (example only).

w_i = (1 / sigma_i) / sum_j (1 / sigma_j), with sigma_i the trailing standard deviation of the
asset's daily returns over ``lookback`` *session* returns (closed-market days carried as stale are
excluded, so a 5-day and a 7-day market are measured on their own trading days). Only
point-in-time members with a price and enough history get a weight. Long only, fully invested,
no forecasts of returns. Registered twice: ``inverse_vol`` and ``naive_risk_parity``.
"""
import numpy as np
import pandas as pd

from qlab.core.universe import investable
from qlab.strategies.base import Strategy, strategy


def _inv_vol(bars, lookback, min_periods):
    close = bars.close
    r = close / close.shift(1) - 1.0
    stale = bars.mask("stale")
    if stale is not None:
        r = r.mask(stale.reindex_like(r).fillna(False).astype(bool))
    # rolling over each asset's own last `lookback` session returns (as of each row)
    vol = pd.DataFrame(index=r.index, columns=r.columns, dtype=float)
    for c in r.columns:
        rc = r[c].dropna()
        vol[c] = rc.rolling(lookback, min_periods=min_periods).std(ddof=1).reindex(r.index).ffill()
    vol = vol.where(close.notna())
    ok = (investable(bars) if bars.is_multi else close.notna()) & vol.gt(0)
    inv = (1.0 / vol).where(ok)
    total = inv.sum(axis=1, min_count=1)
    return inv.div(total, axis=0)


@strategy("inverse_vol")
class InverseVol(Strategy):
    defaults = {"lookback": 63, "min_periods": 0}

    def target_weights(self, bars):
        lb = int(self.params["lookback"])
        mp = int(self.params["min_periods"]) or max(2, int(lb * 0.8))
        return _inv_vol(bars, lb, mp)


@strategy("naive_risk_parity")
class NaiveRiskParity(InverseVol):
    """Alias of inverse_vol (ignores correlations by design)."""
