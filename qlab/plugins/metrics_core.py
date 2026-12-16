"""metrics.core - standard performance metrics.

Each metric is fn(returns, ctx) -> float | None, where returns are per-period
net strategy returns inside the evaluation window (NaN = missing bar) and ctx
carries positions, trades and periods_per_year. Undefined values return None,
never 0.
"""
import math

import numpy as np


def _clean(r):
    return r.dropna()


def _std(r):
    r = _clean(r)
    if len(r) < 2:
        return None
    s = float(r.std(ddof=1))
    return s if s > 0 else None


def total_return(r, c):
    r = _clean(r)
    return float((1 + r).prod() - 1) if len(r) else None


def cagr(r, c):
    r = _clean(r)
    if not len(r):
        return None
    growth = float((1 + r).prod())
    years = len(r) / c["periods_per_year"]
    return growth ** (1 / years) - 1 if growth > 0 and years > 0 else None


def volatility(r, c):
    s = _std(r)
    return s * math.sqrt(c["periods_per_year"]) if s else None


def sr_per_period(r, c):
    s = _std(r)
    return float(_clean(r).mean()) / s if s else None


def sharpe(r, c):
    s = sr_per_period(r, c)
    return s * math.sqrt(c["periods_per_year"]) if s is not None else None


def sortino(r, c):
    r = _clean(r)
    down = r[r < 0]
    if len(r) < 2 or len(down) < 2:
        return None
    dd = float(np.sqrt((down ** 2).sum() / len(r)))
    return float(r.mean()) / dd * math.sqrt(c["periods_per_year"]) if dd > 0 else None


def max_drawdown(r, c):
    r = _clean(r)
    if not len(r):
        return None
    eq = (1 + r).cumprod()
    return float((eq / eq.cummax() - 1).min())


def calmar(r, c):
    a, m = cagr(r, c), max_drawdown(r, c)
    return a / abs(m) if a is not None and m not in (None, 0) else None


def skew(r, c):
    r = _clean(r)
    return float(r.skew()) if len(r) > 2 and _std(r) else None


def kurtosis(r, c):
    """Non-excess kurtosis (normal = 3)."""
    r = _clean(r)
    return float(r.kurt()) + 3.0 if len(r) > 3 and _std(r) else None


def n_obs(r, c):
    return int(r.notna().sum())


def n_missing(r, c):
    return int(r.isna().sum())


def n_trades(r, c):
    t = c["trades"]
    return int((t["kind"] == "entry").sum()) if len(t) else 0


def n_rebalances(r, c):
    """Number of distinct bars on which at least one trade was executed."""
    t = c["trades"]
    return int(t["time"].nunique()) if len(t) else 0


def exposure(r, c):
    p = c["positions"]
    return float((p.abs().sum(axis=1) > 0).mean()) if len(p) else None


def turnover(r, c):
    t = c.get("turnover")
    return float(t.sum() / max(len(t), 1) * c["periods_per_year"]) if t is not None and len(t) else None


METRICS = {f.__name__: f for f in (total_return, cagr, volatility, sharpe, sortino, max_drawdown,
                                    calmar, sr_per_period, skew, kurtosis, n_obs, n_missing,
                                    n_trades, n_rebalances, exposure, turnover)}
ALWAYS = ("sr_per_period", "skew", "kurtosis", "n_obs", "n_missing")


def apply(ctx, config):
    for name, fn in METRICS.items():
        ctx.register("metric", name, fn)
