"""Shared helpers for the validation gates (not a plugin)."""
import math

import numpy as np
import pandas as pd


def sharpe(r, ppy):
    r = pd.Series(r).dropna()
    if len(r) < 3:
        return None
    sd = float(r.std(ddof=1))
    return float(r.mean()) / sd * math.sqrt(ppy) if sd > 0 else None


def trial_matrix(run):
    """Eval-window net returns for every configuration of the sealed param grid (cached)."""
    m = run.artifacts.get("trial_matrix")
    if m is None:
        ev = run.artifacts.get("evaluate")
        grid = run.artifacts.get("param_grid") or []
        if ev is None or not grid:
            return None
        m = pd.DataFrame({cfg_name(c): ev(c) for c in grid})
        run.artifacts["trial_matrix"] = m
    return m


def cfg_name(cfg):
    return ",".join(f"{k}={cfg[k]}" for k in sorted(cfg)) or "base"


def pick_best(m, rows, ppy):
    best, name = -np.inf, None
    for c in m.columns:
        s = sharpe(m[c].iloc[rows], ppy)
        if s is not None and s > best:
            best, name = s, c
    return name
