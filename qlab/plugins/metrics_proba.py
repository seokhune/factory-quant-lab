"""metrics.proba - scoring rules for probability forecasts (Brier, Brier skill, ECE).

For hypotheses whose strategy also outputs probabilities. A strategy opts in by implementing
``predict_proba(bars) -> DataFrame`` (same index/columns as ``bars.close``): the value on row t
is the probability, known at the close of bar t, that the event happens. The default event is
``close[t + horizon] > close[t]`` (an up move over the next ``horizon`` bars). The forecast is
checked for lookahead the same way as weights (past values must not change when future bars are
removed), and values outside [0, 1] are an error.

Optional sealed spec block (all keys optional)::

    forecast: {horizon: 1, n_bins: 10, reference: null}   # reference: null = climatology

Metrics (usable in ``metrics`` and ``pass_criteria``; undefined -> None, so a criterion ERRORs):

* ``brier``        mean squared error of the probability (lower is better, 0 = perfect)
* ``brier_skill``  1 - Brier / Brier of the reference forecast (climatology = the base rate of the
                   outcome in the evaluation window, or the constant ``forecast.reference``)
* ``ece``          expected calibration error, ``n_bins`` equal-width bins on [0, 1]
* ``ece_mass``     expected calibration error, ``n_bins`` equal-mass (quantile) bins

A reliability table (per bin: count, mean forecast, observed frequency) is stored with the result
as ``reliability.csv``. scikit-learn (optional) is used for the Brier score when installed; every
score has a pure-numpy implementation, so nothing needs it.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def _arrays(p, y):
    p = np.asarray(p, dtype=float).ravel()
    y = np.asarray(y, dtype=float).ravel()
    if p.shape != y.shape:
        raise ValueError("forecast and outcome must have the same length")
    ok = ~(np.isnan(p) | np.isnan(y))
    p, y = p[ok], y[ok]
    if len(p) and ((p < 0) | (p > 1)).any():
        raise ValueError("probability forecasts must lie in [0, 1]")
    if len(y) and not np.isin(y, (0.0, 1.0)).all():
        raise ValueError("outcomes must be 0 or 1")
    return p, y


def brier_score(p, y):
    """Mean of (p - y)^2. None when there is nothing to score."""
    p, y = _arrays(p, y)
    if not len(p):
        return None
    try:
        from sklearn.metrics import brier_score_loss
        return float(brier_score_loss(y, p))
    except ImportError:
        return float(np.mean((p - y) ** 2))


def brier_skill_score(p, y, reference=None):
    """1 - BS / BS_ref. ``reference``: None = climatology (base rate of y), a float (constant
    forecast) or an array of reference probabilities. None when BS_ref is 0 or undefined."""
    p, y = _arrays(p, y)
    if not len(p):
        return None
    bs = float(np.mean((p - y) ** 2))
    if reference is None:
        ref = np.full_like(y, y.mean())
    else:
        ref = np.broadcast_to(np.asarray(reference, dtype=float), y.shape)
    bs_ref = float(np.mean((ref - y) ** 2))
    if not bs_ref > 0:
        return None
    return 1.0 - bs / bs_ref


def _bins(p, n_bins, strategy):
    if strategy == "width":
        edges = np.linspace(0.0, 1.0, n_bins + 1)
        idx = np.clip(np.digitize(p, edges[1:-1], right=False), 0, n_bins - 1)
        return [np.nonzero(idx == b)[0] for b in range(n_bins)], edges
    if strategy == "mass":
        order = np.argsort(p, kind="mergesort")
        parts = np.array_split(order, min(n_bins, len(p)))
        return parts, None
    raise ValueError("bin strategy must be 'width' or 'mass'")


def reliability_table(p, y, n_bins=10, strategy="width"):
    """Per bin: count, mean forecast, observed frequency, |gap|. None when nothing to score."""
    p, y = _arrays(p, y)
    if not len(p) or int(n_bins) < 1:
        return None
    parts, edges = _bins(p, int(n_bins), strategy)
    rows = []
    for b, ix in enumerate(parts):
        lo = float(edges[b]) if edges is not None else (float(p[ix].min()) if len(ix) else math.nan)
        hi = float(edges[b + 1]) if edges is not None else (float(p[ix].max()) if len(ix) else math.nan)
        n = len(ix)
        mp = float(p[ix].mean()) if n else math.nan      # empty bin: NaN, never 0
        fy = float(y[ix].mean()) if n else math.nan
        rows.append({"bin": b, "lo": lo, "hi": hi, "count": n, "mean_forecast": mp,
                     "observed_freq": fy, "gap": abs(fy - mp) if n else math.nan})
    return pd.DataFrame(rows).set_index("bin")


def expected_calibration_error(p, y, n_bins=10, strategy="width"):
    """ECE = sum_b (n_b / N) |observed_b - mean_forecast_b| over non-empty bins."""
    t = reliability_table(p, y, n_bins, strategy)
    if t is None:
        return None
    t = t[t["count"] > 0]
    return float((t["count"] / t["count"].sum() * t["gap"]).sum())


# --------------------------------------------------------------------------
# forecasts from a strategy
# --------------------------------------------------------------------------
def forecast_probe(strategy, bars, n_probes=6):
    """predict_proba on the full history; raises LookaheadError if past values change on truncation."""
    from qlab.core.integrity import LookaheadError
    full = strategy.predict_proba(bars)
    if not isinstance(full, pd.DataFrame) or not full.index.equals(bars.index):
        raise LookaheadError("predict_proba must return a DataFrame indexed like the bars")
    n = len(bars.index)
    if n >= 20:
        for k in sorted(set(np.linspace(max(10, n // 4), n - 1, n_probes).astype(int))):
            part = strategy.predict_proba(bars.upto(k)).reindex(columns=full.columns)
            a, b = full.iloc[:k].to_numpy(dtype=float), part.to_numpy(dtype=float)
            if a.shape != b.shape or not np.isclose(a, b, atol=1e-9, equal_nan=True).all():
                raise LookaheadError("lookahead detected: a past forecast changes when future bars are removed")
    return full


def build_forecast(strategy, bars, fspec, start, end):
    """(forecast, outcome) as aligned 1-d Series over the evaluation window (all symbols stacked).

    Outcome on row t = 1 if close[t + h] > close[t], 0 if not, NaN when either close is missing
    (including the last h rows of the window: the bars stop at the sealed period end)."""
    h = int(fspec.get("horizon", 1))
    if h < 1:
        raise ValueError("forecast.horizon must be >= 1")
    prob = forecast_probe(strategy, bars).reindex(columns=bars.symbols).astype(float)
    close = bars.close
    fwd = close.shift(-h)
    out = (fwd > close).astype(float).where(fwd.notna() & close.notna())
    prob, out = prob.loc[start:end], out.loc[start:end]
    mi = pd.MultiIndex.from_product([prob.index, prob.columns], names=["time", "symbol"])
    p = pd.Series(prob.to_numpy(dtype=float).ravel(), index=mi)
    y = pd.Series(out.reindex_like(prob).to_numpy(dtype=float).ravel(), index=mi)
    if ((p < 0) | (p > 1)).any():
        raise ValueError("predict_proba returned values outside [0, 1]")
    return p, y


# --------------------------------------------------------------------------
# metric plugin interface: fn(returns, ctx)
# --------------------------------------------------------------------------
def _fc(c):
    p, y = c.get("forecast"), c.get("outcome")
    if p is None or y is None:
        return None
    return p, y, c.get("forecast_spec") or {}


def brier(r, c):
    f = _fc(c)
    return None if f is None else brier_score(f[0], f[1])


def brier_skill(r, c):
    f = _fc(c)
    return None if f is None else brier_skill_score(f[0], f[1], f[2].get("reference"))


def ece(r, c):
    f = _fc(c)
    return None if f is None else expected_calibration_error(f[0], f[1], int(f[2].get("n_bins", 10)), "width")


def ece_mass(r, c):
    f = _fc(c)
    return None if f is None else expected_calibration_error(f[0], f[1], int(f[2].get("n_bins", 10)), "mass")


def apply(ctx, config):
    for name, fn in (("brier", brier), ("brier_skill", brier_skill), ("ece", ece), ("ece_mass", ece_mass)):
        ctx.register("metric", name, fn)
