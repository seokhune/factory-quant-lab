"""Multiple-testing statistics: PSR, Deflated Sharpe Ratio, Holm-Bonferroni.

References: Bailey & Lopez de Prado (2012, 2014); Holm (1979).
All Sharpe ratios here are per-period (not annualised).
"""
from __future__ import annotations

import math
from statistics import NormalDist
from typing import Dict, List, Optional, Sequence

_N = NormalDist()
EULER_GAMMA = 0.5772156649015329


def _sr_denominator(sr: float, skew: float, kurt: float) -> Optional[float]:
    v = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if not (v > 0) or math.isnan(v):
        return None
    return math.sqrt(v)


def psr(sr: Optional[float], benchmark_sr: float, n_obs: int, skew: Optional[float],
        kurt: Optional[float]) -> Optional[float]:
    """Probabilistic Sharpe Ratio. kurt is non-excess (normal = 3). None if undefined."""
    if sr is None or skew is None or kurt is None or n_obs is None or n_obs < 3:
        return None
    den = _sr_denominator(sr, skew, kurt)
    if den is None:
        return None
    return _N.cdf((sr - benchmark_sr) * math.sqrt(n_obs - 1) / den)


def expected_max_sr(n_trials: int, sr_variance: float) -> float:
    """Expected maximum Sharpe among n_trials unskilled trials (False Strategy Theorem)."""
    if n_trials <= 1 or sr_variance <= 0:
        return 0.0
    a = _N.inv_cdf(1.0 - 1.0 / n_trials)
    b = _N.inv_cdf(1.0 - 1.0 / (n_trials * math.e))
    return math.sqrt(sr_variance) * ((1.0 - EULER_GAMMA) * a + EULER_GAMMA * b)


def trial_sr_variance(trial_srs: Sequence[Optional[float]], n_obs: int) -> float:
    """Variance of Sharpe across trials, floored by the estimator's null variance 1/(T-1).

    The floor keeps the correction conservative when there are few (or very
    similar) trials.
    """
    vals = [s for s in trial_srs if s is not None and not math.isnan(s)]
    floor = 1.0 / max(n_obs - 1, 1)
    if len(vals) < 2:
        return floor
    m = sum(vals) / len(vals)
    var = sum((v - m) ** 2 for v in vals) / (len(vals) - 1)
    return max(var, floor)


def deflated_sharpe(sr: Optional[float], n_obs: int, skew: Optional[float], kurt: Optional[float],
                    n_trials: int, trial_srs: Sequence[Optional[float]] = ()) -> Dict[str, Optional[float]]:
    """DSR = PSR against the expected max Sharpe of n_trials attempts."""
    var = trial_sr_variance(trial_srs, n_obs or 0)
    sr0 = expected_max_sr(max(int(n_trials), 1), var)
    return {"dsr": psr(sr, sr0, n_obs, skew, kurt), "sr0": sr0, "n_trials": int(n_trials),
            "trial_sr_variance": var}


def holm(pvalues: Dict[str, Optional[float]], alpha: float = 0.05) -> Dict[str, dict]:
    """Holm step-down. Returns {key: {p, p_adj, reject}}; None p -> not rejected, p_adj None."""
    valid = sorted(((k, p) for k, p in pvalues.items() if p is not None), key=lambda kv: kv[1])
    m = len(valid)
    out: Dict[str, dict] = {k: {"p": None, "p_adj": None, "reject": False}
                            for k, p in pvalues.items() if p is None}
    running = 0.0
    stop = False
    for i, (k, p) in enumerate(valid):
        adj = min(1.0, (m - i) * p)
        running = max(running, adj)
        reject = (not stop) and p <= alpha / (m - i)
        if not reject:
            stop = True
        out[k] = {"p": p, "p_adj": running, "reject": reject}
    return out
