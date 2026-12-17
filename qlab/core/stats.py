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


# --------------------------------------------------------------------------
# Effective number of trials (correlation clustering)
# --------------------------------------------------------------------------
def effective_trials(returns, rho: float = 0.5, min_overlap: int = 20) -> Dict[str, object]:
    """Number of effectively independent trials among correlated return series.

    Average-linkage agglomerative clustering on the correlation matrix: two clusters merge
    while their average pairwise correlation is >= ``rho``. The number of clusters is the
    effective trial count. A trial with too little overlap (or zero variance) is its own
    cluster (conservative). Also returns the eigenvalue participation ratio
    (sum lambda)^2 / sum lambda^2 as a diagnostic. ``returns``: DataFrame, one column per trial.
    """
    import numpy as np
    import pandas as pd

    df = pd.DataFrame(returns)
    n = df.shape[1]
    if n == 0:
        return {"n_eff": 0, "n_raw": 0, "clusters": [], "n_eff_eigen": None}
    corr = np.array(df.corr(min_periods=min_overlap).to_numpy(dtype=float), copy=True)
    np.fill_diagonal(corr, 1.0)
    clusters = [[i] for i in range(n)]

    def link(a, b):
        vals = corr[np.ix_(a, b)]
        if np.isnan(vals).any():
            return -np.inf          # unknown correlation: never merge (counts as independent)
        return float(vals.mean())

    while len(clusters) > 1:
        best, pair = -np.inf, None
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                v = link(clusters[i], clusters[j])
                if v > best:
                    best, pair = v, (i, j)
        if pair is None or best < rho:
            break
        i, j = pair
        clusters[i] = clusters[i] + clusters[j]
        del clusters[j]
    eig = None
    if not np.isnan(corr).any():
        lam = np.clip(np.linalg.eigvalsh(corr), 0, None)
        eig = float(lam.sum() ** 2 / (lam ** 2).sum()) if (lam ** 2).sum() > 0 else None
    names = list(df.columns)
    return {"n_eff": len(clusters), "n_raw": n, "n_eff_eigen": eig,
            "clusters": [[str(names[k]) for k in c] for c in clusters]}


# --------------------------------------------------------------------------
# Probability of Backtest Overfitting (CSCV)
# --------------------------------------------------------------------------
def pbo_cscv(returns, n_blocks: int = 16, max_combinations: int = 20000, seed: int = 0) -> Dict[str, object]:
    """Probability of Backtest Overfitting via Combinatorially Symmetric Cross-Validation.

    Bailey, Borwein, Lopez de Prado & Zhu (2017). ``returns``: T x N matrix (rows = time,
    columns = strategy configurations). The rows are cut into ``n_blocks`` (even) contiguous
    blocks; for every split into two halves, the configuration with the best in-sample Sharpe is
    ranked out-of-sample. PBO = share of splits where that rank is at or below the median
    (logit <= 0). Returns None values when undefined (fewer than 2 configs or too few rows).
    """
    import itertools

    import numpy as np
    import pandas as pd

    m = pd.DataFrame(returns).dropna(how="any").to_numpy(dtype=float)
    T, N = m.shape if m.ndim == 2 else (0, 0)
    S = int(n_blocks)
    if N < 2 or S < 2 or S % 2 or T < 2 * S:
        return {"pbo": None, "n_configs": N, "n_splits": 0, "logits": [],
                "reason": "need >=2 configs, an even n_blocks and >= 2 rows per block"}
    edges = np.linspace(0, T, S + 1).astype(int)
    cnt = np.array([edges[i + 1] - edges[i] for i in range(S)], dtype=float)
    s1 = np.array([m[edges[i]:edges[i + 1]].sum(axis=0) for i in range(S)])
    s2 = np.array([(m[edges[i]:edges[i + 1]] ** 2).sum(axis=0) for i in range(S)])
    combos = list(itertools.combinations(range(S), S // 2))
    if len(combos) > max_combinations:
        rng = np.random.default_rng(seed)
        combos = [combos[i] for i in sorted(rng.choice(len(combos), max_combinations, replace=False))]

    def sharpe(idx):
        n = cnt[list(idx)].sum()
        mu = s1[list(idx)].sum(axis=0) / n
        var = s2[list(idx)].sum(axis=0) / n - mu ** 2
        var = var * n / max(n - 1, 1)
        sd = np.sqrt(np.where(var > 0, var, np.nan))
        return mu / sd

    logits, degr = [], []
    all_idx = set(range(S))
    for c in combos:
        is_sr = sharpe(c)
        oos_sr = sharpe(tuple(sorted(all_idx - set(c))))
        if np.isnan(is_sr).all() or np.isnan(oos_sr).all():
            continue
        best = int(np.nanargmax(is_sr))
        valid = ~np.isnan(oos_sr)
        rank = (oos_sr[valid] < oos_sr[best]).sum() + 0.5 * ((oos_sr[valid] == oos_sr[best]).sum() + 1)
        w = rank / (valid.sum() + 1)
        logits.append(float(np.log(w / (1 - w))))
        degr.append((float(is_sr[best]), float(oos_sr[best])))
    if not logits:
        return {"pbo": None, "n_configs": N, "n_splits": 0, "logits": [], "reason": "no valid split"}
    lg = np.array(logits)
    return {"pbo": float((lg <= 0).mean()), "n_configs": N, "n_splits": len(lg),
            "logit_median": float(np.median(lg)),
            "is_oos_sharpe_pairs": degr[:2000], "logits": [float(x) for x in lg[:2000]]}


def dsr_evaporation(sr: Optional[float], n_obs: int, skew: Optional[float], kurt: Optional[float],
                    trial_srs: Sequence[Optional[float]] = (), n_now: int = 1,
                    n_points: int = 12) -> List[Dict[str, Optional[float]]]:
    """Deflated Sharpe of one result as a function of the number of trials N ("evaporation curve").

    N runs on a roughly geometric grid from 1 to max(4 * n_now, 10), always including n_now,
    so a reader sees how much of the evidence is left after the attempts the lab has made and
    how fast it vanishes with more."""
    hi = max(4 * int(n_now or 1), 10)
    grid = {1, int(n_now or 1), hi}
    for k in range(n_points):
        grid.add(int(round(hi ** (k / max(n_points - 1, 1)))))
    return [{"n_trials": n, "dsr": deflated_sharpe(sr, n_obs, skew, kurt, n, trial_srs)["dsr"]}
            for n in sorted(x for x in grid if x >= 1)]
