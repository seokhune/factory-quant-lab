"""Calendar alignment and point-in-time FX conversion for multi-asset panels.

Plain library (not a plugin) because it decides what a strategy is allowed to see.

Policy (sealed with the hypothesis under ``universe.calendar_policy``):

* ``grid``: the common date grid every asset is mapped onto.
  ``business_days`` (Mon-Fri, default), ``all_days`` (24/7), ``union`` (every date any
  asset printed), or ``calendar:<name>`` (e.g. ``calendar:nyse``).
* **as-of join**: a grid date takes the asset's last bar dated on or before it - never a later one.
* **closed vs missing**: if the grid date is *not* a session of the asset's calendar (weekend,
  holiday) the last value is carried and marked ``stale``; if it *is* a session but no bar exists,
  the value stays NaN and is marked ``missing``. Nothing is ever filled with 0.
* ``max_stale_bars`` (default 5): a carried value older than this many grid bars becomes NaN.
* ``boundaries`` + ``boundary_ffill_limit`` (default 0): a value may not be carried across a
  boundary date (e.g. the holdout start) by more than this many grid bars.

FX: ``convert_to_base`` multiplies local prices by the local->base rate taken as-of the same
grid date (or ``fx_lag_bars`` earlier). A rate dated after the price is never used; a missing
rate leaves the converted price NaN.
"""
from __future__ import annotations

from typing import Dict, Iterable, Optional

import numpy as np
import pandas as pd

DEFAULT_POLICY = {"grid": "business_days", "max_stale_bars": 5, "boundary_ffill_limit": 0,
                  "fx_lag_bars": 0}
GRID_PPY = {"business_days": 261, "all_days": 365, "union": 252}


def policy_with_defaults(policy: Optional[dict]) -> dict:
    out = dict(DEFAULT_POLICY)
    out.update(policy or {})
    return out


def to_dates(idx) -> pd.DatetimeIndex:
    """Bar timestamps -> tz-naive session dates."""
    idx = pd.DatetimeIndex(idx)
    if idx.tz is not None:
        idx = idx.tz_convert("UTC").tz_localize(None)
    return idx.normalize()


def make_grid(policy: dict, start, end, calendars: Dict[str, object],
              observed: Iterable[pd.DatetimeIndex] = ()) -> pd.DatetimeIndex:
    g = policy.get("grid", "business_days")
    s, e = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    if s.tzinfo is not None:
        s, e = s.tz_localize(None), e.tz_localize(None)
    if g == "business_days":
        return pd.bdate_range(s, e)
    if g == "all_days":
        return pd.date_range(s, e, freq="D")
    if g == "union":
        out = pd.DatetimeIndex([])
        for o in observed:
            out = out.union(o)
        return out[(out >= s) & (out <= e)]
    if isinstance(g, str) and g.startswith("calendar:"):
        name = g.split(":", 1)[1]
        if name not in calendars:
            raise ValueError(f"calendar_policy.grid uses unknown calendar '{name}'")
        return calendars[name].sessions(s, e)
    raise ValueError(f"unknown calendar_policy.grid '{g}'")


def grid_periods_per_year(policy: dict) -> int:
    g = policy.get("grid", "business_days")
    if isinstance(g, str) and g.startswith("calendar:"):
        return 365 if g.endswith("crypto_24_7") else 252
    return GRID_PPY.get(g, 252)


def asof_align(series: pd.Series, grid: pd.DatetimeIndex, sessions: Optional[pd.DatetimeIndex],
               max_stale_bars: int = 5, boundaries: Iterable = (), boundary_ffill_limit: int = 0):
    """Map one date-indexed series onto ``grid``.

    Returns (values, stale, missing, session) aligned to the grid. ``session`` is True where the
    venue was expected to trade (calendar session) or actually printed a bar.
    """
    s = series.copy()
    s.index = to_dates(s.index)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    obs = s.dropna()
    exact = obs.reindex(grid)
    has_bar = exact.notna().to_numpy()
    is_session = grid.isin(sessions).astype(bool) if sessions is not None else np.ones(len(grid), bool)
    is_session = is_session | has_bar

    # as-of position of the last observation on/before each grid date
    pos = np.searchsorted(obs.index.values, grid.values, side="right") - 1
    vals = np.where(pos >= 0, obs.to_numpy(dtype=float)[np.clip(pos, 0, None)], np.nan) \
        if len(obs) else np.full(len(grid), np.nan)
    obs_dates = np.where(pos >= 0, obs.index.values[np.clip(pos, 0, None)], np.datetime64("NaT", "ns")) \
        if len(obs) else np.full(len(grid), np.datetime64("NaT", "ns"))

    out = np.full(len(grid), np.nan)
    stale = np.zeros(len(grid), bool)
    missing = np.zeros(len(grid), bool)
    # age in grid bars since the observation date
    obs_grid_pos = np.searchsorted(grid.values, obs_dates, side="left")
    age = np.arange(len(grid)) - obs_grid_pos
    bnds = [pd.Timestamp(b).normalize().tz_localize(None) if pd.Timestamp(b).tzinfo else
            pd.Timestamp(b).normalize() for b in boundaries]
    first_seen = obs.index[0] if len(obs) else None
    for i in range(len(grid)):
        if has_bar[i]:
            out[i] = exact.iloc[i]
            continue
        if first_seen is None or grid[i] < first_seen:
            continue                                   # before the asset existed: NaN, not missing
        if is_session[i]:
            missing[i] = True                          # expected bar absent -> stays NaN
            continue
        if np.isnan(vals[i]) or age[i] > max_stale_bars:
            continue
        crossed = [b for b in bnds if pd.Timestamp(obs_dates[i]) < b <= grid[i]]
        if crossed:
            bars_after = int(np.sum((grid >= max(crossed)) & (grid <= grid[i])))
            if bars_after > boundary_ffill_limit:
                continue
        out[i] = vals[i]
        stale[i] = True
    return (pd.Series(out, index=grid), pd.Series(stale, index=grid),
            pd.Series(missing, index=grid), pd.Series(is_session, index=grid))


def fx_rate_series(rate: pd.Series, invert: bool = False) -> pd.Series:
    r = rate.astype(float)
    r = r.where(r > 0)                  # a non-positive rate is invalid -> NaN, never 0
    return 1.0 / r if invert else r


def convert_to_base(prices: pd.DataFrame, currencies: Dict[str, str], base: str,
                    rates: Dict[str, pd.Series], lag_bars: int = 0) -> pd.DataFrame:
    """Convert each column from its quote currency to ``base`` with as-of rates.

    ``rates[ccy]`` is a grid-aligned series of base units per 1 unit of ``ccy``.
    The rate applied on grid row t is the one on row t - lag_bars (never a later row).
    """
    out = prices.copy()
    for col in prices.columns:
        ccy = currencies.get(col, base)
        if ccy == base:
            continue
        if ccy not in rates:
            raise ValueError(f"no FX rate {ccy}->{base} declared for {col} (universe.fx)")
        r = rates[ccy].reindex(prices.index)
        if lag_bars:
            r = r.shift(lag_bars)
        out[col] = prices[col] * r
    return out
